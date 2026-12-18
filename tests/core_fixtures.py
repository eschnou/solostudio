"""Shared fixtures for the core tests (mock engine, temp home, no LLM)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from solostudio.config import Settings
from solostudio.pipeline import Studio

DEAD_LLM = "http://127.0.0.1:9/v1"  # nothing listens there: never touch the real LLM


def make_settings(home: Path) -> Settings:
    s = Settings(home=home, engine="mock")
    s.llm.base_url = DEAD_LLM
    return s


@pytest.fixture
def mock_env(monkeypatch, tmp_path):
    monkeypatch.setenv("SOLOSTUDIO_MOCK_DELAY", "0")
    monkeypatch.setenv("SOLOSTUDIO_ENGINE", "mock")
    monkeypatch.setenv("SOLOSTUDIO_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SOLOSTUDIO_LLM_URL", DEAD_LLM)
    return tmp_path


@pytest.fixture
def settings(mock_env) -> Settings:
    return make_settings(mock_env / "home")


@pytest.fixture
async def studio(settings):
    st = Studio(settings)
    await st.start(health=False)
    yield st
    await st.stop()


STORYBOARD = {
    "logline": "A lighthouse keeper finds a message in a bottle.",
    "shots": [
        {
            "title": "The light",
            "description": "The lighthouse at dusk.",
            "keyframe_prompt": "A lighthouse on a cliff at dusk, beam sweeping the sea",
            "motion_prompt": "The beam sweeps slowly; the camera pushes in",
            "duration_s": 2.0,
        },
        {
            "title": "The bottle",
            "description": "A bottle washes up.",
            "keyframe_prompt": "A green glass bottle in the surf, close-up",
            "motion_prompt": "Waves roll the bottle; handheld",
            "duration_s": 1.5,
            "transition": "fade",
        },
        {
            "title": "The note",
            "description": "She reads the note.",
            "keyframe_prompt": "Weathered hands unroll a paper note by lantern light",
            "motion_prompt": "The paper unrolls; slow tilt up",
            "duration_s": 2.5,
        },
    ],
}


def new_film(st: Studio, **kw) -> str:
    view = st.create_project(title=kw.pop("title", "Lighthouse"), idea="A keeper finds a bottle", **kw)
    return view.film.id


def with_storyboard(st: Studio, **kw) -> str:
    pid = new_film(st, **kw)
    st.apply(pid, "write_storyboard", STORYBOARD)
    return pid


async def settle(st: Studio, timeout: float = 60) -> None:
    await asyncio.sleep(0)
    await st.jobs.wait_idle(timeout)
