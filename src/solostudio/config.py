"""Settings. Defaults match the machine this was built on; override in
`~/.solostudio/config.yaml` (same structure as `Settings`) or with env vars:

    SOLOSTUDIO_HOME=/path/to/projects   where projects live
    SOLOSTUDIO_ENGINE=mock|real         mock renders placeholders with ffmpeg (no GPU)
    SOLOSTUDIO_PORT=8765
    SOLOSTUDIO_LLM_URL=http://127.0.0.1:8000/v1
    SOLOSTUDIO_LLM_MODEL=...            default: first model the server lists
    SOLOSTUDIO_STILLS=full|fast         fast: smaller stills and references, about 3x quicker
    SOLOSTUDIO_LTX_REPO=/path/to/ltx-2-mlx   the video tool's checkout
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

CONFIG_PATH = Path("~/.solostudio/config.yaml").expanduser()


class LLMSettings(BaseModel):
    base_url: str = "http://127.0.0.1:8000/v1"
    model: str | None = None  # None: use the first model listed by the server
    api_key: str = "local"
    temperature: float = 0.6
    max_tokens: int = 8192
    request_timeout_s: float = 600.0
    # The app runs the model server itself (real engine only): it starts it when
    # the assistant is needed. False: you start and stop the server yourself.
    managed: bool = True
    # It also stops the server before a render, because the language model and the
    # video model do not fit in memory together. None: on for Macs with less than
    # 60 GB. With it off on a small Mac, renders are refused when memory is short.
    release_for_renders: bool | None = None
    start_command: list[str] = Field(default_factory=lambda: [
        "mtplx", "serve", "--model", "Youssofal/Qwen4-35B-A3B-MTPLX-Optimized-Speed", "--port", "8000", "--yes",
    ])
    stop_command: list[str] = Field(default_factory=lambda: ["mtplx", "stop", "--port", "8000"])
    start_timeout_s: float = 240.0


class ImageSettings(BaseModel):
    command: str = "mflux-generate-flux3"
    edit_command: str = "mflux-generate-flux3-edit"
    model: str = "mflux-community/flux-3-image-klein-mflux-q8"
    base_model: str = "flux3-image-klein"
    steps: int | None = None  # None: the model's default
    # "fast": smaller stills and references, about three times quicker. For working
    # out a story; changing it afterwards repaints every still.
    detail: Literal["full", "fast"] = "full"


class VideoSettings(BaseModel):
    # A checkout of https://github.com/dgrauet/ltx-2-mlx (run with `uv run --project`).
    repo: Path = Path("~/.solostudio/tools/ltx-2-mlx")
    draft_model: str = "dgrauet/ltx-2.5-mlx-q4"
    final_model: str = "dgrauet/ltx-2.5-mlx-q8"
    low_ram: bool = True


def _default_acemusic() -> list[str]:
    """`acemusic` is looked up on PATH and in the places its installers use
    (see `engine.acemusic.KNOWN_BINARIES`)."""
    return ["acemusic", "service", "start"]


class MusicSettings(BaseModel):
    # False: a music service that the app started is shut down after each song, so
    # its memory goes back to the assistant and the renders (it takes about 35 s
    # to start again). A service that was already running is never touched.
    keep_loaded: bool = False
    base_url: str = "http://127.0.0.1:23765"
    start_command: list[str] = Field(default_factory=_default_acemusic)


class Settings(BaseModel):
    home: Path = Path("~/Movies/SoloStudio")
    engine: Literal["real", "mock"] = "real"
    # A render does not start when it would not fit in free memory (engine/memory.py).
    memory_guard: bool = True
    host: str = "127.0.0.1"
    port: int = 8765
    llm: LLMSettings = Field(default_factory=LLMSettings)
    image: ImageSettings = Field(default_factory=ImageSettings)
    video: VideoSettings = Field(default_factory=VideoSettings)
    music: MusicSettings = Field(default_factory=MusicSettings)

    @property
    def projects_dir(self) -> Path:
        return self.home.expanduser()


def load_settings() -> Settings:
    data: dict = {}
    if CONFIG_PATH.exists():
        data = yaml.safe_load(CONFIG_PATH.read_text()) or {}
    settings = Settings.model_validate(data)
    env = os.environ
    if env.get("SOLOSTUDIO_HOME"):
        settings.home = Path(env["SOLOSTUDIO_HOME"])
    if env.get("SOLOSTUDIO_ENGINE"):
        settings.engine = env["SOLOSTUDIO_ENGINE"]  # type: ignore[assignment]
    if env.get("SOLOSTUDIO_PORT"):
        settings.port = int(env["SOLOSTUDIO_PORT"])
    if env.get("SOLOSTUDIO_LLM_URL"):
        settings.llm.base_url = env["SOLOSTUDIO_LLM_URL"]
    if env.get("SOLOSTUDIO_LLM_MODEL"):
        settings.llm.model = env["SOLOSTUDIO_LLM_MODEL"]
    if env.get("SOLOSTUDIO_LTX_REPO"):
        settings.video.repo = Path(env["SOLOSTUDIO_LTX_REPO"])
    if env.get("SOLOSTUDIO_STILLS"):
        settings.image.detail = env["SOLOSTUDIO_STILLS"]  # type: ignore[assignment]
    settings.video.repo = settings.video.repo.expanduser()
    return Settings.model_validate(settings.model_dump())


@lru_cache
def get_settings() -> Settings:
    return load_settings()
