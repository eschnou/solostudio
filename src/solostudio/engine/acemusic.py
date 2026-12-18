"""Music with ACE Music V1 Flash through its local HTTP service.

``POST /api/sessions`` starts a song, ``GET .../events?since=N&progress=1`` follows
it, ``GET .../flac`` downloads it (48 kHz stereo, -16 LUFS). When the service is
not running it is started with ``settings.music.start_command`` and we wait for
``readiness == "ready"``.

Instrumentals: empty lyrics become ``[Instrumental]`` inside the model (docs/
PROMPTING.md), and the docs ask for the word "instrumental" in the caption; we add
it when the caption lacks it. The plan then reports ``language: "zxx"`` (no
linguistic content), which is how we verify it.

The model rewrites the caption into its own "plan" and may drift from it (a
"synth pads" brief came back as an orchestral piece), so the caption is also sent
as ``plan_caption``: the music tokens and the DiT then follow the brief.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import time
import uuid
from pathlib import Path

import httpx

from ..config import MusicSettings
from . import calibration, proc
from .base import EngineError, MusicRequest, MusicResult, Progress
from .progress import Phase, PhaseProgress

POLL_S = 0.5
READY_TIMEOUT_S = 300.0
FOLLOW_CAPTION = True  # send the caption as plan_caption (see module docstring)
WORKSPACE_NAME = "SoloStudio"  # songs go to their own workspace in the ACE library
ABC_TOKENS_PER_S = 140  # score tokens per second of music (20 s -> 2767 tokens), for the progress bar
TOOL = "Music model (ACE Music Flash)"

KNOWN_BINARIES = [
    "~/.local/bin/acemusic",
    "/opt/homebrew/bin/acemusic",
    "/usr/local/bin/acemusic",
    "/Applications/ACE Music.app/Contents/MacOS/acemusic",
]


def resolve_start_command(cmd: list[str]) -> list[str]:
    """``acemusic`` is often not on PATH (the desktop app): look where its installers put it."""
    if not cmd:
        return cmd
    exe = cmd[0]
    if os.sep in exe:
        return [str(Path(exe).expanduser()), *cmd[1:]]
    if shutil.which(exe):
        return cmd
    for cand in KNOWN_BINARIES:
        p = Path(cand).expanduser()
        if p.name == exe and p.is_file() and os.access(p, os.X_OK):
            return [str(p), *cmd[1:]]
    return cmd


def start_command_available(cmd: list[str]) -> bool:
    resolved = resolve_start_command(cmd)
    if not resolved:
        return False
    exe = resolved[0]
    return Path(exe).is_file() if os.sep in exe else shutil.which(exe) is not None


def caption_for(req: MusicRequest) -> str:
    caption = req.prompt.strip()
    if not req.lyrics.strip() and "instrumental" not in caption.lower():
        caption = f"{caption.rstrip('.').rstrip(',')}, instrumental"
    return caption


def session_body(req: MusicRequest, workspace: str | None = None) -> dict:
    caption = caption_for(req)
    body: dict = {
        "caption": caption,
        "lyrics": req.lyrics.strip(),
        "duration": round(float(req.duration_s), 2),
        "seed": int(req.seed),
    }
    if FOLLOW_CAPTION:
        body["plan_caption"] = caption[:2048]
    if req.bpm:
        body["bpm"] = round(req.bpm)
    if workspace:
        body["workspace"] = workspace
    return body


def _client(settings: MusicSettings, timeout: float = 30.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=settings.base_url.rstrip("/"), timeout=timeout)


def _error_text(r: httpx.Response) -> str:
    try:
        return str(r.json().get("error") or r.text)
    except ValueError:
        return r.text[:300]


async def service_state(settings: MusicSettings, timeout: float = 1.5) -> dict | None:
    """``/api/info`` of a running ACE Music service, or None when nothing answers."""
    try:
        async with _client(settings, timeout) as c:
            ident = await c.get("/api/identity")
            if ident.status_code != 200 or ident.json().get("service") != "acemusic":
                return None
            info = await c.get("/api/info")
            return info.json() if info.status_code == 200 else {"readiness": "unknown"}
    except (httpx.HTTPError, ValueError):
        return None


# True while a music service that this process started is running. Only such a
# service is ever shut down by us: one the user runs for themselves is left alone.
_started_here = False


async def release(settings: MusicSettings) -> bool:
    """Shut down the music service if we started it, giving its memory (about 3 GB)
    back to the language model and the renders. The next song starts it again."""
    global _started_here
    if not _started_here or settings.keep_loaded:
        return False
    _started_here = False
    try:
        async with _client(settings, 5.0) as c:
            await c.post("/api/shutdown", json={})
    except httpx.HTTPError:
        return False
    return True


async def ensure_ready(settings: MusicSettings, on_status=None) -> dict:
    """Start the service if needed and wait until its models are loaded."""
    global _started_here
    state = await service_state(settings)
    if state is None:
        cmd = resolve_start_command(list(settings.start_command))
        if not start_command_available(cmd):
            raise EngineError(
                "The ACE Music service is not running and `acemusic` was not found. Start it with "
                "`acemusic service start`, or set music.start_command in ~/.solostudio/config.yaml."
            )
        if on_status:
            await on_status("Starting ACE Music")
        result = await proc.run(cmd, timeout_s=READY_TIMEOUT_S)
        if not result.ok:
            raise EngineError(proc.explain_failure("Starting ACE Music", result))
        _started_here = True
    deadline = time.monotonic() + READY_TIMEOUT_S
    woke = False
    while True:
        state = await service_state(settings)
        readiness = (state or {}).get("readiness")
        if readiness == "ready":
            return state or {}
        if readiness == "failed":
            raise EngineError("ACE Music failed to load its models. See ~/.config/acemusic/service.log.")
        if readiness == "cold" and not woke:
            async with _client(settings) as c:
                await c.post("/api/model/wake", json={})
            woke = True
        if time.monotonic() > deadline:
            raise EngineError(f"ACE Music did not become ready within {READY_TIMEOUT_S:.0f} s (state: {readiness}).")
        if on_status:
            await on_status(f"ACE Music is loading ({readiness or 'starting'})")
        await asyncio.sleep(1.0)


async def _workspace_id(c: httpx.AsyncClient) -> str | None:
    """Best effort: the id of the SoloStudio workspace in the ACE library."""
    try:
        lib = (await c.get("/api/library")).json()
        for ws in lib.get("workspaces", []):
            if ws.get("name") == WORKSPACE_NAME:
                return ws["id"]
        lib = (await c.post("/api/library", json={"action": "create_workspace", "name": WORKSPACE_NAME})).json()
        for ws in lib.get("workspaces", []):
            if ws.get("name") == WORKSPACE_NAME:
                return ws["id"]
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    return None


def music_phases(duration_s: float, service_start: bool = False) -> list[Phase]:
    e = calibration.music_phases_s(duration_s)
    head = [Phase("service", calibration.MUSIC_SERVICE_START_S, "Starting ACE Music")] if service_start else []
    return [
        *head,
        Phase("start", e["start"], "Waking the music model"),
        Phase("plan", e["plan"], "Planning the song"),
        Phase("abc", e["abc"], "Writing the score"),
        Phase("tokens", e["tokens"], "Composing"),
        Phase("dit", e["dit"], "Rendering audio"),
        Phase("decode", e["decode"], "Decoding audio"),
    ]


class SongFollower:
    """Turns ACE events + progress snapshots into phase progress and keeps the plan."""

    def __init__(self, pp: PhaseProgress, duration_s: float):
        self.pp = pp
        self.duration_s = max(duration_s, 1.0)
        self.metadata: dict = {}
        self.condition: dict = {}
        self.errors: list[str] = []
        self.status = "created"
        self.samples = 0

    async def event(self, e: dict) -> None:
        kind = e.get("event")
        pp = self.pp
        if kind == "status":
            self.status = e.get("status", self.status)
            if self.status == "queued":
                await pp.enter("start", "Waiting for ACE Music (another song is rendering)")
            if e.get("samples"):
                self.samples = int(e["samples"])
        elif kind in ("metadata", "metadata_preview"):
            self.metadata.update(e.get("metadata") or {})
            if kind == "metadata":
                self.condition = e.get("condition") or {}
        elif kind == "lm_progress":
            stage = e.get("stage")
            tokens = int(e.get("tokens") or 0)
            if stage == "plan":
                await pp.enter("plan")
            elif stage == "abc":
                total = int(ABC_TOKENS_PER_S * self.duration_s)
                await pp.units("abc", min(tokens, total - 1), total, "Writing the score")
            elif stage == "music":
                total = int(25 * self.duration_s)
                await pp.units("tokens", min(tokens, total), total, "Composing")
        elif kind == "stage_end":
            stage = e.get("stage")
            if stage == "plan":
                await pp.enter("abc")
            elif stage == "abc":
                await pp.enter("tokens")
            elif stage == "music":
                await pp.enter("dit")
        elif kind == "stage_handoff":
            await pp.enter("dit")
        elif kind == "dit":
            total = int(25 * self.duration_s)
            end = int(e.get("end") or 0)
            if end >= total:
                await pp.enter("decode")
            else:
                await pp.units("dit", end, total, "Rendering audio")
        elif kind == "error":
            self.errors.append(str(e.get("message") or "unknown error"))
        elif kind == "warning":
            pass

    async def snapshot(self, p: dict | None) -> None:
        if not p:
            return
        stage, cur, total = p.get("stage"), p.get("current"), p.get("total")
        if not isinstance(cur, int) or not isinstance(total, int) or total <= 0:
            return
        if stage in ("first_window", "music"):
            await self.pp.units("tokens", cur, total, "Composing")
        elif stage == "dit":
            await self.pp.units("dit", cur, total, f"Rendering audio {cur}/{total}")


def result_from(metadata: dict, duration_s: float) -> MusicResult:
    bpm = metadata.get("bpm")
    sig = metadata.get("timesignature")
    try:
        beats = int(str(sig).split("/")[0]) if sig else 4
    except ValueError:
        beats = 4
    return MusicResult(
        duration_s=round(duration_s, 3),
        bpm=float(bpm) if isinstance(bpm, (int, float)) else None,
        key=metadata.get("keyscale") or None,
        beats_per_bar=beats if 1 <= beats <= 12 else 4,
        title=None,
    )


async def _audio_duration(path: Path) -> float | None:
    try:
        p = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return None
    out, _ = await p.communicate()
    try:
        return float(out.decode().strip())
    except ValueError:
        return None


async def stop(settings: MusicSettings, song_id: str) -> None:
    try:
        async with _client(settings, 5.0) as c:
            await c.post(f"/api/sessions/{song_id}/stop", json={})
    except httpx.HTTPError:
        pass


async def generate(settings: MusicSettings, req: MusicRequest, output: Path, progress: Progress | None) -> MusicResult:
    if not req.prompt.strip():
        raise EngineError("The soundtrack has no description: describe how it should sound first.")
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(f".{output.stem}.{uuid.uuid4().hex[:8]}.part{output.suffix or '.flac'}")
    song_id: str | None = None
    try:
        state = await service_state(settings)
        cold = state is None or state.get("readiness") != "ready"
        async with PhaseProgress(music_phases(req.duration_s, service_start=cold), progress) as pp:

            async def status(msg: str) -> None:
                await pp.enter("service" if cold else "start", msg)

            await ensure_ready(settings, status)
            await pp.enter("start")
            follower = SongFollower(pp, req.duration_s)
            async with _client(settings) as c:
                workspace = await _workspace_id(c)
                r = await c.post("/api/sessions", json=session_body(req, workspace))
                if r.status_code == 503:
                    raise EngineError("ACE Music is still loading its models; try again in a moment.")
                if r.status_code != 200:
                    raise EngineError(f"{TOOL} refused the request: {_error_text(r)}")
                song_id = r.json()["id"]
                seen = 0
                while True:
                    r = await c.get(f"/api/sessions/{song_id}/events", params={"since": seen, "progress": 1})
                    if r.status_code != 200:
                        raise EngineError(f"{TOOL} stopped answering: {_error_text(r)}")
                    page = r.json()
                    for e in page.get("events", []):
                        seen = max(seen, int(e.get("seq", seen)))
                        await follower.event(e)
                    await follower.snapshot(page.get("progress"))
                    st = page.get("status")
                    if st == "complete":
                        break
                    if st in ("failed", "stopped", "paused"):
                        why = follower.errors[-1] if follower.errors else f"the song was {st} in ACE Music"
                        raise EngineError(f"{TOOL} failed: {why}")
                    await asyncio.sleep(POLL_S)

                await pp.enter("decode", "Downloading")
                async with c.stream("GET", f"/api/sessions/{song_id}/flac") as audio:
                    if audio.status_code != 200:
                        await audio.aread()
                        raise EngineError(f"Could not download the song: {_error_text(audio)}")
                    with tmp.open("wb") as f:
                        async for chunk in audio.aiter_bytes():
                            f.write(chunk)
            duration = await _audio_duration(tmp) or (follower.samples / 48000 if follower.samples else req.duration_s)
            os.replace(tmp, output)
            song_id = None  # finished: nothing to stop
            await pp.finish()
            return result_from(follower.metadata, duration)
    except asyncio.CancelledError:
        if song_id:
            await asyncio.shield(stop(settings, song_id))
        raise
    except httpx.HTTPError as e:
        if song_id:
            await stop(settings, song_id)
        raise EngineError(f"{TOOL}: lost the connection to the service at {settings.base_url} ({e}).") from e
    finally:
        proc.remove_quietly(tmp)
        with contextlib.suppress(Exception):
            await asyncio.shield(release(settings))
