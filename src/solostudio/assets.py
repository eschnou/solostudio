"""The asset registry: `<project>/assets.json` = {"assets": {id: Asset}}.

Assets are immutable once registered. Ids are `<prefix>_<input_hash[:10]>`: one
asset per input hash, so asking for the same thing twice is a cache hit.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from .models import Asset, AssetKind, Quality
from .store import atomic_write

log = logging.getLogger("solostudio.assets")

PREFIXES = {"still": "st", "ref": "rf", "music": "mu", "export": "ex"}
FOLDERS = {"still": "stills", "clip": "clips", "ref": "refs", "music": "music", "export": "exports"}


def asset_prefix(kind: AssetKind, quality: Quality | None = None) -> str:
    if kind == "clip":
        return "cf" if quality == "final" else "cd"
    return PREFIXES[kind]


def asset_id_for(kind: AssetKind, input_hash: str, quality: Quality | None = None) -> str:
    return f"{asset_prefix(kind, quality)}_{input_hash[:10]}"


def asset_key(a: Asset) -> tuple:
    return (a.kind, a.owner, a.quality, a.input_hash)


@dataclass
class _Entry:
    mtime_ns: int
    assets: dict[str, Asset]
    by_key: dict[tuple, str]


@dataclass
class AssetRegistry:
    """Per-project registry with an mtime-validated in-memory cache."""

    _cache: dict[Path, _Entry] = field(default_factory=dict)

    @staticmethod
    def _file(project_dir: Path) -> Path:
        return project_dir / "assets.json"

    def all(self, project_dir: Path) -> dict[str, Asset]:
        return self._entry(project_dir).assets

    def _entry(self, project_dir: Path) -> _Entry:
        path = self._file(project_dir)
        mtime = path.stat().st_mtime_ns if path.exists() else 0
        entry = self._cache.get(project_dir)
        if entry and entry.mtime_ns == mtime:
            return entry
        assets: dict[str, Asset] = {}
        if path.exists():
            try:
                raw = json.loads(path.read_text()).get("assets", {})
            except ValueError as e:
                log.error("assets.json of %s is corrupt (%s); treating as empty", project_dir.name, e)
                raw = {}
            for aid, data in raw.items():
                try:
                    assets[aid] = Asset.model_validate(data)
                except ValueError as e:
                    log.warning("skipping invalid asset %s: %s", aid, e)
        entry = _Entry(mtime, assets, {asset_key(a): a.id for a in assets.values()})
        self._cache[project_dir] = entry
        return entry

    def _save(self, project_dir: Path, assets: dict[str, Asset]) -> None:
        data = {"assets": {k: v.model_dump(mode="json") for k, v in assets.items()}}
        atomic_write(self._file(project_dir), json.dumps(data, indent=1, ensure_ascii=False))
        self._cache.pop(project_dir, None)

    def get(self, project_dir: Path, asset_id: str | None) -> Asset | None:
        if not asset_id:
            return None
        return self._entry(project_dir).assets.get(asset_id)

    def find(
        self, project_dir: Path, kind: AssetKind, owner: str | None, quality: Quality | None, input_hash: str
    ) -> Asset | None:
        entry = self._entry(project_dir)
        aid = entry.by_key.get((kind, owner, quality, input_hash))
        return entry.assets.get(aid) if aid else None

    def new_id(self, project_dir: Path, kind: AssetKind, input_hash: str, quality: Quality | None) -> str:
        """`<prefix>_<hash10>`, with a suffix in the rare case another owner holds it."""
        base = asset_id_for(kind, input_hash, quality)
        assets = self._entry(project_dir).assets
        aid, n = base, 2
        while aid in assets:
            aid, n = f"{base}_{n}", n + 1
        return aid

    def add(self, project_dir: Path, asset: Asset) -> Asset:
        assets = dict(self._entry(project_dir).assets)
        assets[asset.id] = asset
        self._save(project_dir, assets)
        return asset

    def remove(self, project_dir: Path, asset_id: str) -> Asset | None:
        assets = dict(self._entry(project_dir).assets)
        asset = assets.pop(asset_id, None)
        if asset is None:
            return None
        self._save(project_dir, assets)
        return asset

    def path(self, project_dir: Path, asset_id: str | None) -> Path | None:
        asset = self.get(project_dir, asset_id)
        return project_dir / asset.file if asset else None

    def forget(self, project_dir: Path) -> None:
        self._cache.pop(project_dir, None)
