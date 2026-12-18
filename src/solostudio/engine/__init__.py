"""Engines: `mock` (ffmpeg placeholders) or `real` (mflux, LTX, ACE Music)."""

from __future__ import annotations

from ..config import Settings
from .base import Engine


def get_engine(settings: Settings) -> Engine:
    if settings.engine == "mock":
        from .mock import MockEngine

        return MockEngine()
    from .real import RealEngine  # written separately; imported lazily

    return RealEngine(settings)
