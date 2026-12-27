"""A failed generation gives the money back; a film's background work is billed to its workspace."""
from __future__ import annotations

import uuid

import pytest

import admin_store
import metering
import wallet


@pytest.fixture
def org(monkeypatch):
    monkeypatch.setenv("STUDIO_WALLET", "1")
    name = f"org-{uuid.uuid4().hex[:12]}"
    monkeypatch.setattr(metering, "current_tenant", lambda: f"t:{name}")
    admin_store.get().set_plan(name, "payg")
    wallet.credit(name, 100_000)
    return name


def test_refund_restores_wallet_and_counters(org):
    before = wallet.info(org)["balance"]
    metering.enforce("image")
    receipt = metering.last_receipt()
    assert receipt and receipt["money"] > 0
    assert wallet.info(org)["balance"] == before - receipt["money"]
    assert metering.refund(receipt) is True
    assert wallet.info(org)["balance"] == before
    assert metering.refund(receipt) is False  # never twice


def test_image_provider_failure_refunds(org, monkeypatch, tmp_path):
    from providers import image_factory

    class Boom:
        id = "boom"

        def generate(self, **_):
            raise RuntimeError("provider down")

    monkeypatch.setattr(image_factory, "resolve_image_backend", lambda: ("auto", Boom()))
    before = wallet.info(org)["balance"]
    with pytest.raises(RuntimeError):
        image_factory.generate_image(prompt="x", ratio="9:16", out_path=tmp_path / "a.png")
    assert wallet.info(org)["balance"] == before


def test_background_thread_is_billed_to_the_projects_workspace(tmp_path):
    import auth_context
    import auto_produce
    from store import ProjectStore

    store = ProjectStore(tmp_path)
    state = store.create_project(title="t", brief="b", genre="g", visual_style="s", ratio="9:16")
    pid = state["project"]["id"]
    with store.transaction(pid) as st:
        st["project"].update({"ownerId": "u1", "tenantId": "ten1"})
    auth_context.set_current_user(None)
    auto_produce._bind_project_owner(store, pid)
    user = auth_context.get_current_user()
    assert user["tenantId"] == "ten1" and user["saas"] is True
    auth_context.set_current_user(None)


def test_free_plan_has_no_free_video_and_resolution_changes_price(monkeypatch):
    import metering
    import wallet
    from providers.video_factory import _clip_price

    assert metering.plan_limits("free")["day"]["video_seconds"] == 1
    p720, p1080 = _clip_price("seedance", "", 10, "720p"), _clip_price("seedance", "", 10, "1080p")
    base = p720 or wallet.unit_price("video_seconds") * 10
    assert (p1080 or 0) > base


def test_common_vietnamese_words_do_not_trigger_prop_closeups():
    import prompt_consistency as pc

    base = "Trung cảnh, Lan nhìn Minh trong phòng khách"
    for line in ("Minh: Anh thật tàn nhẫn!", "Lan: Buông cổ tay tôi ra!", "Minh: Em phải kiên nhẫn."):
        out = pc.repair_shot_prompt({"prompt": base, "dialogue": line})["prompt"]
        assert out == base, out
    out = pc.repair_shot_prompt({"prompt": base, "dialogue": "Lan: Chiếc nhẫn này là của mẹ."})["prompt"]
    assert "nhẫn" in out


def test_vietnamese_names_get_the_right_voice_gender():
    import audio_tts as a

    for name in ("Minh", "Tuấn", "Duy", "Hùng", "Anh Khoa", "Ông Ba"):
        assert a.pick_voice_for_speaker(name) in a._MALE_VOICES, name
    for name in ("Lan", "Mai", "Chị Hoa", "Bà Năm", "Ngọc"):
        assert a.pick_voice_for_speaker(name) in a._FEMALE_VOICES, name
