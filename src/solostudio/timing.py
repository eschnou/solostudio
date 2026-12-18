"""Time, frames, resolution and beat arithmetic. Pure functions, no I/O."""

from __future__ import annotations

import math

from .models import Film, Quality, Timeline, TimelineShot

# The video model generates on an 8k+1 frame grid.
MIN_FRAMES = 25
MAX_FRAMES = 241

# (width, height) per aspect and tier. The distilled two-stage video pipeline snaps
# dimensions to multiples of 64, so every entry already is one.
RESOLUTIONS: dict[str, dict[str, tuple[int, int]]] = {
    "16:9": {"draft": (576, 320), "standard": (768, 448), "high": (1024, 576)},
    "9:16": {"draft": (320, 576), "standard": (448, 768), "high": (576, 1024)},
    "1:1": {"draft": (384, 384), "standard": (640, 640), "high": (768, 768)},
    "4:5": {"draft": (384, 448), "standard": (576, 704), "high": (704, 896)},
    "21:9": {"draft": (640, 256), "standard": (896, 384), "high": (1344, 576)},
}


def resolution(film: Film, quality: Quality) -> tuple[int, int]:
    """Pixel size clips are generated at for this quality."""
    tiers = RESOLUTIONS[film.brief.aspect]
    return tiers["draft"] if quality == "draft" else tiers[film.render.final_tier]


# Stills are painted larger than the clips made from them: the image model composes
# and details better near one megapixel, and the video model scales its first frame
# to cover whatever size it renders at.
STILL_SIZES: dict[str, tuple[int, int]] = {
    "16:9": (1280, 720),
    "9:16": (720, 1280),
    "1:1": (1024, 1024),
    "4:5": (896, 1120),
    "21:9": (1344, 576),
}
# Cast reference images. Kept modest on purpose: the cost of a still grows with the
# pixels of its references (two 1024 px references: 175 s a still; two 768 px: 90 s)
# and the likeness holds just as well.
REF_SIZE = (768, 768)
# Quick stills, for working out a story before spending time on detail: about a
# third of the pixels and of the time. Switching back repaints every still.
FAST_STILL_SIZES: dict[str, tuple[int, int]] = {
    "16:9": (768, 432),
    "9:16": (432, 768),
    "1:1": (640, 640),
    "4:5": (576, 720),
    "21:9": (896, 384),
}
FAST_REF_SIZE = (512, 512)


def still_size(film: Film, detail: str = "full") -> tuple[int, int]:
    return (FAST_STILL_SIZES if detail == "fast" else STILL_SIZES)[film.brief.aspect]


def ref_size(detail: str = "full") -> tuple[int, int]:
    return FAST_REF_SIZE if detail == "fast" else REF_SIZE


def canvas(film: Film) -> tuple[int, int]:
    """The film's native canvas: titles and final exports use it."""
    return resolution(film, "final")


def frames_for(duration_s: float, fps: int = 24) -> int:
    """Smallest 8k+1 frame count that covers the slot. Clips are trimmed to the
    slot on the timeline, so slots can be any length (e.g. snapped to beats)."""
    needed = max(1, math.ceil(duration_s * fps - 1e-6))
    k = math.ceil((needed - 1) / 8)
    return max(MIN_FRAMES, min(MAX_FRAMES, 8 * k + 1))


def round_time(t: float) -> float:
    return round(t, 3)


def timeline(film: Film, bpm: float | None = None, beats_per_bar: int = 4) -> Timeline:
    fps = film.render.fps
    width, height = canvas(film)
    shots: list[TimelineShot] = []
    t = 0.0
    for i, shot in enumerate(film.storyboard.shots):
        shots.append(
            TimelineShot(
                id=shot.id,
                index=i,
                start_s=round_time(t),
                duration_s=shot.duration_s,
                frames=frames_for(shot.duration_s, fps),
            )
        )
        t += shot.duration_s
    return Timeline(
        duration_s=round_time(t),
        fps=fps,
        width=width,
        height=height,
        shots=shots,
        bpm=bpm,
        beats_per_bar=beats_per_bar,
        beat_offset_s=film.soundtrack.beat_offset_s - film.soundtrack.offset_s,
    )


def total_duration(film: Film) -> float:
    return round_time(sum(s.duration_s for s in film.storyboard.shots))


def title_start(film: Film, title_shot: str | None, start_s: float) -> float:
    """Absolute start time of a title (titles may be anchored to a shot)."""
    if title_shot:
        t = 0.0
        for shot in film.storyboard.shots:
            if shot.id == title_shot:
                return round_time(t + start_s)
            t += shot.duration_s
    return round_time(start_s)


def fit_to_beats(
    durations: list[float],
    bpm: float,
    *,
    grid_offset_s: float = 0.0,
    beats_per_bar: int = 4,
    unit: str = "beat",
    min_s: float = 1.0,
    max_s: float = 10.0,
) -> list[float]:
    """Move every cut to the nearest grid line (beat or bar) and return new durations.

    Cuts are snapped left to right; each shot keeps at least one grid step and stays
    within [min_s, max_s] where the grid allows it. The film may get slightly longer
    or shorter: music-led cutting trades exact length for cuts that land."""
    if not durations or bpm <= 0:
        return list(durations)
    step = 60.0 / bpm * (beats_per_bar if unit == "bar" else 1)
    out: list[float] = []
    cut_ideal = 0.0  # where the cut would fall with the original durations
    prev_cut = 0.0  # where the previous cut actually landed
    for d in durations:
        cut_ideal += d
        n = round((cut_ideal - grid_offset_s) / step)
        cut = grid_offset_s + n * step
        min_len = max(1, math.ceil(min_s / step - 1e-6)) * step
        while cut - prev_cut < min_len - 1e-6:
            cut += step
        while cut - prev_cut > max_s + 1e-6 and cut - step - prev_cut >= min_len - 1e-6:
            cut -= step
        out.append(round_time(cut - prev_cut))
        prev_cut = cut
    return out


def beat_times(bpm: float, duration_s: float, offset_s: float = 0.0) -> list[float]:
    if bpm <= 0:
        return []
    step = 60.0 / bpm
    first = offset_s % step
    n = int((duration_s - first) / step) + 1
    return [round_time(first + i * step) for i in range(max(0, n))]
