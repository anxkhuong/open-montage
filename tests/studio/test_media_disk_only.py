"""STUDIO_MEDIA_STORAGE=disk keeps file bytes out of Postgres."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "studio" / "server"))
pg = pytest.importorskip("pg_backend")


def _boom(*a, **k):
    raise AssertionError("Postgres must not be touched in disk-only mode")


def test_disk_only_never_touches_postgres(monkeypatch):
    monkeypatch.setenv("STUDIO_MEDIA_STORAGE", "disk")
    monkeypatch.setattr(pg, "enabled", lambda: True)
    monkeypatch.setattr(pg, "connection", _boom)
    assert pg.media_disk_only()
    pg.upsert_media("p1", "media/a.png", b"x")
    assert pg.load_media("p1", "media/a.png") is None
    assert pg.media_exists("p1", "media/a.png") is False
    assert pg.list_media_paths("p1") == []
    assert pg.hydrate_media_to_disk("/nonexistent") == 0
    assert pg.migrate_disk_media_to_pg("/nonexistent") == 0


def test_default_keeps_previous_behaviour(monkeypatch):
    monkeypatch.delenv("STUDIO_MEDIA_STORAGE", raising=False)
    assert not pg.media_disk_only()
