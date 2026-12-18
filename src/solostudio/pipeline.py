"""The Studio: projects, ops, undo/redo, generation jobs and export.

Implements `actions.StudioActions` (the agent's view of the app) plus what the
HTTP API needs. Film mutations are synchronous and short (load → apply → save →
publish) so they never interleave in the single-process asyncio server; blocking
work (rendering, ffmpeg, hashing) runs in engine subprocesses or threads.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from . import __version__, media, ops, timing
from .assets import FOLDERS, AssetRegistry
from .config import Settings
from .engine import get_engine
from .engine.base import ClipRequest, Engine, EngineError, MusicRequest, StillRequest
from .events import EventBus
from .jobs import JobContext, JobQueue
from .models import Asset, Brief, Film, Job, ProjectSummary, ProjectView, Quality
from .ops import OpError
from .status import Resolution, build_view, resolve, summary
from .store import ProjectNotFound, Store, slugify

log = logging.getLogger("solostudio")

HEALTH_INTERVAL_S = 20.0


class Studio:
    def __init__(self, settings: Settings, engine: Engine | None = None, bus: EventBus | None = None) -> None:
        self.settings = settings
        self.store = Store(settings.projects_dir)
        self.registry = AssetRegistry()
        self.bus = bus or EventBus()
        self.engine: Engine = engine or get_engine(settings)
        self.jobs = JobQueue(self.bus, self._run_job, self._log_job)
        self._system: dict[str, Any] | None = None
        self._health_task: asyncio.Task | None = None
        self._health_lock = asyncio.Lock()

    # ───────────────────────── lifecycle ─────────────────────────

    async def start(self, *, health: bool = True) -> None:
        self.jobs.start()
        if health and self._health_task is None:
            self._health_task = asyncio.create_task(self._health_loop(), name="solostudio-health")

    async def stop(self) -> None:
        if self._health_task:
            self._health_task.cancel()
            with contextlib.suppress(BaseException):
                await self._health_task
            self._health_task = None
        await self.jobs.stop()

    # ───────────────────────── system health ─────────────────────────

    def _base_system(self) -> dict[str, Any]:
        return {
            "version": __version__,
            "engine": self.settings.engine,
            "home": str(self.settings.projects_dir),
        }

    async def refresh_system(self) -> dict[str, Any]:
        async with self._health_lock:
            info = self._base_system()
            try:
                health = await asyncio.wait_for(self.engine.health(), 10)
                for k in ("image", "video", "music"):
                    h = health.get(k)
                    info[k] = h.model_dump() if h is not None else {"ok": False, "detail": "unknown"}
            except Exception as e:  # noqa: BLE001
                for k in ("image", "video", "music"):
                    info[k] = {"ok": False, "detail": f"health check failed: {e}"}
            info["llm"] = await self._llm_health()
            changed = info != self._system
            self._system = info
            if changed:
                self.bus.publish("system", {"system": info})
            return info

    async def _llm_health(self) -> dict[str, Any]:
        base = {"ok": False, "detail": "", "model": self.settings.llm.model, "base_url": self.settings.llm.base_url,
                "vision": False}
        try:
            from .agent.chat import llm_health
        except Exception:  # noqa: BLE001
            return {**base, "detail": "assistant not available"}
        try:
            return {**base, **(await asyncio.wait_for(llm_health(self.settings), 10))}
        except Exception as e:  # noqa: BLE001
            return {**base, "detail": f"LLM unreachable: {e}"}

    def system_snapshot(self) -> dict[str, Any]:
        """Cached SystemInfo, or a 'checking' placeholder before the first check."""
        if self._system is not None:
            return self._system
        pending = {"ok": False, "detail": "checking…"}
        return {**self._base_system(), "llm": {**pending, "model": None, "base_url": self.settings.llm.base_url,
                                               "vision": False},
                "image": pending, "video": pending, "music": pending}

    async def system(self) -> dict[str, Any]:
        if self._system is None:
            try:
                return await asyncio.wait_for(self.refresh_system(), 12)
            except TimeoutError:
                return self.system_snapshot()
        return self._system

    async def _health_loop(self) -> None:
        while True:
            try:
                await self.refresh_system()
            except Exception:
                log.exception("health check failed")
            await asyncio.sleep(HEALTH_INTERVAL_S)

    # ───────────────────────── projects ─────────────────────────

    def project_dir(self, project_id: str) -> Path:
        return self.store.require(project_id)

    def asset_path(self, project_id: str, asset_id: str | None) -> Path | None:
        return self.registry.path(self.project_dir(project_id), asset_id)

    def _assets(self, project_id: str) -> dict[str, Asset]:
        return self.registry.all(self.project_dir(project_id))

    def view(self, project_id: str) -> ProjectView:
        d = self.project_dir(project_id)
        film = self.store.load(project_id)
        rev, can_undo, can_redo = self.store.history_state(project_id)
        return build_view(
            film, self.registry.all(d), d, self.settings, rev=rev, can_undo=can_undo, can_redo=can_redo
        )

    def _resolve(self, project_id: str, film: Film | None = None) -> Resolution:
        d = self.project_dir(project_id)
        film = film or self.store.load(project_id)
        return resolve(film, self.registry.all(d), d, self.settings)

    def list_projects(self) -> list[ProjectSummary]:
        out = []
        for pid in self.store.list_ids():
            try:
                film = self.store.load(pid)
                res = self._resolve(pid, film)
                out.append(summary(film, res.status, self._assets(pid)))
            except Exception as e:  # noqa: BLE001
                log.warning("skipping project %s: %s", pid, e)
        return sorted(out, key=lambda s: s.updated_at, reverse=True)

    def create_project(
        self,
        title: str | None = None,
        idea: str | None = None,
        duration_s: float | None = None,
        aspect: str | None = None,
        style: str | None = None,
        mood: str | None = None,
    ) -> ProjectView:
        fields = {"idea": idea, "duration_s": duration_s, "aspect": aspect, "style": style, "mood": mood}
        brief_data = {k: v for k, v in fields.items() if v is not None}
        try:
            brief = Brief.model_validate(brief_data)
        except ValueError as e:
            raise OpError(f"Invalid brief: {e}") from e
        title = (title or "").strip()
        handle = title or " ".join((idea or "").split()[:5]) or "untitled"
        pid = self.store.new_id(handle)
        film = Film(id=pid, title=title or "Untitled", brief=brief)
        self.store.create(film)
        log.info("created project %s", pid)
        self.bus.publish("projects", {})
        return self.view(pid)

    def delete_project(self, project_id: str) -> None:
        self.store.require(project_id)
        self.jobs.cancel_all(project_id)
        d = self.project_dir(project_id)
        self.store.trash(project_id)
        self.registry.forget(d)
        self.bus.publish("projects", {})

    def duplicate_project(self, project_id: str) -> ProjectView:
        new_pid = self.store.duplicate(project_id)
        self.bus.publish("projects", {})
        return self.view(new_pid)

    def _publish(self, project_id: str) -> None:
        try:
            view = self.view(project_id)
        except ProjectNotFound:
            return
        self.bus.publish("project", {"project_id": project_id, "view": view.model_dump(mode="json")})

    # ───────────────────────── ops / history ─────────────────────────

    def apply(
        self, project_id: str, op: str, args: dict, *, source: str = "user"
    ) -> tuple[ProjectView, str, dict]:
        film = self.store.load(project_id)
        result = ops.apply_op(film, op, args)
        if op == "select_take" and source == "user":
            result = self._keep_take(project_id, film, args, result)
        changed = self.store.save(project_id, result.film, source=source, label=result.summary)
        if changed:
            self._publish(project_id)
            if result.film.title != film.title:
                self.bus.publish("projects", {})
        return self.view(project_id), result.summary, result.data

    def _keep_take(self, project_id: str, film: Film, args: dict, result: ops.OpResult) -> ops.OpResult:
        """The take someone picks is the take the shot shows, whatever it was made from.

        Taking over the take's seed is enough when the seed is all that differs.
        A take made from other inputs (an older motion prompt, another still) never
        matches the current request, and the slot would go straight back to the take
        that does: such a take is kept as it is instead (`Shot.kept`), until the
        shot's inputs change again."""
        slot, asset_id = args.get("slot"), args.get("asset_id")
        shot = result.film.shot(str(args.get("id", "")))
        if not asset_id or args.get("keep") or shot is None or slot not in ("still", "draft", "final"):
            return result
        after = self._resolve(project_id, result.film).status.shots.get(shot.id)
        if after is None or getattr(after, slot).asset_id == asset_id:
            return result
        before = self._resolve(project_id, film).status.shots.get(shot.id)
        current = getattr(before, slot).input_hash if before else None
        if not current:
            return result
        return ops.apply_op(film, "select_take", {**args, "seed": None, "keep": current})

    @contextmanager
    def batch(self, project_id: str, label: str = "") -> Iterator[None]:
        self.store.require(project_id)
        self.store.begin_batch(project_id, label)
        try:
            yield
        finally:
            if self.store.end_batch(project_id):
                self._publish(project_id)

    def undo(self, project_id: str) -> ProjectView:
        if self.store.undo(project_id):
            self._publish(project_id)
            self.bus.publish("projects", {})
        return self.view(project_id)

    def redo(self, project_id: str) -> ProjectView:
        if self.store.redo(project_id):
            self._publish(project_id)
            self.bus.publish("projects", {})
        return self.view(project_id)

    def read_yaml(self, project_id: str) -> str:
        return self.store.read_yaml(project_id)

    def put_yaml(self, project_id: str, text: str) -> ProjectView:
        old_title = self.store.load(project_id).title
        film = self.store.put_yaml(project_id, text)
        self._publish(project_id)
        if film.title != old_title:
            self.bus.publish("projects", {})
        return self.view(project_id)

    # ───────────────────────── assets ─────────────────────────

    def delete_asset(self, project_id: str, asset_id: str) -> ProjectView:
        d = self.project_dir(project_id)
        asset = self.registry.get(d, asset_id)
        if asset is None:
            raise KeyError(f"No asset '{asset_id}'")
        self.registry.remove(d, asset_id)
        path = d / asset.file
        path.unlink(missing_ok=True)
        media.peaks_path(path).unlink(missing_ok=True)
        media.strip_path(path).unlink(missing_ok=True)
        # clear selections that point at it (no undo step: the file is gone anyway)
        film = self.store.load(project_id)
        for shot in film.storyboard.shots:
            for slot in ("still", "draft", "final"):
                if getattr(shot, slot) == asset_id:
                    setattr(shot, slot, None)
        for member in film.cast:
            if member.ref == asset_id:
                member.ref = None
        if film.soundtrack.take == asset_id:
            film.soundtrack.take = None
        self.store.save(project_id, film, source="system")
        self._publish(project_id)
        return self.view(project_id)

    async def peaks(self, project_id: str, asset_id: str) -> dict[str, Any]:
        path = self.asset_path(project_id, asset_id)
        if path is None or not path.exists():
            raise KeyError(f"No asset '{asset_id}'")
        return await media.peaks(path)

    async def strip(self, project_id: str, asset_id: str) -> Path:
        """The filmstrip JPEG of a clip (made on first request)."""
        asset = self.registry.get(self.project_dir(project_id), asset_id)
        path = self.asset_path(project_id, asset_id)
        if asset is None or asset.kind != "clip" or path is None or not path.exists():
            raise KeyError(f"No clip '{asset_id}'")
        return await media.strip(path)

    async def title_png(self, project_id: str, title_id: str) -> Path:
        from .titles import render_title

        film = self.store.load(project_id)
        title = next((t for t in film.titles if t.id == title_id), None)
        if title is None:
            raise KeyError(f"No title '{title_id}'")
        w, h = timing.canvas(film)
        cache = self.project_dir(project_id) / "cache" / "titles"
        return await asyncio.to_thread(render_title, title, w, h, cache)

    def reveal(self, project_id: str, rel: str | None = None) -> Path:
        d = self.project_dir(project_id)
        target = (d / rel).resolve() if rel else d
        if not target.is_relative_to(d.resolve()) or not target.exists():
            raise KeyError(f"No file '{rel}'")
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)] if rel else ["open", str(target)])
        return target

    # ───────────────────────── generation ─────────────────────────

    def _job(self, project_id: str, kind: str, target: str | None, quality: Quality | None, label: str) -> Job:
        return self.jobs.submit(
            Job(project_id=project_id, kind=kind, target=target, quality=quality, label=label)  # type: ignore[arg-type]
        )

    @staticmethod
    def _shot_label(film: Film, shot_id: str) -> str:
        for i, s in enumerate(film.storyboard.shots):
            if s.id == shot_id:
                return f"Shot {i + 1}" + (f" “{s.title}”" if s.title else "")
        return shot_id

    async def generate(
        self,
        project_id: str,
        kind: Literal["stills", "clips", "music", "refs"],
        *,
        ids: list[str] | None = None,
        quality: Quality = "draft",
        force: bool = False,
    ) -> list[Job]:
        film = self.store.load(project_id)
        jobs: list[Job] = []
        if kind == "music":
            if not film.soundtrack.prompt.strip():
                raise OpError("Describe the soundtrack first (set_soundtrack with a prompt).")
            if force:
                self.apply(project_id, "update_soundtrack", {"reroll": True})
            elif ids is None and self._resolve(project_id).status.music.state == "ready":
                return []
            return [self._job(project_id, "music", None, None, "Soundtrack")]

        if kind == "refs":
            if ids is not None:
                targets = [ops._need_cast(film, i).id for i in ids]
            else:
                status = self._resolve(project_id, film).status
                targets = [
                    c.id for c in film.cast
                    if c.kind != "location"
                    and c.description.strip()
                    and (force or status.cast[c.id].state != "ready")
                ]
            if force and targets:
                with self.batch(project_id, "New reference takes"):
                    for cid in targets:
                        self.apply(project_id, "reroll_cast_ref", {"id": cid})
            for cid in targets:
                member = film.cast_member(cid)
                if member and member.kind == "location":
                    raise OpError(
                        f"“{member.name}” is a location: places have no reference image, each shot describes its "
                        "own view of them."
                    )
                if member and not member.description.strip():
                    raise OpError(f"Cast “{member.name}” has no description to render.")
                jobs.append(self._job(project_id, "ref", cid, None, f"Reference “{member.name if member else cid}”"))
            return jobs

        if kind not in ("stills", "clips"):
            raise OpError(f"Unknown generation kind '{kind}'")
        slot = "still" if kind == "stills" else quality
        if quality not in ("draft", "final"):
            raise OpError("quality must be 'draft' or 'final'")
        if ids is not None:
            targets = [ops._need_shot(film, i).id for i in ids]
        else:
            status = self._resolve(project_id, film).status
            targets = [
                s.id for s in film.storyboard.shots if force or getattr(status.shots[s.id], slot).state != "ready"
            ]
        if not targets:
            return []
        if force:
            with self.batch(project_id, "New takes"):
                for sid in targets:
                    self.apply(project_id, "reroll", {"id": sid, "slot": "still" if kind == "stills" else "clip"})
        status = self._resolve(project_id).status
        # Stills are conditioned on cast references, so render the missing ones first
        # (same priority, queued earlier): otherwise the first batch of stills would
        # be made without them and the cast would not match from shot to shot.
        needs_still = {
            sid for sid in targets if kind == "stills" or status.shots[sid].still.state == "missing"
        }
        wanted: list[str] = []
        for shot in film.storyboard.shots:
            if shot.id in needs_still:
                wanted += [c for c in shot.cast if c not in wanted]
        for cid in wanted:
            member = film.cast_member(cid)
            slot_state = status.cast.get(cid)
            if not (member and member.description.strip() and slot_state and slot_state.state == "missing"):
                continue
            if not any(j.kind == "ref" and j.target == cid for j in self.jobs.active(project_id)):
                jobs.append(self._job(project_id, "ref", cid, None, f"Reference “{member.name}”"))
        for sid in targets:
            label = self._shot_label(film, sid)
            if kind == "stills":
                jobs.append(self._job(project_id, "still", sid, None, f"{label} · still"))
            else:
                if status.shots[sid].still.state == "missing":
                    jobs.append(self._job(project_id, "still", sid, None, f"{label} · still"))
                jobs.append(self._job(project_id, "clip", sid, quality, f"{label} · {quality} clip"))
        return jobs

    async def export(self, project_id: str, quality: Literal["draft", "final"] = "final") -> Job:
        film = self.store.load(project_id)
        if not film.storyboard.shots:
            raise OpError("The storyboard is empty: nothing to export.")
        if quality not in ("draft", "final"):
            raise OpError("quality must be 'draft' or 'final'")
        return self._job(project_id, "export", None, quality, f"Export ({quality})")

    async def produce(self, project_id: str) -> list[Job]:
        film = self.store.load(project_id)
        if not film.storyboard.shots:
            raise OpError("The storyboard is empty: write it first.")
        status = self._resolve(project_id, film).status
        jobs: list[Job] = []
        for shot in film.storyboard.shots:
            st = status.shots[shot.id]
            label = self._shot_label(film, shot.id)
            if st.still.state != "ready":
                jobs.append(self._job(project_id, "still", shot.id, None, f"{label} · still"))
            if st.final.state != "ready":
                jobs.append(self._job(project_id, "clip", shot.id, "final", f"{label} · final clip"))
        if film.soundtrack.prompt.strip() and status.music.state != "ready":
            jobs.append(self._job(project_id, "music", None, None, "Soundtrack"))
        jobs.append(await self.export(project_id, "final"))
        return jobs

    # ───────────────────────── job execution ─────────────────────────

    async def _run_job(self, job: Job, ctx: JobContext) -> None:
        try:
            d = self.project_dir(job.project_id)
        except ProjectNotFound as e:
            raise EngineError("The project was deleted.") from e
        if job.kind == "export":
            await self._run_export(job, ctx, d)
            return
        film = self.store.load(job.project_id)
        res = self._resolve(job.project_id, film)
        if job.kind in ("still", "clip"):
            if film.shot(job.target or "") is None:
                raise EngineError("The shot was removed.")
            if job.kind == "still":
                req = res.request("still", job.target)
            else:
                req = res.request("clip", job.target, job.quality)
                if req is None:
                    raise EngineError("The shot has no still yet: generate its still first.")
        elif job.kind == "ref":
            member = film.cast_member(job.target or "")
            if member is None:
                raise EngineError("The cast member was removed.")
            req = res.request("ref", job.target)
            if req is None:
                raise EngineError(f"Cast “{member.name}” has no description to render.")
        elif job.kind == "music":
            req = res.request("music")
            if req is None:
                raise EngineError("Describe the soundtrack first.")
        else:
            raise EngineError(f"Unknown job kind {job.kind}")
        assert req is not None
        asset = await self._render(job, ctx, d, req)
        job.asset_id = asset.id
        self._select(job, asset)

    async def _render(
        self, job: Job, ctx: JobContext, d: Path, req: StillRequest | ClipRequest | MusicRequest
    ) -> Asset:
        kind = job.kind
        owner = job.target if kind != "music" else None
        quality = job.quality if kind == "clip" else None
        h = req.input_hash
        existing = self.registry.find(d, kind, owner, quality, h)  # type: ignore[arg-type]
        if existing and (d / existing.file).exists():
            job.message = "Already rendered"
            await ctx.progress(1.0, "Already rendered")
            return existing
        aid = self.registry.new_id(d, kind, h, quality)  # type: ignore[arg-type]
        ext = {"still": "png", "ref": "png", "clip": "mp4", "music": "flac"}[kind]
        rel = f"{FOLDERS[kind]}/{aid}.{ext}" if kind == "music" else f"{FOLDERS[kind]}/{owner}/{aid}.{ext}"
        out = d / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(Exception):
            ctx.set_estimate(self.engine.estimate_s(req))
        t0 = time.time()
        try:
            if kind in ("still", "ref"):
                result = await self.engine.still(req, out, ctx.progress)  # type: ignore[arg-type]
            elif kind == "clip":
                result = await self.engine.clip(req, out, ctx.progress)  # type: ignore[arg-type]
            else:
                result = await self.engine.music(req, out, ctx.progress)  # type: ignore[arg-type]
        except BaseException:
            out.unlink(missing_ok=True)
            raise
        if not out.exists():
            raise EngineError(f"The engine finished but wrote no file ({rel}).")
        asset = Asset(
            id=aid,
            kind=kind,  # type: ignore[arg-type]
            owner=owner,
            quality=quality,  # type: ignore[arg-type]
            input_hash=h,
            file=rel,
            # Not the machine's absolute input paths (ref_ids / still_id already say which
            # assets went in): a project folder must stay valid when moved or copied.
            params=req.model_dump(mode="json", exclude={"ref_paths", "still_path"}),
            meta=result.model_dump(mode="json"),
            elapsed_s=round(time.time() - t0, 2),
        )
        self.registry.add(d, asset)
        if kind == "music":
            try:
                await media.peaks(out)
            except Exception as e:  # noqa: BLE001
                log.warning("peaks failed for %s: %s", aid, e)
        return asset

    def _select(self, job: Job, asset: Asset) -> None:
        pid = job.project_id
        try:
            if job.kind == "still":
                self.apply(pid, "select_take", {"id": job.target, "slot": "still", "asset_id": asset.id},
                           source="system")
            elif job.kind == "clip":
                self.apply(pid, "select_take", {"id": job.target, "slot": job.quality, "asset_id": asset.id},
                           source="system")
            elif job.kind == "ref":
                self.apply(pid, "select_cast_ref", {"id": job.target, "asset_id": asset.id}, source="system")
            elif job.kind == "music":
                self.apply(pid, "update_soundtrack", {"take": asset.id}, source="system")
        except (OpError, ProjectNotFound) as e:
            log.info("job %s: result not selected (%s)", job.id, e)
        # registry changed even if the selection did not
        self._publish(pid)

    async def _run_export(self, job: Job, ctx: JobContext, d: Path) -> None:
        from .export import export_film

        view = self.view(job.project_id)
        film = view.film
        quality: Quality = job.quality or "final"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        rel = f"exports/{slugify(film.title, 40)}-{quality}-{stamp}.mp4"
        n = 2
        while (d / rel).exists():
            rel = f"exports/{slugify(film.title, 40)}-{quality}-{stamp}-{n}.mp4"
            n += 1
        out = d / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        ctx.set_estimate(2.0 + timing.total_duration(film) * (0.25 if quality == "draft" else 0.5))
        t0 = time.time()
        try:
            meta = await export_film(view, d, quality, out, ctx.progress)
        except BaseException:
            out.unlink(missing_ok=True)
            raise
        film_hash = hashlib.sha256(
            json.dumps(film.model_dump(mode="json", exclude={"updated_at"}), sort_keys=True).encode()
        ).hexdigest()[:12]
        aid = f"ex_{hashlib.sha256(rel.encode()).hexdigest()[:10]}"
        meta = dict(meta or {})
        meta["size_bytes"] = out.stat().st_size
        asset = Asset(
            id=aid,
            kind="export",
            quality=quality,
            input_hash=film_hash,
            file=rel,
            params={"quality": quality, "title": film.title, "rev": view.rev},
            meta=meta,
            elapsed_s=round(time.time() - t0, 2),
        )
        self.registry.add(d, asset)
        job.asset_id = aid
        self._publish(job.project_id)

    def _log_job(self, job: Job) -> None:
        try:
            d = self.store.require(job.project_id)
        except ProjectNotFound:
            return
        line = json.dumps(
            {
                "id": job.id,
                "kind": job.kind,
                "target": job.target,
                "quality": job.quality,
                "status": job.status,
                "asset_id": job.asset_id,
                "error": job.error,
                "started_at": job.started_at,
                "finished_at": job.finished_at,
                "elapsed_s": round(job.finished_at - job.started_at, 2)
                if job.finished_at and job.started_at
                else None,
            },
            ensure_ascii=False,
        )
        path = d / "cache" / "jobs.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(line + "\n")

