"""Per-tenant metering and plan quotas (studio/server/metering.py)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STUDIO_SERVER = ROOT / "studio" / "server"
if str(STUDIO_SERVER) not in sys.path:
    sys.path.insert(0, str(STUDIO_SERVER))

import metering  # noqa: E402
from auth_context import set_current_user  # noqa: E402
from github_star import GitHubStarError  # noqa: E402

CFG = {
    "enabled": True,
    "default_plan": "free",
    "video_seconds_per_shot": 5,
    "plans": {
        "free": {"limits": {"day": {"tokens": 100, "images": 2, "video_seconds": 10}, "month": {"images": 3}}},
        "pro": {"limits": {"day": {"images": 5}}},
    },
}


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    monkeypatch.delenv("STUDIO_METERING_ENABLED", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("STUDIO_REDIS_URL", raising=False)
    monkeypatch.setattr(metering, "_cfg", lambda: CFG)
    metering._reset_for_tests()
    set_current_user({"userId": "u1", "tenantId": "A"})
    yield
    set_current_user(None)
    metering._reset_for_tests()


def test_disabled_is_noop(monkeypatch):
    monkeypatch.setattr(metering, "_cfg", lambda: {**CFG, "enabled": False})
    for _ in range(10):
        metering.enforce("image")
    assert metering.used("t:A", "day", "images") == 0


def test_env_override_disables(monkeypatch):
    monkeypatch.setenv("STUDIO_METERING_ENABLED", "0")
    assert not metering.enabled()


def test_image_limit_blocks_and_rolls_back():
    metering.enforce("image")
    metering.enforce("image")
    with pytest.raises(metering.MeteringError) as ei:
        metering.enforce("image")
    assert isinstance(ei.value, GitHubStarError) and ei.value.code == "quota_exceeded"
    assert ei.value.metric == "images" and ei.value.period == "day"
    assert metering.used("t:A", "day", "images") == 2  # rejected call rolled back
    assert metering.used("t:A", "month", "images") == 2


def test_monthly_limit_independent_of_daily(monkeypatch):
    cfg = {**CFG, "plans": {"free": {"limits": {"day": {"images": 10}, "month": {"images": 1}}}}}
    monkeypatch.setattr(metering, "_cfg", lambda: cfg)
    metering.enforce("image")
    with pytest.raises(metering.MeteringError) as ei:
        metering.enforce("image")
    assert ei.value.period == "month"
    assert metering.used("t:A", "day", "images") == 1


def test_video_seconds_charged_per_shot():
    metering.enforce("video")  # 5s
    metering.enforce("video", video_seconds=5)  # 10s, at cap
    with pytest.raises(metering.MeteringError):
        metering.enforce("video")
    assert metering.used("t:A", "day", "video_seconds") == 10


def test_tokens_recorded_then_blocked():
    metering.enforce("text")
    metering.record_tokens(60)
    metering.enforce("text")
    metering.record_tokens(60)  # post-hoc may overshoot
    with pytest.raises(metering.MeteringError) as ei:
        metering.enforce("text")
    assert ei.value.metric == "tokens"


def test_tenants_are_isolated():
    metering.enforce("image")
    metering.enforce("image")
    set_current_user({"userId": "u2", "tenantId": "B"})
    metering.enforce("image")  # other tenant unaffected
    assert metering.used("t:B", "day", "images") == 1
    assert metering.used("t:A", "day", "images") == 2


def test_plan_from_user_and_resolvers():
    set_current_user({"userId": "u1", "tenantId": "A", "planId": "pro"})
    for _ in range(5):
        metering.enforce("image")
    with pytest.raises(metering.MeteringError):
        metering.enforce("image")
    metering.set_plan_resolver(lambda tenant: "free")
    assert metering.current_plan() == "free"
    metering.set_tenant_resolver(lambda: "t:custom")
    assert metering.current_tenant() == "t:custom"


def test_unlimited_when_limit_zero():
    set_current_user({"userId": "u1", "tenantId": "A", "planId": "pro"})
    for _ in range(3):
        metering.enforce("video")  # pro has no video limit
    assert metering.used("t:A", "day", "video_seconds") == 15


def test_summary_shape():
    metering.enforce("image")
    s = metering.summary()
    assert s["enabled"] and s["plan"] == "free" and s["tenant"] == "t:A"
    row = s["periods"]["day"]["images"]
    assert row == {"used": 1, "limit": 2, "remaining": 1}
    assert s["periods"]["day"]["tokens"]["limit"] == 100


def test_gate_hook_enforces_via_github_star():
    from github_star import assert_github_star_or_raise

    assert_github_star_or_raise("image")
    assert_github_star_or_raise("image")
    with pytest.raises(GitHubStarError) as ei:
        assert_github_star_or_raise("image")
    assert ei.value.code == "quota_exceeded"
    assert "free" in str(ei.value)


def test_usage_store_records_tokens(tmp_path):
    import usage_store

    usage_store.init_usage(tmp_path)
    usage_store.record_usage(provider="p", model="m", kind="text", tokens_in=30, tokens_out=20)
    usage_store.record_usage(provider="p", model="m", kind="image")
    assert metering.used("t:A", "day", "tokens") == 50
