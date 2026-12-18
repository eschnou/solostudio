"""From film to generation requests: prompt composition and what-depends-on-what.

Everything that turns intent (film.yaml) into a concrete model request lives
here, so that the pipeline (which runs requests), the status view (which compares
hashes) and the agent (which explains what a change will invalidate) agree.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from . import timing
from .config import Settings
from .engine.base import ClipRequest, MusicRequest, StillRequest
from .models import Asset, CastMember, Film, Quality, Shot

# Resolves an asset id to (asset, absolute path), or None when it does not exist.
AssetLookup = Callable[[str | None], tuple[Asset, Path] | None]

MUSIC_TAIL_S = 2.0  # music runs a little past the picture so the fade-out has material


# The image model takes at most four reference images.
MAX_STILL_REFS = 4

# Phase one of the motion work: every shot is on a locked camera, so that the
# video model spends the clip on the subjects' action instead of a slow pan.
STATIC_OPEN = "The shot holds on a locked, static camera"
STATIC_CLOSE = "The camera never moves: every bit of motion is in the subjects and their surroundings"
STATIC_NEGATIVE = "camera movement, camera pan, tracking shot, dolly, zoom, handheld shake, moving background"


def _sentences(*parts: str) -> str:
    cleaned = [p.strip().rstrip(".").strip() for p in parts if p and p.strip()]
    return ". ".join(cleaned) + "." if cleaned else ""


def _referenced_cast(film: Film, shot: Shot, lookup: AssetLookup) -> list[tuple[CastMember, Asset, Path]]:
    """Cast of the shot that has a reference image, in the order the images are sent.

    Locations never condition a still: a reference of a place brings its whole
    view and light along, which makes every shot the same picture. A place is
    written into each shot's caption instead.
    """
    out: list[tuple[CastMember, Asset, Path]] = []
    for cast_id in shot.cast:
        member = film.cast_member(cast_id)
        if not member or member.kind == "location":
            continue
        found = lookup(member.ref)
        if found and len(out) < MAX_STILL_REFS:
            out.append((member, *found))
    return out


_BEHIND = re.compile(
    r"\b(?:from (?:directly )?behind|back (?:is )?(?:turned )?to(?:wards?)? (?:the camera|us)"
    r"|facing away from (?:the camera|us))\b",
    re.IGNORECASE,
)


def seen_from_behind(caption: str, name: str) -> bool:
    """Whether the caption shows this cast member from behind: a sentence that names
    them says "from behind", "with its back to the camera" or "facing away from us"."""
    named = re.compile(rf"\b{re.escape(name.strip())}\b", re.IGNORECASE)
    return any(named.search(s) and _BEHIND.search(s) for s in re.split(r"(?<=[.!?;])\s+", caption))


def keyframe_prompt(film: Film, shot: Shot, referenced: list[CastMember] | None = None) -> str:
    """A full scene caption, the way the image model was trained to read them:
    the shot's own caption (framing, subject and action, background, light), then
    who is who (tying each reference image to a name), then the film's style line.
    """
    referenced = referenced or []
    numbers = {m.id: i + 1 for i, m in enumerate(referenced)}
    who: list[str] = []
    for cast_id in shot.cast:
        member = film.cast_member(cast_id)
        if not member or member.kind == "location" or not member.description.strip():
            continue
        behind = seen_from_behind(shot.keyframe_prompt, member.name)
        if member.id in numbers and behind:
            # A reference shows the front, and so does the description (face, eyes,
            # what is on the chest). Repeating it makes the image model turn the
            # subject to face the camera, whatever the caption says.
            noun = "character" if member.kind == "character" else "object"
            who.append(
                f"{member.name} is the {noun} from image {numbers[member.id]}, shown here from behind: the same "
                "build, colours and materials, with the face and everything on the front turned away from the camera"
            )
        elif member.id in numbers:
            noun = "character" if member.kind == "character" else "object"
            who.append(
                f"{member.name} is the {noun} from image {numbers[member.id]}, with exactly the same "
                f"appearance: {member.description}"
            )
        else:
            who.append(f"{member.name} is {member.description}")
    return _sentences(shot.keyframe_prompt or shot.description, *who, film.look.style_prompt)


def motion_prompt(film: Film, shot: Shot) -> str:
    """The action, for the video model: as the shot wrote it, framed by a locked
    camera, then the sound. The still already shows the scene, so nothing here
    describes it again. Whether the action leads away from the still, through it or
    up to it is `shot.still_at`, and the shot's motion is written accordingly."""
    sound = shot.sound.strip().rstrip(".")
    audio = f"Audio: {sound}. No music" if sound else "Audio: the quiet natural ambience of the scene. No music"
    return _sentences(STATIC_OPEN, shot.motion_prompt or shot.description, STATIC_CLOSE, audio)


