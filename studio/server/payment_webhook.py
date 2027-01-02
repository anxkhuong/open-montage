"""Public endpoint for the payment Worker.  The signature is the only credential."""

from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

import bank_payments
import rate_limit

router = APIRouter(prefix="/api/payments/bank")


@router.post("/webhook")
async def webhook(request: Request) -> JSONResponse:
    peer = request.client.host if request.client else ""
    ip = rate_limit.client_key(request.headers, peer).removeprefix("ip:")

    def refuse(status: int, outcome: str, error: str, **seen) -> JSONResponse:
        bank_payments.log_hook(outcome, ip, signed=seen.pop("signed", False), **seen)
        return JSONResponse({"ok": False, "error": error}, status_code=status)

    if not bank_payments.public_key():
        return refuse(503, "not_configured", "bank payments are not configured")
    body = await request.body()
    problem = "too_large" if len(body) > 4000 else bank_payments.signature_problem(
        body, request.headers.get("x-bank-timestamp") or "", request.headers.get("x-bank-signature") or "")
    if problem:
        # Nothing from an unproven caller is stored beyond why it was refused.
        return refuse(401, problem, "bad signature")
    text = body.decode("utf-8", "replace")
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    event = bank_payments.parse_event(data)
    if not event:
        return refuse(400, "bad_event", "bad event", signed=True, body=text)
    status = bank_payments.receive(event)
    bank_payments.log_hook(status, ip, signed=True, event_id=event["id"], body=text)
    return JSONResponse({"ok": True, "status": status})
