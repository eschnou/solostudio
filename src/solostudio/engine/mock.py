"""Placeholder engine: Pillow stills, ffmpeg clips and music, about a second each.

The whole UI is developed against it, so placeholders try to look decent:
stills are seed-coloured gradients with the prompt on them, clips push in on the
still with a drifting light so motion is visible, music is a soft beat at the
requested tempo. `SOLOSTUDIO_MOCK_DELAY` (seconds, default 1.0) adds simulated
time spread over the progress steps.
"""

from __future__ import annotations

import asyncio
import colorsys
import math
import os
import random
import tempfile
import textwrap
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from .. import media
from .base import (
    ClipRequest,
    ClipResult,
    EngineHealth,
    MusicRequest,
    MusicResult,
    Progress,
    StillRequest,
    StillResult,
)

_FONT_CANDIDATES = [
    ("/System/Library/Fonts/Avenir Next.ttc", 5),
    ("/System/Library/Fonts/Helvetica.ttc", 1),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", 0),
]

_KEYS = ["A minor", "C major", "D minor", "E minor", "F major", "G major"]


def _delay() -> float:
    try:
        return max(0.0, float(os.environ.get("SOLOSTUDIO_MOCK_DELAY", "1.0")))
    except ValueError:
        return 1.0


def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for path, index in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size, index=index)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _palette(seed: int) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    rng = random.Random(seed)
    h = rng.random()

    def rgb(hue: float, s: float, v: float) -> tuple[int, int, int]:
        r, g, b = colorsys.hsv_to_rgb(hue % 1.0, s, v)
        return int(r * 255), int(g * 255), int(b * 255)

    return (
        rgb(h, 0.55, 0.22),
        rgb(h + 0.08 + rng.random() * 0.1, 0.5, 0.62),
        rgb(h + 0.5, 0.35, 0.95),
    )


def render_still(prompt: str, width: int, height: int, seed: int, label: str = "") -> Image.Image:
    dark, light, accent = _palette(seed)
    rng = random.Random(seed * 7 + 1)
    # diagonal gradient
    small = Image.new("RGB", (64, 64))
    px = small.load()
    angle = rng.random() * math.pi
    ca, sa = math.cos(angle), math.sin(angle)
    for y in range(64):
        for x in range(64):
            t = ((x / 63 - 0.5) * ca + (y / 63 - 0.5) * sa) + 0.5
            t = max(0.0, min(1.0, t))
            px[x, y] = tuple(int(dark[i] + (light[i] - dark[i]) * t) for i in range(3))
    img = small.resize((width, height), Image.Resampling.BICUBIC)
    # soft light blobs
    glow = Image.new("RGB", (width, height), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for _ in range(4):
        r = int(min(width, height) * (0.15 + rng.random() * 0.35))
        cx, cy = int(rng.random() * width), int(rng.random() * height)
        tone = tuple(int(c * (0.25 + rng.random() * 0.3)) for c in accent)
        gd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=tone)
    glow = glow.filter(ImageFilter.GaussianBlur(min(width, height) * 0.12))
    img = ImageChops.screen(img, glow)
    # vignette
    vig = Image.new("L", (width, height), 0)
    ImageDraw.Draw(vig).ellipse((-width * 0.2, -height * 0.25, width * 1.2, height * 1.25), fill=255)
    vig = vig.filter(ImageFilter.GaussianBlur(min(width, height) * 0.15))
    img = Image.composite(img, Image.new("RGB", img.size, (0, 0, 0)), vig)
    # text
    draw = ImageDraw.Draw(img)
    size = max(12, int(height * 0.045))
    font = _font(size)
    small_font = _font(max(10, int(size * 0.62)))
    margin = int(width * 0.07)
    chars = max(16, int((width - 2 * margin) / (size * 0.52)))
    text = prompt.strip() or "(no prompt)"
    lines = textwrap.wrap(text, chars)[:6]
    if len(textwrap.wrap(text, chars)) > 6:
        lines[-1] = lines[-1].rstrip(" .,") + "…"
    line_h = int(size * 1.3)
    y = height - margin - line_h * len(lines)
    for line in lines:
        draw.text((margin + 1, y + 2), line, font=font, fill=(0, 0, 0))
        draw.text((margin, y), line, font=font, fill=(245, 245, 240))
        y += line_h
    tag = f"MOCK  ·  seed {seed}" + (f"  ·  {label}" if label else "")
    draw.text((margin, int(margin * 0.7)), tag, font=small_font, fill=(*accent,))
    return img


def _dot(size: int) -> Image.Image:
    img = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((size * 1.5, size * 1.5, size * 2.5, size * 2.5), fill=(255, 250, 235, 235))
    halo = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(halo).ellipse((size, size, size * 3, size * 3), fill=(255, 240, 210, 110))
    halo = halo.filter(ImageFilter.GaussianBlur(size * 0.5))
    return Image.alpha_composite(halo, img)


