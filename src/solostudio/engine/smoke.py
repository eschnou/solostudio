"""Run one real generation with a live progress line (integration checks).

    uv run python -m solostudio.engine.smoke health
    uv run python -m solostudio.engine.smoke still --prompt "..." [--ref ref.png ...] -o still.png
    uv run python -m solostudio.engine.smoke clip --still still.png --prompt "..." --quality draft -o draft.mp4
    uv run python -m solostudio.engine.smoke clip --still still.png --prompt "..." --quality final --tier high
    uv run python -m solostudio.engine.smoke music --prompt "..." --duration 20 -o song.flac

``--cancel-after S`` cancels the job after S seconds (cancellation test): the
command then lists any leftover ltx/mflux process and exits non-zero if one is found.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

from .. import timing
from ..config import load_settings
from .base import ClipRequest, EngineError, MusicRequest, StillRequest
from .real import RealEngine

BAR = 28


class Line:
    def __init__(self) -> None:
        self.started = time.monotonic()
        self.last = 0.0
        self.log: list[tuple[float, float, str]] = []

    def __call__(self, fraction: float, message: str) -> None:
        elapsed = time.monotonic() - self.started
        self.log.append((round(elapsed, 2), fraction, message))
        filled = int(BAR * fraction)
        bar = "█" * filled + "·" * (BAR - filled)
        sys.stderr.write(f"\r{bar} {fraction * 100:5.1f}%  {elapsed:6.1f}s  {message[:48]:<48}")
        sys.stderr.flush()


def leftovers() -> list[str]:
    out = subprocess.run(["ps", "-axo", "pid,ppid,command"], capture_output=True, text=True, check=False).stdout
    keys = ("ltx-2-mlx generate", "mflux-generate-flux3")
    return [ln.strip() for ln in out.splitlines() if any(k in ln for k in keys) and "smoke" not in ln]


def max_rss_children_gb() -> float:
    import resource

    return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1e9  # bytes on macOS


async def run(args: argparse.Namespace) -> int:
    settings = load_settings()
    engine = RealEngine(settings)
    if args.cmd == "health":
        h = await engine.health()
        print(json.dumps({k: v.model_dump() for k, v in h.items()}, indent=2))
        return 0

    out = Path(args.output).expanduser().resolve()
    if args.cmd == "still":
        w, h = args.width, args.height
        req = StillRequest(prompt=args.prompt, width=w, height=h, seed=args.seed, model=settings.image.model,
                           ref_ids=[Path(r).stem for r in args.ref], ref_paths=[Path(r).resolve() for r in args.ref])
    elif args.cmd == "clip":
        aspect = args.aspect
        if args.width and args.height:
            w, h = args.width, args.height
        else:
            tier = "draft" if args.quality == "draft" else args.tier
            w, h = timing.RESOLUTIONS[aspect][tier]
        frames = args.frames or timing.frames_for(args.duration, args.fps)
        model = settings.video.draft_model if args.quality == "draft" else settings.video.final_model
        req = ClipRequest(prompt=args.prompt, still_id="smoke", still_path=Path(args.still).resolve(), width=w,
                          height=h, frames=frames, fps=args.fps, seed=args.seed, model=model, audio=not args.no_audio)
    elif args.cmd == "music":
        req = MusicRequest(prompt=args.prompt, lyrics=args.lyrics, duration_s=args.duration, seed=args.seed,
                           bpm=args.bpm)
    else:
        raise SystemExit(f"unknown command {args.cmd}")

    line = Line()
    print(f"estimate: {engine.estimate_s(req):.0f} s", file=sys.stderr)
    if args.cmd == "still":
        coro = engine.still(req, out, line)
    elif args.cmd == "clip":
        coro = engine.clip(req, out, line)
    else:
        coro = engine.music(req, out, line)
    task = asyncio.create_task(coro)
    code = 0
    try:
        if args.cancel_after:
            done, _ = await asyncio.wait({task}, timeout=args.cancel_after)
            if not done:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                sys.stderr.write("\n")
                await asyncio.sleep(0.5)
                left = leftovers()
                partial = list(out.parent.glob(f".{out.stem}.*.part*"))
                print(json.dumps({"cancelled": True, "leftover_processes": left,
                                  "partial_files": [str(p) for p in partial], "output_exists": out.exists()}))
                return 1 if left or partial else 0
        result = await task
        sys.stderr.write("\n")
        report = {"result": result.model_dump(), "elapsed_s": round(time.monotonic() - line.started, 1),
                  "estimate_s": engine.estimate_s(req), "output": str(out),
                  "max_rss_children_gb": round(max_rss_children_gb(), 2)}
        print(json.dumps(report, indent=2))
        if args.progress_log:
            Path(args.progress_log).write_text("\n".join(json.dumps(x) for x in line.log))
    except EngineError as e:
        sys.stderr.write("\n")
        print(f"EngineError: {e}", file=sys.stderr)
        code = 2
    return code


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m solostudio.engine.smoke", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("health")

    def common(sp: argparse.ArgumentParser, default_out: str) -> None:
        sp.add_argument("--prompt", "-p", required=True)
        sp.add_argument("--seed", type=int, default=7)
        sp.add_argument("--output", "-o", default=default_out)
        sp.add_argument("--cancel-after", type=float, default=None, help="cancel after N seconds (test)")
        sp.add_argument("--progress-log", default=None, help="write (t, fraction, message) lines here")

    sp = sub.add_parser("still")
    common(sp, "smoke-still.png")
    sp.add_argument("--width", type=int, default=768)
    sp.add_argument("--height", type=int, default=448)
    sp.add_argument("--ref", action="append", default=[], help="reference image (repeatable)")

    sp = sub.add_parser("clip")
    common(sp, "smoke-clip.mp4")
    sp.add_argument("--still", required=True)
    sp.add_argument("--quality", choices=["draft", "final"], default="draft")
    sp.add_argument("--tier", choices=["standard", "high"], default="standard", help="final tier")
    sp.add_argument("--aspect", default="16:9", choices=sorted(timing.RESOLUTIONS))
    sp.add_argument("--width", type=int, default=None)
    sp.add_argument("--height", type=int, default=None)
    sp.add_argument("--duration", type=float, default=4.0)
    sp.add_argument("--frames", type=int, default=None)
    sp.add_argument("--fps", type=int, default=24)
    sp.add_argument("--no-audio", action="store_true")

    sp = sub.add_parser("music")
    common(sp, "smoke-music.flac")
    sp.add_argument("--lyrics", default="")
    sp.add_argument("--duration", type=float, default=20.0)
    sp.add_argument("--bpm", type=float, default=None)

    args = p.parse_args(argv)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        left = leftovers()
        print(f"\ninterrupted; leftover processes: {left or 'none'}", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