def cast_ref_prompt(film: Film, member: CastMember) -> str:
    """A neutral reference picture: evenly lit and on a plain ground, so that it
    lends the stills its subject and nothing of its own setting or light."""
    if member.kind == "character":
        framing = (
            f"A full-body reference photo, the whole figure visible and centred in the frame: {member.description}, "
            "in a relaxed neutral pose, turned three-quarters toward the camera"
        )
    else:
        framing = (
            f"A centred product-style reference photo, the whole object visible: {member.description}"
        )
    return _sentences(
        framing,
        "Plain light grey seamless studio background with nothing else in the frame",
        "Soft, even, neutral light with no strong shadows",
        film.look.style_prompt,
    )


def still_request(film: Film, shot: Shot, settings: Settings, lookup: AssetLookup) -> StillRequest:
    width, height = timing.still_size(film, settings.image.detail)
    refs = _referenced_cast(film, shot, lookup)
    return StillRequest(
        prompt=keyframe_prompt(film, shot, [m for m, _, _ in refs]),
        width=width,
        height=height,
        seed=shot.seed,
        model=settings.image.model,
        ref_ids=[asset.id for _, asset, _ in refs],
        ref_paths=[path for _, _, path in refs],
    )


def cast_ref_request(film: Film, member: CastMember, settings: Settings) -> StillRequest | None:
    """None for locations: they have no reference image (see _referenced_cast)."""
    if member.kind == "location":
        return None
    width, height = timing.ref_size(settings.image.detail)
    return StillRequest(
        prompt=cast_ref_prompt(film, member),
        width=width,
        height=height,
        seed=member.seed,
        model=settings.image.model,
    )


def clip_request(
    film: Film, shot: Shot, quality: Quality, settings: Settings, lookup: AssetLookup
) -> ClipRequest | None:
    """None when the shot has no selected still yet: a clip is always built on one
    (as its first frame, its midpoint or its last frame: `shot.still_at`)."""
    found = lookup(shot.still)
    if not found:
        return None
    still, still_path = found
    width, height = timing.resolution(film, quality)
    return ClipRequest(
        prompt=motion_prompt(film, shot),
        still_id=still.id,
        still_path=still_path,
        width=width,
        height=height,
        frames=timing.frames_for(shot.duration_s, film.render.fps),
        fps=film.render.fps,
        seed=shot.motion_seed,
        model=settings.video.draft_model if quality == "draft" else settings.video.final_model,
        negative_prompt=STATIC_NEGATIVE,
        still_at=shot.still_at,
    )


def music_duration(film: Film) -> float:
    """Length of music to generate: the storyboard if there is one, else the brief."""
    total = timing.total_duration(film) or film.brief.duration_s
    return float(round(total + MUSIC_TAIL_S))


def music_request(film: Film) -> MusicRequest | None:
    st = film.soundtrack
    if not st.prompt.strip():
        return None
    return MusicRequest(
        prompt=st.prompt.strip(),
        lyrics=st.lyrics.strip(),
        duration_s=music_duration(film),
        seed=st.seed,
        bpm=st.bpm,
    )
