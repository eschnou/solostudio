"""Prompt composition: what the image and video models are actually asked for."""

from __future__ import annotations

from pathlib import Path

from solostudio import recipes
from solostudio.config import Settings
from solostudio.models import Asset, CastMember, Film, Shot


def film() -> Film:
    f = Film(id="f", title="F")
    f.look.style_prompt = "Photoreal film still, 35mm lens, warm amber palette, fine grain"
    f.look.motion_style = "slow drifting camera"  # legacy field: must not reach the clip prompt
    f.cast = [
        CastMember(id="mara", name="Mara", kind="character", description="a keeper in her sixties, yellow oilskin",
                   ref="rf_mara"),
        CastMember(id="lamp", name="the lamp", kind="prop", description="a brass oil lamp with a glass chimney"),
        CastMember(id="tower", name="the lighthouse", kind="location", description="a white stone lighthouse",
                   ref="rf_tower"),
    ]
    f.storyboard.shots = [
        Shot(
            id="s1",
            keyframe_prompt="A low medium shot from the foot of the stairs. Mara climbs, one hand on the rail.",
            motion_prompt="Mara climbs three steps, pauses, and lifts the lamp above her head.",
            sound="boots on iron steps, wind moaning in the tower",
            cast=["mara", "lamp", "tower"],
            duration_s=4,
        )
    ]
    return f


def lookup(aid):
    if aid in ("rf_mara", "rf_tower"):
        return Asset(id=aid, kind="ref", owner=aid[3:], input_hash="h", file=f"refs/{aid}.png"), Path(f"/p/{aid}.png")
    return None


def test_still_caption_names_references_and_leaves_places_to_the_caption():
    f = film()
    req = recipes.still_request(f, f.storyboard.shots[0], Settings(), lookup)
    assert (req.width, req.height) == (1280, 720)
    assert req.ref_ids == ["rf_mara"]  # the location's picture is never a reference
    p = req.prompt
    assert p.startswith("A low medium shot from the foot of the stairs.")  # framing comes first
    assert "Mara is the character from image 1, with exactly the same appearance: a keeper" in p
    assert "the lamp is a brass oil lamp" in p  # no reference yet: described in words
    assert "white stone lighthouse" not in p
    assert p.endswith("fine grain.")


def test_references_are_capped_at_four():
    f = film()
    f.cast = [CastMember(id=f"c{i}", name=f"C{i}", description="d", ref="rf_mara") for i in range(6)]
    f.storyboard.shots[0].cast = [c.id for c in f.cast]
    req = recipes.still_request(f, f.storyboard.shots[0], Settings(), lookup)
    assert len(req.ref_ids) == 4 and "from image 4" in req.prompt and "from image 5" not in req.prompt
    assert "C5 is d" in req.prompt


def test_clip_prompt_is_action_on_a_locked_camera_then_audio():
    f = film()
    p = recipes.motion_prompt(f, f.storyboard.shots[0])
    assert p.startswith("The shot holds on a locked, static camera. Mara climbs three steps")
    assert "The camera never moves" in p
    assert p.endswith("Audio: boots on iron steps, wind moaning in the tower. No music.")
    assert "drifting" not in p
    f.storyboard.shots[0].sound = ""
    assert recipes.motion_prompt(f, f.storyboard.shots[0]).endswith("ambience of the scene. No music.")


def test_reference_pictures_are_neutral_and_places_have_none():
    f = film()
    req = recipes.cast_ref_request(f, f.cast[0], Settings())
    assert (req.width, req.height) == (768, 768)
    assert "full-body reference photo" in req.prompt and "light grey seamless" in req.prompt
    assert "product-style" in recipes.cast_ref_request(f, f.cast[1], Settings()).prompt
    assert recipes.cast_ref_request(f, f.cast[2], Settings()) is None


def test_fast_stills_are_smaller_for_working_out_a_story():
    f = film()
    fast = Settings()
    fast.image.detail = "fast"
    req = recipes.still_request(f, f.storyboard.shots[0], fast, lookup)
    assert (req.width, req.height) == (768, 432)
    ref = recipes.cast_ref_request(f, f.cast[0], fast)
    assert (ref.width, ref.height) == (512, 512)


def test_a_subject_written_from_behind_is_not_described_by_its_front():
    f = film()
    shot = f.storyboard.shots[0]
    shot.keyframe_prompt = ("A wide shot from the foot of the stairs. Mara climbs with her back to the camera, "
                            "one hand on the rail. The lamp hangs from a hook above her.")
    p = recipes.still_request(f, shot, Settings(), lookup).prompt
    assert "Mara is the character from image 1, shown here from behind" in p
    assert "a keeper in her sixties" not in p  # the description is a front view
    assert "the lamp is a brass oil lamp" in p  # others keep theirs
    assert recipes.seen_from_behind("Mara waits. The lamp is seen from behind.", "Mara") is False
    assert recipes.seen_from_behind("The robot wades out, facing away from us.", "the robot") is True


def test_the_still_can_be_the_first_frame_the_midpoint_or_the_last_frame():
    from solostudio import ops

    f = film()
    shot = f.storyboard.shots[0]
    shot.still = "st_1"

    def stills(aid):
        return (Asset(id=aid, kind="still", owner="s1", input_hash="h", file="stills/st_1.png"), Path("/p/st_1.png"))

    first = recipes.clip_request(f, shot, "draft", Settings(), stills)
    assert first.still_at == "start"
    f = ops.apply_op(f, "update_shot", {"id": "s1", "still_at": "end"}).film
    last = recipes.clip_request(f, f.storyboard.shots[0], "draft", Settings(), stills)
    assert last.still_at == "end"
    assert last.input_hash != first.input_hash  # moving the still makes the clip stale ...
    assert last.prompt == first.prompt and last.still_id == first.still_id  # ... and changes nothing else
    assert Film.model_validate({"id": "x", "title": "X", "storyboard": {"shots": [{"id": "s"}]}}).storyboard.shots[0].still_at == "start"
