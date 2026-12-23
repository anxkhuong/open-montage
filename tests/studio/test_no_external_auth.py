"""Sign-in is local only: no route forwards credentials or tokens to another service."""

from pathlib import Path

SERVER = Path(__file__).resolve().parents[2] / "studio" / "server"


def test_external_auth_is_gone():
    assert not (SERVER / "auth_proxy.py").exists()
    app = (SERVER / "app.py").read_text(encoding="utf-8")
    for route in ("/api/auth/login", "/api/auth/register", "/api/auth/social", "/api/auth/send-code"):
        assert route not in app
