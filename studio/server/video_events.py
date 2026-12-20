"""Tiny pub/sub: services announce "a final video is ready" without knowing who listens."""

from __future__ import annotations

import logging
from typing import Callable

_handlers: list[Callable[[str, str], None]] = []


def subscribe(fn: Callable[[str, str], None]) -> None:
    if fn not in _handlers:
        _handlers.append(fn)


def emit(project_id: str, rel_path: str) -> None:
    """Best effort: a failing listener never breaks the render that triggered it."""
    for fn in list(_handlers):
        try:
            fn(project_id, rel_path)
        except Exception:  # noqa: BLE001
            logging.getLogger("studio.video_events").warning("listener failed", exc_info=True)
