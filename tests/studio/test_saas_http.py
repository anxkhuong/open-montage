"""HTTP-level tenant isolation in SaaS mode (needs fastapi; skipped otherwise)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "studio" / "server"))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SAAS_MODE", "1")
    monkeypatch.setenv("STUDIO_SAAS_SECRET", "http-test-secret-0123456789abcdef")
    monkeypatch.delenv("STUDIO_PLATFORM_ADMINS", raising=False)
    import app as appmod
    import tenancy
    from fastapi.testclient import TestClient
    from store import ProjectStore

    import os

    url = os.environ.get("TEST_DATABASE_URL")
    if url:  # run the same HTTP suite on a real Postgres
        monkeypatch.setenv("DATABASE_URL", url)
        import pg_backend

        pg_backend.init_schema()
        store = tenancy.PgStore()
        with store._pg.connection() as conn, conn.cursor() as cur:
            cur.execute("TRUNCATE saas_totp, saas_account_tokens, saas_verified_emails, saas_login_failures, saas_invites, saas_members, saas_orgs, saas_users CASCADE")
        tenancy.set_store(store)
    else:
        tenancy.set_store(tenancy.MemoryStore())
    monkeypatch.setattr(appmod, "PROJECTS_ROOT", tmp_path)
    monkeypatch.setattr(appmod, "STORE", ProjectStore(tmp_path))
    return TestClient(appmod.app)


def _signup(c, email):
    r = c.post("/api/saas/register", json={"email": email, "password": "correct-horse-battery", "name": email.split("@")[0]})
    assert r.status_code in (200, 201), r.text
    tok = r.json()["data"]["token"]
    assert tok, r.json()
    return {"Authorization": f"Bearer {tok}"}


def test_tenants_cannot_see_or_touch_each_other(env):
    c = env
    a, b = _signup(c, "alice@a.test"), _signup(c, "bob@b.test")
    r = c.post("/api/projects", json={"title": "secret-a", "brief": "x"}, headers=a)
    assert r.status_code == 201, r.text
    pid = r.json().get("id") or r.json().get("project", {}).get("id")
    assert pid
    assert c.get(f"/api/projects/{pid}", headers=a).status_code == 200
    assert c.get(f"/api/projects/{pid}", headers=b).status_code == 404
    assert c.get(f"/api/projects/{pid}").status_code in (401, 404)
    ids = lambda h: [p.get("id") for p in c.get("/api/projects", headers=h).json().get("projects", c.get("/api/projects", headers=h).json())] if h else []
    assert pid in ids(a) and pid not in ids(b)
    assert c.delete(f"/api/projects/{pid}", headers=b).status_code in (403, 404)


def test_platform_wide_endpoints_are_admin_only(env):
    c = env
    a = _signup(c, "alice@a.test")
    assert c.post("/api/settings/jobs/purge-satisfied-stills", headers=a).status_code == 403


def test_asset_library_and_saved_prompts_are_per_workspace(env):
    c = env
    a, b = _signup(c, "alice@a.test"), _signup(c, "bob@b.test")
    r = c.post("/api/platform/assets/upload", json={"dataUrl": "data:text/plain;base64,aGk=", "filename": "x.txt"}, headers=a)
    assert r.status_code == 200, r.text
    asset = r.json()["asset"]
    names = lambda h: [x["name"] for x in c.get("/api/platform/assets", headers=h).json()["assets"]]
    assert asset["name"] in names(a)
    assert asset["name"] not in names(b) and asset["name"] not in names({})
    item = {"items": [{"projectId": asset["projectId"], "path": asset["path"]}]}
    assert c.request("DELETE", "/api/platform/assets", json=item, headers=b).status_code == 404
    assert c.get(f"/api/projects/{asset['projectId']}", headers=b).status_code == 404
    assert c.request("DELETE", "/api/platform/assets", json=item, headers=a).json()["deleted"] == 1

    assert c.post("/api/platform/prompts", json={"text": "alice-secret-prompt"}, headers=a).status_code == 200
    assert "alice-secret-prompt" in c.get("/api/platform/prompts", headers=a).text
    assert "alice-secret-prompt" not in c.get("/api/platform/prompts", headers=b).text


def test_byok_keys_and_credits_are_per_workspace(env, tmp_path):
    c = env
    import settings_store

    settings_store.init_secrets(tmp_path)
    a, b = _signup(c, "alice@a.test"), _signup(c, "bob@b.test")
    r = c.post("/api/settings/keys", json={"DEEPSEEK_API_KEY": "sk-alice-secret-value"}, headers=a)
    assert r.status_code == 200, r.text
    assert "sk-alice-secret-value" not in c.get("/api/settings/keys", headers=b).text
    paths = {p.parent.name for p in tmp_path.rglob("secrets.json")}
    assert len(paths) == 1 and next(iter(paths)).startswith("t_")  # stored under the workspace scope


def test_only_owner_or_admin_may_change_workspace_keys(env):
    c = env
    owner = _signup(c, "owner@a.test")
    guest = _signup(c, "guest@g.test")
    org_id = c.get("/api/saas/orgs", headers=owner).json()["data"][0]["id"]
    inv = c.post("/api/saas/invites", json={"email": "guest@g.test", "role": "viewer"}, headers=owner)
    assert inv.status_code == 201, inv.text
    tok = inv.json()["data"]["inviteToken"]
    acc = c.post("/api/saas/invites/accept", json={"inviteToken": tok}, headers=guest)
    assert acc.status_code in (200, 201), acc.text
    sw = c.post("/api/saas/orgs/switch", json={"tenantId": org_id}, headers=guest)
    assert sw.status_code == 200, sw.text
    gh = {"Authorization": f"Bearer {sw.json()['data']['token']}"}
    assert c.post("/api/settings/keys", json={"DEEPSEEK_API_KEY": "sk-guest-attempt"}, headers=gh).status_code == 403


def test_usage_is_filtered_per_tenant(env, tmp_path):
    import app as appmod
    import tenancy
    import usage_store
    from auth_context import set_current_user

    usage_store.init_usage(tmp_path)
    c = env
    a, b = _signup(c, "alice@a.test"), _signup(c, "bob@b.test")
    for hdr, tag in ((a, "alice-model"), (b, "bob-model")):
        tok = hdr["Authorization"].split()[1]
        set_current_user(tenancy.resolve_token(tok))
        usage_store.record_usage(provider="p", model=tag, kind="text", tokens_in=5)
    set_current_user(None)
    ra = c.get("/api/settings/usage", headers=a).text
    assert "alice-model" in ra and "bob-model" not in ra
    rb = c.get("/api/settings/usage", headers=b).text
    assert "bob-model" in rb and "alice-model" not in rb
    assert "alice-model" not in c.get("/api/settings/usage").text  # anonymous sees nothing


def test_password_reset_and_email_verification(env):
    import account_security

    c = env
    sent = []
    account_security.set_mailer(sent.append)
    try:
        a = _signup(c, "alice@a.test")
        old = a["Authorization"]
        # unknown email: same 200, nothing sent (no account enumeration)
        assert c.post("/api/saas/password/forgot", json={"email": "ghost@x.test"}).status_code == 200 and not sent
        assert c.post("/api/saas/password/forgot", json={"email": "alice@a.test"}).status_code == 200
        tok = sent[-1]["token"]
        assert sent[-1]["template"] == "password_reset" and sent[-1]["to"] == "alice@a.test"
        assert c.post("/api/saas/password/reset", json={"token": tok, "newPassword": "short"}).status_code == 400
        assert c.post("/api/saas/password/reset", json={"token": tok, "newPassword": "brand-new-password-1"}).status_code == 200
        assert c.post("/api/saas/password/reset", json={"token": tok, "newPassword": "another-password-2"}).status_code == 400  # single use
        assert c.get("/api/saas/orgs", headers={"Authorization": old}).status_code == 401  # old sessions revoked
        assert c.post("/api/saas/login", json={"email": "alice@a.test", "password": "brand-new-password-1"}).status_code == 200

        h = {"Authorization": "Bearer " + c.post("/api/saas/login", json={"email": "alice@a.test", "password": "brand-new-password-1"}).json()["data"]["token"]}
        assert c.post("/api/saas/email/send-verification", headers=h).json()["data"]["verified"] is False
        vtok = sent[-1]["token"]
        assert sent[-1]["template"] == "verify_email"
        assert c.post("/api/saas/email/verify", json={"token": "nope"}).status_code == 400
        assert c.post("/api/saas/email/verify", json={"token": vtok}).status_code == 200
        assert c.post("/api/saas/email/send-verification", headers=h).json()["data"]["verified"] is True
    finally:
        account_security.set_mailer(None)


def test_totp_two_factor_flow(env):
    import account_security as acc

    c = env
    h = _signup(c, "alice@a.test")
    r = c.post("/api/saas/2fa/enroll", headers=h).json()["data"]
    secret = r["secret"]
    assert r["otpauthUri"].startswith("otpauth://totp/")
    # RFC 6238 test vector (SHA1, secret "12345678901234567890", T=59 -> 94287082 -> last 6 digits)
    import base64
    assert acc._totp_at(base64.b32encode(b"12345678901234567890").decode(), 59) == "287082"
    # not active until confirmed: password-only login still works
    assert c.post("/api/saas/login", json={"email": "alice@a.test", "password": "correct-horse-battery"}).status_code == 200
    import time
    code = acc._totp_at(secret, time.time())
    assert c.post("/api/saas/2fa/confirm", json={"code": "000000"}, headers=h).status_code == 400
    assert c.post("/api/saas/2fa/confirm", json={"code": code}, headers=h).status_code == 200
    bad = c.post("/api/saas/login", json={"email": "alice@a.test", "password": "correct-horse-battery"})
    assert bad.status_code == 401 and bad.json().get("mfaRequired") is True
    ok = c.post("/api/saas/login", json={"email": "alice@a.test", "password": "correct-horse-battery", "code": acc._totp_at(secret, time.time())})
    assert ok.status_code == 200
    # a stolen session cannot switch 2FA off without password + code
    assert c.post("/api/saas/2fa/disable", json={"password": "correct-horse-battery", "code": "000000"}, headers=h).status_code == 403
    assert c.post("/api/saas/2fa/disable", json={"password": "correct-horse-battery", "code": acc._totp_at(secret, time.time())}, headers=h).status_code == 200


def test_admin_console_and_is_admin_flag(env, monkeypatch):
    c = env
    admin = _signup(c, "root@a.test")
    user = _signup(c, "alice@a.test")
    # not an admin yet: flag false, console closed
    assert c.get("/api/auth/me", headers=admin).json()["data"]["isAdmin"] is False
    assert c.get("/api/admin/overview", headers=admin).status_code == 403
    monkeypatch.setenv("STUDIO_PLATFORM_ADMINS", "root@a.test")
    assert c.get("/api/auth/me", headers=admin).json()["data"]["isAdmin"] is True
    assert c.get("/api/auth/me", headers=user).json()["data"]["isAdmin"] is False
    assert c.get("/api/admin/overview", headers=admin).status_code == 200
    assert c.get("/api/admin/overview", headers=user).status_code == 403
    assert c.get("/api/admin/audit").status_code == 401
    rows = c.get("/api/admin/users?q=alice", headers=admin).json()["users"]
    assert [u["email"] for u in rows] == ["alice@a.test"]


def test_legal_pages_are_public_and_localized(env):
    for loc in ("vi", "en"):
        r = env.get(f"/api/legal/privacy?locale={loc}")
        assert r.status_code == 200 and r.json()["sections"] and r.json()["ui"]["privacy_export"]


def test_soft_delete_hides_revokes_and_login_restores(env, monkeypatch):
    c = env
    import app as appmod

    a = _signup(c, "alice@a.test")
    r = c.post("/api/projects", json={"title": "mine", "brief": "x"}, headers=a)
    pid = r.json().get("id") or r.json().get("project", {}).get("id")
    assert c.post("/api/privacy/delete", json={"confirm": "DELETE"}, headers=a).status_code == 200
    # session revoked, project hidden and answers 404 even for its owner after re-login (still pending)
    assert c.get("/api/auth/me", headers=a).status_code == 401
    assert appmod.STORE.load(pid)["project"]["deletedAt"]
    # signing in again cancels the deletion
    r = c.post("/api/saas/login", json={"email": "alice@a.test", "password": "correct-horse-battery"})
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['data']['token']}"}
    assert c.get(f"/api/projects/{pid}", headers=h).status_code == 200
    assert not appmod.STORE.load(pid)["project"].get("deletedAt")


def test_admin_can_restore_and_purge_pending_deletions(env, monkeypatch):
    c = env
    root = _signup(c, "root@a.test")
    monkeypatch.setenv("STUDIO_PLATFORM_ADMINS", "root@a.test")
    bob = _signup(c, "bob@b.test")
    uid = c.get("/api/auth/me", headers=bob).json()["data"]["id"]
    c.post("/api/privacy/delete", json={"confirm": "DELETE"}, headers=bob)
    assert c.get("/api/admin/privacy/pending", headers=_signup(c, "carol@c.test")).status_code == 403
    pend = c.get("/api/admin/privacy/pending", headers=root).json()["pending"]
    assert [p["uid"] for p in pend] == [uid]
    assert c.post(f"/api/admin/privacy/{uid}/restore", headers=root).json()["restored"] is True
    c.post("/api/saas/login", json={"email": "bob@b.test", "password": "correct-horse-battery"})
    c.post("/api/privacy/delete", json={"confirm": "DELETE"}, headers={"Authorization": "Bearer " + c.post("/api/saas/login", json={"email": "bob@b.test", "password": "correct-horse-battery"}).json()["data"]["token"]})
    assert c.post(f"/api/admin/privacy/purge?uid={uid}", headers=root).json()["purged"] == 1
    assert c.get("/api/admin/privacy/pending", headers=root).json()["pending"] == []


def test_social_routes_are_per_user_and_validate_ownership(env):
    c = env
    a, b = _signup(c, "alice@a.test"), _signup(c, "bob@b.test")
    assert c.get("/api/social/accounts").status_code == 401
    r = c.get("/api/social/accounts", headers=a)
    assert r.status_code == 200 and r.json()["data"]["accounts"] == [] and r.json()["data"]["canConnect"] is True
    assert c.get("/api/social/connections", headers=a).status_code == 200  # old path kept
    # publishing to an account that is not yours looks exactly like a missing one
    r = c.post("/api/social/publish", json={"accountIds": ["nope"], "projectId": "", "videoPath": "x.mp4"}, headers=b)
    assert r.status_code == 404 and r.json()["error"] == "account_not_found"
    assert c.post("/api/social/publish", json={"accountIds": []}, headers=b).status_code == 400
    assert c.get("/api/social/jobs", headers=b).json()["data"]["jobs"] == []
    assert c.get("/api/social/notifications", headers=b).json()["data"]["unread"] == 0
    assert c.post("/api/social/notifications/read", headers=b).status_code == 200
    assert c.post("/api/social/jobs/zzz/retry", headers=b).status_code == 404
    assert c.delete("/api/social/accounts/zzz", headers=b).status_code == 404
    assert c.patch("/api/social/accounts/zzz", json={"autoPublish": True}, headers=b).status_code == 404


def test_storage_quota_follows_plan_and_admin_override(env, tmp_path, monkeypatch):
    import activity
    import metering
    import storage_quota
    import wallet

    c = env
    monkeypatch.setenv("STUDIO_PLATFORM_ADMINS", "root@thonit.test")
    monkeypatch.setenv("PROJECTS_ROOT", str(tmp_path))
    admin, a, b = _signup(c, "root@thonit.test"), _signup(c, "alice@a.test"), _signup(c, "bob@b.test")
    org = c.get("/api/saas/orgs", headers=a).json()["data"][0]["id"]
    upload = lambda h: c.post("/api/platform/assets/upload", json={"dataUrl": "data:text/plain;base64,aGk=", "filename": "x.txt"}, headers=h)
    quota = lambda h: c.get("/api/platform/assets", headers=h).json()["storage"]
    set_own = lambda v, h=admin: c.post(f"/api/admin/wallet/orgs/{org}/storage", json={"storageMb": v}, headers=h)

    assert quota(a) == {"usedBytes": 0, "limitMb": 500}  # the free plan's default
    assert set_own(0, a).status_code in (401, 403, 404)  # members cannot raise their own quota
    assert set_own(-5).status_code == 400 and set_own(True).status_code == 400

    r = c.post("/api/projects", json={"title": "big-film", "brief": "x"}, headers=a)
    pid = r.json().get("id") or r.json()["project"]["id"]
    media = tmp_path / pid / "media" / "videos"
    media.mkdir(parents=True, exist_ok=True)
    (media / "take.mp4").write_bytes(b"0" * (2 * storage_quota.MB))
    activity.flush()

    view = set_own(2).json()["storage"]
    assert view["overrideMb"] == 2 and view["planMb"] == 500 and view["usedBytes"] >= 2 * storage_quota.MB
    full = upload(a)
    assert full.status_code == 413, full.text
    assert upload(b).status_code == 200  # another workspace is not affected
    with pytest.raises(metering.MeteringError):
        metering._require_storage(org, "image")
    metering._require_storage(org, "text")

    assert set_own(0).json()["storage"]["limitMb"] == 0  # unlimited
    assert upload(a).status_code == 200
    assert set_own(None).json()["storage"]["limitMb"] == 500

    # An administrator changes the plan's quota: everyone who follows the plan gets it.
    pricing = c.get("/api/admin/pricing", headers=admin).json()
    for plan in pricing["plans"]:
        if plan["id"] == wallet.effective_plan(org):
            plan["storageMb"] = 1
    saved = c.post("/api/admin/pricing", json=pricing, headers=admin)
    assert saved.status_code == 200, saved.text
    assert quota(a)["limitMb"] == 1
    assert upload(a).status_code == 413

    assert c.delete(f"/api/projects/{pid}", headers=a).status_code == 200
    activity.flush()
    assert upload(a).status_code == 200  # deleting the film freed the space


def test_payment_screen_reports_waiting_review_and_paid(env):
    import bank_payments
    import wallet

    c = env
    a, b = _signup(c, "alice@a.test"), _signup(c, "bob@b.test")
    made = c.post("/api/wallet/topups", json={"amount": 100_000}, headers=a)
    assert made.status_code == 200, made.text
    topup = made.json()["topup"]
    state = lambda h=a: c.get(f"/api/wallet/topups/{topup['id']}", headers=h)
    assert state().json()["state"] == "waiting"
    assert state(b).status_code == 404  # someone else's request
    event = {"id": "FT00000000000077-abc", "direction": "in", "amount": 100_000, "balance": 1, "occurredAt": 1, "memo": topup["ref_code"],
             "code": topup["ref_code"], "balanceOk": True}
    assert bank_payments.receive(bank_payments.parse_event(event)) == "held"  # automatic approval is off
    assert state().json()["state"] == "review"
    wallet.decide_topup(topup["id"], True, "admin")
    paid = state().json()
    assert paid["state"] == "paid" and paid["balance"] == 100_000 and paid["qrUrl"] == ""
