"""Admin console (studio/server/admin_console.py)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studio" / "server"))
os.environ["STUDIO_SAAS_MODE"] = "1"
os.environ["STUDIO_SAAS_SECRET"] = "test-secret"
os.environ["STUDIO_PLATFORM_ADMINS"] = "boss@x.com, boss2@x.com"

import admin_console as ac  # noqa: E402
import tenancy  # noqa: E402

PW = "correct-horse-battery"


def _setup():
    tenancy.set_store(tenancy.MemoryStore())
    ac.set_audit(ac.AuditLog())
    ac._billing = ac.MockBilling()
    ac._jobs = ac.MockJobs([{"id": "j1", "status": "failed", "tenantId": "t"}, {"id": "j2", "status": "done"}])
    out = {}
    for name in ("boss", "boss2", "alice"):
        s, b = tenancy.register({"email": f"{name}@x.com", "password": PW, "name": name})
        assert s in (200, 201), b
        out[name] = tenancy.resolve_token(b["data"]["token"])
        out[name]["_org"] = b["data"]["tenantId"]
    return out


def test_non_admin_forbidden_everywhere():
    u = _setup()
    a = u["alice"]
    for res in (ac.overview(a), ac.list_users(a, {}), ac.list_failed_jobs(a, {}), ac.list_audit(a, {}),
                ac.set_user_disabled(a, u["boss"]["id"], True), ac.adjust_credits(a, a["_org"], 5, "x"),
                ac.set_org_plan(a, a["_org"], "pro"), ac.job_action(a, "j1", "retry")):
        assert res[0] == 403
    assert ac.overview(None)[0] == 403


def test_org_owner_role_is_not_platform_admin():
    u = _setup()
    assert u["alice"]["role"] == "owner" and not ac.is_admin(u["alice"])


def test_disable_enable_revokes_session_and_audits():
    u = _setup()
    boss, alice = u["boss"], u["alice"]
    s, _ = tenancy.login({"email": "alice@x.com", "password": PW})
    assert s == 200
    assert ac.set_user_disabled(boss, alice["id"], True, "abuse")[0] == 200
    assert tenancy.login({"email": "alice@x.com", "password": PW})[0] != 200
    assert ac.set_user_disabled(boss, alice["id"], False)[0] == 200
    assert tenancy.login({"email": "alice@x.com", "password": PW})[0] == 200
    acts = [e["action"] for e in ac.audit().list(10)]
    assert acts == ["user.enable", "user.disable"]
    assert ac.audit().list(10)[1]["detail"]["reason"] == "abuse"


def test_cannot_disable_self_or_other_admin():
    u = _setup()
    assert ac.set_user_disabled(u["boss"], u["boss"]["id"], True)[1]["errorKey"] == "admin_cannot_disable_self"
    assert ac.set_user_disabled(u["boss"], u["boss2"]["id"], True)[1]["errorKey"] == "admin_cannot_disable_admin"


def test_disabled_admin_loses_access():
    u = _setup()
    tenancy.get_store().users[u["boss"]["id"]]["disabled"] = True
    assert ac.overview(u["boss"])[0] == 403


def test_credits_and_plan_validation_and_audit():
    u = _setup()
    boss, org = u["boss"], u["alice"]["_org"]
    assert ac.adjust_credits(boss, org, 100, "")[1]["errorKey"] == "admin_reason_required"
    assert ac.adjust_credits(boss, org, 0, "r")[0] == 400
    assert ac.adjust_credits(boss, org, True, "r")[0] == 400
    assert ac.adjust_credits(boss, org, 10**9, "r")[0] == 400
    assert ac.adjust_credits(boss, org, -1, "r")[1]["errorKey"] == "admin_balance_negative"
    assert ac.adjust_credits(boss, org, 100, "gift")[1]["balance"] == 100
    assert ac.adjust_credits(boss, "nope", 1, "r")[0] == 404
    assert ac.set_org_plan(boss, org, "gold")[0] == 400
    assert ac.set_org_plan(boss, org, "pro")[0] == 200
    s, body = ac.list_users(boss, {"q": "alice"})
    assert body["users"][0]["orgs"][0]["plan"] == "pro" and body["users"][0]["orgs"][0]["credits"] == 100
    assert {e["action"] for e in ac.audit().list(10)} == {"credits.adjust", "plan.set"}


def test_failed_jobs_actions():
    u = _setup()
    boss = u["boss"]
    assert [j["id"] for j in ac.list_failed_jobs(boss, {})[1]["jobs"]] == ["j1"]
    assert ac.job_action(boss, "j1", "retry")[0] == 200
    assert ac.job_action(boss, "zz", "cancel")[0] == 404
    assert ac.job_action(boss, "j1", "delete")[0] == 400
    assert ac.list_failed_jobs(boss, {})[1]["jobs"] == []


def test_audit_jsonl_file(tmp_path):
    p = tmp_path / "audit.jsonl"
    log = ac.AuditLog(str(p))
    log.record({"id": "a", "email": "e"}, "plan.set", "t", {"to": "pro"})
    assert json.loads(p.read_text().splitlines()[0])["action"] == "plan.set"


def test_i18n_packs_complete():
    d = ROOT / "studio" / "config" / "locales"
    packs = {l: json.loads((d / f).read_text(encoding="utf-8")) for l, f in ac.config()["i18nPacks"].items()}
    assert set(packs) == {"zh", "en", "vi"}
    assert set(packs["zh"]) == set(packs["en"]) == set(packs["vi"])
    for p in packs.values():
        assert all(v.strip() for v in p.values())
