"""security-compliance: encryption at rest, rate limit, CSRF/CORS, export/erase."""

from __future__ import annotations

import io
import time
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "studio" / "server"
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import secret_crypto as sc  # noqa: E402
from rate_limit import SlidingWindowLimiter, match_rule  # noqa: E402

KEY = "unit-test-master-key-0123456789"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("STUDIO_SECRETS_KEY", KEY)
    monkeypatch.delenv("STUDIO_SECRETS_KEY_PREVIOUS", raising=False)


# ---------- crypto ----------
@pytest.mark.parametrize("backend", ["default", "hmac"])
def test_roundtrip_and_no_plaintext(backend, monkeypatch):
    if backend == "hmac":
        monkeypatch.setattr(sc, "_AESGCM", None)
    enc = sc.encrypt_text("sk-very-secret", "byok")
    assert enc.startswith("enc:") and "sk-very-secret" not in enc
    assert sc.decrypt_text(enc, "byok") == "sk-very-secret"
    assert sc.encrypt_text("sk-very-secret", "byok") != enc  # random nonce


def test_context_binding_and_tamper(monkeypatch):
    monkeypatch.setattr(sc, "_AESGCM", None)
    enc = sc.encrypt_text("tok", "oauth:tiktok:t1")
    with pytest.raises(sc.SecretCryptoError):
        sc.decrypt_text(enc, "oauth:tiktok:t2")
    with pytest.raises(sc.SecretCryptoError):
        sc.decrypt_text(enc[:-4] + "AAAA", "oauth:tiktok:t1")


def test_gcm_context_binding():
    enc = sc.encrypt_text("tok", "a")
    with pytest.raises(sc.SecretCryptoError):
        sc.decrypt_text(enc, "b")


def test_key_rotation(monkeypatch):
    enc = sc.encrypt_text("tok")
    monkeypatch.setenv("STUDIO_SECRETS_KEY", "new-master-key-abcdefghijklmnop")
    with pytest.raises(sc.SecretCryptoError):
        sc.decrypt_text(enc)
    monkeypatch.setenv("STUDIO_SECRETS_KEY_PREVIOUS", KEY)
    assert sc.decrypt_text(enc) == "tok"
    assert sc.decrypt_text(sc.reencrypt_text(enc)) == "tok"
    monkeypatch.delenv("STUDIO_SECRETS_KEY_PREVIOUS")
    assert sc.decrypt_text(sc.reencrypt_text(sc.encrypt_text("x"))) == "x"


def test_no_key_modes(monkeypatch):
    monkeypatch.delenv("STUDIO_SECRETS_KEY")
    assert not sc.is_configured()
    assert sc.encrypt_text("plain") == "plain"  # legacy/dev passthrough
    with pytest.raises(sc.SecretCryptoError):
        sc.encrypt_text("plain", require=True)
    assert sc.decrypt_text("legacy-plaintext") == "legacy-plaintext"
    assert sc.decrypt_map({"a": "enc:gcm1:zzzz"}) == {}  # unreadable dropped, no crash


def test_no_hardcoded_key():
    src = (SERVER / "secret_crypto.py").read_text()
    assert "os.environ" in src and "STUDIO_SECRETS_KEY" in src


# ---------- settings_store integration ----------
def test_byok_encrypted_on_disk_and_readable(tmp_path):
    import settings_store as ss

    ss._projects_root = tmp_path
    ss._invalidate_cache()
    ss.save_secrets(tmp_path, {"DEEPSEEK_API_KEY": "sk-plain-123"}, user_id="u1")
    raw = (tmp_path / ".users" / "u1" / "secrets.json").read_text()
    assert "sk-plain-123" not in raw and "enc:" in raw
    assert ss._load_file(tmp_path / ".users" / "u1" / "secrets.json")["DEEPSEEK_API_KEY"] == "sk-plain-123"


def test_legacy_plaintext_file_still_loads(tmp_path):
    import settings_store as ss

    p = tmp_path / "s.json"
    p.write_text(json.dumps({"DEEPSEEK_API_KEY": "legacy-key"}))
    assert ss._load_file(p)["DEEPSEEK_API_KEY"] == "legacy-key"


# ---------- rate limit ----------
def test_sliding_window():
    t = [0.0]
    lim = SlidingWindowLimiter(clock=lambda: t[0])
    assert all(lim.hit("k", 3, 10)[0] for _ in range(3))
    ok, retry = lim.hit("k", 3, 10)
    assert not ok and retry >= 1
    assert lim.hit("other", 3, 10)[0]
    t[0] = 11
    assert lim.hit("k", 3, 10)[0]


def test_rules_from_config():
    assert match_rule("/api/auth/login", "POST")["id"] == "auth"
    assert match_rule("/api/privacy/export", "GET")["id"] == "privacy"
    assert match_rule("/api/health", "GET") is None
    assert match_rule("/", "GET") is None


# ---------- CSRF / CORS ----------
def test_cors_never_wildcard_with_credentials():
    from security_middleware import cors_kwargs

    assert cors_kwargs(["*"])["allow_credentials"] is False
    k = cors_kwargs(["https://app.example.com"])
    assert k["allow_credentials"] is True and k["allow_origins"] == ["https://app.example.com"]


def test_csrf_rules():
    from security_middleware import csrf_blocked

    allowed = ["https://app.example.com"]
    h = lambda **kw: {k.replace("_", "-"): v for k, v in kw.items()}  # noqa: E731
    assert not csrf_blocked("POST", h(authorization="Bearer x", origin="https://evil.com"), allowed)  # no cookie
    assert csrf_blocked("POST", h(cookie="s=1", origin="https://evil.com", host="app.example.com"), allowed)
    assert not csrf_blocked("POST", h(cookie="s=1", origin="https://app.example.com"), allowed)
    assert csrf_blocked("DELETE", h(cookie="s=1"), allowed)  # no provenance
    assert not csrf_blocked("GET", h(cookie="s=1", origin="https://evil.com"), allowed)


