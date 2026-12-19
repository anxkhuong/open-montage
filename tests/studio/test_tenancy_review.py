"""Adversarial tenant-isolation tests added by the auth-tenancy review."""

from __future__ import annotations

import contextvars
import os
import sys
import tempfile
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
    tenancy.set_store(tenancy.MemoryStore())


def _signup(email: str) -> dict:
    status, body = tenancy.register({"email": email, "password": PW, "name": email.split("@")[0]})
    assert status == 201, body
    return body["data"]


def _user(token: str) -> dict:
    u = tenancy.resolve_token(token)
    assert u
    return u


def _join(owner_user: dict, guest: dict, role: str) -> dict:
    raw = tenancy.invite(owner_user, {"email": guest["email"], "role": role})[1]["data"]["inviteToken"]
    return _user(tenancy.accept_invite(guest["token"], {"inviteToken": raw})[1]["data"]["token"])


def test_wrong_user_cannot_burn_someone_elses_invite():
    _fresh()
    owner, eve, guest = _signup("o@example.com"), _signup("eve@example.com"), _signup("g@example.com")
    raw = tenancy.invite(_user(owner["token"]), {"email": "g@example.com", "role": "member"})[1]["data"]["inviteToken"]
    assert tenancy.accept_invite(eve["token"], {"inviteToken": raw})[0] == 400
    assert tenancy.accept_invite(guest["token"], {"inviteToken": raw})[0] == 200  # still valid for its owner


def test_admin_cannot_escalate_or_touch_other_admins():
    _fresh()
    owner, a1, a2, m = (_signup(f"{n}@example.com") for n in ("o", "a1", "a2", "m"))
    ou = _user(owner["token"])
    adm1, adm2 = _join(ou, a1, "admin"), _join(ou, a2, "admin")
    mem = _join(ou, m, "member")
    assert tenancy.set_role(adm1, mem["id"], "admin")[0] == 403  # member -> admin only by an owner
    assert tenancy.set_role(adm1, adm2["id"], "viewer")[0] == 403  # demote a peer admin
    assert tenancy.set_role(adm1, ou["id"], "viewer")[0] == 403
    assert tenancy.set_role(ou, mem["id"], "admin")[0] == 200  # owner may
    assert tenancy.set_role(adm1, mem["id"], "viewer")[0] == 403  # member is admin now


def test_cross_tenant_membership_management_is_impossible():
    _fresh()
    a, b = _signup("a@example.com"), _signup("b@example.com")
    ua, ub = _user(a["token"]), _user(b["token"])
    assert tenancy.set_role(ua, ub["id"], "viewer")[0] == 404  # b is not in a's workspace
    assert tenancy.remove_member(ua, ub["id"])[0] == 404
    assert tenancy.switch_org(ua, {"tenantId": b["tenantId"]})[0] == 404


def test_forged_and_tampered_tokens_rejected():
    _fresh()
    a, b = _signup("a@example.com"), _signup("b@example.com")
    tok = a["token"]
    part, sig = tok[len(tenancy.TOKEN_PREFIX):].rsplit(".", 1)
    import json
    payload = json.loads(tenancy._unb64(part))
    payload["tid"] = b["tenantId"]  # try to jump to b's tenant
    forged = f"{tenancy.TOKEN_PREFIX}{tenancy._b64(json.dumps(payload).encode())}.{sig}"
    assert tenancy.resolve_token(forged) is None
    assert tenancy.resolve_token(tenancy.TOKEN_PREFIX + "x.y") is None
    # valid signature but for a tenant the user does not belong to
    ua = _user(a["token"])
    store = tenancy.get_store()
    crossed = tenancy.issue_token(store.get_user(ua["id"]), b["tenantId"])
    assert tenancy.resolve_token(crossed) is None


def test_password_change_cannot_be_bruteforced_with_stolen_session():
    _fresh()
    a = _signup("a@example.com")
    for _ in range(tenancy.MAX_FAILED_LOGINS):
        assert tenancy.change_password(a["token"], {"currentPassword": "wrong-wrong-1", "newPassword": "n" * 12})[0] == 403
    assert tenancy.change_password(a["token"], {"currentPassword": PW, "newPassword": "n" * 12})[0] == 429


def test_failed_login_tracker_is_bounded():
    _fresh()
    for i in range(tenancy.MAX_TRACKED_FAILURES + 50):
        tenancy._note_failure(f"x{i}@example.com")
    assert len(tenancy._failed_logins) <= tenancy.MAX_TRACKED_FAILURES


def test_anonymous_listing_hides_tenant_projects_in_saas_mode():
    from store import ProjectStore

    _fresh()
    a = _signup("a@example.com")
    with tempfile.TemporaryDirectory() as tmp:
        store = ProjectStore(Path(tmp))

        def as_user(user, fn):
            def run():
                set_current_user(user)
                return fn()
            return contextvars.copy_context().run(run)

        mine = as_user(_user(a["token"]), lambda: store.create_project(title="Secret"))["project"]
        pub = as_user(_user(a["token"]), lambda: store.create_project(title="Showcase"))["project"]
        state = store.load(pub["id"])
        state["project"]["public"] = True
        store.save(state)
        anon = [p["id"] for p in as_user(None, store.list_items)]
        assert mine["id"] not in anon  # was leaked via /api/platform/assets and /exports
        assert pub["id"] in anon  # explicitly published projects stay browsable


def test_media_requires_tenant_membership_or_signed_token():
    _fresh()
    a, b = _signup("a@example.com"), _signup("b@example.com")
    ua, ub = _user(a["token"]), _user(b["token"])
    proj = {"id": "alpha", "tenantId": a["tenantId"], "ownerId": ua["id"]}
    assert tenancy.media_access(None, proj, "alpha", None) is False  # anonymous: was open
    assert tenancy.media_access(ub, proj, "alpha", None) is False  # other tenant
    assert tenancy.media_access(ua, proj, "alpha", None) is True
    mt = tenancy.sign_media("alpha")
    assert tenancy.media_access(None, proj, "alpha", mt) is True  # <img src=...?mt=...>
    assert tenancy.media_access(None, proj, "beta", mt) is False  # token is bound to one project
    assert tenancy.verify_media("alpha", mt[:-1] + ("0" if mt[-1] != "0" else "1")) is False
    assert tenancy.verify_media("alpha", tenancy.sign_media("alpha", ttl=-5)) is False  # expired
    assert tenancy.verify_media("alpha", "garbage") is False
    # legacy / seed / published content stays public
    assert tenancy.media_access(None, {"ownerId": "demo"}, "welcome", None) is True
    assert tenancy.media_access(None, {**proj, "public": True}, "alpha", None) is True


def test_legacy_tokens_disabled_in_saas_mode_unless_opted_in():
    assert tenancy.enabled() and tenancy.legacy_auth_allowed() is False
    os.environ["STUDIO_SAAS_ALLOW_LEGACY_AUTH"] = "1"
    try:
        assert tenancy.legacy_auth_allowed() is True
    finally:
        del os.environ["STUDIO_SAAS_ALLOW_LEGACY_AUTH"]
    import ast
    src = (STUDIO_SERVER / "app.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "_resolve_user")
    assert "legacy_auth_allowed" in ast.get_source_segment(src, fn)
