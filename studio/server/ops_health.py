"""Liveness/readiness router. Wire-up (one line, in app.py, owner: integrator):
    from ops_health import router as ops_router; app.include_router(ops_router)
Paths must also be added to the auth-exempt lists in app.py next to /api/health.
"""
from __future__ import annotations

from typing import Any, Callable

try:
    from fastapi import APIRouter
    from fastapi.responses import JSONResponse
except ImportError:  # keeps module importable where FastAPI is absent (CI lint)
    APIRouter = None  # type: ignore


def run_checks(checks: dict[str, Callable[[], dict[str, Any]]]) -> tuple[bool, dict[str, Any]]:
    """Run named probes; a probe returning ok=False or raising marks not-ready.
    A probe returning {'enabled': False} is skipped (optional dependency)."""
    ok, report = True, {}
    for name, fn in checks.items():
        try:
            r = fn() or {}
        except Exception as exc:  # noqa: BLE001
            r = {"ok": False, "error": str(exc)[:120]}
        if r.get("enabled") is False:
            report[name] = {"skipped": True}
            continue
        good = bool(r.get("ok", True))
        report[name] = {"ok": good, **({"error": r["error"]} if "error" in r else {})}
        ok = ok and good
    return ok, report


def default_checks() -> dict[str, Callable[[], dict[str, Any]]]:
    import object_store, pg_backend  # noqa: E401
    return {"postgres": pg_backend.ping, "object_store": object_store.ping}


if APIRouter is not None:
    router = APIRouter()

    @router.get("/api/livez")
    def livez() -> dict[str, bool]:
        return {"ok": True}

    @router.get("/api/ready")
    def ready():
        ok, report = run_checks(default_checks())
        return JSONResponse({"ok": ok, "checks": report}, status_code=200 if ok else 503)
