"""Public endpoint for the payment Worker.  The signature is the only credential."""

from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

import bank_payments

router = APIRouter(prefix="/api/payments/bank")


@router.post("/webhook")
async def webhook(request: Request) -> JSONResponse:
    if not bank_payments.public_key():
        return JSONResponse({"ok": False, "error": "bank payments are not configured"}, status_code=503)
    body = await request.body()
    if len(body) > 4000 or not bank_payments.verify_signature(
            body, request.headers.get("x-bank-timestamp") or "", request.headers.get("x-bank-signature") or ""):
        return JSONResponse({"ok": False, "error": "bad signature"}, status_code=401)
    try:
        event = bank_payments.parse_event(json.loads(body))
    except ValueError:
        event = None
    if not event:
        return JSONResponse({"ok": False, "error": "bad event"}, status_code=400)
    return JSONResponse({"ok": True, "status": bank_payments.receive(event)})
