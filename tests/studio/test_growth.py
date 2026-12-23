"""Onboarding & growth: pricing source, onboarding flow, referral, email templates."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studio" / "server"))

import growth  # noqa: E402


@pytest.fixture(autouse=True)
def _root(tmp_path, monkeypatch):
    monkeypatch.setenv("PROJECTS_ROOT", str(tmp_path))


class FakeStore:
    def create_project(self, **kw):
        return {"project": {"id": "p1", "title": kw["title"]}}


class Rec:
    def __init__(self):
        self.calls = []

    def grant(self, uid, amount, *, reason, meta):
        self.calls.append((uid, amount, reason))


def test_plans_fall_back_to_draft_and_prefer_platform(monkeypatch):
    assert [p["id"] for p in growth.plans()] == ["free", "payg", "pro", "team"]
    monkeypatch.setattr(growth, "_platform", lambda: {"plans": [{"id": "solo", "priceMonthly": 0}]})
    assert [p["id"] for p in growth.plans()] == ["solo"]
    assert growth.pricing_payload()["source"] == "platform"


def test_first_project_idempotent_and_complete():
    r = growth.create_first_project("u1", "en", FakeStore())
    assert r["created"] and r["projectId"] == "p1"
    assert not growth.create_first_project("u1", "en", FakeStore())["created"]
    v = growth.onboarding_view("u1")
    assert v["complete"] is False  # "generate" step still open
    growth.mark_step("u1", "generate")
    assert growth.onboarding_view("u1")["complete"] and growth.onboarding_view("u1")["withinTarget"]
    with pytest.raises(KeyError):
        growth.mark_step("u1", "nope")


def test_referral_reward_once_sized_by_inviter_plan():
    rec = Rec()
    growth.set_credit_grantor(rec)
    code = growth.referral_view("inv")["code"]
    assert growth.attribute_referral("new", code)["attributed"]
    assert not growth.attribute_referral("new", code)["attributed"]  # no re-attribution
    assert not growth.attribute_referral("inv", code)["attributed"]  # no self-referral
    growth.create_first_project("new", "en", FakeStore())
    growth.mark_step("new", "project")  # second call: no double pay
    assert rec.calls == [("inv", 20, "referral_inviter"), ("new", 20, "referral_invitee")]
    assert growth.referral_view("inv")["earned"] == 20


def test_referral_reward_scales_with_plan():
    rec = Rec()
    growth.set_credit_grantor(rec)
    growth.ensure_ref_code("inv")
    st = growth.load_state("inv"); st["plan"] = "pro"; growth.save_state("inv", st)
    growth.attribute_referral("n2", growth.referral_view("inv")["code"])
    growth.mark_step("n2", "project")
    assert rec.calls[0] == ("inv", 150, "referral_inviter")


@pytest.mark.parametrize("loc", growth.LOCALES)
def test_email_templates_all_locales_and_never_send(loc):
    class Boom:
        def send(self, *a, **k):
            raise AssertionError("must not send")

    growth.set_email_sender(Boom())
    for name, t in growth.email_templates().items():
        for k in ("subject", "body"):
            assert set(t[k]) == set(growth.LOCALES), (name, k)
        out = growth.render_email(name, loc, {"name": "An", "credits": 5})
        assert out["subject"] and "{" not in out["subject"]


def test_growth_locale_keys_exist_in_en_vi():
    import json
    import re

    text = (ROOT / "studio" / "config" / "growth.yaml").read_text(encoding="utf-8")
    text += (ROOT / "studio/src/components/growth/PricingTable.jsx").read_text(encoding="utf-8")
    text += (ROOT / "studio/src/components/growth/OnboardingChecklist.jsx").read_text(encoding="utf-8")
    text += (ROOT / "studio/src/components/growth/GrowthLanding.jsx").read_text(encoding="utf-8")
    need = set(re.findall(r"growth_[a-z0-9_]+", text)) - {"growth_plan_"}
    for loc in growth.LOCALES:
        have = set(json.loads((ROOT / "studio/config/locales" / f"{loc}.json").read_text(encoding="utf-8")))
        assert not [k for k in need if k not in have and not k.startswith("growth_plan_$")], (loc, need - have)