# ---------- HTTP layer ----------
@pytest.fixture()
def client(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from starlette.middleware.base import BaseHTTPMiddleware

    from auth_context import set_current_user
    import privacy_routes
    import rate_limit
    from security_middleware import install_security
    from store import ProjectStore

    rate_limit.LIMITER.reset()
    store = ProjectStore(tmp_path)
    app = FastAPI()

    class Fake(BaseHTTPMiddleware):  # stand-in for AuthContextMiddleware
        async def dispatch(self, request, call_next):
            uid = request.headers.get("x-test-user")
            set_current_user({"id": uid} if uid else None)
            try:
                return await call_next(request)
            finally:
                set_current_user(None)

    app.add_middleware(Fake)
    install_security(app, allowed_origins=["https://app.example.com"])
    app.include_router(privacy_routes.build_router(store, tmp_path))
    return TestClient(app), store, tmp_path


def test_headers_and_429(client):
    c, *_ = client
    r = c.get("/api/legal/privacy")
    assert r.status_code == 200 and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    codes = [c.get("/api/privacy/export").status_code for _ in range(8)]
    assert 429 in codes
    r = c.get("/api/privacy/export", headers={"x-studio-locale": "vi"})
    assert r.status_code == 429 and "Retry-After" in r.headers and "yêu cầu" in r.json()["error"]


def test_csrf_http(client):
    c, *_ = client
    r = c.post("/api/privacy/delete", headers={"cookie": "s=1", "origin": "https://evil.com"}, json={})
    assert r.status_code == 403


@pytest.mark.parametrize("loc", ["zh", "en", "vi"])
def test_legal_all_locales(client, loc):
    c, *_ = client
    for doc in ("terms", "privacy"):
        j = c.get(f"/api/legal/{doc}?locale={loc}").json()
        assert j["title"] and len(j["sections"]) >= 5 and j["ui"]["privacy_delete"]


def test_locale_packs_same_keys():
    packs = {l: json.loads((ROOT / "studio/config/locales" / f"security.{l}.json").read_text()) for l in ("zh", "en", "vi")}
    assert packs["zh"]["ui"].keys() == packs["en"]["ui"].keys() == packs["vi"]["ui"].keys()


# ---------- export / delete ----------
def _seed(store, tmp_path, uid, name):
    st = store.create_project(title=name, owner_id=uid)
    pid = st["project"]["id"]
    store.write_media(pid, "media/images/a.png", b"PNGDATA")
    return pid


def test_export_and_delete_user_data(client):
    c, store, tmp = client
    a1 = _seed(store, tmp, "alice", "A1")
    a2 = _seed(store, tmp, "alice", "A2")
    b1 = _seed(store, tmp, "bob", "B1")
    import settings_store as ss

    ss._projects_root = tmp
    ss._invalidate_cache()
    ss.save_secrets(tmp, {"DEEPSEEK_API_KEY": "sk-alice"}, user_id="alice")
    ss.save_secrets(tmp, {"DEEPSEEK_API_KEY": "sk-bob"}, user_id="bob")
    (tmp / ".users" / "alice" / "credits.json").write_text('{"balance": 5}')

    # export: only alice's data, never key values
    assert c.get("/api/privacy/export").status_code == 401
    r = c.get("/api/privacy/export", headers={"x-test-user": "alice"})
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert f"projects/{a1}/state.json" in names and f"projects/{a2}/state.json" in names
    assert f"projects/{a1}/media/images/a.png" in names
    assert not any(b1 in n for n in names)
    blob = b"".join(z.read(n) for n in names)
    assert b"sk-alice" not in blob and b"sk-bob" not in blob and b"DEEPSEEK_API_KEY" in blob

    # delete requires login + confirmation
    assert c.post("/api/privacy/delete", json={"confirm": "DELETE"}).status_code == 401
    assert c.post("/api/privacy/delete", headers={"x-test-user": "alice"}, json={}).status_code == 400
    assert store.load(a1) is not None

    r = c.post("/api/privacy/delete", headers={"x-test-user": "alice"}, json={"confirm": "DELETE"})
    assert r.status_code == 200 and len(r.json()["softDeleted"]["projects"]) == 2

    # soft delete: hidden but still on disk and restorable
    assert store.load(a1)["project"]["deletedAt"]
    assert (tmp / ".users" / "alice").exists()
    assert (tmp / ".studio_deletions.json").exists()
    import privacy_data

    assert privacy_data.restore_user_data(store, tmp, "alice") is True
    assert not store.load(a1)["project"].get("deletedAt") and not store.load(a1)["project"].get("hidden")
    assert privacy_data.restore_user_data(store, tmp, "alice") is False

    # after the retention window the purge is irreversible
    c.post("/api/privacy/delete", headers={"x-test-user": "alice"}, json={"confirm": "DELETE"})
    assert privacy_data.purge_due(store, tmp) == []  # window not over yet
    assert len(privacy_data.purge_due(store, tmp, now=time.time() + 31 * 86400)) == 1
    assert store.load(a1) is None and store.load(a2) is None
    assert not (tmp / a1).exists()
    assert not (tmp / ".users" / "alice").exists()
    # bob untouched
    assert store.load(b1) is not None
    assert "sk-bob" not in (tmp / ".users" / "bob" / "secrets.json").read_text()
    assert (tmp / ".users" / "bob" / "secrets.json").exists()
    # audit written without raw uid
    audit = (tmp / ".studio_privacy_audit.jsonl").read_text()
    assert "user_data_soft_deleted" in audit and "user_data_purged" in audit and "alice" not in audit
