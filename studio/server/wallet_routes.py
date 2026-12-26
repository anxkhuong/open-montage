"""Customer billing API: balance, plans, top-up requests, transaction history.

Any member may look; only the workspace owner/admin may move money.  Impersonation tabs are
read-only here (``app.IMPERSONATION_READONLY_PREFIXES``).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

import bank_payments
import metering
import model_catalog
import runtime_settings
import wallet
from auth_context import get_current_user

router = APIRouter(prefix="/api/wallet")


def _fail(status: int, key: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"ok": False, "error": key, "errorKey": key})


def _who(manage: bool = False) -> tuple[dict[str, Any] | None, str, JSONResponse | None]:
    u = get_current_user() or {}
    org = str(u.get("tenantId") or "")
    if not org:
        return None, "", _fail(401, "wallet_login_required")
    if manage and u.get("role") not in ("owner", "admin"):
        return None, "", _fail(403, "wallet_owner_only")
    return u, org, None


async def _body(request: Request) -> dict[str, Any]:
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


def _int(v: Any) -> int:
    try:
        return int(str(v).strip() or 0)
    except (TypeError, ValueError):
        return 0


@router.get("")
def overview() -> JSONResponse:
    u, org, err = _who()
    if err:
        return err
    cfg = wallet._cfg()  # noqa: SLF001
    plan = wallet.effective_plan(org)
    view = runtime_settings.plans_view()
    return JSONResponse({
        "ok": True, "enabled": wallet.enabled(), "canManage": u.get("role") in ("owner", "admin"),
        "currency": view["currency"], **wallet.info(org), "plan": plan, "payg": wallet.is_payg(plan),
        "plans": view["plans"], "prices": {m: wallet.unit_price(m) for m in metering.METRICS if m != "tokens"},
        "modelPrices": model_catalog.price_list(),
        "overage": wallet.overage_allowed(), "minTopup": wallet.min_topup(),
        "topupAmounts": [_int(x) for x in str(cfg.get("topupAmounts") or "").split(",") if _int(x) > 0],
        "bankInfo": str(cfg.get("bankInfo") or ""),
        "topups": [
            {**t, "qrUrl": bank_payments.qr_url(t["amount"], t["ref_code"]) if t["status"] == "pending" else ""}
            for t in wallet.store().list_topups(org=org, limit=50)
        ],
        "usage": metering.summary()["periods"],
    })


@router.get("/transactions")
def transactions(before: int = 0, limit: int = 30) -> JSONResponse:
    _, org, err = _who()
    if err:
        return err
    limit = max(1, min(100, limit))
    rows = wallet.store().list_tx(org, before, limit + 1)
    more = len(rows) > limit
    rows = rows[:limit]
    return JSONResponse({"ok": True, "items": rows, "nextBefore": rows[-1]["id"] if more else 0})


@router.post("/topups")
async def create_topup(request: Request) -> JSONResponse:
    u, org, err = _who(manage=True)
    if err:
        return err
    try:
        row = wallet.request_topup(org, _int((await _body(request)).get("amount")), str(u.get("userId") or ""), str(u.get("email") or ""))
    except wallet.WalletError as e:
        return _fail(400, e.code)
    return JSONResponse({"ok": True, "topup": row})


@router.get("/topups/{tid}")
def topup_status(tid: int) -> JSONResponse:
    """What the payment screen polls. ``state``: waiting, review, paid, cancelled or rejected."""
    _, org, err = _who()
    if err:
        return err
    topup = next((t for t in wallet.store().list_topups(org=org, limit=50) if t["id"] == tid), None)
    if not topup:
        return _fail(404, "topup_not_pending")
    state = {"approved": "paid", "pending": "waiting"}.get(topup["status"], topup["status"])
    if state != "paid":
        seen = bank_payments.payment_states(topup["ref_code"])
        if "credited" in seen or "manual" in seen:
            state = "paid"  # money for a cancelled request still reaches the wallet
        elif "held" in seen or "unmatched" in seen:
            state = "review"
    return JSONResponse({"ok": True, "topup": topup, "state": state, "balance": wallet.info(org)["balance"],
                         "qrUrl": bank_payments.qr_url(topup["amount"], topup["ref_code"]) if state in ("waiting", "review") else ""})


@router.delete("/topups/{tid}")
def cancel_topup(tid: int) -> JSONResponse:
    u, org, err = _who(manage=True)
    if err:
        return err
    try:
        wallet.cancel_topup(org, tid, str(u.get("email") or ""))
    except wallet.WalletError as e:
        return _fail(400, e.code)
    return JSONResponse({"ok": True})


@router.post("/subscribe")
async def subscribe(request: Request) -> JSONResponse:
    u, org, err = _who(manage=True)
    if err:
        return err
    try:
        wallet.subscribe(org, str((await _body(request)).get("plan") or ""), str(u.get("email") or ""))
    except wallet.WalletError as e:
        return _fail(402 if e.code == "insufficient_balance" else 400, e.code)
    return overview()
