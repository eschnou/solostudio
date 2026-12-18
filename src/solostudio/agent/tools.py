"""The tools the model can call: film ops (from `ops.py`) plus studio tools.

`ToolBox.run(name, args)` executes one call against `StudioActions` and returns a
`ToolOutcome`: a one-line `summary` for the UI and a short `content` for the model
(summary plus the ids it needs, never the whole film), and for `look_at` the
images to show the model.
"""

from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass, field
from typing import Any

from .. import ops, timing
from ..actions import StudioActions
from ..models import Film, Job
from .context import shot_label, status_summary

MAX_LOOK_IMAGES = 6
LOOK_MAX_PX = 768

_ID_LIST = {"type": "array", "items": {"type": "string"}}

STUDIO_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "generate_stills",
            "description": "Queue still (keyframe image) generation. Only when the user asks for stills/images. "
            "Without shot_ids: every shot whose still is missing or stale.",
            "parameters": {
                "type": "object",
                "properties": {
                    "shot_ids": {**_ID_LIST, "description": "Shot ids; omit for all that need one"},
                    "force": {"type": "boolean", "description": "Make a new take even if the current one is fresh"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_cast_refs",
            "description": "Queue reference images for cast members (keeps characters/props consistent across "
            "stills). Only when the user asks.",
            "parameters": {
                "type": "object",
                "properties": {"cast_ids": {**_ID_LIST, "description": "Cast ids; omit for all that need one"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_music",
            "description": "Queue the soundtrack generation from the soundtrack description. Only when the user asks.",
            "parameters": {
                "type": "object",
                "properties": {"force": {"type": "boolean", "description": "New take even if one is fresh"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "render_clips",
            "description": "Queue video clips (image-to-video from each shot's still). 'draft' is a fast low-res "
            "preview (~40 s per shot), 'final' is full quality (~2 min per shot). Shots without a still get one "
            "first. Only when the user asks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "shot_ids": {**_ID_LIST, "description": "Shot ids; omit for all that need one"},
                    "quality": {"type": "string", "enum": ["draft", "final"], "default": "draft"},
                    "force": {"type": "boolean", "description": "New take even if the current one is fresh"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_status",
            "description": "What is rendered: per shot still/draft/final state (ready, stale, missing), cast "
            "references and music.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "look_at",
            "description": "See generated images (shot stills and/or cast reference images) to critique or "
            "compare them. At most 6 at once. Omit both lists to see every shot still.",
            "parameters": {
                "type": "object",
                "properties": {"shot_ids": _ID_LIST, "cast_ids": _ID_LIST},
            },
        },
    },
]

STUDIO_TOOL_NAMES = {t["function"]["name"] for t in STUDIO_TOOLS}


def all_tools() -> list[dict[str, Any]]:
    return ops.agent_tools() + STUDIO_TOOLS


def tool_names() -> set[str]:
    return {t["function"]["name"] for t in all_tools()}


@dataclass
class ToolOutcome:
    ok: bool
    summary: str  # one line for the UI / history digest
    content: str  # what the model reads
    images: list[tuple[str, str]] = field(default_factory=list)  # (caption, data URL)


# Rough job durations (s) on the target machine, used when a Job has no eta.
_ETA = {"still": 16, "ref": 16, "music": 60}


def _job_eta(job: Job, film: Film) -> float:
    if job.eta_s:
        return job.eta_s
    if job.kind == "clip":
        shot = film.shot(job.target or "")
        d = shot.duration_s if shot else 4.0
        return 15 + d * (11 if job.quality == "draft" else 22)
    return _ETA.get(job.kind, 30)


def _fmt_eta(seconds: float) -> str:
    if seconds < 90:
        return f"~{max(5, round(seconds / 5) * 5):.0f} s"
    return f"~{round(seconds / 60):.0f} min"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class ToolBox:
    def __init__(self, studio: StudioActions, project_id: str):
        self.studio = studio
        self.project_id = project_id
        self.names = tool_names()
        self._rewrite_warned = False

    # ── dispatch ──
    async def run(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        if name in STUDIO_TOOL_NAMES:
            return await getattr(self, f"_t_{name}")(**_known(args, name))
        if name in ops.OPS and ops.OPS[name].agent:
            return self._op(name, args)
        if name in ops.OPS:
            msg = f"{name} is not available to the assistant."
        else:
            close = [n for n in sorted(self.names) if n.split("_")[0] in name or name in n]
            msg = f"Unknown tool '{name}'." + (f" Did you mean: {', '.join(close[:4])}?" if close else "")
        return ToolOutcome(False, msg, msg)

    # ── film ops ──
    def _op(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        before = self.studio.view(self.project_id).film
        if name == "write_storyboard" and before.storyboard.shots and not self._rewrite_warned:
            self._rewrite_warned = True
            taken = sum(1 for s in before.storyboard.shots if s.still or s.draft or s.final)
            msg = (
                f"Not applied: the storyboard already has {_plural(len(before.storyboard.shots), 'shot')}"
                + (f" ({taken} with rendered takes)" if taken else "")
                + ". write_storyboard replaces every shot and discards their takes. For a local change use "
                "update_shot / add_shot / remove_shot / move_shot. If the user really wants a complete rewrite, "
                "call write_storyboard again."
            )
            return ToolOutcome(False, "Full rewrite held back (would replace every shot)", msg)
        order_before = [s.id for s in before.storyboard.shots]
        try:
            view, summary, data = self.studio.apply(self.project_id, name, args, source="agent")
        except ops.OpError as e:
            return ToolOutcome(False, str(e), f"Error: {e}")
        film = view.film
        if name == "move_shot" and [s.id for s in film.storyboard.shots] == order_before:
            n = order_before.index(film.shot(args.get("id", "")).id) + 1 if film.shot(args.get("id", "")) else "?"
            msg = (f"No change: that shot is already at position {n}. `after` names the shot it should follow; "
                   "to swap shots 2 and 3, move shot 2 after shot 3.")
            return ToolOutcome(False, "Move had no effect", msg)
        content = summary
        if name == "write_storyboard":
            content += "\n" + _shot_index(film)
        elif name in ("add_shot", "remove_shot", "move_shot"):
            content += "\nOrder now: " + ", ".join(
                f"{i} {s.id}" for i, s in enumerate(film.storyboard.shots, 1))
            if name == "add_shot" and data.get("id"):
                content += f"\nNew shot id: {data['id']}"
        elif data.get("id"):
            content += f" (id: {data['id']})"
        notes = _lint(film, name, args, data)
        if notes:
            content += "\nCheck: " + " ".join(notes)
        if name in ("write_storyboard", "add_shot", "remove_shot", "update_shot", "move_shot"):
            total = timing.total_duration(film)
            content += f"\nFilm length now {total:g}s (target {film.brief.duration_s:g}s)."
        return ToolOutcome(True, summary, content)

    # ── studio tools ──
    async def _queue(self, kind: str, ids: list[str] | None, quality: str = "draft", force: bool = False,
                     what: str = "") -> ToolOutcome:
        film = self.studio.view(self.project_id).film
        try:
            jobs = await self.studio.generate(self.project_id, kind, ids=ids or None, quality=quality,  # type: ignore[arg-type]
                                              force=bool(force))
        except ops.OpError as e:
            return ToolOutcome(False, str(e), f"Error: {e}")
        except (ValueError, KeyError) as e:
            return ToolOutcome(False, f"Could not queue {what}: {e}", f"Error: {e}")
        if not jobs:
            msg = f"Nothing to queue: every {what.rstrip('s')} needed is already ready (force=true makes new takes)."
            if kind == "music" and not film.soundtrack.prompt.strip():
                msg = "Nothing queued: the soundtrack has no description yet (set_soundtrack first)."
            return ToolOutcome(True, msg, msg)
        by_kind: dict[str, int] = {}
        for j in jobs:
            label = {"still": "still", "ref": "cast reference", "music": "music track",
                     "clip": f"{j.quality or quality} clip", "export": "export"}.get(j.kind, j.kind)
            by_kind[label] = by_kind.get(label, 0) + 1
        eta = sum(_job_eta(j, film) for j in jobs)
        parts = ", ".join(_plural(n, k) for k, n in by_kind.items())
        summary = f"Queued {parts} ({_fmt_eta(eta)})"
        return ToolOutcome(True, summary, summary + ". They render in the background; the user sees progress.")

    async def _t_generate_stills(self, shot_ids: list[str] | None = None, force: bool = False) -> ToolOutcome:
        ids, err = self._shot_ids(shot_ids)
        if err:
            return err
        return await self._queue("stills", ids, force=force, what="stills")

    async def _t_generate_cast_refs(self, cast_ids: list[str] | None = None) -> ToolOutcome:
        ids, err = self._cast_ids(cast_ids)
        if err:
            return err
        return await self._queue("refs", ids, what="cast references")

    async def _t_generate_music(self, force: bool = False) -> ToolOutcome:
        return await self._queue("music", None, force=force, what="music")

    async def _t_render_clips(self, shot_ids: list[str] | None = None, quality: str = "draft",
                              force: bool = False) -> ToolOutcome:
        if quality not in ("draft", "final"):
            return ToolOutcome(False, f"quality must be draft or final, not {quality!r}",
                               "Error: quality must be 'draft' or 'final'.")
        ids, err = self._shot_ids(shot_ids)
        if err:
            return err
        return await self._queue("clips", ids, quality=quality, force=force, what=f"{quality} clips")

    async def _t_get_status(self) -> ToolOutcome:
        view = self.studio.view(self.project_id)
        lines = [status_summary(view)]
        for i, shot in enumerate(view.film.storyboard.shots, 1):
            st = view.status.shots.get(shot.id)
            if st:
                lines.append(f"{i} {shot.id}: still {st.still.state}, draft {st.draft.state}, final {st.final.state}")
        for c in view.film.cast:
            slot = view.status.cast.get(c.id)
            lines.append(f"cast {c.id}: reference {slot.state if slot else 'missing'}")
        summary = lines[0]
        return ToolOutcome(True, summary, "\n".join(lines))

    async def _t_look_at(self, shot_ids: list[str] | None = None, cast_ids: list[str] | None = None) -> ToolOutcome:
        view = self.studio.view(self.project_id)
        film = view.film
        wanted: list[tuple[str, str | None]] = []  # (caption, asset id)
        missing: list[str] = []
        if not shot_ids and not cast_ids:
            shot_ids = [s.id for s in film.storyboard.shots]
        sids, err = self._shot_ids(shot_ids)
        if err:
            return err
        for sid in sids or []:
            shot = film.shot(sid)
            st = view.status.shots.get(sid)
            asset = (st.still.asset_id if st and st.still.state != "missing" else None) or (shot.still if shot else None)
            label = shot_label(film, sid)
            stale = " — stale: made from an older prompt" if st and st.still.state == "stale" else ""
            # The beat and the planned motion sit next to the picture they must agree with.
            plan = ""
            if shot and shot.description.strip():
                plan += f" Beat: {shot.description.strip()}"
            if shot and shot.motion_prompt.strip():
                plan += f" Planned motion: {shot.motion_prompt.strip()}"
            (wanted.append((f"Still of {label}{stale}.{plan}", asset)) if asset else missing.append(label))
        cids, err = self._cast_ids(cast_ids)
        if err:
            return err
        for cid in cids or []:
            member = film.cast_member(cid)
            slot = view.status.cast.get(cid)
            asset = (slot.asset_id if slot and slot.state != "missing" else None) or (member.ref if member else None)
            label = f"cast reference of {member.name if member else cid} ({cid})"
            (wanted.append((label[0].upper() + label[1:], asset)) if asset else missing.append(label))
        images: list[tuple[str, str]] = []
        for caption, asset_id in wanted:
            if len(images) >= MAX_LOOK_IMAGES:
                missing.append(f"{caption} (over the {MAX_LOOK_IMAGES}-image limit; ask again)")
                continue
            path = self.studio.asset_path(self.project_id, asset_id)
            url = image_data_url(path) if path else None
            if url:
                images.append((caption, url))
            else:
                missing.append(caption + " (file unavailable)")
        parts = []
        if images:
            parts.append(f"{_plural(len(images), 'image')} attached below, in this order: "
                         + "; ".join(c.split(". Beat:")[0].split(". Planned motion:")[0].rstrip(".") for c, _ in images)
                         + ".")
        if missing:
            parts.append("Not available: " + "; ".join(missing) + ".")
        if not images and not missing:
            parts.append("There is nothing to look at yet.")
        content = " ".join(parts)
        summary = f"Looked at {_plural(len(images), 'image')}" if images else "No images to look at yet"
        return ToolOutcome(bool(images) or not missing, summary, content, images)

    # ── id helpers (accept ids, 1-based numbers or names) ──
    def _shot_ids(self, ids: list[str] | None) -> tuple[list[str] | None, ToolOutcome | None]:
        if not ids:
            return None, None
        film = self.studio.view(self.project_id).film
        out = []
        for raw in ids:
            try:
                out.append(ops._need_shot(film, str(raw)).id)
            except ops.OpError as e:
                return None, ToolOutcome(False, str(e), f"Error: {e}")
        return out, None

    def _cast_ids(self, ids: list[str] | None) -> tuple[list[str] | None, ToolOutcome | None]:
        if not ids:
            return None, None
        film = self.studio.view(self.project_id).film
        out = []
        for raw in ids:
            try:
                out.append(ops._need_cast(film, str(raw)).id)
            except ops.OpError as e:
                return None, ToolOutcome(False, str(e), f"Error: {e}")
        return out, None


def _known(args: dict[str, Any], name: str) -> dict[str, Any]:
    spec = next(t for t in STUDIO_TOOLS if t["function"]["name"] == name)
    allowed = spec["function"]["parameters"]["properties"].keys()
    out = {k: v for k, v in args.items() if k in allowed}
    for k in ("shot_ids", "cast_ids"):
        if isinstance(out.get(k), str):
            out[k] = [out[k]]
    return out


def _shot_index(film: Film) -> str:
    lines = ["Shot ids:"]
    for i, s in enumerate(film.storyboard.shots, 1):
        lines.append(f"{i} {s.id} “{s.title}” {s.duration_s:g}s")
    return "\n".join(lines)


KEYFRAME_MIN_WORDS = 45
MOTION_MIN_WORDS = 25
_CAMERA_MOVE = re.compile(
    r"\b(camera (?:pans?|tilts?|tracks?|follows?|pushes|pulls|moves|drifts|orbits|circles|cranes|zooms|dollies|rises"
    r"|swings|glides)|zooms? (?:in|out)|push(?:es)?[- ]in|pull(?:s)?[- ]back|dolly|tracking shot|handheld)\b",
    re.IGNORECASE,
)


def _lint(film: Film, name: str, args: dict[str, Any], data: dict[str, Any]) -> list[str]:
    """Cheap mechanical checks fed back to the model so it can fix its own work."""
    notes: list[str] = []
    if name == "write_storyboard":
        shots = film.storyboard.shots
        total = timing.total_duration(film)
        target = film.brief.duration_s
        if target and abs(total - target) > 0.1 * target:
            notes.append(f"Total is {total:g}s but the brief asks for {target:g}s: adjust durations with update_shot.")
    elif name in ("add_shot", "update_shot"):
        shot = film.shot(data.get("id") or args.get("id") or "")
        shots = [shot] if shot else []
    else:
        return notes
    for shot in shots:
        n = film.storyboard.shots.index(shot) + 1
        if not shot.title.strip():
            notes.append(f"Shot {n} has no title.")
        if not shot.keyframe_prompt.strip():
            notes.append(f"Shot {n} has no keyframe_prompt.")
        elif len(shot.keyframe_prompt.split()) < KEYFRAME_MIN_WORDS:
            notes.append(f"Shot {n}: keyframe_prompt is too thin ({len(shot.keyframe_prompt.split())} words). Write "
                         "the full caption: framing, subject and action, background from this camera position, light.")
        if not shot.motion_prompt.strip():
            notes.append(f"Shot {n} has no motion_prompt.")
        else:
            if len(shot.motion_prompt.split()) < MOTION_MIN_WORDS:
                notes.append(f"Shot {n}: motion_prompt is too thin. Tell the action as 2-4 beats with physical verbs.")
            if _CAMERA_MOVE.search(shot.motion_prompt):
                notes.append(f"Shot {n}: motion_prompt describes a camera move, but the camera is locked. "
                             "Describe only what the subjects and surroundings do.")
        text = f"{shot.keyframe_prompt} {shot.motion_prompt}".lower()
        for c in film.cast:
            if c.kind == "location":
                continue  # a place is written into the caption, listing it changes nothing
            if c.id not in shot.cast and c.description and re.search(rf"\b{re.escape(c.name.lower())}\b", text):
                notes.append(f"Shot {n} mentions {c.name} but does not list cast id '{c.id}' "
                             "(so their description is not applied).")
    return notes


def image_data_url(path, max_px: int = LOOK_MAX_PX) -> str | None:
    """Downscale an image to ≤max_px on its long side and return a JPEG data URL."""
    try:
        from PIL import Image

        with Image.open(path) as im:
            im = im.convert("RGB")
            im.thumbnail((max_px, max_px))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except (OSError, ValueError):
        return None
