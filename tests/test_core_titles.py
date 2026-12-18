from __future__ import annotations

import os
import time

import numpy as np
import pytest
from PIL import Image

from solostudio.models import Title
from solostudio.titles import _font, render_card, render_title, title_hash


def test_render_title_transparent_png_at_canvas_size(tmp_path):
    title = Title(text="The Last Lighthouse", kind="title", font="serif")
    path = render_title(title, 768, 448, tmp_path)
    assert path.parent == tmp_path and path.suffix == ".png"
    img = Image.open(path)
    assert img.size == (768, 448)
    assert img.mode == "RGBA"
    alpha = img.getchannel("A")
    assert alpha.getpixel((0, 0)) == 0  # corners transparent
    assert alpha.getpixel((767, 447)) == 0
    assert alpha.getbbox() is not None  # text drawn
    assert not list(tmp_path.glob(".*"))  # no temp files left


def test_render_title_cache_hit_and_hash(tmp_path):
    title = Title(text="Hello", start_s=1.0, duration_s=2.0)
    first = render_title(title, 576, 320, tmp_path)
    mtime = first.stat().st_mtime_ns
    os.utime(first, ns=(mtime - 10_000_000_000, mtime - 10_000_000_000))
    stamp = first.stat().st_mtime_ns
    time.sleep(0.01)
    # Timing fields do not affect pixels: same file, not redrawn.
    moved = title.model_copy(update={"start_s": 5.0, "duration_s": 1.0, "fade_s": 0.1, "id": "t_other"})
    again = render_title(moved, 576, 320, tmp_path)
    assert again == first and again.stat().st_mtime_ns == stamp
    assert title_hash(title, 576, 320) == title_hash(moved, 576, 320)
    assert title_hash(title, 576, 320) != title_hash(title, 768, 448)
    assert title_hash(title, 576, 320) != title_hash(title.model_copy(update={"text": "Bye"}), 576, 320)
    assert title_hash(title, 576, 320) != title_hash(title.model_copy(update={"uppercase": True}), 576, 320)


def test_scrim_darkens_whole_frame(tmp_path):
    img = Image.open(render_title(Title(text="Night", scrim=True), 400, 300, tmp_path))
    r, g, b, a = img.getpixel((2, 2))
    assert (r, g, b) == (0, 0, 0) and 80 <= a <= 100


@pytest.mark.parametrize("kind", ["title", "subtitle", "lower_third", "caption", "credits"])
@pytest.mark.parametrize("font", ["sans", "serif", "display", "condensed", "mono"])
def test_all_kinds_and_fonts_render(tmp_path, kind, font):
    title = Title(text="Directed by\nSomeone Long Named", kind=kind, font=font, uppercase=kind == "credits")
    img = Image.open(render_title(title, 448, 768, tmp_path))
    assert img.size == (448, 768)
    bbox = img.getchannel("A").getbbox()
    assert bbox is not None
    # Wrapped within the frame.
    assert bbox[0] >= 0 and bbox[2] <= 448


@pytest.mark.parametrize("position", ["center", "top", "bottom", "lower_left"])
def test_positions(tmp_path, position):
    img = Image.open(render_title(Title(text="Somewhere", position=position), 1000, 1000, tmp_path))
    x0, y0, x1, y1 = img.getchannel("A").point(lambda v: 255 if v > 200 else 0).getbbox()
    cy = (y0 + y1) / 2
    if position == "top":
        assert 90 <= y0 <= 140
    elif position == "center":
        assert 430 <= cy <= 570
    else:
        assert 840 <= y1 <= 890
    if position == "lower_left":
        assert 55 <= x0 <= 70
    else:
        assert abs((x0 + x1) / 2 - 500) < 15


def _most_opaque(img: Image.Image) -> tuple[int, ...]:
    arr = np.asarray(img).reshape(-1, 4)
    return tuple(int(v) for v in arr[arr[:, 3].argmax()])


def test_bad_color_falls_back_to_white(tmp_path):
    img = Image.open(render_title(Title(text="X" * 3, color="not-a-colour", size=3), 300, 300, tmp_path))
    px = _most_opaque(img)
    assert px[3] == 255 and px[:3] == (255, 255, 255)
    img = Image.open(render_title(Title(text="X" * 3, color="#ff0000", size=3), 300, 300, tmp_path))
    assert _most_opaque(img)[:3] == (255, 0, 0)


def test_system_fonts_resolve():
    names = {
        fam: _font(fam, False, 20).getname() for fam in ("sans", "serif", "display", "condensed", "mono")
    }
    assert names["sans"] == ("Avenir Next", "Demi Bold")
    assert names["display"][0] == "Futura"
    assert names["condensed"] == ("Avenir Next Condensed", "Demi Bold")


def test_render_card(tmp_path):
    out = render_card("The keeper climbs", "A long description " * 20, 576, 320, tmp_path / "c" / "card.png")
    img = Image.open(out)
    assert img.size == (576, 320) and img.mode == "RGB"
    assert max(img.getpixel((5, 5))) < 40  # dark
    assert np.asarray(img).max() > 200  # has bright text


def test_credits_sign_off_line_is_small_and_not_part_of_a_pair():
    from solostudio import titles

    sizes = lambda text: [ln.size for ln in titles._layout_lines(Title(text=text, kind="credits"), 1280, 720)]
    film, made = sizes("Low Tide\nMade with SoloStudio on local AI")
    assert film > made  # the film's name leads; without the rule the two lines read as role and name
    role, name, made = sizes("Directed by\nAnna\nMade with SoloStudio on local AI")
    assert role < name and made < name  # the pair before it is still a pair
