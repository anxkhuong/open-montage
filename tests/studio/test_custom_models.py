"""Per-workspace custom LLM models: isolation, SSRF guard, routing."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "studio" / "server"))

import custom_models as cm  # noqa: E402
from tests.studio.test_saas_http import _signup, env  # noqa: E402,F401


def _public_dns(monkeypatch, ip="93.184.216.34"):
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kw: [(2, 1, 6, "", (ip, 443))])


@pytest.mark.parametrize(
    "url,code",
    [
        ("", "base_required"),
        ("ftp://x.example.com/v1", "base_invalid"),
        ("http://x.example.com/v1", "base_https_required"),
        ("https://user:pw@x.example.com/v1", "base_invalid"),
        ("https://127.0.0.1/v1", "base_private"),
        ("https://169.254.169.254/latest", "base_private"),
        ("https://10.0.0.5/v1", "base_private"),
        ("https://[::1]/v1", "base_private"),
    ],
)
def test_base_url_rejects_unsafe(url, code):
    with pytest.raises(cm.ModelError) as e:
        cm.validate_base_url(url)
    assert e.value.code == code


def test_hostname_resolving_to_private_is_blocked(monkeypatch):
    _public_dns(monkeypatch, "192.168.1.10")
    with pytest.raises(cm.ModelError) as e:
        cm.validate_base_url("https://sneaky.example.com/v1")
    assert e.value.code == "base_private"


def test_public_host_accepted(monkeypatch):
    _public_dns(monkeypatch)
    assert cm.validate_base_url("https://api.example.com/v1/") == "https://api.example.com/v1"


def test_models_are_per_workspace_and_keys_are_masked(env, monkeypatch):
    _public_dns(monkeypatch)
    c = env
    a, b = _signup(c, "alice@a.test"), _signup(c, "bob@b.test")
    r = c.post("/api/settings/models", headers=a, json={
        "label": "My GPT", "kind": "openai", "baseUrl": "https://api.example.com/v1",
        "model": "gpt-x", "apiKey": "sk-secret-1234567890"})
    assert r.status_code == 200, r.text
    m = r.json()["model"]
    assert m["id"] == "user:my-gpt" and "apiKey" not in m
    assert "secret" not in r.text
    assert [x["id"] for x in c.get("/api/settings/models", headers=a).json()["models"]] == ["user:my-gpt"]
    assert c.get("/api/settings/models", headers=b).json()["models"] == []
    assert c.delete("/api/settings/models/user:my-gpt", headers=b).status_code == 404
    assert c.delete("/api/settings/models/user:my-gpt", headers=a).status_code == 200
    assert c.get("/api/settings/models", headers=a).json()["models"] == []


def test_bad_inputs_return_error_keys(env, monkeypatch):
    _public_dns(monkeypatch)
    h = _signup(env, "carol@c.test")
    r = env.post("/api/settings/models", headers=h, json={
        "kind": "openai", "baseUrl": "https://127.0.0.1/v1", "model": "m", "apiKey": "k"})
    assert r.status_code == 400 and r.json()["errorKey"] == "model_base_private"
    r = env.post("/api/settings/models", headers=h, json={
        "kind": "openai", "baseUrl": "https://api.example.com/v1", "model": "m"})
    assert r.json()["errorKey"] == "model_key_required"


def test_user_model_is_tried_first_and_pinnable(env, monkeypatch):
    _public_dns(monkeypatch)
    h = _signup(env, "dave@d.test")
    env.post("/api/settings/models", headers=h, json={
        "label": "Mine", "kind": "anthropic", "baseUrl": "https://api.example.com",
        "model": "m1", "apiKey": "k-1234567890"})
    # Route inside the same request scope: use the test hook through the API test endpoint.
    import providers.llm_transports as t

    seen = {}

    class Fake:
        returns_parsed = False

        def complete(self, **kw):
            seen.update(kw)
            return "OK"

    monkeypatch.setattr(t, "transport_for", lambda kind: Fake())
    r = env.post("/api/settings/models/test", headers=h, json={"id": "user:mine"})
    assert r.json() == {"ok": True, "reply": "OK"}
    assert seen["base"] == "https://api.example.com" and seen["key"] == "k-1234567890"


def test_llm_router_puts_user_models_first_and_pins(monkeypatch):
    from providers import llm

    metas = [cm.as_provider_meta({"id": "user:a", "kind": "openai", "baseUrl": "https://x.example.com/v1",
                                  "model": "m", "apiKey": "k-1234567890"})]
    monkeypatch.setattr(cm, "provider_metas", lambda: metas)
    monkeypatch.setattr(llm, "_secret", lambda name, default="": "free" if name == "LLM_PROVIDER" else default)
    assert llm.provider_candidates()[0]["id"] == "user:a"
    monkeypatch.setattr(llm, "_secret", lambda name, default="": "user:a" if name == "LLM_PROVIDER" else default)
    assert [m["id"] for m in llm.provider_candidates()] == ["user:a"]
    monkeypatch.setattr(cm, "validate_base_url", lambda u, **k: u)
    assert llm._prepare_provider_endpoint(metas[0]) == ("user:a", "k-1234567890", "https://x.example.com/v1", "m")


# --- admin console entry point --------------------------------------------------


def test_admin_path_marker_and_ip_gate(env, monkeypatch):
    import app as appmod

    if not (appmod.DIST_DIR / "index.html").is_file():
        pytest.skip("UI not built")
    c = env
    monkeypatch.delenv("STUDIO_ADMIN_PATH", raising=False)
    monkeypatch.delenv("STUDIO_ADMIN_ALLOWED_IPS", raising=False)
    r = c.get("/admin")
    assert r.status_code == 200 and 'name="om-admin-console"' in r.text
    assert 'om-admin-console' not in c.get("/").text and 'om-admin-console' not in c.get("/somewhere").text
    monkeypatch.setenv("STUDIO_ADMIN_PATH", "/console-xyz")
    assert 'om-admin-console' in c.get("/console-xyz").text
    assert 'om-admin-console' not in c.get("/admin").text
    monkeypatch.setenv("STUDIO_ADMIN_ALLOWED_IPS", "203.0.113.0/24")
    assert c.get("/console-xyz").status_code == 404
    assert c.get("/api/admin/overview").status_code == 404
    monkeypatch.setenv("STUDIO_ADMIN_ALLOWED_IPS", "testclient,10.0.0.0/8")
    assert c.get("/console-xyz").status_code == 404  # 'testclient' is not an IP -> denied


def test_admin_is_not_in_the_public_nav():
    import yaml

    nav = yaml.safe_load((Path(__file__).resolve().parents[2] / "studio/config/platform.yaml").read_text())["nav"]
    assert "admin" not in [n["id"] for n in nav]
