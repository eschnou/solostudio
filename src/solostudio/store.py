"""Project directories, film.yaml and revisions (undo/redo).

Layout of one project: see docs/ARCHITECTURE.md "A project on disk".

Revisions are full film snapshots in `history/<n>.json` plus `history/index.json`
(`{"head": n, "revs": [{"n", "label", "t"}]}`). The head snapshot always equals
the current film: user/agent changes push a new revision, `system` changes (take
selection after a render) amend the head in place, so they never create an undo
step. Undo/redo move the head and rewrite film.yaml from the snapshot.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import tempfile
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .models import Film

MAX_REVISIONS = 200
FILM_FILE = "film.yaml"


class ProjectNotFound(KeyError):
    def __str__(self) -> str:  # KeyError quotes its message otherwise
        return f"No project '{self.args[0]}'"


class FilmError(ValueError):
    """film.yaml could not be parsed or validated. The message is for humans."""


# ───────────────────────────── file helpers ─────────────────────────────


def atomic_write(path: Path, data: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data.encode() if isinstance(data, str) else data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def slugify(text: str, max_len: int = 32) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:max_len].strip("-") or "film"


# ───────────────────────────── YAML ─────────────────────────────


class _Dumper(yaml.SafeDumper):
    pass


def _str_representer(dumper: yaml.SafeDumper, value: str) -> yaml.Node:
    if "\n" in value:
        return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", value)


_Dumper.add_representer(str, _str_representer)


def film_to_yaml(film: Film) -> str:
    data = film.model_dump(mode="json")
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100, indent=2)


def film_from_yaml(text: str) -> Film:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        problem = getattr(e, "problem", None) or str(e)
        raise FilmError(f"film.yaml is not valid YAML{where}: {problem}") from e
    if not isinstance(data, dict):
        raise FilmError("film.yaml must contain a mapping at the top level")
    try:
        return Film.model_validate(data)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'film'}: {err['msg']}" for err in e.errors()[:8]
        )
        raise FilmError(f"film.yaml is invalid: {problems}") from e


def _film_key(film: Film) -> str:
    """Comparable form of a film, ignoring the modification time."""
    return json.dumps(film.model_dump(mode="json", exclude={"updated_at"}), sort_keys=True)


# ───────────────────────────── store ─────────────────────────────


@dataclass
class _Batch:
    depth: int = 0
    label: str = ""
    dirty: bool = False


@dataclass
class _Cached:
    mtime_ns: int
    film: Film


@dataclass
class Store:
    home: Path
    _films: dict[str, _Cached] = field(default_factory=dict)
    _batches: dict[str, _Batch] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.home = Path(self.home).expanduser()
        self.home.mkdir(parents=True, exist_ok=True)

    # ── projects ──

    def project_dir(self, pid: str) -> Path:
        if not pid or "/" in pid or pid.startswith(".") or ".." in pid:
            raise ProjectNotFound(pid)
        return self.home / pid

    def exists(self, pid: str) -> bool:
        try:
            return (self.project_dir(pid) / FILM_FILE).is_file()
        except ProjectNotFound:
            return False

    def require(self, pid: str) -> Path:
        d = self.project_dir(pid)
        if not (d / FILM_FILE).is_file():
            raise ProjectNotFound(pid)
        return d

    def list_ids(self) -> list[str]:
        if not self.home.exists():
            return []
        return sorted(
            p.name for p in self.home.iterdir() if p.is_dir() and not p.name.startswith(".") and (p / FILM_FILE).is_file()
        )

    def new_id(self, title: str) -> str:
        base = slugify(title)
        while True:
            pid = f"{base}-{secrets.token_hex(2)}"
            if not (self.home / pid).exists():
                return pid

    def create(self, film: Film) -> Path:
        d = self.project_dir(film.id)
        if d.exists():
            raise FileExistsError(f"Project '{film.id}' already exists")
        d.mkdir(parents=True)
        self._write_film(film.id, film)
        self._reset_history(film.id, film, "Created")
        return d

    def trash(self, pid: str) -> Path:
        d = self.require(pid)
        trash = self.home / ".trash"
        trash.mkdir(exist_ok=True)
        dest = trash / f"{pid}-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.move(str(d), dest)
        self._films.pop(pid, None)
        self._batches.pop(pid, None)
        return dest

    def duplicate(self, pid: str, new_title: str | None = None) -> str:
        src = self.require(pid)
        film = self.load(pid)
        new_pid = self.new_id(new_title or film.title)
        dest = self.home / new_pid
        shutil.copytree(
            src, dest, ignore=shutil.ignore_patterns("history", "cache", "exports", "chat.jsonl", ".*.tmp")
        )
        copy = film.model_copy(deep=True)
        copy.id = new_pid
        copy.title = new_title or f"{film.title} (copy)"
        copy.created_at = copy.updated_at = time.time()
        # export assets are not copied
        assets_file = dest / "assets.json"
        if assets_file.exists():
            data = json.loads(assets_file.read_text())
            data["assets"] = {k: v for k, v in data.get("assets", {}).items() if v.get("kind") != "export"}
            atomic_write(assets_file, json.dumps(data, indent=1, ensure_ascii=False))
        self._write_film(new_pid, copy)
        self._reset_history(new_pid, copy, "Duplicated")
        return new_pid

    # ── film ──

    def film_path(self, pid: str) -> Path:
        return self.project_dir(pid) / FILM_FILE

    def load(self, pid: str) -> Film:
        path = self.require(pid) / FILM_FILE
        mtime = path.stat().st_mtime_ns
        cached = self._films.get(pid)
        if cached and cached.mtime_ns == mtime:
            return cached.film.model_copy(deep=True)
        film = film_from_yaml(path.read_text())
        if film.id != pid:
            film.id = pid  # the folder name is the identity
        self._films[pid] = _Cached(mtime, film)
        return film.model_copy(deep=True)

    def read_yaml(self, pid: str) -> str:
        return (self.require(pid) / FILM_FILE).read_text()

    def _write_film(self, pid: str, film: Film) -> None:
        path = self.project_dir(pid) / FILM_FILE
        atomic_write(path, film_to_yaml(film))
        self._films[pid] = _Cached(path.stat().st_mtime_ns, film.model_copy(deep=True))

    def save(self, pid: str, film: Film, *, source: str = "user", label: str = "") -> bool:
        """Persist a film change. Returns True when the film actually changed.

        user/agent → one revision (or folded into the open batch); system → amends
        the head snapshot, never an undo step."""
        self.require(pid)
        current = self.load(pid)
        if _film_key(current) == _film_key(film):
            return False
        film.id = pid
        self._write_film(pid, film)
        batch = self._batches.get(pid)
        if source == "system":
            if not (batch and batch.depth):
                self._amend_head(pid, film)
        elif batch and batch.depth:
            batch.dirty = True
        else:
            self._push(pid, film, label)
        return True

    # ── batches ──

    def begin_batch(self, pid: str, label: str = "") -> None:
        b = self._batches.setdefault(pid, _Batch())
        if b.depth == 0:
            b.label, b.dirty = label, False
        b.depth += 1

    def end_batch(self, pid: str) -> bool:
        """Close a batch; pushes one revision if anything changed. Returns that."""
        b = self._batches.get(pid)
        if not b or b.depth == 0:
            return False
        b.depth -= 1
        if b.depth > 0:
            return False
        if not self.exists(pid):
            return False
        film = self.load(pid)
        head = self._head_film(pid)
        if head is not None and _film_key(head) == _film_key(film):
            return False
        if b.dirty:
            self._push(pid, film, b.label)
            return True
        # only system changes happened inside the batch
        self._amend_head(pid, film)
        return False

    def in_batch(self, pid: str) -> bool:
        b = self._batches.get(pid)
        return bool(b and b.depth)

    # ── history ──

    def _hist(self, pid: str) -> Path:
        return self.project_dir(pid) / "history"

    def _index(self, pid: str) -> dict[str, Any]:
        path = self._hist(pid) / "index.json"
        if path.exists():
            try:
                return json.loads(path.read_text())
            except ValueError:
                pass
        # missing or corrupt history: start one from the current film
        film = self.load(pid)
        return self._reset_history(pid, film, "Opened")

    def _save_index(self, pid: str, index: dict[str, Any]) -> None:
        atomic_write(self._hist(pid) / "index.json", json.dumps(index))

    def _snap_path(self, pid: str, n: int) -> Path:
        return self._hist(pid) / f"{n}.json"

    def _write_snap(self, pid: str, n: int, film: Film) -> None:
        atomic_write(self._snap_path(pid, n), json.dumps(film.model_dump(mode="json"), ensure_ascii=False))

    def _reset_history(self, pid: str, film: Film, label: str) -> dict[str, Any]:
        hist = self._hist(pid)
        if hist.exists():
            shutil.rmtree(hist)
        hist.mkdir(parents=True)
        self._write_snap(pid, 0, film)
        index = {"head": 0, "revs": [{"n": 0, "label": label, "t": time.time()}]}
        self._save_index(pid, index)
        return index

    def _head_pos(self, index: dict[str, Any]) -> int:
        return next((i for i, r in enumerate(index["revs"]) if r["n"] == index["head"]), len(index["revs"]) - 1)

    def _head_film(self, pid: str) -> Film | None:
        index = self._index(pid)
        path = self._snap_path(pid, index["head"])
        if not path.exists():
            return None
        return Film.model_validate_json(path.read_text())

    def _push(self, pid: str, film: Film, label: str) -> None:
        index = self._index(pid)
        pos = self._head_pos(index)
        # a new edit after undo drops the redo tail
        for r in index["revs"][pos + 1 :]:
            self._snap_path(pid, r["n"]).unlink(missing_ok=True)
        revs = index["revs"][: pos + 1]
        n = max(r["n"] for r in revs) + 1 if revs else 0
        self._write_snap(pid, n, film)
        revs.append({"n": n, "label": label, "t": time.time()})
        while len(revs) > MAX_REVISIONS:
            old = revs.pop(0)
            self._snap_path(pid, old["n"]).unlink(missing_ok=True)
        index["revs"], index["head"] = revs, n
        self._save_index(pid, index)

    def _amend_head(self, pid: str, film: Film) -> None:
        index = self._index(pid)
        self._write_snap(pid, index["head"], film)

    def history_state(self, pid: str) -> tuple[int, bool, bool]:
        """(rev, can_undo, can_redo)."""
        index = self._index(pid)
        pos = self._head_pos(index)
        return index["head"], pos > 0, pos < len(index["revs"]) - 1

    def _move(self, pid: str, delta: int) -> bool:
        self.require(pid)
        index = self._index(pid)
        pos = self._head_pos(index) + delta
        if not 0 <= pos < len(index["revs"]):
            return False
        n = index["revs"][pos]["n"]
        snap = Film.model_validate_json(self._snap_path(pid, n).read_text())
        snap.updated_at = time.time()
        self._write_film(pid, snap)
        index["head"] = n
        self._save_index(pid, index)
        return True

    def undo(self, pid: str) -> bool:
        return self._move(pid, -1)

    def redo(self, pid: str) -> bool:
        return self._move(pid, +1)

    def put_yaml(self, pid: str, text: str) -> Film:
        """Replace film.yaml with hand-edited text (validated). One undo step."""
        film = film_from_yaml(text)
        film.id = pid
        film.updated_at = time.time()
        self.save(pid, film, source="user", label="Edited film.yaml")
        return film
