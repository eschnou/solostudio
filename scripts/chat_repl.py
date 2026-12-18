"""Terminal REPL for the SoloStudio assistant, against an in-memory fake studio.

    uv run python scripts/chat_repl.py                       # brief (a), interactive
    uv run python scripts/chat_repl.py --brief c --thinking  # show reasoning
    uv run python scripts/chat_repl.py --brief a -m "make shot 3 shorter" -m "@2 make this one a close-up"
    uv run python scripts/chat_repl.py --idea "A fox in the snow" --duration 20 --aspect 9:16

The first message is the brief (as the UI's new-film flow sends it) unless --no-draft.
Messages starting with `@N ` are sent with focus on shot N. Commands:
    /film     print the film YAML the model sees      /status   render status
    /focus N  set focus to shot N (/focus off)        /still N PATH  register an image as shot N's still
    /ops      list ops applied so far                 /save FILE / /load FILE  film JSON
    /clear    clear chat history                      /quit
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

from solostudio.agent import chat
from solostudio.agent.context import film_yaml, status_summary
from solostudio.agent.testing import FakeStudio
from solostudio.config import load_settings
from solostudio.models import Film

BRIEFS = {
    "a": {"idea": "A lighthouse keeper discovers the light has gone out during a storm", "duration_s": 30,
              "aspect": "16:9", "style": "cinematic", "mood": "moody"},
    "b": {"idea": "Product teaser for a hand-built titanium bicycle", "duration_s": 20, "aspect": "9:16",
              "style": "clean premium", "mood": "confident"},
    "c": {"idea": "A paper boat's journey down a city gutter to the sea", "duration_s": 45, "aspect": "16:9",
              "style": "warm stop-motion feel", "mood": "whimsical"},
    "d": {"idea": "something about autumn", "duration_s": 15, "aspect": "16:9", "style": "", "mood": ""},
}

DIM, BOLD, CYAN, YEL, RED, RESET = "\033[2m", "\033[1m", "\033[36m", "\033[33m", "\033[31m", "\033[0m"


def brief_message(b: dict) -> str:
    bits = [f"{b['duration_s']:g} s", b["aspect"]]
    bits += [x for x in (b.get("style"), b.get("mood")) if x]
    return f"{b['idea']} ({', '.join(bits)})"


async def turn(studio: FakeStudio, settings, pid: str, message: str, focus: dict | None, show_thinking: bool):
    t0 = time.monotonic()
    first_token = None
    thinking_chars = 0
    in_thinking = False
    async for ev in chat.run_turn(studio, settings, pid, message, focus):
        e, d = ev["event"], ev["data"]
        if e in ("thinking", "text") and first_token is None:
            first_token = time.monotonic() - t0
        if e == "thinking":
            thinking_chars += len(d["delta"])
            if show_thinking:
                if not in_thinking:
                    sys.stdout.write(DIM + "· ")
                    in_thinking = True
                sys.stdout.write(d["delta"])
        elif e == "text":
            if in_thinking:
                sys.stdout.write(RESET + "\n")
                in_thinking = False
            sys.stdout.write(d["delta"])
        elif e == "tool":
            if in_thinking:
                sys.stdout.write(RESET + "\n")
                in_thinking = False
            if d["status"] == "running":
                args = json.dumps(d["args"], ensure_ascii=False)
                if len(args) > 160:
                    args = args[:160] + "…"
                sys.stdout.write(f"\n{CYAN}→ {d['name']} {args}{RESET}")
            else:
                colour = CYAN if d["status"] == "ok" else RED
                sys.stdout.write(f"\n{colour}  {'✓' if d['status'] == 'ok' else '✗'} {d['summary']}{RESET}\n")
        elif e == "error":
            sys.stdout.write(f"\n{RED}error: {d['message']}{RESET}\n")
        sys.stdout.flush()
    if in_thinking:
        sys.stdout.write(RESET)
    print(f"\n{DIM}[{time.monotonic() - t0:.1f}s, first token {first_token or 0:.1f}s, "
          f"thinking {thinking_chars} chars]{RESET}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--brief", choices=sorted(BRIEFS), default="a")
    ap.add_argument("--idea")
    ap.add_argument("--duration", type=float, default=30)
    ap.add_argument("--aspect", default="16:9")
    ap.add_argument("--style", default="")
    ap.add_argument("--mood", default="")
    ap.add_argument("--load", help="start from a saved film JSON (skips the first draft)")
    ap.add_argument("--save", help="save the film JSON here at the end")
    ap.add_argument("--no-draft", action="store_true", help="do not send the brief as the first message")
    ap.add_argument("-m", "--message", action="append", default=[], help="send these messages then exit")
    ap.add_argument("--thinking", action="store_true", help="stream the model's reasoning")
    ap.add_argument("--still", action="append", default=[], metavar="N=PATH",
                    help="register an image as shot N's still before the scripted messages (for look_at)")
    ap.add_argument("--quiet-film", action="store_true", help="do not print the film after scripted runs")
    args = ap.parse_args()

    logging.basicConfig(level=logging.WARNING, format=f"{DIM}%(message)s{RESET}")
    logging.getLogger("solostudio.agent").setLevel(logging.INFO)
    settings = load_settings()
    studio = FakeStudio()
    if args.load:
        film = Film.model_validate_json(Path(args.load).read_text())
        studio.set_film(film.id, film)
        pid = film.id
        b = film.brief.model_dump()
    else:
        b = {"idea": args.idea, "duration_s": args.duration, "aspect": args.aspect, "style": args.style,
                 "mood": args.mood} if args.idea else BRIEFS[args.brief]
        pid = studio.create("film", **b)
    print(f"{DIM}project dir: {studio.project_dir(pid)}  model: {settings.llm.base_url}{RESET}")

    focus: dict | None = None

    async def send(text: str) -> None:
        nonlocal focus
        f = focus
        if text.startswith("@"):
            head, _, rest = text.partition(" ")
            n = int(head[1:])
            shots = studio.films[pid].storyboard.shots
            f = {"stage": "story", "shot_id": shots[n - 1].id} if 0 < n <= len(shots) else None
            text = rest
        print(f"\n{BOLD}you{' @' + f['shot_id'] if f and f.get('shot_id') else ''}: {text}{RESET}")
        await turn(studio, settings, pid, text, f, args.thinking)

    async def run() -> None:
        nonlocal focus
        if not args.load and not args.no_draft:
            await send(brief_message(b))
        for spec in args.still:
            n, _, path = spec.partition("=")
            shot = studio.films[pid].storyboard.shots[int(n) - 1]
            studio.add_still(pid, shot.id, Path(path).expanduser())
        for m in args.message:
            if m.strip():
                await send(m)
        if args.message or (not sys.stdin.isatty()):
            if not args.quiet_film:
                print("\n" + film_yaml(studio.view(pid)))
            if args.save:
                Path(args.save).write_text(studio.films[pid].model_dump_json(indent=2))
            return
        while True:
            try:
                line = await asyncio.to_thread(input, f"\n{YEL}> {RESET}")
            except (EOFError, KeyboardInterrupt):
                break
            line = line.strip()
            if not line:
                continue
            if line in ("/quit", "/q", "/exit"):
                break
            if line == "/film":
                print(film_yaml(studio.view(pid)))
            elif line == "/status":
                print(status_summary(studio.view(pid)))
            elif line.startswith("/focus"):
                arg = line.split()[1] if len(line.split()) > 1 else "off"
                shots = studio.films[pid].storyboard.shots
                focus = None if arg == "off" else {"stage": "story", "shot_id": shots[int(arg) - 1].id}
                print(f"focus: {focus}")
            elif line.startswith("/still"):
                _, n, path = line.split(maxsplit=2)
                shot = studio.films[pid].storyboard.shots[int(n) - 1]
                print("registered", studio.add_still(pid, shot.id, Path(path).expanduser()))
            elif line == "/ops":
                for op, a, _src in studio.applied:
                    print(op, json.dumps(a, ensure_ascii=False)[:200])
            elif line.startswith("/save"):
                Path(line.split()[1]).write_text(studio.films[pid].model_dump_json(indent=2))
            elif line.startswith("/load"):
                film = Film.model_validate_json(Path(line.split()[1]).read_text())
                studio.set_film(pid, film.model_copy(update={"id": pid}))
            elif line == "/clear":
                chat.clear_history(studio.project_dir(pid))
            else:
                await send(line)
        if args.save:
            Path(args.save).write_text(studio.films[pid].model_dump_json(indent=2))

    asyncio.run(run())


if __name__ == "__main__":
    main()
