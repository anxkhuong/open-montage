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
    assert c.get("/api/settings/usage", headers=a).status_code == 403
    assert c.post("/api/settings/jobs/purge-satisfied-stills", headers=a).status_code == 403
    r = c.post("/api/platform/assets/upload", json={"dataUrl": "data:text/plain;base64,aGk=", "filename": "x.txt"}, headers=a)
    assert r.status_code == 403