class MockEngine:
    name = "mock"

    async def _steps(self, progress: Progress, steps: int, start: float, end: float, message: str) -> None:
        delay = _delay()
        for i in range(steps):
            await asyncio.sleep(delay / steps)
            await media.call_progress(progress, start + (end - start) * (i + 1) / steps, message)

    async def still(self, req: StillRequest, output: Path, progress: Progress) -> StillResult:
        await media.call_progress(progress, 0.02, "Composing")
        await self._steps(progress, 3, 0.02, 0.7, "Denoising")
        img = await asyncio.to_thread(render_still, req.prompt, req.width, req.height, req.seed)
        output.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(img.save, output, "PNG")
        await media.call_progress(progress, 1.0, "Done")
        return StillResult(width=req.width, height=req.height)

    async def clip(self, req: ClipRequest, output: Path, progress: Progress) -> ClipResult:
        await media.call_progress(progress, 0.02, "Loading still")
        await self._steps(progress, 2, 0.02, 0.4, "Sampling")
        w, h, fps, frames = req.width, req.height, req.fps, req.frames
        dur = frames / fps
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="ssmock-") as tmp:
            dot = Path(tmp) / "dot.png"
            size = max(6, h // 30)
            await asyncio.to_thread(_dot(size).save, dot, "PNG")
            rng = random.Random(req.seed)
            y0 = int(h * (0.25 + rng.random() * 0.4))
            direction = 1 if rng.random() > 0.5 else -1
            # push in from 1.0 to 1.12 at 2x internal resolution (smooth enough for a mock)
            W2, H2 = w * 3, h * 3
            x_expr = f"(main_w-overlay_w)*({0 if direction > 0 else 1}+{direction}*t/{dur:.4f})"
            vf = (
                f"[0:v]scale={W2}:{H2}:force_original_aspect_ratio=increase,crop={W2}:{H2},"
                f"zoompan=z='1+0.12*on/{frames}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                f":s={w}x{h}:fps={fps},setsar=1[bg];"
                f"[bg][1:v]overlay=x='{x_expr}':y='{y0}+{h * 0.04:.1f}*sin(2*PI*t/{dur:.4f})':shortest=0,"
                f"format=yuv420p[v]"
            )
            args = [
                "-loop", "1", "-framerate", str(fps), "-t", f"{dur:.4f}", "-i", str(req.still_path),
                "-loop", "1", "-framerate", str(fps), "-t", f"{dur:.4f}", "-i", str(dot),
            ]
            if req.audio:
                args += ["-f", "lavfi", "-t", f"{dur:.4f}", "-i", "anoisesrc=color=brown:amplitude=0.04:r=48000"]
            args += ["-filter_complex", vf, "-map", "[v]"]
            if req.audio:
                args += ["-map", "2:a", "-c:a", "aac", "-b:a", "96k", "-ac", "2"]
            args += [
                "-frames:v", str(frames), "-r", str(fps), "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "23", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output),
            ]
            await media.run_ffmpeg(args, duration_s=dur, progress=progress, message="Decoding", span=(0.4, 0.98))
        await media.call_progress(progress, 1.0, "Done")
        return ClipResult(width=w, height=h, frames=frames, fps=fps, duration_s=round(dur, 4), has_audio=req.audio)

    async def music(self, req: MusicRequest, output: Path, progress: Progress) -> MusicResult:
        await media.call_progress(progress, 0.02, "Writing the score")
        await self._steps(progress, 3, 0.02, 0.5, "Generating")
        bpm = float(req.bpm or 100)
        beat = 60.0 / bpm
        rng = random.Random(req.seed)
        key = _KEYS[rng.randrange(len(_KEYS))]
        root = 110.0 * 2 ** (rng.randrange(0, 7) / 12)
        third, fifth = root * 2 ** (3 / 12), root * 2 ** (7 / 12)
        dur = float(req.duration_s)
        # kick on every beat, hat on the off-beat, a pad that changes every bar
        kick = f"0.55*sin(2*PI*(48+60*exp(-30*mod(t,{beat:.5f})))*mod(t,{beat:.5f}))*exp(-9*mod(t,{beat:.5f}))"
        hat = f"0.06*(random(0)*2-1)*exp(-60*mod(t+{beat / 2:.5f},{beat:.5f}))"
        bar = beat * 4
        pad = (
            f"0.07*(sin(2*PI*{root:.3f}*t)+sin(2*PI*{third:.3f}*t)+0.8*sin(2*PI*{fifth:.3f}*t))"
            f"*(1+0.25*if(lt(mod(t,{2 * bar:.4f}),{bar:.4f}),1,-1))"
        )
        expr = f"{kick}+{hat}+{pad}"
        output.parent.mkdir(parents=True, exist_ok=True)
        args = [
            "-f", "lavfi", "-i", f"aevalsrc='{expr}':s=48000:d={dur:.3f}",
            "-af", f"afade=t=in:d=0.5,afade=t=out:st={max(0.0, dur - 1.5):.3f}:d=1.5,pan=stereo|c0=c0|c1=c0",
            "-c:a", "flac", str(output),
        ]
        await media.run_ffmpeg(args, duration_s=dur, progress=progress, message="Rendering", span=(0.5, 0.98))
        await media.call_progress(progress, 1.0, "Done")
        return MusicResult(duration_s=dur, bpm=bpm, key=key, beats_per_bar=4, title="Mock groove")

    async def health(self) -> dict[str, EngineHealth]:
        ok = EngineHealth(ok=True, detail="mock (ffmpeg placeholders)")
        return {"image": ok, "video": ok, "music": ok}

    def estimate_s(self, req: StillRequest | ClipRequest | MusicRequest) -> float:
        base = 0.5 if isinstance(req, StillRequest) else 1.5
        return round(base + _delay(), 1)
