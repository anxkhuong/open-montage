"""FastAPI router for the admin console. Mount in app.py (see docs/saas/admin-console.md):

    import admin_routes
    app.include_router(admin_routes.router)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

import admin_console as ac
import admin_ext as ext
import admin_ops as ops
from auth_context import get_current_user

router = APIRouter(prefix="/api/admin")


def _user() -> dict[str, Any] | None:
    return get_current_user()


def _out(res: tuple[int, dict[str, Any]]) -> JSONResponse:
    return JSONResponse(status_code=res[0], content=res[1])


async def _body(request: Request) -> dict[str, Any]:
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


@router.get("/overview")
def overview() -> JSONResponse:
    return _out(ac.overview(_user()))


@router.get("/users")
def users(request: Request) -> JSONResponse:
    return _out(ops.users_page(_user(), dict(request.query_params)))


@router.get("/dashboard")
def dashboard() -> JSONResponse:
    return _out(ops.dashboard(_user()))


@router.get("/users/{uid}")
def user_detail(uid: str) -> JSONResponse:
    return _out(ops.user_detail(_user(), uid))


@router.post("/users/{uid}/actions/{action}")
async def user_action(uid: str, action: str, request: Request) -> JSONResponse:
    return _out(ops.user_action(_user(), uid, action, await _body(request)))


@router.post("/orgs/{org_id}/members/{uid}/role")
async def member_role(org_id: str, uid: str, request: Request) -> JSONResponse:
    return _out(ops.set_member_role(_user(), org_id, uid, str((await _body(request)).get("role") or "")))


@router.get("/orgs")
def orgs(request: Request) -> JSONResponse:
    return _out(ops.orgs_page(_user(), dict(request.query_params)))


@router.get("/orgs/{org_id}")
def org_detail(org_id: str) -> JSONResponse:
    return _out(ops.org_detail(_user(), org_id))


@router.get("/events")
def events(request: Request) -> JSONResponse:
    return _out(ops.events_page(_user(), dict(request.query_params)))


@router.get("/projects")
def projects(request: Request) -> JSONResponse:
    return _out(ops.projects_page(_user(), dict(request.query_params)))


@router.get("/social/jobs")
def social_jobs(request: Request) -> JSONResponse:
    return _out(ops.social_page(_user(), dict(request.query_params)))


@router.get("/system")
def system() -> JSONResponse:
    return _out(ops.system_info(_user()))


@router.post("/users/{uid}/disable")
async def disable(uid: str, request: Request) -> JSONResponse:
    return _out(ac.set_user_disabled(_user(), uid, True, str((await _body(request)).get("reason") or "")))


@router.post("/users/{uid}/enable")
async def enable(uid: str, request: Request) -> JSONResponse:
    return _out(ac.set_user_disabled(_user(), uid, False, str((await _body(request)).get("reason") or "")))


@router.post("/orgs/{org_id}/plan")
async def plan(org_id: str, request: Request) -> JSONResponse:
    return _out(ac.set_org_plan(_user(), org_id, str((await _body(request)).get("plan") or "")))


@router.post("/orgs/{org_id}/credits")
async def credits(org_id: str, request: Request) -> JSONResponse:
    b = await _body(request)
    return _out(ac.adjust_credits(_user(), org_id, b.get("delta"), str(b.get("reason") or "")))


@router.get("/jobs/failed")
def failed_jobs(request: Request) -> JSONResponse:
    return _out(ac.list_failed_jobs(_user(), dict(request.query_params)))


@router.post("/jobs/{job_id}/{action}")
def job(job_id: str, action: str) -> JSONResponse:
    return _out(ac.job_action(_user(), job_id, action))


@router.get("/audit")
def audit(request: Request) -> JSONResponse:
    return _out(ops.audit_page(_user(), dict(request.query_params)))


# ---- activity log ---------------------------------------------------------------------------


@router.get("/activity")
def activity_feed(request: Request) -> JSONResponse:
    return _out(ext.activity_page(_user(), dict(request.query_params)))


@router.get("/activity/summary")
def activity_summary(request: Request) -> JSONResponse:
    return _out(ext.activity_summary(_user(), dict(request.query_params)))


# ---- project media (watch users' videos) ----------------------------------------------------


@router.post("/projects/reindex")
def projects_reindex() -> JSONResponse:
    return _out(ext.reindex(_user()))


@router.get("/projects/{pid}")
def project_detail(pid: str) -> JSONResponse:
    return _out(ext.project_detail(_user(), pid))


@router.post("/projects/{pid}/media-sign")
async def media_sign(pid: str, request: Request) -> JSONResponse:
    return _out(ext.media_sign(_user(), pid, str((await _body(request)).get("rel") or "")))


@router.get("/media-file/{pid}/{rel:path}")
def media_file(pid: str, rel: str, exp: str = "", sig: str = ""):
    """Public path (see app.AUTH_PUBLIC_GET_PREFIXES): authorised by the HMAC from media-sign only."""
    path, ctype = ext.media_path(pid, rel, exp, sig)
    if path is None:
        return JSONResponse(status_code=404, content={"ok": False, "error": "not found"})
    return FileResponse(path, media_type=ctype, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


# ---- settings + pricing ---------------------------------------------------------------------


@router.get("/settings")
def settings_get() -> JSONResponse:
    return _out(ext.settings_get(_user()))


@router.post("/settings")
async def settings_update(request: Request) -> JSONResponse:
    return _out(ext.settings_update(_user(), await _body(request)))


@router.get("/backup")
def backup_status() -> JSONResponse:
    return _out(ext.backup_status(_user()))


@router.post("/backup/run")
def backup_now() -> JSONResponse:
    return _out(ext.backup_now(_user()))


@router.get("/pricing")
def pricing_get() -> JSONResponse:
    return _out(ext.pricing_get(_user()))


@router.post("/pricing")
async def pricing_save(request: Request) -> JSONResponse:
    return _out(ext.pricing_save(_user(), await _body(request)))


# ---- router models ---------------------------------------------------------------------------


@router.get("/models")
def models_get() -> JSONResponse:
    return _out(ext.models_get(_user()))


@router.post("/models")
async def models_save(request: Request) -> JSONResponse:
    return _out(ext.models_save(_user(), await _body(request)))


# ---- money ----------------------------------------------------------------------------------


@router.get("/wallet/topups")
def wallet_topups(request: Request) -> JSONResponse:
    return _out(ext.topups_page(_user(), dict(request.query_params)))


@router.post("/wallet/topups/{tid}/{action}")
async def wallet_topup_decide(tid: int, action: str, request: Request) -> JSONResponse:
    return _out(ext.topup_decide(_user(), tid, action, await _body(request)))


@router.get("/wallet/bank")
def wallet_bank(request: Request) -> JSONResponse:
    return _out(ext.bank_page(_user(), dict(request.query_params)))


@router.get("/wallet/bank-worker")
def wallet_bank_worker() -> JSONResponse:
    return _out(ext.bank_worker(_user()))


@router.post("/wallet/bank-worker/retry")
def wallet_bank_worker_retry() -> JSONResponse:
    return _out(ext.bank_worker(_user(), retry=True))


@router.post("/wallet/bank-reconcile")
async def wallet_bank_reconcile(request: Request) -> JSONResponse:
    return _out(ext.bank_reconcile(_user(), await _body(request)))


@router.post("/wallet/orgs/{org_id}/bank-block")
async def wallet_bank_block(org_id: str, request: Request) -> JSONResponse:
    return _out(ext.bank_block(_user(), org_id, await _body(request)))


@router.get("/wallet/bank-hooks")
def wallet_bank_hooks(request: Request) -> JSONResponse:
    return _out(ext.bank_hooks(_user(), dict(request.query_params)))


@router.post("/wallet/bank-hooks/{hook_id}/delete")
def wallet_bank_hook_delete(hook_id: int) -> JSONResponse:
    return _out(ext.bank_hook_delete(_user(), hook_id))


@router.get("/wallet/bank/{event_id}")
def wallet_bank_detail(event_id: str) -> JSONResponse:
    return _out(ext.bank_detail(_user(), event_id))


@router.post("/wallet/bank/{event_id}")
async def wallet_bank_resolve(event_id: str, request: Request) -> JSONResponse:
    return _out(ext.bank_resolve(_user(), event_id, await _body(request)))


@router.get("/wallet/orgs/{org_id}")
def wallet_view(org_id: str) -> JSONResponse:
    return _out(ext.wallet_view(_user(), org_id))


@router.post("/wallet/orgs/{org_id}/money")
async def wallet_money(org_id: str, request: Request) -> JSONResponse:
    return _out(ext.wallet_money(_user(), org_id, await _body(request)))


@router.post("/wallet/orgs/{org_id}/storage")
async def wallet_storage(org_id: str, request: Request) -> JSONResponse:
    return _out(ext.wallet_storage(_user(), org_id, await _body(request)))


@router.post("/wallet/orgs/{org_id}/plan")
async def wallet_plan(org_id: str, request: Request) -> JSONResponse:
    return _out(ext.wallet_plan(_user(), org_id, await _body(request)))


@router.post("/wallet/orgs/{org_id}")
async def wallet_terms(org_id: str, request: Request) -> JSONResponse:
    return _out(ext.wallet_terms(_user(), org_id, await _body(request)))
