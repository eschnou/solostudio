"""Film operations: the one vocabulary for changing a film.

The UI calls them through `POST /api/projects/{id}/ops`; the agent calls the same
ones as tools. Each op is a pure function `Film -> Film` with a pydantic argument
model, so its JSON schema doubles as the tool definition the LLM sees.

    result = apply_op(film, "update_shot", {"id": "s_ab12cd", "duration_s": 3})
    result.film      # the new film (the input is never mutated)
    result.summary   # one human line: "Shot 2 “The door”: duration → 3.0s"

Ops marked `agent=False` are UI plumbing (take selection, mix sliders) that the
agent has no reason to call.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import timing
from .models import (
    Aspect,
    CastKind,
    CastMember,
    Film,
    Shot,
    StillAt,
    Title,
    TitleFont,
    TitleKind,
    TitlePosition,
    Transition,
    new_seed,
)


class OpError(ValueError):
    """The op was understood but cannot be applied (unknown id, bad value…).
    The message is written for the caller — the agent reads it and corrects itself."""


@dataclass
class OpResult:
    film: Film
    summary: str
    data: dict[str, Any] = field(default_factory=dict)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass
class OpSpec:
    name: str
    description: str
    args: type[_Args]
    fn: Callable[[Film, Any], OpResult]
    agent: bool = True

    def tool_schema(self) -> dict[str, Any]:
        """OpenAI-style function tool definition."""
        schema = self.args.model_json_schema()
        schema.pop("title", None)
        _strip_titles(schema)
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": schema},
        }


OPS: dict[str, OpSpec] = {}


def op(name: str, description: str, *, agent: bool = True):
    def register(fn):
        args_type = fn.__annotations__["a"]
        if isinstance(args_type, str):
            args_type = globals()[args_type]
        OPS[name] = OpSpec(name=name, description=description, args=args_type, fn=fn, agent=agent)
        return fn

    return register


def apply_op(film: Film, name: str, args: dict[str, Any] | None = None) -> OpResult:
    spec = OPS.get(name)
    if spec is None:
        raise OpError(f"Unknown operation '{name}'. Available: {', '.join(sorted(OPS))}")
    try:
        parsed = spec.args.model_validate(args or {})
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(str(p) for p in err['loc']) or 'args'}: {err['msg']}" for err in e.errors())
        raise OpError(f"Invalid arguments for {name}: {problems}") from e
    work = film.model_copy(deep=True)
    try:
        result = spec.fn(work, parsed)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors())
        raise OpError(f"{name} produced an invalid film: {problems}") from e
    return result


def agent_tools() -> list[dict[str, Any]]:
    return [spec.tool_schema() for spec in OPS.values() if spec.agent]


# ───────────────────────────── helpers ─────────────────────────────


def _strip_titles(node: Any) -> None:
    if isinstance(node, dict):
        if "title" in node and isinstance(node["title"], str) and "type" in node or "anyOf" in node:
            node.pop("title", None) if isinstance(node.get("title"), str) else None
        for v in node.values():
            _strip_titles(v)
    elif isinstance(node, list):
        for v in node:
            _strip_titles(v)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:24] or "item"


def _shot_ref(film: Film, shot: Shot) -> str:
    n = film.storyboard.shots.index(shot) + 1
    return f"Shot {n} “{shot.title}”" if shot.title else f"Shot {n}"


def _need_shot(film: Film, shot_id: str) -> Shot:
    shot = film.shot(shot_id)
    if shot is None:
        # Agents often say "3" or "shot 3" instead of the id; accept a 1-based number.
        m = re.fullmatch(r"(?:shot\s*)?#?(\d+)", shot_id.strip().lower())
        if m and 1 <= int(m.group(1)) <= len(film.storyboard.shots):
            return film.storyboard.shots[int(m.group(1)) - 1]
        ids = ", ".join(s.id for s in film.storyboard.shots) or "none yet"
        raise OpError(f"No shot with id '{shot_id}'. Shot ids: {ids}")
    return shot


def _need_cast(film: Film, cast_id: str) -> CastMember:
    member = film.cast_member(cast_id)
    if member is None:
        wanted = cast_id.strip().lower()
        member = next((c for c in film.cast if c.name.lower() == wanted), None)
    if member is None:
        ids = ", ".join(f"{c.id} ({c.name})" for c in film.cast) or "none yet"
        raise OpError(f"No cast member '{cast_id}'. Cast: {ids}")
    return member


def _resolve_cast(film: Film, refs: list[str]) -> list[str]:
    return [_need_cast(film, ref).id for ref in refs]


_LABELS = {
    "duration_s": "length",
    "keyframe_prompt": "still prompt",
    "motion_prompt": "motion",
    "style_prompt": "style",
    "motion_style": "camera",
    "start_s": "start",
    "fade_s": "fade",
    "offset_s": "start",
    "beat_offset_s": "grid nudge",
    "bpm": "tempo",
    "music_volume": "music level",
    "clip_volume": "clip sound level",
    "fade_in_s": "fade in",
    "fade_out_s": "fade out",
    "final_tier": "final quality",
}


def _changes(before: BaseModel, after: BaseModel, fields: set[str]) -> str:
    """Human summary of what changed: shown in the chat and in the undo history."""
    parts = []
    for name in sorted(fields):
        old, new = getattr(before, name), getattr(after, name)
        if old == new:
            continue
        label = _LABELS.get(name, name.replace("_", " "))
        if isinstance(new, bool):
            parts.append(f"{label} {'on' if new else 'off'}")
        elif isinstance(new, float | int):
            unit = "s" if name.endswith("_s") else " BPM" if name == "bpm" else ""
            parts.append(f"{label} → {new:g}{unit}")
        elif isinstance(new, str) and len(new) <= 32 and "prompt" not in name:
            parts.append(f"{label} → {new or 'none'}")
        else:
            parts.append(label)
    return ", ".join(parts) or "no change"


def _touch(film: Film) -> Film:
    import time

    film.updated_at = time.time()
    return film


# ───────────────────────────── film & brief ─────────────────────────────


class RenameFilm(_Args):
    title: str = Field(min_length=1, max_length=120)


@op("rename_film", "Set the film's title.")
def rename_film(film: Film, a: RenameFilm) -> OpResult:
    film.title = a.title.strip()
    return OpResult(_touch(film), f"Title → “{film.title}”")


class UpdateBrief(_Args):
    idea: str | None = None
    duration_s: float | None = Field(None, description="Target film length in seconds")
    aspect: Aspect | None = None
    style: str | None = None
    mood: str | None = None
    notes: str | None = None


@op("update_brief", "Update the film brief (idea, target duration, aspect ratio, style, mood). Only pass fields that change.")
def update_brief(film: Film, a: UpdateBrief) -> OpResult:
    before = film.brief.model_copy()
    changed = a.model_dump(exclude_none=True)
    film.brief = film.brief.model_copy(update=changed)
    film.brief = type(film.brief).model_validate(film.brief.model_dump())
    return OpResult(_touch(film), f"Brief: {_changes(before, film.brief, set(changed))}")


class SetLook(_Args):
    style_prompt: str | None = Field(
        None,
        description="One short style line appended to EVERY still: medium, lens feel, depth of field, palette, "
        "texture. No content, no lighting.",
    )
    palette: list[str] | None = Field(None, description="3-6 hex colours that define the grade")


@op(
    "set_look",
    "Set the film's look (style bible). Its text is appended to every shot prompt, so keep shot prompts free of "
    "repeated style words. Only pass fields that change.",
)
def set_look(film: Film, a: SetLook) -> OpResult:
    before = film.look.model_copy()
    changed = a.model_dump(exclude_none=True)
    film.look = film.look.model_copy(update=changed)
    labels = {"style_prompt": "style", "palette": "palette"}
    touched = [labels[k] for k in labels if k in changed and getattr(before, k) != getattr(film.look, k)]
    return OpResult(_touch(film), f"Look: {', '.join(touched)} updated" if touched else "Look: no change")


# ───────────────────────────── cast ─────────────────────────────


class UpsertCast(_Args):
    id: str | None = Field(
        None, description="Existing cast id (or name) to update. Omit to create: the new id is derived from the name"
    )
    name: str | None = Field(
        None, description="Short name that shot prompts use, e.g. 'Elias' or 'the lamp'. Capitalise proper names."
    )
    kind: CastKind | None = None
    description: str | None = Field(
        None,
        description="Concrete, reusable visual description as a noun phrase (age, build, hair, clothing, colours, "
        "materials). Characters and props get a reference image from it; a location is a text note only.",
    )


@op(
    "upsert_cast",
    "Create or update a recurring character, location or prop. Its description is injected into every shot that "
    "lists it, which is how a subject stays consistent across shots.",
)
def upsert_cast(film: Film, a: UpsertCast) -> OpResult:
    if a.id and (film.cast_member(a.id) or any(c.name.lower() == a.id.lower() for c in film.cast)):
        member = _need_cast(film, a.id)
        before = member.model_copy()
        changed = a.model_dump(exclude_none=True, exclude={"id"})
        for k, v in changed.items():
            setattr(member, k, v)
        return OpResult(
            _touch(film), f"Cast “{member.name}”: {_changes(before, member, set(changed))}", {"id": member.id}
        )
    if not a.name:
        raise OpError("A new cast member needs a name.")
    base = _slug(a.name)
    cid, n = base, 2
    while film.cast_member(cid):
        cid, n = f"{base}_{n}", n + 1
    member = CastMember(id=cid, name=a.name, kind=a.kind or "character", description=a.description or "")
    film.cast.append(member)
    return OpResult(_touch(film), f"Added {member.kind} “{member.name}”", {"id": member.id})


class RemoveCast(_Args):
    id: str


@op("remove_cast", "Remove a cast member (also removes it from every shot).")
def remove_cast(film: Film, a: RemoveCast) -> OpResult:
    member = _need_cast(film, a.id)
    film.cast = [c for c in film.cast if c.id != member.id]
    for shot in film.storyboard.shots:
        shot.cast = [c for c in shot.cast if c != member.id]
    return OpResult(_touch(film), f"Removed cast “{member.name}”")


class SelectCastRef(_Args):
    id: str
    asset_id: str | None
    seed: int | None = None


@op("select_cast_ref", "Select the reference image take of a cast member.", agent=False)
def select_cast_ref(film: Film, a: SelectCastRef) -> OpResult:
    member = _need_cast(film, a.id)
    member.ref = a.asset_id
    if a.seed is not None:
        member.seed = a.seed
    return OpResult(_touch(film), f"Cast “{member.name}”: reference selected")


class RerollCastRef(_Args):
    id: str


@op("reroll_cast_ref", "Pick a new seed for a cast member's reference image.", agent=False)
def reroll_cast_ref(film: Film, a: RerollCastRef) -> OpResult:
    member = _need_cast(film, a.id)
    member.seed = new_seed()
    return OpResult(_touch(film), f"Cast “{member.name}”: new seed")


# ───────────────────────────── storyboard ─────────────────────────────


class ShotDraft(_Args):
    title: str = Field(description="2-4 word handle for the shot")
    description: str = Field("", description="The story beat in one plain sentence")
    keyframe_prompt: str = Field(
        description="Full scene caption for the shot's still, 70-120 words, in this order: framing (shot size, "
        "camera height, subject placement), subject and the first moment of its action (its last moment when "
        "still_at is end), the background seen from this camera position, the light. No style words (the look "
        "adds them), no camera motion."
    )
    motion_prompt: str = Field(
        description="What happens, 40-90 words: one action told as beats in order, concrete physical verbs, "
        "plus what the surroundings do. Nothing about appearance or setting. No camera moves: the camera is locked. "
        "With still_at start it continues from the still; with end it leads up to the still."
    )
    sound: str = Field("", description="Diegetic sound: an ambient bed plus effects tied to the action. No music.")
    duration_s: float = Field(4.0, ge=1.0, le=10.0, description="Seconds. Most shots 4-6, never under 3.")
    cast: list[str] = Field(default_factory=list, description="Cast ids (or names) visible in this shot")
    transition: Transition = "cut"
    still_at: StillAt = Field(
        "start",
        description="Where the still sits in the clip. start: its first frame (the usual case). end: its last "
        "frame, for entrances, arrivals and reveals. middle: its midpoint, for something that passes through.",
    )


class WriteStoryboard(_Args):
    logline: str = Field(description="The film in one sentence")
    shots: list[ShotDraft] = Field(min_length=1, max_length=40)


@op(
    "write_storyboard",
    "Replace the whole storyboard with a new list of shots. Use it for the first draft or a full rewrite; "
    "for targeted changes use add_shot / update_shot / remove_shot / move_shot so existing takes survive.",
)
def write_storyboard(film: Film, a: WriteStoryboard) -> OpResult:
    shots = []
    for d in a.shots:
        data = d.model_dump()
        data["cast"] = _resolve_cast(film, d.cast)
        shots.append(Shot(**data))
    film.storyboard.logline = a.logline
    film.storyboard.shots = shots
    total = timing.total_duration(film)
    return OpResult(
        _touch(film),
        f"Storyboard written: {len(shots)} shots, {total:.1f}s",
        {"shot_ids": [s.id for s in shots], "duration_s": total},
    )


class SetLogline(_Args):
    logline: str


@op("set_logline", "Set the film's one-sentence logline.")
def set_logline(film: Film, a: SetLogline) -> OpResult:
    film.storyboard.logline = a.logline
    return OpResult(_touch(film), "Logline updated")


class AddShot(ShotDraft):
    title: str = ""
    keyframe_prompt: str = ""
    motion_prompt: str = ""
    after: str | None = Field(
        None, description="Insert after this shot id; omit to append. Use 'start' to insert first."
    )


@op("add_shot", "Insert one new shot.")
def add_shot(film: Film, a: AddShot) -> OpResult:
    data = a.model_dump(exclude={"after"})
    data["cast"] = _resolve_cast(film, a.cast)
    shot = Shot(**data)
    shots = film.storyboard.shots
    if a.after is None:
        shots.append(shot)
    elif a.after == "start":
        shots.insert(0, shot)
    else:
        shots.insert(shots.index(_need_shot(film, a.after)) + 1, shot)
    return OpResult(_touch(film), f"Added {_shot_ref(film, shot)} ({shot.duration_s:.1f}s)", {"id": shot.id})


class UpdateShot(_Args):
    id: str = Field(description="Shot id")
    title: str | None = None
    description: str | None = None
    keyframe_prompt: str | None = None
    motion_prompt: str | None = None
    sound: str | None = None
    duration_s: float | None = Field(None, ge=1.0, le=10.0)
    cast: list[str] | None = None
    transition: Transition | None = None
    still_at: StillAt | None = Field(None, description="start, middle or end: where the still sits in the clip")
    notes: str | None = None


@op(
    "update_shot",
    "Change fields of one shot. Only pass fields that change. Changing keyframe_prompt makes the still stale; "
    "changing motion_prompt, sound, duration or still_at makes the clips stale.",
)
def update_shot(film: Film, a: UpdateShot) -> OpResult:
    shot = _need_shot(film, a.id)
    before = shot.model_copy()
    changed = a.model_dump(exclude_none=True, exclude={"id"})
    if "cast" in changed:
        changed["cast"] = _resolve_cast(film, changed["cast"])
    for k, v in changed.items():
        setattr(shot, k, v)
    return OpResult(_touch(film), f"{_shot_ref(film, shot)}: {_changes(before, shot, set(changed))}", {"id": shot.id})


class ShotId(_Args):
    id: str = Field(description="Shot id")


@op("remove_shot", "Delete one shot.")
def remove_shot(film: Film, a: ShotId) -> OpResult:
    shot = _need_shot(film, a.id)
    ref = _shot_ref(film, shot)
    film.storyboard.shots.remove(shot)
    for title in film.titles:
        if title.shot == shot.id:
            title.shot = None
    return OpResult(_touch(film), f"Removed {ref}")


class MoveShot(_Args):
    id: str = Field(description="Shot id to move")
    after: str | None = Field(
        None,
        description="Place it right after this shot id; omit or 'start' to move it first. "
        "To swap shots 2 and 3: move shot 2 after shot 3",
    )


@op("move_shot", "Move one shot to a new position in the storyboard (the other shots keep their order).")
def move_shot(film: Film, a: MoveShot) -> OpResult:
    shot = _need_shot(film, a.id)
    shots = film.storyboard.shots
    anchor = None if a.after in (None, "start") else _need_shot(film, a.after)
    if anchor is shot:
        raise OpError("A shot cannot be moved after itself.")
    shots.remove(shot)
    shots.insert(0 if anchor is None else shots.index(anchor) + 1, shot)
    return OpResult(_touch(film), f"Moved “{shot.title or shot.id}” to position {shots.index(shot) + 1}")


@op("duplicate_shot", "Duplicate a shot (new seeds, no takes) right after the original.", agent=False)
def duplicate_shot(film: Film, a: ShotId) -> OpResult:
    shot = _need_shot(film, a.id)
    data = shot.model_dump(exclude={"id", "seed", "motion_seed", "still", "draft", "final"})
    copy = Shot(**data)
    shots = film.storyboard.shots
    shots.insert(shots.index(shot) + 1, copy)
    return OpResult(_touch(film), f"Duplicated {_shot_ref(film, shot)}", {"id": copy.id})


class SetDurations(_Args):
    durations: dict[str, float] = Field(description="Shot id → new duration in seconds")


@op("set_durations", "Set the duration of several shots at once (timeline trimming, beat fitting).", agent=False)
def set_durations(film: Film, a: SetDurations) -> OpResult:
    for shot_id, d in a.durations.items():
        _need_shot(film, shot_id).duration_s = max(1.0, min(10.0, timing.round_time(d)))
    return OpResult(_touch(film), f"Retimed {len(a.durations)} shots → {timing.total_duration(film):.1f}s")


class FitToMusic(_Args):
    bpm: float = Field(gt=0)
    beats_per_bar: int = 4
    unit: Literal["beat", "bar"] = "beat"


@op("fit_to_music", "Snap every cut to the music's beat grid.", agent=False)
def fit_to_music(film: Film, a: FitToMusic) -> OpResult:
    shots = film.storyboard.shots
    new = timing.fit_to_beats(
        [s.duration_s for s in shots],
        a.bpm,
        grid_offset_s=film.soundtrack.beat_offset_s - film.soundtrack.offset_s,
        beats_per_bar=a.beats_per_bar,
        unit=a.unit,
    )
    for shot, d in zip(shots, new):
        shot.duration_s = max(1.0, min(10.0, d))
    return OpResult(_touch(film), f"Cuts snapped to {a.unit}s at {a.bpm:g} BPM → {timing.total_duration(film):.1f}s")


class SelectTake(_Args):
    id: str = Field(description="Shot id")
    slot: Literal["still", "draft", "final"]
    asset_id: str | None
    seed: int | None = Field(None, description="Seed of the selected take, so the take is not seen as stale")
    keep: str | None = Field(
        None,
        description="The slot's current input hash, when the take was made from other inputs (an older prompt, "
        "another still): the take is kept as the slot's material until the shot's inputs change again",
    )


@op("select_take", "Select which take a shot uses.", agent=False)
def select_take(film: Film, a: SelectTake) -> OpResult:
    shot = _need_shot(film, a.id)
    setattr(shot, a.slot, a.asset_id)
    if a.keep and a.asset_id:
        # The take stays what it is: nothing about the shot (not even the seed) follows it.
        shot.kept[a.slot] = a.keep
        return OpResult(_touch(film), f"{_shot_ref(film, shot)}: {a.slot} take selected")
    shot.kept.pop(a.slot, None)
    if a.seed is not None:
        if a.slot == "still":
            shot.seed = a.seed
        else:
            shot.motion_seed = a.seed
    return OpResult(_touch(film), f"{_shot_ref(film, shot)}: {a.slot} take selected")


class Reroll(_Args):
    id: str = Field(description="Shot id")
    slot: Literal["still", "clip"]


@op("reroll", "Pick a new random seed for a shot's still or clip.", agent=False)
def reroll(film: Film, a: Reroll) -> OpResult:
    shot = _need_shot(film, a.id)
    if a.slot == "still":
        shot.seed = new_seed()
    else:
        shot.motion_seed = new_seed()
    return OpResult(_touch(film), f"{_shot_ref(film, shot)}: new {a.slot} seed")


# ───────────────────────────── sound ─────────────────────────────


class SetSoundtrack(_Args):
    prompt: str | None = Field(
        None, description="What the music sounds like: genre, instruments, mood, energy, vocal or instrumental"
    )
    lyrics: str | None = Field(None, description="Lyrics with [Verse]/[Chorus] tags. Empty string = instrumental")
    bpm: float | None = Field(None, ge=40, le=220)


@op("set_soundtrack", "Describe the soundtrack. Only pass fields that change. Does not generate audio.")
def set_soundtrack(film: Film, a: SetSoundtrack) -> OpResult:
    before = film.soundtrack.model_copy()
    changed = a.model_dump(exclude_none=True)
    for k, v in changed.items():
        setattr(film.soundtrack, k, v)
    return OpResult(_touch(film), f"Soundtrack: {_changes(before, film.soundtrack, set(changed))}")


class UpdateSoundtrack(_Args):
    take: str | None = None
    seed: int | None = None
    offset_s: float | None = None
    beat_offset_s: float | None = None
    clear_bpm: bool = False
    clear_take: bool = False
    reroll: bool = False


@op("update_soundtrack", "Soundtrack plumbing: take selection, offsets, seed.", agent=False)
def update_soundtrack(film: Film, a: UpdateSoundtrack) -> OpResult:
    st = film.soundtrack
    for k in ("take", "seed", "offset_s", "beat_offset_s"):
        v = getattr(a, k)
        if v is not None:
            setattr(st, k, v)
    if a.clear_bpm:
        st.bpm = None
    if a.clear_take:
        st.take = None
    if a.reroll:
        st.seed = new_seed()
    return OpResult(_touch(film), "Soundtrack updated")


class SetMix(_Args):
    music_gain: float | None = None
    ambience_gain: float | None = None
    fade_in_s: float | None = None
    fade_out_s: float | None = None


@op("set_mix", "Set the audio mix (music level, level of the sound generated with the clips) and film fades.")
def set_mix(film: Film, a: SetMix) -> OpResult:
    before = film.mix.model_copy()
    changed = a.model_dump(exclude_none=True)
    film.mix = type(film.mix).model_validate({**film.mix.model_dump(), **changed})
    return OpResult(_touch(film), f"Mix: {_changes(before, film.mix, set(changed))}")


# ───────────────────────────── titles ─────────────────────────────


class AddTitle(_Args):
    text: str = Field(min_length=1)
    kind: TitleKind = "title"
    shot: str | None = Field(None, description="Anchor to this shot id: start_s is then relative to the shot")
    start_s: float = Field(0.0, ge=0)
    duration_s: float = Field(3.0, ge=0.2, le=60)
    position: TitlePosition | None = None
    font: TitleFont | None = None
    size: float | None = None
    color: str | None = None
    uppercase: bool | None = None
    scrim: bool | None = None


_TITLE_DEFAULTS: dict[str, dict[str, Any]] = {
    "title": {"position": "center", "font": "display", "size": 1.6},
    "subtitle": {"position": "center", "font": "sans", "size": 0.8},
    "lower_third": {"position": "lower_left", "font": "sans", "size": 0.7},
    "caption": {"position": "bottom", "font": "sans", "size": 0.6},
    "credits": {"position": "center", "font": "sans", "size": 0.7},
}


@op("add_title", "Add on-screen text (opening title, caption, lower third, credits).")
def add_title(film: Film, a: AddTitle) -> OpResult:
    data = {**_TITLE_DEFAULTS[a.kind], **a.model_dump(exclude_none=True)}
    if data.get("shot"):
        data["shot"] = _need_shot(film, data["shot"]).id
    title = Title(**data)
    film.titles.append(title)
    return OpResult(_touch(film), f"Added {title.kind} “{title.text}”", {"id": title.id})


class UpdateTitle(_Args):
    id: str
    text: str | None = None
    kind: TitleKind | None = None
    shot: str | None = None
    detach: bool = Field(False, description="Remove the shot anchor (start_s becomes absolute)")
    start_s: float | None = None
    duration_s: float | None = None
    position: TitlePosition | None = None
    font: TitleFont | None = None
    size: float | None = None
    color: str | None = None
    fade_s: float | None = None
    uppercase: bool | None = None
    scrim: bool | None = None


@op("update_title", "Change an on-screen text element. Only pass fields that change.")
def update_title(film: Film, a: UpdateTitle) -> OpResult:
    title = next((t for t in film.titles if t.id == a.id), None)
    if title is None:
        raise OpError(f"No title with id '{a.id}'. Title ids: {', '.join(t.id for t in film.titles) or 'none'}")
    changed = a.model_dump(exclude_none=True, exclude={"id", "detach"})
    if changed.get("shot"):
        changed["shot"] = _need_shot(film, changed["shot"]).id
    for k, v in changed.items():
        setattr(title, k, v)
    if a.detach:
        title.start_s = timing.title_start(film, title.shot, title.start_s)
        title.shot = None
    return OpResult(_touch(film), f"Title “{title.text}” updated")


class TitleId(_Args):
    id: str


@op("remove_title", "Remove an on-screen text element.")
def remove_title(film: Film, a: TitleId) -> OpResult:
    title = next((t for t in film.titles if t.id == a.id), None)
    if title is None:
        raise OpError(f"No title with id '{a.id}'.")
    film.titles.remove(title)
    return OpResult(_touch(film), f"Removed title “{title.text}”")


# ───────────────────────────── render ─────────────────────────────


class SetRender(_Args):
    final_tier: Literal["standard", "high"] | None = None


@op("set_render", "Set render options (final resolution tier).", agent=False)
def set_render(film: Film, a: SetRender) -> OpResult:
    if a.final_tier:
        film.render.final_tier = a.final_tier
    return OpResult(_touch(film), f"Final renders at {film.render.final_tier} resolution")
