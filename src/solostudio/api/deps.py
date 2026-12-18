from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from ..config import Settings
from ..pipeline import Studio


def studio(request: Request) -> Studio:
    return request.app.state.studio


def settings(request: Request) -> Settings:
    return request.app.state.settings


StudioDep = Annotated[Studio, Depends(studio)]
