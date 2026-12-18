"""Slot status: which generated material is ready, stale or missing.

Rules (docs/ARCHITECTURE.md "Slots, takes and staleness"):

0. the selected take was kept on purpose for the current request (`Shot.kept`) → ready
1. an asset whose (kind, owner, quality, input_hash) equals the current request → ready
2. else the selected take exists → stale
3. else missing

Rule 0 is how an older take is chosen: one made from another motion prompt or
another still never matches the current request, so without it rule 1 would
hand the slot straight back to the take that does.

Requests are built from a *resolved* film: each cast member's `ref` and each
shot's `still` are replaced by the slot's resolved asset (ready or stale). So a
clip depends on the still the shot actually shows, and undoing a selection never
orphans takes that still match by hash.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import recipes, timing
from .assets import asset_key
from .config import Settings
from .engine.base import ClipRequest, MusicRequest, StillRequest
from .models import (
    Asset,
    AssetKind,
    Film,
    ProjectStatus,
    ProjectSummary,
    ProjectView,
    Quality,
    ShotStatus,
    Slot,
)

Request = StillRequest | ClipRequest | MusicRequest


@dataclass
class Resolution:
    film: Film  # copy with resolved selections
    status: ProjectStatus
    requests: dict[tuple[str, str | None, str | None], Request] = field(default_factory=dict)

    def request(self, kind: str, owner: str | None = None, quality: str | None = None) -> Request | None:
        return self.requests.get((kind, owner, quality))


def resolve(film: Film, assets: dict[str, Asset], project_dir: Path, settings: Settings) -> Resolution:
    by_key = {asset_key(a): a for a in assets.values()}
    work = film.model_copy(deep=True)
    status = ProjectStatus()
    requests: dict[tuple[str, str | None, str | None], Request] = {}

    def lookup(aid: str | None) -> tuple[Asset, Path] | None:
        a = assets.get(aid) if aid else None
        return (a, project_dir / a.file) if a else None

    def slot(
        kind: AssetKind,
        owner: str | None,
        quality: Quality | None,
        req: Request | None,
        selected: str | None,
        kept: str | None = None,
    ) -> Slot:
        h = req.input_hash if req is not None else None
        if h is not None and kept == h:
            chosen = assets.get(selected) if selected else None
            if chosen is not None and chosen.kind == kind:
                return Slot(state="ready", asset_id=chosen.id, input_hash=h)
        if h is not None:
            hit = by_key.get((kind, owner, quality, h))
            if hit:
                return Slot(state="ready", asset_id=hit.id, input_hash=h)
        sel = assets.get(selected) if selected else None
        if sel is not None and sel.kind == kind:
            return Slot(state="stale", asset_id=sel.id, input_hash=h)
        return Slot(state="missing", input_hash=h)

    for member in work.cast:
        if member.kind == "location":
            # Places have no reference image (recipes._referenced_cast): nothing to render.
            status.cast[member.id] = Slot(state="ready")
            member.ref = None
            continue
        req = recipes.cast_ref_request(work, member, settings) if member.description.strip() else None
        s = slot("ref", member.id, None, req, member.ref)
        status.cast[member.id] = s
        if req is not None:
            requests[("ref", member.id, None)] = req
        member.ref = s.asset_id

    for shot in work.storyboard.shots:
        st = ShotStatus()
        sreq = recipes.still_request(work, shot, settings, lookup)
        st.still = slot("still", shot.id, None, sreq, shot.still, shot.kept.get("still"))
        requests[("still", shot.id, None)] = sreq
        shot.still = st.still.asset_id
        for q in ("draft", "final"):
            creq = recipes.clip_request(work, shot, q, settings, lookup)  # type: ignore[arg-type]
            s = slot("clip", shot.id, q, creq, getattr(shot, q), shot.kept.get(q))  # type: ignore[arg-type]
            setattr(st, q, s)
            if creq is not None:
                requests[("clip", shot.id, q)] = creq
            setattr(shot, q, s.asset_id)
        status.shots[shot.id] = st

    mreq = recipes.music_request(work)
    status.music = slot("music", None, None, mreq, work.soundtrack.take)
    if mreq is not None:
        requests[("music", None, None)] = mreq
    work.soundtrack.take = status.music.asset_id
    return Resolution(work, status, requests)


def build_view(
    film: Film,
    assets: dict[str, Asset],
    project_dir: Path,
    settings: Settings,
    *,
    rev: int = 0,
    can_undo: bool = False,
    can_redo: bool = False,
) -> ProjectView:
    res = resolve(film, assets, project_dir, settings)
    bpm, bpb = None, 4
    music = assets.get(res.status.music.asset_id) if res.status.music.asset_id else None
    if music is not None:
        bpm = music.meta.get("bpm") or None
        bpb = int(music.meta.get("beats_per_bar") or 4)
    return ProjectView(
        film=film,
        assets=assets,
        status=res.status,
        timeline=timing.timeline(film, bpm=bpm, beats_per_bar=bpb),
        rev=rev,
        can_undo=can_undo,
        can_redo=can_redo,
    )


def summary(film: Film, view_status: ProjectStatus, assets: dict[str, Asset]) -> ProjectSummary:
    poster = None
    if film.storyboard.shots:
        aid = view_status.shots[film.storyboard.shots[0].id].still.asset_id
        if aid and aid in assets:
            poster = assets[aid].file
    return ProjectSummary(
        id=film.id,
        title=film.title,
        updated_at=film.updated_at,
        duration_s=timing.total_duration(film) or film.brief.duration_s,
        shot_count=len(film.storyboard.shots),
        aspect=film.brief.aspect,
        poster=poster,
    )
