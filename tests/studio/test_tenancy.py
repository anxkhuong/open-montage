"""SaaS accounts + tenant isolation (studio/server/tenancy.py, store.py)."""

from __future__ import annotations

import contextvars
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STUDIO_SERVER = ROOT / "studio" / "server"
if str(STUDIO_SERVER) not in sys.path:
    sys.path.insert(0, str(STUDIO_SERVER))

os.environ["STUDIO_SAAS_MODE"] = "1"
os.environ["STUDIO_SAAS_SECRET"] = "test-secret"

import tenancy  # noqa: E402
from auth_context import set_current_user  # noqa: E402

PW = "correct-horse-battery"


def _fresh() -> None:
    """MemoryStore by default; PgStore when TEST_DATABASE_URL is set (run the same suite on Postgres)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        tenancy.set_store(tenancy.MemoryStore())
        return
    os.environ["DATABASE_URL"] = url
    import pg_backend

    pg_backend.init_schema()
    store = tenancy.PgStore()
    with store._pg.connection() as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE saas_totp, saas_account_tokens, saas_verified_emails, saas_login_failures, saas_invites, saas_members, saas_orgs, saas_users CASCADE")
    tenancy.set_store(store)


def _signup(email: str, name: str = "") -> dict:
    status, body = tenancy.register({"email": email, "password": PW, "name": name or email.split("@")[0]})
    assert status == 201, body
    return body["data"]


def _user(token: str) -> dict:
    u = tenancy.resolve_token(token)
    assert u
    return u


def test_register_login_and_me():
    _fresh()
    s = _signup("a@example.com")
    assert s["role"] == "owner" and s["tenantId"]
    assert tenancy.register({"email": "A@example.com", "password": PW})[0] == 409  # case-insensitive
    status, body = tenancy.login({"email": "a@example.com", "password": PW})
    assert status == 200 and body["data"]["tenantId"] == s["tenantId"]
    assert tenancy.me(body["data"]["token"])[0] == 200


def test_weak_password_and_bad_email_rejected():
    _fresh()
    assert tenancy.register({"email": "x@example.com", "password": "short"})[0] == 400
    assert tenancy.register({"email": "not-an-email", "password": PW})[0] == 400


def test_wrong_password_and_lockout():
    _fresh()
    _signup("a@example.com")
    for _ in range(tenancy.MAX_FAILED_LOGINS):
        assert tenancy.login({"email": "a@example.com", "password": "wrong-password"})[0] == 401
    # Locked even with the right password until the window passes.
    assert tenancy.login({"email": "a@example.com", "password": PW})[0] == 429


def test_unknown_email_looks_like_wrong_password():
    _fresh()
    assert tenancy.login({"email": "ghost@example.com", "password": PW}) == (
        401, {"ok": False, "error": "invalid email or password"})


def test_tampered_and_expired_tokens_rejected():
    _fresh()
    s = _signup("a@example.com")
    tok = s["token"]
    assert tenancy.resolve_token(tok)
    assert tenancy.resolve_token(tok[:-2] + ("aa" if not tok.endswith("aa") else "bb")) is None
    store = tenancy.get_store()
    user = store.get_user(s["userId"])
    expired = tenancy.issue_token(user, s["tenantId"], ttl=-10)
    assert tenancy.resolve_token(expired) is None
    assert tenancy.resolve_token("omsaas.garbage") is None


def test_token_for_other_tenant_requires_membership():
    _fresh()
    a, b = _signup("a@example.com"), _signup("b@example.com")
    store = tenancy.get_store()
    forged = tenancy.issue_token(store.get_user(a["userId"]), b["tenantId"])  # a is not a member of b's org
    assert tenancy.resolve_token(forged) is None
    assert tenancy.switch_org(_user(a["token"]), {"tenantId": b["tenantId"]})[0] == 404


def test_logout_and_password_change_revoke_sessions():
    _fresh()
    s = _signup("a@example.com")
    tenancy.logout(s["token"])
    assert tenancy.resolve_token(s["token"]) is None
    status, body = tenancy.login({"email": "a@example.com", "password": PW})
    old = body["data"]["token"]
    st, nb = tenancy.change_password(old, {"currentPassword": PW, "newPassword": "another-long-password"})
    assert st == 200 and tenancy.resolve_token(old) is None and tenancy.resolve_token(nb["data"]["token"])
    assert tenancy.login({"email": "a@example.com", "password": PW})[0] == 401


def test_invite_flow_roles_and_single_use():
    _fresh()
    owner, guest = _signup("o@example.com"), _signup("g@example.com")
    ou = _user(owner["token"])
    st, inv = tenancy.invite(ou, {"email": "g@example.com", "role": "viewer"})
    assert st == 201
    raw = inv["data"]["inviteToken"]
    store = tenancy.get_store()
    if hasattr(store, "invites"):
        dump = str(store.invites)
    else:  # PgStore
        with store._pg.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM saas_invites")
            dump = str(cur.fetchall())
    assert raw not in dump  # only the hash is stored
    # Wrong person cannot accept (and the failed attempt does not burn the invite for the right one? it does consume:
    # a stolen token is single-use either way).
    st, acc = tenancy.accept_invite(guest["token"], {"inviteToken": raw})
    assert st == 200 and acc["data"]["role"] == "viewer" and acc["data"]["tenantId"] == owner["tenantId"]
    assert tenancy.accept_invite(guest["token"], {"inviteToken": raw})[0] == 400  # single use
    members = tenancy.list_members(ou)[1]["data"]
    assert {m["role"] for m in members} == {"owner", "viewer"}


def test_invite_for_other_email_denied_and_admin_only_by_owner():
    _fresh()
    owner, eve = _signup("o@example.com"), _signup("eve@example.com")
    ou = _user(owner["token"])
    raw = tenancy.invite(ou, {"email": "g@example.com", "role": "member"})[1]["data"]["inviteToken"]
    assert tenancy.accept_invite(eve["token"], {"inviteToken": raw})[0] == 400  # review: was 403 and burned the invite
    assert tenancy.invite(ou, {"email": "x@example.com", "role": "owner"})[0] == 400
    # make an admin; admin cannot invite admins
    raw = tenancy.invite(ou, {"email": "eve@example.com", "role": "admin"})[1]["data"]["inviteToken"]
    tok = tenancy.accept_invite(eve["token"], {"inviteToken": raw})[1]["data"]["token"]
    admin = _user(tok)
    assert admin["role"] == "admin"
    assert tenancy.invite(admin, {"email": "y@example.com", "role": "admin"})[0] == 403
    assert tenancy.invite(admin, {"email": "y@example.com", "role": "member"})[0] == 201


def test_member_cannot_manage_and_last_owner_protected():
    _fresh()
    owner, m = _signup("o@example.com"), _signup("m@example.com")
    ou = _user(owner["token"])
    raw = tenancy.invite(ou, {"email": "m@example.com", "role": "member"})[1]["data"]["inviteToken"]
    mu = _user(tenancy.accept_invite(m["token"], {"inviteToken": raw})[1]["data"]["token"])
    assert tenancy.invite(mu, {"email": "z@example.com", "role": "member"})[0] == 403
    assert tenancy.set_role(mu, ou["id"], "viewer")[0] == 403
    assert tenancy.remove_member(mu, ou["id"])[0] == 403
    assert tenancy.set_role(ou, ou["id"], "member")[0] == 409  # last owner
    assert tenancy.remove_member(ou, ou["id"])[0] == 409


def test_removed_member_loses_access_immediately():
    _fresh()
    owner, m = _signup("o@example.com"), _signup("m@example.com")
    ou = _user(owner["token"])
    raw = tenancy.invite(ou, {"email": "m@example.com", "role": "member"})[1]["data"]["inviteToken"]
    tok = tenancy.accept_invite(m["token"], {"inviteToken": raw})[1]["data"]["token"]
    assert tenancy.resolve_token(tok)
    assert tenancy.remove_member(ou, m["userId"])[0] == 200
    assert tenancy.resolve_token(tok) is None


def test_project_access_rules():
    _fresh()
    a, b = _signup("a@example.com"), _signup("b@example.com")
    ua, ub = _user(a["token"]), _user(b["token"])
    proj = {"tenantId": a["tenantId"], "ownerId": ua["id"]}
    assert tenancy.check_project_access(ua, proj, write=True, is_public=False) is None
    assert tenancy.check_project_access(ub, proj, write=False, is_public=False)[0] == 404
    assert tenancy.check_project_access(ub, proj, write=False, is_public=True)[0] == 404  # public flag doesn't bypass tenancy
    viewer = {**ua, "role": "viewer"}
    assert tenancy.check_project_access(viewer, proj, write=False, is_public=False) is None
    assert tenancy.check_project_access(viewer, proj, write=True, is_public=False)[0] == 403
    legacy = {"ownerId": "someone-else"}
    assert tenancy.check_project_access(ua, legacy, write=False, is_public=False)[0] == 404
    assert tenancy.check_project_access(ua, legacy, write=False, is_public=True) is None
    assert tenancy.check_project_access(ua, legacy, write=True, is_public=True)[0] == 404
    assert tenancy.check_project_access({"id": "demo"}, proj, write=True, is_public=False) is None  # non-SaaS untouched


def test_store_project_listing_isolated_between_tenants():
    from store import ProjectStore

    _fresh()
    a, b = _signup("a@example.com"), _signup("b@example.com")
    with tempfile.TemporaryDirectory() as tmp:
        store = ProjectStore(Path(tmp))

        def as_user(tok: str, fn):
            def run():
                set_current_user(_user(tok))
                return fn()
            return contextvars.copy_context().run(run)

        pa = as_user(a["token"], lambda: store.create_project(title="Alpha"))["project"]
        pb = as_user(b["token"], lambda: store.create_project(title="Beta"))["project"]
        assert pa["tenantId"] == a["tenantId"] and pb["tenantId"] == b["tenantId"]
        seen_a = [p["id"] for p in as_user(a["token"], store.list_items)]
        seen_b = [p["id"] for p in as_user(b["token"], store.list_items)]
        assert pa["id"] in seen_a and pb["id"] not in seen_a
        assert pb["id"] in seen_b and pa["id"] not in seen_b
        # Teammate with a different user id still sees the tenant's project (ownerId != uid).
        raw = tenancy.invite(_user(a["token"]), {"email": "b@example.com", "role": "member"})[1]["data"]["inviteToken"]
        tok = tenancy.accept_invite(b["token"], {"inviteToken": raw})[1]["data"]["token"]
        seen_shared = [p["id"] for p in as_user(tok, store.list_items)]
        assert pa["id"] in seen_shared and pb["id"] not in seen_shared  # active tenant is A now


def test_register_is_atomic_and_lockout_is_shared_across_store_instances():
    _fresh()
    s1 = _signup("atomic@example.com")
    assert tenancy.register({"email": "atomic@example.com", "password": PW})[0] == 409
    assert tenancy.get_store().list_user_orgs(_user(s1["token"])["id"])  # always has a workspace
    for _ in range(tenancy.MAX_FAILED_LOGINS):
        tenancy.login({"email": "atomic@example.com", "password": "wrong-password-1"})
    # a second "replica" sees the same lockout when the store is shared (Postgres); memory is per process
    if os.environ.get("TEST_DATABASE_URL"):
        tenancy._failed_logins.clear()  # simulate a different process: no local state
    assert tenancy.login({"email": "atomic@example.com", "password": PW})[0] == 429
