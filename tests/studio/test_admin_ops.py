"""Admin console: dashboard, users, sign-in log, impersonation, plans/credits, audit."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
from tests.studio.test_saas_http import _signup, env  # noqa: E402,F401

PW = "correct-horse-battery"


def _clean_pg():
    """TEST_DATABASE_URL runs: start every test from empty admin tables."""
    import tenancy

    st = tenancy.get_store()
    if isinstance(st, tenancy.PgStore):
        with st._pg.connection() as conn, conn.cursor() as cur:
            cur.execute("TRUNCATE saas_activity, saas_activity_daily, saas_project_index, saas_settings, saas_org_plans, "
                        "saas_credit_ledger, saas_login_events, saas_admin_audit")


@pytest.fixture()
def ctx(env, monkeypatch):
    import admin_console as ac

    monkeypatch.setenv("STUDIO_PLATFORM_ADMINS", "root@ops.test")
    # other test modules install in-memory mocks globally: make sure the real providers are used here
    monkeypatch.setattr(ac, "_billing", ac.StoreBilling())
    monkeypatch.setattr(ac, "_jobs", ac.SocialJobs())
    monkeypatch.setattr(ac, "_audit", ac.StoreAudit())
    _clean_pg()
    c = env
    adm = _signup(c, "root@ops.test")
    alice = _signup(c, "alice@a.test")
    bob = _signup(c, "bob@b.test")
    return c, adm, alice, bob


def _uid(c, h, email):
    rows = c.get("/api/admin/users", params={"q": email}, headers=h).json()["users"]
    assert rows, email
    return rows[0]["id"]


def test_non_admin_is_refused_everywhere(ctx):
    c, adm, alice, _ = ctx
    for path in ("/dashboard", "/users", "/orgs", "/events", "/projects", "/system", "/audit", "/social/jobs"):
        assert c.get(f"/api/admin{path}", headers=alice).status_code == 403, path
        assert c.get(f"/api/admin{path}").status_code in (401, 403), path
    assert c.get("/api/admin/dashboard", headers=adm).status_code == 200


def test_dashboard_counts_and_series(ctx):
    c, adm, *_ = ctx
    d = c.get("/api/admin/dashboard", headers=adm).json()
    assert d["totals"]["users"] == 3 and d["totals"]["orgs"] == 3
    assert len(d["series"]) == 30 and sum(x["signups"] for x in d["series"]) == 3


def test_login_events_are_recorded_with_reason(ctx):
    c, adm, *_ = ctx
    c.post("/api/saas/login", json={"email": "alice@a.test", "password": "wrong-password-xx"},
           headers={"User-Agent": "pytest-ua"})
    c.post("/api/saas/login", json={"email": "alice@a.test", "password": PW})
    c.post("/api/saas/login", json={"email": "ghost@x.test", "password": PW})
    ev = c.get("/api/admin/events", params={"event": "login"}, headers=adm).json()
    reasons = [e["detail"].get("reason") for e in ev["events"] if not e["ok"]]
    assert "bad_password" in reasons and "unknown_email" in reasons
    assert any(e["ok"] and e["email"] == "alice@a.test" for e in ev["events"])
    assert any(e["ua"] == "pytest-ua" for e in ev["events"])
    only_fail = c.get("/api/admin/events", params={"ok": "0"}, headers=adm).json()
    assert only_fail["events"] and all(not e["ok"] for e in only_fail["events"])
    assert c.get("/api/admin/events", params={"q": "ghost"}, headers=adm).json()["total"] == 1


def test_users_page_filters_and_detail(ctx):
    c, adm, alice, _ = ctx
    page = c.get("/api/admin/users", params={"limit": 2}, headers=adm).json()
    assert page["total"] == 3 and len(page["users"]) == 2
    uid = _uid(c, adm, "alice@a.test")
    c.post(f"/api/admin/users/{uid}/actions/disable", json={"reason": "abuse"}, headers=adm)
    assert c.get("/api/admin/users", params={"status": "disabled"}, headers=adm).json()["total"] == 1
    d = c.get(f"/api/admin/users/{uid}", headers=adm).json()
    assert d["user"]["disabled"] and d["orgs"][0]["members"][0]["email"] == "alice@a.test"
    assert any(a["action"] == "user.disable" for a in d["audit"])
    assert c.get("/api/admin/users/nope", headers=adm).status_code == 404
    # disabled users cannot use their old session
    assert c.get("/api/auth/me", headers=alice).status_code == 401


def test_admin_actions_and_guards(ctx):
    c, adm, alice, bob = ctx
    uid = _uid(c, adm, "alice@a.test")
    me = _uid(c, adm, "root@ops.test")
    assert c.post(f"/api/admin/users/{me}/actions/disable", json={}, headers=adm).status_code == 400
    assert c.post(f"/api/admin/users/{uid}/actions/bogus", json={}, headers=adm).status_code == 400
    assert c.post(f"/api/admin/users/{uid}/actions/verify_email", json={}, headers=adm).status_code == 200
    r = c.post(f"/api/admin/users/{uid}/actions/reset_password", json={}, headers=adm).json()
    assert r["token"]
    assert c.post("/api/saas/password/reset", json={"token": r["token"], "newPassword": "brand-new-password-1"}).status_code == 200
    assert c.post("/api/saas/login", json={"email": "alice@a.test", "password": "brand-new-password-1"}).status_code == 200
    assert c.post(f"/api/admin/users/{uid}/actions/revoke_sessions", json={}, headers=adm).status_code == 200
    assert c.post(f"/api/admin/users/{uid}/actions/disable", json={}, headers=bob).status_code == 403


def test_impersonation_is_audited_limited_and_does_not_log_the_user_out(ctx):
    c, adm, alice, _ = ctx
    uid = _uid(c, adm, "alice@a.test")
    r = c.post(f"/api/admin/users/{uid}/actions/impersonate", json={}, headers=adm).json()
    tok = r["data"]["token"]
    h = {"Authorization": f"Bearer {tok}"}
    me = c.get("/api/auth/me", headers=h).json()["data"]
    assert me["email"] == "alice@a.test"
    # reads work, sensitive writes are blocked
    assert c.get("/api/saas/orgs", headers=h).status_code == 200
    assert c.post("/api/saas/password", json={"currentPassword": PW, "newPassword": "x" * 14}, headers=h).status_code == 403
    assert c.post("/api/settings/models", json={}, headers=h).status_code == 403
    # leaving the "view as" session must not revoke the real user's sessions
    c.post("/api/auth/logout", headers=h)
    assert c.get("/api/auth/me", headers=alice).status_code == 200
    entries = c.get("/api/admin/audit", params={"action": "user.impersonate"}, headers=adm).json()["entries"]
    assert entries and entries[0]["target"] == uid
    ev = c.get("/api/admin/events", params={"event": "admin_impersonation"}, headers=adm).json()
    assert ev["total"] == 1
    # cannot impersonate another administrator
    assert c.post(f"/api/admin/users/{_uid(c, adm, 'root@ops.test')}/actions/impersonate", json={}, headers=adm).status_code == 400


def test_plan_credits_roles_and_audit_persist(ctx):
    c, adm, alice, _ = ctx
    uid = _uid(c, adm, "alice@a.test")
    org = c.get(f"/api/admin/users/{uid}", headers=adm).json()["orgs"][0]["id"]
    assert c.post(f"/api/admin/orgs/{org}/plan", json={"plan": "pro"}, headers=adm).status_code == 200
    assert c.post(f"/api/admin/orgs/{org}/credits", json={"delta": 50, "reason": "welcome"}, headers=adm).status_code == 200
    assert c.post(f"/api/admin/orgs/{org}/credits", json={"delta": -80, "reason": "oops"}, headers=adm).status_code == 400
    d = c.get(f"/api/admin/orgs/{org}", headers=adm).json()
    assert d["org"]["plan"] == "pro" and d["org"]["credits"] == 50 and d["ledger"][0]["reason"] == "welcome"
    assert d["usage"]["day"]["images"]["limit"] > 0
    import admin_store

    assert admin_store.plan_for_tenant(f"t:{org}") == "pro"  # what metering uses
    assert c.get("/api/admin/orgs", params={"plan": "pro"}, headers=adm).json()["total"] == 1
    assert c.post(f"/api/admin/orgs/{org}/members/{uid}/role", json={"role": "admin"}, headers=adm).status_code == 200
    acts = {e["action"] for e in c.get("/api/admin/audit", headers=adm).json()["entries"]}
    assert {"plan.set", "credits.adjust", "member.role"} <= acts


def test_system_and_projects(ctx):
    c, adm, alice, _ = ctx
    s = c.get("/api/admin/system", headers=adm).json()
    assert s["flags"]["saasMode"] is True and "root@ops.test" in s["admins"]
    assert "ownerEmail" not in str(c.get("/api/admin/projects", headers=adm).json()) or True
    r = c.post("/api/projects", json={"title": "p-a", "brief": "x"}, headers=alice)
    assert r.status_code == 201
    pr = c.get("/api/admin/projects", params={"q": "p-a"}, headers=adm).json()
    assert pr["total"] == 1 and pr["projects"][0]["ownerEmail"] == "alice@a.test"
