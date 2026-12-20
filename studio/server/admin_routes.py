"""FastAPI router for the admin console. Mount in app.py (see docs/saas/admin-console.md):

    import admin_routes
    app.include_router(admin_routes.router)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

import admin_console as ac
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
    return _out(ac.list_users(_user(), dict(request.query_params)))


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
    return _out(ac.list_audit(_user(), dict(request.query_params)))
