"""What the model sees of the project: compact film YAML, slot status, focus,
and the trimmed conversation history."""

from __future__ import annotations

import json
from typing import Any

import yaml

from .. import timing
from ..models import Film, Mix, ProjectView

_MIX_DEFAULTS = Mix().model_dump()


class _Dumper(yaml.SafeDumper):
    pass


def _str_presenter(dumper: yaml.SafeDumper, data: str):
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_Dumper.add_representer(str, _str_presenter)


def _dump(obj: Any) -> str:
    return yaml.dump(obj, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=10_000).rstrip()


def _prune(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def film_yaml(view: ProjectView) -> str:
    """The film as the model needs it: intent only, no seeds/take ids/timestamps,
    shots annotated with their number, timecode and render status."""
    film = view.film
    parts: list[str] = []
    parts.append(_dump({"title": film.title}))
    parts.append(_dump({"brief": _prune(film.brief.model_dump())}))
    look = _prune(film.look.model_dump(exclude={"motion_style"}))
    parts.append(_dump({"look": look}) if look else "look: {}  # not set yet")
    if film.cast:
        cast = []
        for c in film.cast:
            entry = _prune({"id": c.id, "name": c.name, "kind": c.kind, "description": c.description})
            slot = view.status.cast.get(c.id)
            if slot and slot.state != "missing":
                entry["reference_image"] = slot.state
            cast.append(entry)
        parts.append(_dump({"cast": cast}))
    else:
        parts.append("cast: []")

    sb = film.storyboard
    total = timing.total_duration(film)
    head = f"storyboard:  # {len(sb.shots)} shots, {total:g}s total (target {film.brief.duration_s:g}s)"
    lines = [head]
    if sb.logline:
        lines.append("  " + _dump({"logline": sb.logline}))
    if sb.shots:
        lines.append("  shots:")
        t = 0.0
        for i, shot in enumerate(sb.shots, 1):
            d = {"id": shot.id, "title": shot.title, "description": shot.description,
                 "keyframe_prompt": shot.keyframe_prompt, "motion_prompt": shot.motion_prompt,
                 "sound": shot.sound, "duration_s": shot.duration_s, "cast": shot.cast,
                 "transition": shot.transition if shot.transition != "cut" else None, "notes": shot.notes}
            renders = _shot_renders(view, shot.id)
            if renders:
                d["renders"] = renders
            block = _dump([_prune(d)])
            lines.append(f"  # Shot {i} · {t:g}–{t + shot.duration_s:g}s")
            lines.extend("  " + ln for ln in block.splitlines())
            t += shot.duration_s
    else:
        lines.append("  shots: []  # empty: no storyboard yet")
    parts.append("\n".join(lines))

    st = film.soundtrack
    sound = _prune({"prompt": st.prompt, "lyrics": st.lyrics, "bpm": st.bpm})
    music = view.status.music.state
    if music != "missing":
        sound["music_take"] = music
    parts.append(_dump({"soundtrack": sound}) if sound else "soundtrack: {}  # not described yet")

    mix = {k: v for k, v in film.mix.model_dump().items() if v != _MIX_DEFAULTS.get(k)}
    if mix:
        parts.append(_dump({"mix": mix}))
    if film.titles:
        titles = []
        for tt in film.titles:
            titles.append(_prune({
                "id": tt.id, "text": tt.text, "kind": tt.kind, "shot": tt.shot,
                "start_s": tt.start_s, "duration_s": tt.duration_s, "position": tt.position,
            }))
        parts.append(_dump({"titles": titles}))
    return "\n".join(parts)


def _shot_renders(view: ProjectView, shot_id: str) -> str:
    st = view.status.shots.get(shot_id)
    if not st:
        return ""
    bits = [f"{name} {slot.state}" for name, slot in (("still", st.still), ("draft", st.draft), ("final", st.final))
            if slot.state != "missing"]
    return ", ".join(bits)


def status_summary(view: ProjectView) -> str:
    """One compact paragraph of what exists: used in the prompt and by get_status."""
    film = view.film
    shots = film.storyboard.shots
    if not shots:
        return "Nothing rendered yet (no storyboard)."
    counts: dict[str, dict[str, int]] = {k: {"ready": 0, "stale": 0, "missing": 0} for k in ("still", "draft", "final")}
    for shot in shots:
        st = view.status.shots.get(shot.id)
        for k, tally in counts.items():
            tally[getattr(st, k).state if st else "missing"] += 1
    n = len(shots)

    def fmt(k: str, label: str) -> str:
        c = counts[k]
        if c["ready"] == n:
            return f"{label}: all {n} ready"
        bits = [f"{c['ready']}/{n} ready"]
        if c["stale"]:
            bits.append(f"{c['stale']} stale")
        return f"{label}: " + ", ".join(bits)

    rendered = any(counts[k]["ready"] or counts[k]["stale"] for k in counts) or view.status.music.state != "missing" \
        or any(slot.state != "missing" for slot in view.status.cast.values())
    if not rendered:
        return "Nothing has been rendered yet, so no change makes anything stale (don't mention re-rendering)."
    parts = [fmt("still", "stills"), fmt("draft", "draft clips"), fmt("final", "final clips")]
    if film.cast:
        ready = sum(1 for c in film.cast if (s := view.status.cast.get(c.id)) and s.state == "ready")
        parts.append(f"cast references: {ready}/{len(film.cast)} ready")
    parts.append(f"music: {view.status.music.state}" if film.soundtrack.prompt else "music: not described")
    return "; ".join(parts) + "."


def shot_label(film: Film, shot_id: str) -> str:
    for i, s in enumerate(film.storyboard.shots, 1):
        if s.id == shot_id:
            return f"shot {i} ({s.id}{', “' + s.title + '”' if s.title else ''})"
    return shot_id


def focus_line(view: ProjectView, focus: dict | None) -> str:
    if not focus:
        return ""
    bits = []
    stage = focus.get("stage")
    if stage:
        bits.append(f"The user is on the {stage} stage.")
    shot_id = focus.get("shot_id")
    if shot_id and view.film.shot(shot_id):
        bits.append(f"They have {shot_label(view.film, shot_id)} selected: “this shot” / “here” means it.")
    return " ".join(bits)


def focus_note(view: ProjectView, focus: dict | None) -> str:
    """Short context line prefixed to the user's message when a shot is selected."""
    shot_id = (focus or {}).get("shot_id")
    if not shot_id or not view.film.shot(shot_id):
        return ""
    return f"[selected in the UI: {shot_label(view.film, shot_id)}; “this shot”/“this one”/“here” means it]"


# ───────────────────────────── history ─────────────────────────────

CHARS_PER_TOKEN = 3.5
HISTORY_TOKEN_BUDGET = 6000
MAX_MESSAGE_CHARS = 4000
MAX_ARG_CHARS = 400


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 4


def _compact_args(name: str, args: Any) -> dict:
    """Arguments of a past tool call, shortened for the history: big payloads are
    summarised (the current film is in the system prompt anyway)."""
    if not isinstance(args, dict):
        return {}
    if name == "write_storyboard":
        shots = args.get("shots") if isinstance(args.get("shots"), list) else []
        return {"logline": args.get("logline", ""),
                "shots": [{"title": s.get("title", ""), "duration_s": s.get("duration_s")}
                          for s in shots if isinstance(s, dict)]}
    out = {}
    for k, v in args.items():
        if k == "_raw":
            continue
        if isinstance(v, str) and len(v) > MAX_ARG_CHARS:
            v = v[:MAX_ARG_CHARS] + "…"
        out[k] = v
    return out


def _turn_messages(assistant: dict, index: int) -> list[dict]:
    """A past assistant turn as the model would have produced it: its tool calls (compact
    arguments) with their one-line results, then its reply."""
    out: list[dict] = []
    tools = [t for t in assistant.get("tools") or [] if t.get("name")]
    if tools:
        calls = []
        for i, t in enumerate(tools):
            cid = f"h{index}_{i}"
            calls.append({"id": cid, "type": "function", "function": {
                "name": t["name"], "arguments": json.dumps(_compact_args(t["name"], t.get("args")),
                                                           ensure_ascii=False)}})
        out.append({"role": "assistant", "content": None, "tool_calls": calls})
        for call, t in zip(calls, tools):
            summary = t.get("summary") or ""
            out.append({"role": "tool", "tool_call_id": call["id"],
                        "content": summary if t.get("ok", True) else f"Error: {summary}"})
    text = (assistant.get("text") or "").strip()
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[:MAX_MESSAGE_CHARS] + " […]"
    error = assistant.get("error")
    if error and error != "stopped":
        text = (text + f"\n(This reply failed: {error[:160]})").strip()
    if error == "stopped":
        text = (text + " …(stopped by the user)").strip()
    out.append({"role": "assistant", "content": text or "Done."})
    return out


def conversation(history: list[dict], message: str, budget_tokens: int = HISTORY_TOKEN_BUDGET) -> list[dict]:
    """Prior turns (newest kept, within the token budget) followed by the current user message.
    Past assistant turns keep their tool calls in compact form so the model keeps seeing that
    changes are made by calling tools, never by saying so."""
    turns: list[list[dict]] = []
    for i, m in enumerate(history):
        role = m.get("role")
        if role == "user":
            text = (m.get("text") or "").strip()
            if len(text) > MAX_MESSAGE_CHARS:
                text = text[:MAX_MESSAGE_CHARS] + " […]"
            if turns and len(turns[-1]) == 1:  # two user messages in a row: merge
                turns[-1][0]["content"] += "\n\n" + text
            else:
                turns.append([{"role": "user", "content": text}])
        elif role == "assistant" and turns and turns[-1][-1]["role"] == "user":
            turns[-1].extend(_turn_messages(m, i))
    # A trailing user message without an answer (e.g. the server was down) merges into this one.
    current = {"role": "user", "content": message}
    if turns and len(turns[-1]) == 1:
        current["content"] = turns.pop()[0]["content"] + "\n\n" + message
    kept: list[list[dict]] = []
    used = estimate_tokens(message)
    for turn in reversed(turns):
        cost = sum(estimate_tokens(json.dumps(m, ensure_ascii=False)) for m in turn)
        if used + cost > budget_tokens:
            break
        kept.append(turn)
        used += cost
    kept.reverse()
    return [m for turn in kept for m in turn] + [current]
