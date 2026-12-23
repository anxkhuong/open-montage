"""Admin console part 2: activity log, project media, settings, pricing."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
from tests.studio.test_saas_http import _signup, env  # noqa: E402,F401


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
    import activity
    import admin_console as ac
    import runtime_settings

    monkeypatch.setenv("STUDIO_PLATFORM_ADMINS", "root@ops.test")
    monkeypatch.setattr(ac, "_billing", ac.StoreBilling())
    monkeypatch.setattr(ac, "_jobs", ac.SocialJobs())
    monkeypatch.setattr(ac, "_audit", ac.StoreAudit())
    runtime_settings.install()
    runtime_settings.invalidate()
    _clean_pg()
    c = env
    adm = _signup(c, "root@ops.test")
    alice = _signup(c, "alice@a.test")
    yield c, adm, alice, activity
    runtime_settings.get_store().rows.clear() if hasattr(runtime_settings.get_store(), "rows") else None
    runtime_settings.invalidate()


def _feed(c, h, **q):
    return c.get("/api/admin/activity", params=q, headers=h).json()


def test_sanitize_redacts_and_truncates():
    import activity

    out = activity.sanitize({"password": "hunter2", "note": "x" * 9000, "k": "Bearer abcdefghijklmnopqrstuv", "nest": {"api_key": "zz"}})
    assert out["password"] == "***" and out["nest"]["api_key"] == "***"
    assert out["k"] == "***" and len(out["note"]) < 4100 and "…" in out["note"]


def test_admin_only_and_project_lifecycle_is_logged(ctx):
    c, adm, alice, activity = ctx
    assert c.get("/api/admin/activity", headers=alice).status_code == 403
    r = c.post("/api/projects", json={"title": "Phim cua Alice", "brief": "tinh yeu"}, headers=alice)
    assert r.status_code == 201, r.text
    pid = r.json()["project"]["id"]
    assert c.delete(f"/api/projects/{pid}", headers=alice).status_code == 200
    activity.flush()
    feed = _feed(c, adm, userId="")
    acts = {e["action"]: e for e in feed["events"]}
    assert "project.create" in acts and acts["project.create"]["email"] == "alice@a.test"
    assert acts["project.create"]["detail"]["input"]["title"] == "Phim cua Alice"
    d = acts["project.delete"]
    assert d["target"] == pid and d["detail"]["title"] == "Phim cua Alice" and d["email"] == "alice@a.test"
    only = _feed(c, adm, action="project.delete")["events"]
    assert [e["action"] for e in only] == ["project.delete"]


def test_keyset_pagination_has_no_gaps_or_dupes(ctx):
    c, adm, alice, activity = ctx
    for i in range(7):
        activity.record("test.event", category="other", target=f"t{i}", user={"userId": "u1", "email": "a@x.test"})
    seen, cursor = [], ""
    for _ in range(10):
        page = _feed(c, adm, action="test.event", limit=3, cursor=cursor)
        seen += [e["target"] for e in page["events"]]
        cursor = page["nextCursor"]
        if not cursor:
            break
    assert sorted(seen) == [f"t{i}" for i in range(7)] and len(set(seen)) == 7


def test_prompts_respect_capture_setting(ctx):
    c, adm, alice, activity = ctx
    activity.record("llm.call", category="prompt", detail={"prompt": "viet kich ban", "provider": "p"}, user={"userId": "u9", "email": "q@x.test"})
    ev = _feed(c, adm, category="prompt")["events"][0]
    assert ev["detail"]["prompt"] == "viet kich ban"
    s = c.get("/api/admin/activity/summary", headers=adm).json()
    assert s["categories"]["prompt"]["n"] >= 1 and s["top"][0]["n"] >= 1 and len(s["series"]) == 7


def test_settings_are_validated_applied_and_audited(ctx):
    c, adm, alice, _ = ctx
    from platform_config import load_platform_config

    cat = c.get("/api/admin/settings", headers=adm).json()
    keys = [s["key"] for g in cat["groups"] for s in g["settings"]]
    assert "activity.retentionDays" in keys and "metering.enabled" in keys
    assert c.post("/api/admin/settings", json={"changes": {"activity.retentionDays": 0}}, headers=adm).status_code == 400
    assert c.post("/api/admin/settings", json={"changes": {"nope.key": 1}}, headers=adm).status_code == 400
    assert c.post("/api/admin/settings", json={"changes": {"billing.defaultPlan": "ghost"}}, headers=adm).status_code == 400
    assert c.post("/api/admin/settings", json={"changes": {"activity.retentionDays": 30}}, headers=alice).status_code == 403
    r = c.post("/api/admin/settings", json={"changes": {"activity.retentionDays": 30, "metering.enabled": True}}, headers=adm)
    assert r.status_code == 200, r.text
    assert load_platform_config()["activity"]["retentionDays"] == 30
    import metering

    assert metering.enabled() is True
    c.post("/api/admin/settings", json={"changes": {"activity.retentionDays": None, "metering.enabled": None}}, headers=adm)
    assert load_platform_config()["activity"]["retentionDays"] == 90
    audit = c.get("/api/admin/audit", params={"action": "settings.update"}, headers=adm).json()
    assert audit["total"] >= 2


def test_pricing_edit_flows_to_public_pricing_and_checks_inputs(ctx):
    c, adm, alice, _ = ctx
    view = c.get("/api/admin/pricing", headers=adm).json()
    plans = view["plans"]
    assert {p["id"] for p in plans} >= {"free", "pro", "team"}
    pro = next(p for p in plans if p["id"] == "pro")
    pro["priceMonthly"] = 29.5
    pro["name"]["vi"] = "Chuyên nghiệp Plus"
    pro["limits"]["month"]["images"] = 777
    plans.append({"id": "enterprise", "name": {"en": "Enterprise"}, "desc": {}, "priceMonthly": 199, "monthlyCredits": 50000,
                  "seats": 50, "features": ["priority_queue", "bogus"], "limits": {"day": {}, "month": {"tokens": 5}}})
    r = c.post("/api/admin/pricing", json={"plans": plans, "topups": view["topups"], "currency": "vnd", "defaultPlan": "free"}, headers=adm)
    assert r.status_code == 200, r.text
    pub = c.get("/api/growth/pricing").json()["plans"]
    p = next(x for x in pub if x["id"] == "pro")
    assert p["priceMonthly"] == 29.5 and p["name"]["vi"] == "Chuyên nghiệp Plus" and p["currency"] == "VND"
    ent = next(x for x in pub if x["id"] == "enterprise")
    assert ent["features"] == ["priority_queue"]
    import metering

    assert metering.plan_limits("pro")["month"]["images"] == 777
    assert metering.plan_limits("enterprise")["month"]["tokens"] == 5
    bad = [dict(p) for p in plans]
    bad[0] = {**bad[0], "priceMonthly": -1}
    assert c.post("/api/admin/pricing", json={"plans": bad, "defaultPlan": "free"}, headers=adm).status_code == 400
    assert c.post("/api/admin/pricing", json={"plans": [{**plans[0], "id": "Bad Id"}], "defaultPlan": "free"}, headers=adm).status_code == 400
    assert c.post("/api/admin/pricing", json={"plans": plans, "defaultPlan": "ghost"}, headers=adm).status_code == 400
    assert c.post("/api/admin/pricing", json={"plans": plans}, headers=alice).status_code == 403


def test_plan_in_use_cannot_be_removed_and_org_plan_accepts_new_plan(ctx):
    c, adm, alice, _ = ctx
    view = c.get("/api/admin/pricing", headers=adm).json()
    plans = view["plans"] + [{"id": "gold", "name": {"en": "Gold"}, "priceMonthly": 5, "monthlyCredits": 1, "seats": 1,
                              "features": [], "limits": {}, "desc": {}}]
    assert c.post("/api/admin/pricing", json={"plans": plans, "defaultPlan": "free"}, headers=adm).status_code == 200
    org = c.get("/api/admin/orgs", headers=adm).json()["orgs"][0]["id"]
    assert c.post(f"/api/admin/orgs/{org}/plan", json={"plan": "gold"}, headers=adm).status_code == 200
    only_free = [p for p in plans if p["id"] != "gold"]
    r = c.post("/api/admin/pricing", json={"plans": only_free, "defaultPlan": "free"}, headers=adm)
    assert r.status_code == 400 and r.json()["errorKey"] == "plan_in_use"


def test_project_media_is_listed_and_streamed_by_signed_url(ctx, tmp_path):
    import app as appmod

    c, adm, alice, activity = ctx
    pid = c.post("/api/projects", json={"title": "Co video"}, headers=alice).json()["project"]["id"]
    appmod.STORE.write_media(pid, "media/videos/final.mp4", b"\x00\x00\x00\x18ftypmp42" + b"0" * 5000)
    activity.flush()
    det = c.get(f"/api/admin/projects/{pid}", headers=adm).json()
    vid = next(f for f in det["files"] if f["name"] == "final.mp4")
    assert vid["kind"] == "video" and det["totals"]["video"] == 1 and det["project"]["ownerEmail"] == "alice@a.test"
    assert any(e["action"] == "media.created" and e["detail"]["rel"] == "media/videos/final.mp4" for e in det["activity"])
    assert c.post(f"/api/admin/projects/{pid}/media-sign", json={"rel": vid["rel"]}, headers=alice).status_code == 403
    assert c.post(f"/api/admin/projects/{pid}/media-sign", json={"rel": "../../etc/passwd"}, headers=adm).status_code == 400
    assert c.post(f"/api/admin/projects/{pid}/media-sign", json={"rel": "studio_state.json"}, headers=adm).status_code == 400
    url = c.post(f"/api/admin/projects/{pid}/media-sign", json={"rel": vid["rel"]}, headers=adm).json()["url"]
    ok = c.get(url)  # no Authorization header: this is what <video src> does
    assert ok.status_code == 200 and len(ok.content) > 5000
    part = c.get(url, headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and len(part.content) == 10
    assert c.get(url.replace("sig=", "sig=0")).status_code == 404
    assert c.get(url.replace("final.mp4", "other.mp4")).status_code == 404
    assert c.get(url.split("?")[0] + "?exp=1&sig=abc").status_code == 404
    audit = c.get("/api/admin/audit", params={"action": "media.view"}, headers=adm).json()
    assert audit["total"] >= 1


def test_project_index_drives_the_projects_page(ctx):
    c, adm, alice, activity = ctx
    ids = [c.post("/api/projects", json={"title": f"P{i}"}, headers=alice).json()["project"]["id"] for i in range(5)]
    activity.flush()
    page1 = c.get("/api/admin/projects", params={"limit": 2}, headers=adm).json()
    assert len(page1["projects"]) == 2 and page1["nextCursor"] and page1["projects"][0]["ownerEmail"] == "alice@a.test"
    page2 = c.get("/api/admin/projects", params={"limit": 10, "cursor": page1["nextCursor"]}, headers=adm).json()
    got = {p["id"] for p in page1["projects"]} | {p["id"] for p in page2["projects"]}
    assert set(ids) <= got
    assert c.get("/api/admin/projects", params={"q": "P3"}, headers=adm).json()["projects"][0]["title"] == "P3"
    c.delete(f"/api/projects/{ids[0]}", headers=alice)
    activity.flush()
    assert ids[0] not in {p["id"] for p in c.get("/api/admin/projects", params={"limit": 100}, headers=adm).json()["projects"]}
