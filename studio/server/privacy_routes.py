"""HTTP routes: data export/erasure and legal documents.

Wire-up in app.py (see docs/saas/security-compliance.md):
    from privacy_routes import build_router
    app.include_router(build_router(STORE, PROJECTS_ROOT))
and add "/api/legal/" to AUTH_PUBLIC_PREFIXES.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

import privacy_data
from auth_context import current_user_id, get_current_user
from security_config import security_config

LOCALES_DIR = Path(__file__).resolve().parents[1] / "config" / "locales"
LOCALES = ("zh", "en", "vi")
DOCS = ("terms", "privacy")


def load_security_locale(locale: str) -> dict:
    loc = locale if locale in LOCALES else "en"
    return json.loads((LOCALES_DIR / f"security.{loc}.json").read_text(encoding="utf-8"))


def build_router(store_ref, root_ref) -> APIRouter:
    """``store_ref`` / ``root_ref`` may be the objects or zero-arg callables returning them (late binding)."""
    router = APIRouter()
    _get = lambda ref: ref() if callable(ref) and not hasattr(ref, "load") and not isinstance(ref, Path) else ref  # noqa: E731

    @router.get("/api/legal/{doc}")
    def legal(doc: str, locale: str = "en"):
        if doc not in DOCS:
            return JSONResponse(status_code=404, content={"error": "unknown document"})
        pack = load_security_locale(locale.split("-")[0].lower())
        return {"doc": doc, **pack["legal"][doc], "ui": pack["ui"]}

    @router.get("/api/privacy/export")
    def export(request: Request):
        uid = current_user_id()
        if not uid:
            return JSONResponse(status_code=401, content={"error": "login required"})
        store, projects_root = _get(store_ref), _get(root_ref)
        data = privacy_data.export_user_data(store, projects_root, uid)
        privacy_data.audit(projects_root, "user_data_exported", uid, {"bytes": len(data)})
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="openmontage-export.zip"',
                     "Cache-Control": "no-store"},
        )

    @router.post("/api/privacy/delete")
    async def delete(request: Request):
        uid = current_user_id()
        if not uid:
            return JSONResponse(status_code=401, content={"error": "login required"})
        try:
            body = await request.json()
        except Exception:
            body = {}
        token = security_config().get("privacy", {}).get("deleteConfirmToken", "DELETE")
        if not isinstance(body, dict) or str(body.get("confirm") or "") != token:
            return JSONResponse(status_code=400, content={"error": "confirmation required", "confirmToken": token})
        store, projects_root = _get(store_ref), _get(root_ref)
        tenants: list[str] = []
        user = get_current_user()
        if user and user.get("saas"):
            import tenancy

            ts = tenancy.get_store()
            for org in ts.list_user_orgs(uid):
                members = ts.list_members(org["id"])
                if all(str(m.get("user_id") or m.get("id")) == uid for m in members):
                    tenants.append(org["id"])  # nobody else uses this workspace: its data goes with the user
            ts.bump_token_version(uid)  # revoke every session; signing in again cancels the deletion
        sched = privacy_data.soft_delete_user_data(store, projects_root, uid, tenants)
        return {"ok": True, "softDeleted": sched, "deleted": None}

    return router
