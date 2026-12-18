"""Title overlays and placeholder cards, rendered with Pillow and macOS system fonts.

`render_title` draws one `Title` onto a transparent canvas-sized PNG. The web player
and the exporter overlay the same PNGs, so what you preview is what exports.
`render_card` draws the opaque card the exporter uses for a shot with no material.

ffmpeg here has no `drawtext`, which is why text is rasterised in Python.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont

from .models import Title

# Bump when the rendering changes so cached PNGs (and export segments) are redrawn.
RENDERER_VERSION = 4

_SYS = "/System/Library/Fonts"
_SUP = "/System/Library/Fonts/Supplemental"

# family -> (primary face, secondary face); each face is a list of (path, ttc index) candidates.
_FaceSpec = list[tuple[str, int]]
_HELVETICA_BOLD: _FaceSpec = [(f"{_SYS}/HelveticaNeue.ttc", 10), (f"{_SYS}/Helvetica.ttc", 1)]
_HELVETICA: _FaceSpec = [(f"{_SYS}/HelveticaNeue.ttc", 0), (f"{_SYS}/Helvetica.ttc", 0)]
FONTS: dict[str, tuple[_FaceSpec, _FaceSpec]] = {
    "sans": (
        [(f"{_SYS}/Avenir Next.ttc", 2)],  # Demi Bold
        [(f"{_SYS}/Avenir Next.ttc", 5)],  # Medium
    ),
    "serif": (
        [(f"{_SUP}/Baskerville.ttc", 4), (f"{_SYS}/NewYork.ttf", 0)],  # SemiBold
        [(f"{_SUP}/Baskerville.ttc", 2), (f"{_SYS}/NewYorkItalic.ttf", 0)],  # Italic
    ),
    "display": (
        [(f"{_SUP}/Futura.ttc", 2)],  # Bold
        [(f"{_SUP}/Futura.ttc", 0)],  # Medium
    ),
    "condensed": (
        [(f"{_SYS}/Avenir Next Condensed.ttc", 2)],  # Demi Bold
        [(f"{_SYS}/Avenir Next Condensed.ttc", 5)],  # Medium
    ),
    "mono": (
        [(f"{_SYS}/Menlo.ttc", 1), (f"{_SYS}/SFNSMono.ttf", 0)],  # Bold
        [(f"{_SYS}/Menlo.ttc", 0), (f"{_SYS}/SFNSMono.ttf", 0)],  # Regular
    ),
}

# Size of each kind relative to the base size (canvas height × 0.07 × title.size).
KIND_SCALE = {"title": 1.0, "subtitle": 0.66, "lower_third": 0.6, "caption": 0.55, "credits": 0.62}
SECONDARY_SCALE = 0.72  # follow-up lines of lower thirds and credits
SIGNOFF = re.compile(r"made with\b", re.IGNORECASE)  # the closing line of end credits
WRAP_WIDTH = 0.84
SCRIM_ALPHA = 0.35


@lru_cache(maxsize=256)
def _font(family: str, secondary: bool, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    primary, second = FONTS.get(family, FONTS["sans"])
    candidates = (second if secondary else primary) + (_HELVETICA if secondary else _HELVETICA_BOLD)
    for path, index in candidates:
        try:
            return ImageFont.truetype(path, size, index=index)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _color(value: str) -> tuple[int, int, int]:
    try:
        rgb = ImageColor.getrgb(value.strip())
    except (ValueError, AttributeError):
        return (255, 255, 255)
    return (rgb[0], rgb[1], rgb[2])


def title_hash(title: Title, width: int, height: int) -> str:
    fields = title.model_dump(mode="json", exclude={"id", "shot", "start_s", "duration_s", "fade_s"})
    blob = json.dumps({"t": fields, "w": width, "h": height, "v": RENDERER_VERSION}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


# ───────────────────────────── text layout ─────────────────────────────


@dataclass
class _Line:
    text: str
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont
    size: int
    tracking: float  # extra px between glyphs
    gap_before: float = 0.0  # extra space above the line

    def width(self) -> float:
        return _measure(self.text, self.font, self.tracking)


def _measure(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, tracking: float) -> float:
    if not text:
        return 0.0
    return font.getlength(text) + tracking * (len(text) - 1)


def _wrap(
    text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, tracking: float, max_w: float
) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for word in words[1:]:
            cand = f"{cur} {word}"
            if _measure(cand, font, tracking) <= max_w:
                cur = cand
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def _wrap_balanced(
    text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, tracking: float, max_w: float
) -> list[str]:
    """Greedy wrap, then shrink the measure as far as possible without adding lines,
    so wrapped paragraphs get even line lengths instead of a lonely last word."""
    out: list[str] = []
    for para in text.split("\n"):
        lines = _wrap(para, font, tracking, max_w)
        if len(lines) > 1:
            lo, hi = max_w * 0.4, max_w
            for _ in range(12):
                mid = (lo + hi) / 2
                if len(_wrap(para, font, tracking, mid)) == len(lines):
                    hi = mid
                else:
                    lo = mid
            lines = _wrap(para, font, tracking, hi)
        out.extend(lines)
    return out


def _draw_line(draw: ImageDraw.ImageDraw, x: float, baseline: float, line: _Line, fill: int | tuple) -> None:
    if line.tracking <= 0.01:
        draw.text((x, baseline), line.text, font=line.font, fill=fill, anchor="ls")
        return
    # Per-glyph placement keeps the font's kerning (prefix widths) and adds tracking.
    for i, ch in enumerate(line.text):
        if ch == " ":
            continue
        dx = line.font.getlength(line.text[:i]) + line.tracking * i
        draw.text((x + dx, baseline), ch, font=line.font, fill=fill, anchor="ls")


def _metrics(line: _Line) -> tuple[float, float]:
    font = line.font
    if isinstance(font, ImageFont.FreeTypeFont):
        ascent, descent = font.getmetrics()
        return float(ascent), float(descent)
    return line.size * 0.8, line.size * 0.2


def _layout_lines(title: Title, width: int, height: int) -> list[_Line]:
    base = height * 0.07 * title.size * KIND_SCALE.get(title.kind, 1.0)
    text = title.text.upper() if title.uppercase else title.text
    family = title.font
    max_w = width * WRAP_WIDTH

    def track_for(size: float) -> float:
        em = 0.0
        if title.uppercase:
            em = 0.08 if title.kind in ("lower_third", "caption", "credits", "subtitle") else 0.06
        elif family == "display":
            em = 0.03
        return size * em

    paragraphs = [p.strip() for p in text.split("\n")]
    # A closing "Made with …" line of the credits is a sign-off: small, set apart,
    # and not part of the role/name pairs.
    signoff = title.kind == "credits" and len(paragraphs) >= 2 and bool(SIGNOFF.match(paragraphs[-1]))
    n = len(paragraphs) - (1 if signoff else 0)
    # Credits written as role/name pairs ("Directed by\nAnna") get small roles and big
    # names; other multi-line credits and lower thirds lead with a big first line.
    pairs = title.kind == "credits" and n >= 2 and n % 2 == 0
    lines: list[_Line] = []
    for pi, para in enumerate(paragraphs):
        if signoff and pi == n:
            size = max(6, round(base * SECONDARY_SCALE))
            font = _font(family, True, size)
            tracking = track_for(size) * (1.4 if title.uppercase else 1.0)
            for ci, chunk in enumerate(_wrap_balanced(para, font, tracking, max_w)):
                lines.append(_Line(chunk, font, size, tracking, size * 0.9 if ci == 0 else 0.0))
            continue
        if pairs:
            secondary = pi % 2 == 0
        else:
            secondary = title.kind in ("lower_third", "credits") and pi > 0
        size = max(6, round(base * (SECONDARY_SCALE if secondary else 1.0)))
        use_light = secondary or title.kind in ("subtitle", "caption")
        font = _font(family, use_light, size)
        tracking = track_for(size) * (1.4 if secondary and title.uppercase else 1.0)
        gap = size * 0.9 if pairs and pi > 0 and pi % 2 == 0 else 0.0
        for ci, chunk in enumerate(_wrap_balanced(para, font, tracking, max_w)):
            lines.append(_Line(chunk, font, size, tracking, gap if ci == 0 else 0.0))
    return lines


# ───────────────────────────── rendering ─────────────────────────────


def _atomic_save(img: Image.Image, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{out.stem}.", suffix=".png", dir=out.parent)
    os.close(fd)
    try:
        img.save(tmp, format="PNG", optimize=False, compress_level=4)
        os.replace(tmp, out)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _draw_title(title: Title, width: int, height: int) -> Image.Image:
    color = _color(title.color)
    lines = _layout_lines(title, width, height)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if title.scrim:
        canvas.paste((0, 0, 0, round(255 * SCRIM_ALPHA)), (0, 0, width, height))
    if not lines or not any(ln.text.strip() for ln in lines):
        return canvas

    # Vertical metrics: each line box = ascent + descent scaled by a leading factor.
    leading = 1.08 if title.kind in ("title", "credits") else 1.14
    boxes: list[tuple[float, float]] = []  # (ascent, line advance)
    for ln in lines:
        asc, desc = _metrics(ln)
        boxes.append((asc, (asc + desc) * leading))
    # Visible block height: from the first line's top to the last line's baseline + descent.
    last_desc = _metrics(lines[-1])[1]
    block_h = sum(b[1] for b in boxes[:-1]) + boxes[-1][0] + last_desc + sum(ln.gap_before for ln in lines)

    main_size = max(ln.size for ln in lines)
    rule = title.kind == "lower_third"
    rule_gap = main_size * 0.45 if rule else 0.0
    rule_h = max(2, round(main_size * 0.06)) if rule else 0
    total_h = block_h + (rule_gap + rule_h if rule else 0)

    if title.position == "top":
        top = height * 0.10
    elif title.position in ("bottom", "lower_left"):
        top = height * 0.88 - total_h
    else:
        top = (height - total_h) / 2
    left_aligned = title.position == "lower_left"
    margin_x = width * 0.06

    # Text mask (alpha), drawn once and reused for the shadow.
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    y = top + (rule_gap + rule_h if rule else 0)
    for ln, (asc, adv) in zip(lines, boxes):
        y += ln.gap_before
        w = ln.width()
        x = margin_x if left_aligned else (width - w) / 2
        _draw_line(draw, x, y + asc, ln, 255)
        y += adv
    if rule:
        rule_w = max(lines[0].width() * 0.35, lines[0].size * 1.6)
        rx = margin_x if left_aligned else (width - rule_w) / 2
        draw.rectangle((rx, top, rx + rule_w, top + rule_h - 1), fill=230)

    # Soft shadow: a wide faint glow plus a tighter darker one, offset slightly down.
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for radius, strength, offset in ((main_size * 0.28, 0.35, 0.04), (main_size * 0.07, 0.55, 0.025)):
        blurred = mask.filter(ImageFilter.GaussianBlur(max(1.0, radius)))
        blurred = blurred.point(lambda v, s=strength: round(v * s))
        shifted = Image.new("L", (width, height), 0)
        shifted.paste(blurred, (0, round(main_size * offset)))
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        layer.putalpha(shifted)
        shadow = Image.alpha_composite(shadow, layer)
    canvas = Image.alpha_composite(canvas, shadow)

    text_layer = Image.new("RGBA", (width, height), (*color, 0))
    text_layer.putalpha(mask)
    return Image.alpha_composite(canvas, text_layer)


def render_title(title: Title, width: int, height: int, cache_dir: Path) -> Path:
    """Render `title` to a transparent RGBA PNG of `width`×`height`, cached by content."""
    out = Path(cache_dir) / f"{title_hash(title, width, height)}.png"
    if out.exists():
        return out
    _atomic_save(_draw_title(title, width, height), out)
    return out


def _card_background(width: int, height: int) -> Image.Image:
    """Dark vertical gradient with a soft lift in the centre, lightly dithered against banding."""
    ys = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    xs = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
    top, bottom = np.array([24, 26, 32], np.float32), np.array([9, 10, 13], np.float32)
    base = top + (bottom - top) * ys[..., None]
    dx = xs * (width / 2.0)
    dy = (ys - 0.45) * height
    dist = np.sqrt(dx**2 + dy**2) / (0.65 * max(width, height))
    lift = np.clip(1.0 - dist, 0.0, 1.0) ** 2 * 14.0
    noise = np.random.default_rng(7).uniform(-0.6, 0.6, (height, width, 1)).astype(np.float32)
    rgb = base + lift[..., None] * np.array([1.0, 1.05, 1.25], np.float32) + noise
    return Image.fromarray(np.clip(rgb + 0.5, 0, 255).astype(np.uint8), "RGB")


def render_card(heading: str, body: str, width: int, height: int, out: Path) -> Path:
    """An opaque dark card for a shot that has no material yet."""
    out = Path(out)
    img = _card_background(width, height)
    draw = ImageDraw.Draw(img)

    unit = 0.1 * min(width, height)  # ~58 px on a 1024×576 canvas
    label_font = _font("sans", False, max(8, round(unit * 0.32)))
    head_font = _font("sans", False, max(10, round(unit * 0.78)))
    body_font = _font("sans", True, max(8, round(unit * 0.4)))
    max_w = width * 0.72

    label = _Line("MISSING SHOT", label_font, label_font.size, label_font.size * 0.22)
    head_lines = [
        _Line(t, head_font, head_font.size, 0) for t in _wrap(heading or "Untitled shot", head_font, 0, max_w)
    ]
    body_text = " ".join((body or "").split())
    body_lines = [_Line(t, body_font, body_font.size, 0) for t in _wrap(body_text, body_font, 0, max_w)][:4]
    if body_text and len(_wrap(body_text, body_font, 0, max_w)) > 4:
        last = body_lines[-1].text
        while last and _measure(last + "…", body_font, 0) > max_w:
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        body_lines[-1] = _Line(last + "…", body_font, body_font.size, 0)
    head_lines = head_lines[:2]

    gap = unit * 0.35
    rows: list[tuple[_Line, float]] = [(label, gap * 1.4)]
    rows += [(ln, 0) for ln in head_lines]
    if body_lines:
        rows[-1] = (rows[-1][0], gap)
        rows += [(ln, 0) for ln in body_lines]
    heights = []
    for ln, extra in rows:
        asc, desc = _metrics(ln)
        heights.append((asc, (asc + desc) * 1.12 + extra))
    total = sum(h[1] for h in heights)
    y = (height - total) / 2
    colors = {id(label): (150, 156, 170)}
    for ln, (asc, adv) in zip((r[0] for r in rows), heights):
        fill = colors.get(id(ln))
        if fill is None:
            fill = (236, 238, 242) if ln.font is head_font else (160, 165, 178)
        _draw_line(draw, (width - ln.width()) / 2, y + asc, ln, fill)
        if ln is label:
            rule_w = unit * 0.9
            ry = y + asc + unit * 0.22
            draw.rectangle(
                ((width - rule_w) / 2, ry, (width + rule_w) / 2, ry + max(1, unit * 0.03)), fill=(80, 86, 100)
            )
        y += adv
    _atomic_save(img, out)
    return out
