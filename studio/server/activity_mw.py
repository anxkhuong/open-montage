"""ASGI middleware: declaratively record state-changing API calls into the activity log.

Rules come from ``config/activity.json`` (method + route template -> action/category/body fields).
Only a rule that asks for body fields makes the middleware tee the request body (bounded by
``maxBodyBytes``); every other request is untouched.  Recording happens after the response has
started, never blocks, and never raises.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import activity

_WRITE = {"POST", "PUT", "PATCH", "DELETE"}


def _compile(template: str) -> re.Pattern[str]:
    out, i = "", 0
    for m in re.finditer(r"\{([^}:]+)(?::path)?\}", template):
        out += re.escape(template[i:m.start()]) + (r"(?P<%s>.+)" % m.group(1) if ":path" in m.group(0) else r"(?P<%s>[^/]+)" % m.group(1))
        i = m.end()
    return re.compile("^" + out + re.escape(template[i:]) + "$")


_compiled: list[tuple[dict[str, Any], re.Pattern[str]]] = []


def _rules() -> list[tuple[dict[str, Any], re.Pattern[str]]]:
    if not _compiled:
        for r in activity.rules_config().get("rules") or []:
            _compiled.append((r, _compile(str(r["path"]))))
    return _compiled


def match(method: str, path: str) -> tuple[dict[str, Any], dict[str, str]] | None:
    for rule, rx in _rules():
        if rule["method"] == method:
            m = rx.match(path)
            if m:
                return rule, {k: v for k, v in m.groupdict().items()}
    return None


def _category_for(path: str) -> str:
    for prefix, cat in (activity.rules_config().get("pathCategories") or {}).items():
        if path.startswith(prefix):
            return cat
    return "other"


def _pick(body: Any, spec: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        return {}
    if spec == "*":
        return dict(body)
    return {k: body[k] for k in (spec or []) if k in body}


class ActivityMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] not in _WRITE or not activity.enabled():
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        if not path.startswith("/api/") or any(path.startswith(p) for p in (activity.rules_config().get("ignorePathPrefixes") or ())):
            await self.app(scope, receive, send)
            return
        hit = match(scope["method"], path)
        if hit and hit[0].get("skip"):
            await self.app(scope, receive, send)
            return
        if not hit and not activity.cfg("captureAllWrites", True):
            await self.app(scope, receive, send)
            return

        want_body = bool(hit and hit[0].get("body") not in (None, [])) and bool(activity.cfg("capturePrompts", True))
        ctype = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"content-type"), "")
        want_body = want_body and "json" in ctype.lower()
        cap = int(activity.rules_config().get("maxBodyBytes", 65536))
        buf = bytearray()
        status = {"v": 0}
        ctx: dict[str, Any] = {}
        scope["om_ctx"] = ctx  # AuthContextMiddleware stores the resolved user here
        t0 = time.time()

        async def recv() -> Any:
            msg = await receive()
            if want_body and msg["type"] == "http.request" and len(buf) < cap:
                buf.extend(msg.get("body", b"")[: cap - len(buf)])
            return msg

        async def snd(msg: Any) -> None:
            if msg["type"] == "http.response.start":
                status["v"] = int(msg["status"])
            await send(msg)

        try:
            await self.app(scope, recv if want_body else receive, snd)
        finally:
            try:
                self._record(scope, hit, status["v"], bytes(buf), ctx, int((time.time() - t0) * 1000))
            except Exception:  # noqa: BLE001
                pass

    def _record(self, scope: dict[str, Any], hit: Any, status: int, raw: bytes, ctx: dict[str, Any], ms: int) -> None:
        method, path = scope["method"], scope["path"]
        route = getattr(scope.get("route"), "path", "") or path
        params = dict(scope.get("path_params") or {})
        rule = hit[0] if hit else {}
        user = ctx.get("user") or {}
        detail: dict[str, Any] = {"route": route, "ms": ms}
        if rule.get("body") not in (None, []) and raw and activity.cfg("capturePrompts", True):
            try:
                detail["input"] = _pick(json.loads(raw.decode("utf-8", "replace")), rule["body"])
            except Exception:  # noqa: BLE001
                pass
        pid = params.get("project_id") or (hit[1].get("project_id") if hit else "") or ""
        target = pid or next((str(v) for v in params.values()), "")
        action = rule.get("action") or f"api.{method.lower()}"
        owner = ""
        if pid and not user.get("userId"):
            owner = activity.project_owner(pid)[0]
        activity.record(
            action,
            category=rule.get("category") or _category_for(path),
            target=target,
            ok=status < 400,
            status=status,
            detail=detail,
            user=user,
            user_id=owner,
            ip=ctx.get("ip", ""),
        )
