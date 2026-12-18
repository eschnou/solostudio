"""`solostudio doctor`: is everything SoloStudio needs installed?

Checks tools and model files without loading any model, and says how to fix what
is missing. Exit code 0 when a film can be made, 1 otherwise.
"""

from __future__ import annotations

import asyncio
import platform
import shutil
from pathlib import Path

from . import llmhost
from .config import CONFIG_PATH, Settings, load_settings
from .engine import memory
from .engine.real import RealEngine

FIXES = {
    "image": "uv tool install mflux",
    "video": "git clone https://github.com/dgrauet/ltx-2-mlx ~/.solostudio/tools/ltx-2-mlx && "
    "(cd ~/.solostudio/tools/ltx-2-mlx && uv sync --all-extras)",
    "music": "install ACE Music Flash: https://github.com/ACE-Music/ACE-Music-V1-Flash#install",
    "llm": "brew install youssofal/mtplx/mtplx && mtplx pull Youssofal/Qwen4-35B-A3B-MTPLX-Optimized-Speed",
    "ffmpeg": "brew install ffmpeg",
    "uv": "https://docs.astral.sh/uv/getting-started/installation/",
}


def _mtplx_model(settings: Settings) -> str | None:
    """The model the default start command serves (`mtplx serve --model X …`)."""
    cmd = list(settings.llm.start_command)
    if cmd and Path(cmd[0]).name == "mtplx" and "--model" in cmd[:-1]:
        return cmd[cmd.index("--model") + 1]
    return None


async def checks(settings: Settings) -> list[tuple[str, bool, str, str]]:
    """(name, ok, detail, how to fix) for each requirement."""
    out: list[tuple[str, bool, str, str]] = []
    arm = platform.system() == "Darwin" and platform.machine() == "arm64"
    out.append(("Apple Silicon Mac", arm, f"{platform.system()} {platform.machine()}",
                "the image, video and music models run on MLX, which needs Apple Silicon"))
    for tool in ("ffmpeg", "ffprobe", "uv"):
        path = shutil.which(tool)
        out.append((tool, bool(path), path or "not found", FIXES["ffmpeg" if tool != "uv" else "uv"]))
    health = await RealEngine(settings).health()
    names = {"image": "Stills (mflux, FLUX)", "video": "Video (ltx-2-mlx, LTX)", "music": "Music (ACE Music)"}
    models = {"image": [settings.image.model], "video": [settings.video.draft_model, settings.video.final_model]}
    for key, label in names.items():
        fix = FIXES[key]
        if "not downloaded" in health[key].detail:
            # The tool is there, a model is not: fetch it now rather than on the first render.
            fix = " && ".join(f"uvx --from huggingface_hub hf download {m}" for m in models[key])
        out.append((label, health[key].ok, health[key].detail, fix))
    if await llmhost.reachable(settings):
        out.append(("Assistant (language model)", True, f"answering at {settings.llm.base_url}", ""))
    elif llmhost.managed(settings) and llmhost.can_start(settings):
        detail = f"not running: the app starts it with `{' '.join(settings.llm.start_command[:2])}`"
        model = _mtplx_model(settings)
        if model and not (Path("~/.mtplx/models").expanduser() / model.replace("/", "--")).is_dir():
            # MTPLX can keep models elsewhere, so this is a hint, not a failure.
            detail += f". Model not found in ~/.mtplx/models: `mtplx pull {model}`"
        out.append(("Assistant (language model)", True, detail, ""))
    else:
        out.append(("Assistant (language model)", False, f"nothing answers at {settings.llm.base_url}", FIXES["llm"]))
    return out


def run() -> int:
    settings = load_settings()
    settings.engine = "real"  # the doctor is about the real tools, whatever SOLOSTUDIO_ENGINE says
    results = asyncio.run(checks(settings))
    width = max(len(name) for name, *_ in results)
    for name, ok, detail, fix in results:
        print(f"  {'ok' if ok else 'MISSING':<7}  {name.ljust(width)}  {detail}")
        if not ok and fix:
            print(f"  {'':<7}  {' ' * width}  → {fix}")
    ram = llmhost.physical_gb()
    free = memory.available_gb()
    print()
    print(f"  Memory: {ram:.0f} GB" + (f", {free:.0f} GB free now" if free is not None else "")
          + (". The app stops the language model while it renders." if llmhost.swaps(settings) else "."))
    print(f"  Films:  {settings.projects_dir}")
    print(f"  Config: {CONFIG_PATH}" + ("" if CONFIG_PATH.exists() else " (not created: defaults are in use)"))
    bad = [name for name, ok, *_ in results if not ok]
    print()
    print("  Ready to make a film: `solostudio serve`." if not bad else f"  Not ready: {len(bad)} thing(s) to fix above.")
    return 0 if not bad else 1
