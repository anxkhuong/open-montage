"""Regression tests for the security fixes: ops token, SSRF, file paths, uploaded markup."""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_saas_http import _signup, env  # noqa: E402,F401 - fixture


def _project(c, headers):
    r = c.post("/api/projects", json={"title": "p", "brief": "x"}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json().get("id") or r.json()["project"]["id"]


def test_no_built_in_operations_token(env, monkeypatch):  # noqa: F811
    monkeypatch.delenv("STUDIO_OPS_TOKEN", raising=False)
    monkeypatch.delenv("STUDIO_DEMO_SECRET", raising=False)
    h = {"X-Studio-Ops-Token": "openmontage-demo-local"}
    assert env.post("/api/settings/keys", json={"DEEPSEEK_API_KEY": "sk-x"}, headers=h).status_code == 401
    user = _signup(env, "eve@e.test")
    assert env.get("/api/ops/stats", headers={**user, **h}).status_code == 403
    monkeypatch.setenv("STUDIO_OPS_TOKEN", "a-long-configured-token")
    good = {**user, "X-Studio-Ops-Token": "a-long-configured-token"}
    assert env.get("/api/ops/stats", headers=good).status_code == 200


@pytest.mark.parametrize("url", [
    "https://evilpinimg.com/a.jpg",
    "https://pinimg.com.attacker.test/a.jpg",
    "https://i.pinimg.com@127.0.0.1/a.jpg",
    "https://127.0.0.1\\@i.pinimg.com/a.jpg",
    "https://i.pinimg.com:8443/a.jpg",
    "http://i.pinimg.com/a.jpg",
    "file:///etc/passwd",
])
def test_remote_image_refuses_other_hosts(url):
    import pinterest_feed

    with pytest.raises(ValueError):
        pinterest_feed.fetch_remote_image(url)


def test_remote_image_redirects_are_checked():
    import pinterest_feed

    handler = pinterest_feed._ImageRedirects()
    with pytest.raises(ValueError):
        handler.redirect_request(None, None, 302, "Found", {}, "http://169.254.169.254/latest/meta-data/")


def test_paths_stay_inside_their_folder(tmp_path):
    from safe_paths import image_ext, inside

    (tmp_path / "p").mkdir()
    (tmp_path / "outside").write_text("secret")
    (tmp_path / "p" / "link").symlink_to(tmp_path / "outside")
    for bad in ("/proc/self/environ", "../outside", "link", "", "."):
        assert inside(tmp_path / "p", bad) is None, bad
    assert inside(tmp_path / "p", "media/a.png")
    assert image_ext("html") == "png" and image_ext("svg") == "png" and image_ext(".JPG") == "jpg"


def test_browser_cannot_set_file_references_or_extensions(env, tmp_path):  # noqa: F811
    a = _signup(env, "alice@a.test")
    pid = _project(env, a)
    body = {"kind": "scene", "name": "s", "description": "a room", "metadata": {"identityLockPath": "/proc/self/environ", "tone": "warm"}}
    r = env.post(f"/api/projects/{pid}/entities", json=body, headers=a)
    assert r.status_code == 200, r.text
    ent = r.json()["entity"]
    assert ent["metadata"] == {"tone": "warm"}
    upload = {"action": "upload", "entityId": ent["id"], "ext": "html",
              "dataUrl": base64.b64encode(b"<script>alert(1)</script>").decode()}
    r = env.post(f"/api/projects/{pid}/entities", json=upload, headers=a)
    assert r.status_code == 200, r.text
    assert r.json()["image"]["path"].endswith(".png")


def test_export_refuses_an_unknown_episode(env):  # noqa: F811
    a = _signup(env, "alice@a.test")
    pid = _project(env, a)
    r = env.post(f"/api/projects/{pid}/edits", json={"action": "save", "episodeId": "../../../x", "clips": []}, headers=a)
    assert r.status_code == 404, r.text


def test_markup_stored_as_media_is_sandboxed(env, tmp_path):  # noqa: F811
    a = _signup(env, "alice@a.test")
    pid = _project(env, a)
    (tmp_path / pid / "media").mkdir(parents=True, exist_ok=True)
    for name in ("x.svg", "x.html"):
        (tmp_path / pid / "media" / name).write_text("<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>")
        got = env.get(f"/api/media/{pid}/media/{name}", headers=a)
        assert got.status_code == 200, got.text
        assert got.headers["content-security-policy"].startswith("sandbox"), name


def test_shared_skill_belongs_to_its_author(env):  # noqa: F811
    a, b = _signup(env, "alice@a.test"), _signup(env, "bob@b.test")
    body = {"id": "community-shared", "title": "t", "prompt": "mine"}
    assert env.post("/api/platform/skills/community", json=body, headers=a).status_code == 200
    assert env.post("/api/platform/skills/community", json={**body, "prompt": "theirs"}, headers=b).status_code == 403
    assert env.post("/api/platform/skills/community", json={**body, "prompt": "new"}, headers=a).status_code == 200


def test_forwarded_address_is_the_one_the_proxy_added():
    from rate_limit import client_key

    assert client_key({"x-forwarded-for": "1.1.1.1, 2.2.2.2"}, "10.0.0.1", trust_proxy=True) == "ip:2.2.2.2"
