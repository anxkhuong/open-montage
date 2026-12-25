"""A video is paid for once, by its length and before the provider is asked; user titles cannot claim sample ids."""

from __future__ import annotations

import pytest

import metering
import visitor_quota
from providers import comfyui, seedance, video_factory
from store import ProjectStore


@pytest.fixture()
def charges(monkeypatch):
    seen: list[tuple[str, int | None]] = []
    monkeypatch.setattr(metering, "enforce", lambda kind, video_seconds=None: seen.append((kind, video_seconds)))
    monkeypatch.setattr(visitor_quota, "consume", lambda kind: None)
    return seen


def test_local_video_is_charged_once_by_length(charges, monkeypatch, tmp_path):
    monkeypatch.setattr(comfyui, "generate_video", lambda **kw: (kw["out_path"], "model"))
    video_factory.generate_video_file(prompt="x", ratio="9:16", duration=15, out_path=tmp_path / "a.mp4")
    assert charges == [("video", 15)]


def test_running_a_queued_job_adds_no_second_charge(charges, monkeypatch):
    ran = []
    monkeypatch.setattr(video_factory.VIDEO_JOBS, "get", lambda key: lambda **kw: ran.append(key))
    video_factory.run_registered_video_job("seedance", store=None, project_id="p", shot_id="s")
    assert ran == ["seedance"] and charges == []


def test_seedance_is_not_called_when_the_wallet_refuses(monkeypatch):
    def refuse(kind, video_seconds=None):
        raise metering.MeteringError("no money", metric="video_seconds")

    called = []
    monkeypatch.setattr(metering, "enforce", refuse)
    monkeypatch.setattr(visitor_quota, "consume", lambda kind: None)
    monkeypatch.setattr(seedance, "create_task", lambda **kw: called.append(kw))
    shot = {"status": "generating"}
    store = type("Store", (), {"save": lambda self, state: None})()
    with pytest.raises(metering.MeteringError):
        video_factory.require_video_backend("seedance").submit(
            store=store, shot=shot, state={}, payload={}, model="m", content=[], ratio="9:16",
            resolution="720p", duration=10)
    assert called == [] and shot["status"] == "failed"


@pytest.mark.parametrize("title", ["Welcome", "Welcome to my secret film", "welcome-ep01"])
def test_title_cannot_make_a_project_a_public_sample(tmp_path, title):
    state = ProjectStore(tmp_path).create_project(title=title, owner_id="u1")
    assert not state["project"]["id"].startswith("welcome")
