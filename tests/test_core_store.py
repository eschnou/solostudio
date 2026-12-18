"""Project lifecycle, film.yaml, ops, undo/redo and batches."""

from __future__ import annotations

import pytest
import yaml
from core_fixtures import STORYBOARD, new_film, with_storyboard

from solostudio.ops import OpError
from solostudio.store import MAX_REVISIONS, FilmError, ProjectNotFound, Store, film_from_yaml, film_to_yaml


async def test_project_lifecycle(studio):
    view = studio.create_project(title="Café Noir", idea="A night in a café", duration_s=20, aspect="9:16")
    pid = view.film.id
    assert pid.startswith("cafe-noir-")
    assert view.film.brief.aspect == "9:16"
    assert view.timeline.width == 448 and view.timeline.height == 768
    assert not view.can_undo and not view.can_redo
    d = studio.project_dir(pid)
    assert (d / "film.yaml").is_file()
    text = (d / "film.yaml").read_text()
    assert "Café Noir" in text  # unicode kept
    assert text.index("brief:") < text.index("storyboard:")  # model key order

    summaries = studio.list_projects()
    assert [s.id for s in summaries] == [pid]
    assert summaries[0].title == "Café Noir" and summaries[0].poster is None

    dup = studio.duplicate_project(pid)
    assert dup.film.id != pid and dup.film.title == "Café Noir (copy)"
    assert len(studio.list_projects()) == 2

    studio.delete_project(pid)
    assert not studio.store.exists(pid)
    assert any(p.name.startswith(pid) for p in (studio.settings.projects_dir / ".trash").iterdir())
    with pytest.raises(ProjectNotFound):
        studio.view(pid)
    assert [s.id for s in studio.list_projects()] == [dup.film.id]


async def test_project_id_never_changes(studio):
    pid = new_film(studio)
    studio.apply(pid, "rename_film", {"title": "Something else"})
    assert studio.view(pid).film.id == pid
    assert studio.view(pid).film.title == "Something else"


async def test_yaml_roundtrip_and_hand_edits(studio):
    pid = with_storyboard(studio)
    studio.apply(pid, "update_brief", {"notes": "line one\nline two"})
    text = studio.read_yaml(pid)
    assert "notes: |" in text  # multi-line strings in block style
    film = film_from_yaml(text)
    assert film == studio.store.load(pid)
    assert film_from_yaml(film_to_yaml(film)) == film

    # hand edit: valid change is picked up (mtime cache)
    data = yaml.safe_load(text)
    data["title"] = "Edited by hand"
    (studio.project_dir(pid) / "film.yaml").write_text(yaml.safe_dump(data, sort_keys=False))
    assert studio.view(pid).film.title == "Edited by hand"

    with pytest.raises(FilmError, match="line"):
        film_from_yaml("title: [unclosed")
    with pytest.raises(FilmError, match="duration_s"):
        studio.put_yaml(pid, text.replace("duration_s: 2.0", "duration_s: 99"))


async def test_put_yaml_is_one_undo_step(studio):
    pid = with_storyboard(studio)
    text = studio.read_yaml(pid).replace("title: Lighthouse", "title: From YAML")
    view = studio.put_yaml(pid, text)
    assert view.film.title == "From YAML" and view.can_undo
    assert studio.undo(pid).film.title == "Lighthouse"


async def test_ops_undo_redo(studio):
    pid = new_film(studio)
    v0 = studio.view(pid)
    v1, summary, data = studio.apply(pid, "write_storyboard", STORYBOARD)
    assert "3 shots" in summary and len(data["shot_ids"]) == 3
    assert v1.can_undo and not v1.can_redo and v1.rev > v0.rev
    sid = data["shot_ids"][0]
    studio.apply(pid, "update_shot", {"id": sid, "title": "Beam"})
    studio.apply(pid, "update_shot", {"id": sid, "title": "Beam 2"})

    assert studio.undo(pid).film.shot(sid).title == "Beam"
    v = studio.undo(pid)
    assert v.film.shot(sid).title == "The light" and v.can_redo
    assert studio.redo(pid).film.shot(sid).title == "Beam"

    # a new edit after undo truncates the redo tail
    v = studio.apply(pid, "update_shot", {"id": sid, "title": "Fork"})[0]
    assert not v.can_redo
    assert studio.redo(pid).film.shot(sid).title == "Fork"  # nothing to redo
    assert studio.undo(pid).film.shot(sid).title == "Beam"

    # undo all the way, then no further
    while studio.view(pid).can_undo:
        studio.undo(pid)
    assert studio.view(pid).film.storyboard.shots == []
    assert studio.undo(pid).film.storyboard.shots == []


async def test_op_errors_do_not_change_anything(studio):
    pid = with_storyboard(studio)
    rev = studio.view(pid).rev
    with pytest.raises(OpError, match="No shot"):
        studio.apply(pid, "update_shot", {"id": "s_nope", "title": "x"})
    with pytest.raises(OpError, match="Unknown operation"):
        studio.apply(pid, "explode", {})
    assert studio.view(pid).rev == rev


async def test_noop_and_system_ops_make_no_revision(studio):
    pid = with_storyboard(studio)
    view = studio.view(pid)
    sid = view.film.storyboard.shots[0].id
    rev = view.rev
    studio.apply(pid, "update_shot", {"id": sid, "title": "The light"})  # no actual change
    assert studio.view(pid).rev == rev
    studio.apply(pid, "set_mix", {"music_gain": 0.5}, source="system")
    v = studio.view(pid)
    assert v.rev == rev and v.film.mix.music_gain == 0.5
    # the system change survives undo/redo of later edits (head snapshot amended)
    studio.apply(pid, "rename_film", {"title": "New"})
    studio.undo(pid)
    assert studio.view(pid).film.mix.music_gain == 0.5


async def test_batch_coalesces(studio):
    pid = new_film(studio)
    rev = studio.view(pid).rev
    with studio.batch(pid, "assistant"):
        studio.apply(pid, "write_storyboard", STORYBOARD)
        studio.apply(pid, "rename_film", {"title": "Batch"})
        with studio.batch(pid, "nested"):
            studio.apply(pid, "set_logline", {"logline": "Nested"})
    v = studio.view(pid)
    assert v.rev == rev + 1
    assert v.film.title == "Batch" and len(v.film.storyboard.shots) == 3
    v = studio.undo(pid)
    assert v.film.title == "Lighthouse" and v.film.storyboard.shots == []

    # nothing changed inside → no revision
    rev = studio.view(pid).rev
    with studio.batch(pid, "assistant"):
        studio.apply(pid, "rename_film", {"title": "Lighthouse"})
    assert studio.view(pid).rev == rev


async def test_history_is_capped(settings):
    store = Store(settings.projects_dir)
    from solostudio.models import Film

    film = Film(id="cap-0000", title="t0")
    store.create(film)
    for i in range(MAX_REVISIONS + 10):
        f = store.load("cap-0000")
        f.title = f"t{i + 1}"
        store.save("cap-0000", f, label=str(i))
    files = list((store.project_dir("cap-0000") / "history").glob("*.json"))
    assert len(files) == MAX_REVISIONS + 1  # snapshots + index.json
    n = 0
    while store.undo("cap-0000"):
        n += 1
    assert n == MAX_REVISIONS - 1
