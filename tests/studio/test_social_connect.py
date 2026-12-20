"""Social connect (studio/server/social_connect.py, token_vault.py -> secret_crypto) with a mock OAuth provider."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STUDIO_SERVER = ROOT / "studio" / "server"
if str(STUDIO_SERVER) not in sys.path:
    sys.path.insert(0, str(STUDIO_SERVER))

os.environ["STUDIO_SAAS_MODE"] = "1"
os.environ["STUDIO_SAAS_SECRET"] = "test-secret"
os.environ["STUDIO_SECRETS_KEY"] = "unit-test-master-key-0123456789"
os.environ["SOCIAL_MOCK_CLIENT_ID"] = "cid"
os.environ["SOCIAL_MOCK_CLIENT_SECRET"] = "csecret"
os.environ["SOCIAL_MOCK_REDIRECT_URI"] = "https://studio.test/api/social/callback/mock"

import social_connect as sc  # noqa: E402
import tenancy  # noqa: E402
import token_vault  # noqa: E402

PW = "correct-horse-battery"
PROVIDERS = {"mock": {
    "id": "mock", "label": "Mock", "authorizeUrl": "https://idp.test/auth", "tokenUrl": "https://idp.test/token",
    "revokeUrl": "https://idp.test/revoke", "scopes": ["a", "b"], "scopeSeparator": " ",
    "extraAuthParams": {"access_type": "offline"},
}}


class MockIdp(sc.Transport):
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.n = 0
        self.refresh_ok = True
        self.expires_in = 3600

    def post_form(self, url, data):
        self.calls.append((url, dict(data)))
        if url.endswith("/revoke"):
            return 200, {}
        if data["grant_type"] == "authorization_code":
            assert data["code"].startswith("good-code") and data["code_verifier"]
            self.n += 1
            acct = data["code"].split(":")[1] if ":" in data["code"] else "acct-1"
            return 200, {"access_token": f"AT{self.n}", "refresh_token": "RT1", "expires_in": self.expires_in,
                         "scope": "a b", "open_id": acct}
        if data["grant_type"] == "refresh_token":
            if not self.refresh_ok:
                return 400, {"error": "invalid_grant"}
            assert data["refresh_token"] == "RT1"
            self.n += 1
            return 200, {"access_token": f"AT{self.n}", "expires_in": 3600}  # no new refresh token
        return 400, {}


def _setup():
    tenancy.set_store(tenancy.MemoryStore())
    sc.set_store(sc.MemoryStore())
    sc.set_providers(PROVIDERS)
    idp = MockIdp()
    sc.set_transport(idp)
    return idp


def _signup(email):
    status, body = tenancy.register({"email": email, "password": PW, "name": email.split("@")[0]})
    assert status == 201, body
    return tenancy.resolve_token(body["data"]["token"])


def _connect(user, idp, code="good-code"):
    status, body = sc.start_authorize(user, "mock")
    assert status == 200, body
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(body["data"]["url"]).query))
    assert q["code_challenge_method"] == "S256" and q["state"] and q["code_challenge"] and q["access_type"] == "offline"
    return sc.handle_callback("mock", {"state": q["state"], "code": code}), q


def _accounts(user):
    return sc.list_status(user)[1]["data"]["accounts"]


def test_vault_roundtrip_and_binding():
    blob = token_vault.encrypt("secret-token", "t1|mock|c|access")
    assert "secret-token" not in blob
    assert token_vault.decrypt(blob, "t1|mock|c|access") == "secret-token"
    try:
        token_vault.decrypt(blob, "t2|mock|c|access")
        raise AssertionError("must fail")
    except token_vault.VaultError:
        pass
    tampered = blob[:-3] + ("AAA" if not blob.endswith("AAA") else "BBB")
    try:
        token_vault.decrypt(tampered, "t1|mock|c|access")
        raise AssertionError("must fail")
    except token_vault.VaultError:
        pass


def test_connect_flow_stores_encrypted_and_hides_tokens():
    idp = _setup()
    user = _signup("owner@a.test")
    outcome, _ = _connect(user, idp)
    assert outcome == "connected"
    (acc,) = _accounts(user)
    raw = sc.get_store().get_conn(acc["id"])
    assert raw["access_enc"].startswith("enc:") and "AT1" not in json.dumps(raw) and "RT1" not in json.dumps(raw)
    dumped = json.dumps(sc.list_status(user)[1])
    assert "AT1" not in dumped and "RT1" not in dumped and "enc:" not in dumped
    assert acc["status"] == "connected" and acc["accountId"] == "acct-1"
    assert sc.get_access_token(acc["id"]) == "AT1"


def test_one_user_can_link_unlimited_accounts_and_relinking_does_not_duplicate():
    idp = _setup()
    user = _signup("owner@a.test")
    for n in range(1, 8):
        assert _connect(user, idp, f"good-code:acct-{n}")[0] == "connected"
    assert len(_accounts(user)) == 7
    assert _connect(user, idp, "good-code:acct-3")[0] == "connected"  # same account again -> updated in place
    accs = _accounts(user)
    assert len(accs) == 7 and len({a["id"] for a in accs}) == 7
    tokens = {sc.get_access_token(a["id"]) for a in accs}
    assert len(tokens) == 7  # each account has its own token


def test_state_is_single_use_and_bound():
    idp = _setup()
    user = _signup("owner@a.test")
    outcome, q = _connect(user, idp)
    assert outcome == "connected"
    assert sc.handle_callback("mock", {"state": q["state"], "code": "good-code"}) == "invalid_state"
    assert sc.handle_callback("mock", {"state": "forged", "code": "good-code"}) == "invalid_state"
    _, body = sc.start_authorize(user, "mock")
    q2 = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(body["data"]["url"]).query))
    PROVIDERS["other"] = dict(PROVIDERS["mock"], id="other")
    try:
        assert sc.handle_callback("other", {"state": q2["state"], "code": "good-code"}) == "invalid_state"
    finally:
        del PROVIDERS["other"]


def test_expired_state_and_provider_denial():
    idp = _setup()
    user = _signup("owner@a.test")
    _, body = sc.start_authorize(user, "mock")
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(body["data"]["url"]).query))
    for rec in sc.get_store().states.values():
        rec["expires"] = time.time() - 1
    assert sc.handle_callback("mock", {"state": q["state"], "code": "good-code"}) == "invalid_state"
    _, body = sc.start_authorize(user, "mock")
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(body["data"]["url"]).query))
    assert sc.handle_callback("mock", {"state": q["state"], "error": "access_denied"}) == "denied"
    assert _accounts(user) == []


def test_refresh_when_expired_keeps_refresh_token():
    idp = _setup()
    user = _signup("owner@a.test")
    idp.expires_in = 10  # inside the refresh skew -> next use must refresh
    assert _connect(user, idp)[0] == "connected"
    cid = _accounts(user)[0]["id"]
    assert sc.get_access_token(cid) == "AT2"  # refreshed
    assert any(d.get("grant_type") == "refresh_token" for _, d in idp.calls)
    conn = sc.get_store().get_conn(cid)
    assert conn["status"] == "connected" and conn["refresh_enc"]  # old refresh token kept
    assert conn["expires_at"] > time.time() + 3000
    assert sc.get_access_token(cid) == "AT2"  # fresh: no second refresh
    assert sum(1 for _, d in idp.calls if d.get("grant_type") == "refresh_token") == 1


def test_refresh_failure_marks_needs_reauth():
    idp = _setup()
    user = _signup("owner@a.test")
    idp.expires_in = 10
    _connect(user, idp)
    cid = _accounts(user)[0]["id"]
    idp.refresh_ok = False
    assert sc.get_access_token(cid) is None
    assert _accounts(user)[0]["status"] == "needs_reauth"
    assert sc.get_access_token(cid) is None


def test_disconnect_revokes_tokens_and_deletes_only_that_account():
    idp = _setup()
    user = _signup("owner@a.test")
    _connect(user, idp, "good-code:acct-1")
    _connect(user, idp, "good-code:acct-2")
    first, second = _accounts(user)
    status, body = sc.disconnect(user, first["id"])
    assert status == 200 and body["data"]["revoked"] is True
    revoked = [d["token"] for url, d in idp.calls if url.endswith("/revoke")]
    assert revoked == ["AT1", "RT1"]
    assert sc.get_store().get_conn(first["id"]) is None and sc.get_access_token(first["id"]) is None
    assert [a["id"] for a in _accounts(user)] == [second["id"]]
    assert sc.disconnect(user, first["id"])[0] == 404


def test_accounts_are_private_to_their_user_even_inside_one_workspace():
    idp = _setup()
    owner = _signup("owner@a.test")
    _connect(owner, idp)
    acc = _accounts(owner)[0]
    # a teammate of the SAME workspace (member) sees nothing of the owner's accounts and cannot touch them
    member = dict(owner, id="someone-else", role="member")
    assert _accounts(member) == []
    assert sc.disconnect(member, acc["id"])[0] == 404
    assert sc.update_settings(member, acc["id"], {"autoPublish": True})[0] == 404
    # another workspace entirely
    other = _signup("b@b.test")
    assert _accounts(other) == [] and sc.disconnect(other, acc["id"])[0] == 404
    # a member can link THEIR OWN accounts; a viewer cannot
    assert sc.start_authorize(member, "mock")[0] == 200
    assert sc.start_authorize(dict(owner, id="v", role="viewer"), "mock")[0] == 403
    # ciphertext copied into another tenant must not decrypt there
    conn = sc.get_store().get_conn(acc["id"])
    sc.get_store().put_conn(dict(conn, tenant_id=other["tenantId"]))
    try:
        sc.get_access_token(acc["id"])
        raise AssertionError("must fail")
    except token_vault.VaultError:
        pass


def test_auto_publish_settings_are_validated():
    idp = _setup()
    user = _signup("owner@a.test")
    _connect(user, idp)
    cid = _accounts(user)[0]["id"]
    st, body = sc.update_settings(user, cid, {"autoPublish": True, "defaults": {"privacy": "bogus", "tags": ["a", "b"]}})
    assert st == 200 and body["data"]["autoPublish"] is True
    assert body["data"]["defaults"]["privacy"] == "private" and body["data"]["defaults"]["tags"] == ["a", "b"]


def test_unconfigured_and_unknown_provider():
    _setup()
    user = _signup("owner@a.test")
    assert sc.start_authorize(user, "nope")[0] == 404
    saved = os.environ.pop("SOCIAL_MOCK_CLIENT_SECRET")
    try:
        assert sc.start_authorize(user, "mock")[0] == 503
    finally:
        os.environ["SOCIAL_MOCK_CLIENT_SECRET"] = saved


def test_tokens_not_logged(caplog=None):
    import logging

    idp = _setup()
    user = _signup("owner@a.test")
    records: list[str] = []

    class H(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    h = H()
    sc.log.addHandler(h)
    sc.log.setLevel(logging.DEBUG)
    try:
        idp.expires_in = 10
        _connect(user, idp)
        idp.refresh_ok = False
        sc.get_access_token(_accounts(user)[0]["id"])
    finally:
        sc.log.removeHandler(h)
    assert records and not any(t in r for r in records for t in ("AT1", "RT1", "csecret"))
