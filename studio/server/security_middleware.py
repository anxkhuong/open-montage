"""Rate limit, CSRF (origin check), CORS hardening and security headers for FastAPI.

Wire-up (one call, see docs/saas/security-compliance.md):

    from security_middleware import install_security, cors_kwargs
    app.add_middleware(CORSMiddleware, **cors_kwargs(CORS_ORIGINS))
    install_security(app, allowed_origins=CORS_ORIGINS)

Auth here is Bearer-token (not cookie) so classic CSRF needs a cookie to ride on;
we still reject cross-origin state-changing requests that carry cookies, and
refuse the unsafe "wildcard origin + credentials" CORS combination.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from rate_limit import check_request
from security_config import security_config

# Types a browser can run scripts from. Served under /api/ they are user or third-party content.
ACTIVE_CONTENT_TYPES = {"text/html", "application/xhtml+xml", "image/svg+xml", "text/xml", "application/xml"}

MESSAGES = {
    "rate_limited": {
        "en": "Too many requests, retry in {retry}s",
        "vi": "Quá nhiều yêu cầu, vui lòng thử lại sau {retry} giây",
    },
    "body_too_large": {
        "en": "That request is too large",
        "vi": "Dữ liệu gửi lên quá lớn",
    },
    "csrf_blocked": {
        "en": "Cross-site request rejected",
        "vi": "Yêu cầu từ trang khác bị từ chối",
    },
}


def _msg(key: str, locale: str | None, **kw: Any) -> str:
    loc = (locale or "en").split("-")[0].lower()
    table = MESSAGES[key]
    return table.get(loc, table["en"]).format(**kw)


def cors_kwargs(origins: list[str]) -> dict[str, Any]:
    """CORS settings; credentials are only allowed for explicit origins."""
    wildcard = not origins or "*" in origins
    return {
        "allow_origins": ["*"] if wildcard else origins,
        "allow_credentials": not wildcard,
        "allow_methods": ["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        "allow_headers": ["Authorization", "Content-Type", "X-Studio-Locale", "X-Studio-Ops-Token"],
    }


def origin_allowed(origin: str, host: str, allowed: list[str]) -> bool:
    if not origin:
        return True
    if "*" in allowed:
        return True
    o = urlsplit(origin)
    if o.netloc and o.netloc == host:  # same-origin
        return True
    return origin.rstrip("/") in {a.rstrip("/") for a in allowed}


def csrf_blocked(method: str, headers, allowed: list[str]) -> bool:
    cfg = security_config().get("csrf", {})
    if not cfg.get("enabled", True) or method.upper() in cfg.get("safeMethods", []):
        return False
    if not headers.get("cookie"):  # Bearer-only requests are not CSRF-able
        return False
    origin = headers.get("origin") or ""
    if not origin:
        ref = headers.get("referer") or ""
        sp = urlsplit(ref)
        origin = f"{sp.scheme}://{sp.netloc}" if sp.netloc else ""
    if not origin:
        return True  # cookie + state-changing + no provenance -> reject
    return not origin_allowed(origin, headers.get("host") or "", allowed)


class SecurityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, allowed_origins: list[str] | None = None) -> None:
        super().__init__(app)
        self.allowed = list(allowed_origins or [])

    async def dispatch(self, request, call_next):
        path, method = request.url.path or "/", request.method.upper()
        locale = request.headers.get("x-studio-locale")
        if path.startswith("/api/") and method != "OPTIONS":
            if csrf_blocked(method, request.headers, self.allowed):
                return JSONResponse(status_code=403, content={"error": _msg("csrf_blocked", locale)})
            limits = security_config().get("bodyLimit", {})
            cap_mb = float(limits.get("uploadMb", 64) if path in set(limits.get("uploadPaths") or []) else limits.get("defaultMb", 8))
            try:
                declared = int(request.headers.get("content-length") or 0)
            except ValueError:
                declared = 0
            if declared > cap_mb * 1024 * 1024:  # refuse before the body is read into memory
                return JSONResponse(status_code=413, content={"error": _msg("body_too_large", locale)})
            peer = request.client.host if request.client else ""
            ok, retry, _rule = check_request(path, method, request.headers, peer, _bearer_id(request))
            if not ok:
                return JSONResponse(
                    status_code=429,
                    content={"error": _msg("rate_limited", locale, retry=retry), "retryAfter": retry},
                    headers={"Retry-After": str(retry)},
                )
        resp = await call_next(request)
        h = security_config().get("headers", {})
        kind = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if path.startswith("/api/") and kind in ACTIVE_CONTENT_TYPES:
            resp.headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
        resp.headers.setdefault("X-Content-Type-Options", h.get("contentTypeOptions", "nosniff"))
        resp.headers.setdefault("X-Frame-Options", h.get("frameOptions", "DENY"))
        resp.headers.setdefault("Referrer-Policy", h.get("referrerPolicy", "strict-origin-when-cross-origin"))
        csp = h.get("contentSecurityPolicy")
        if csp and not path.startswith("/api/") and resp.headers.get("content-type", "").startswith("text/html"):
            resp.headers.setdefault("Content-Security-Policy", " ".join(str(csp).split()))
        if h.get("permissionsPolicy"):
            resp.headers.setdefault("Permissions-Policy", h["permissionsPolicy"])
        if request.url.scheme == "https":
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return resp


def _bearer_id(request) -> str:
    """Key by token hash (cheap, no network call) so users behind one NAT don't share a bucket."""
    import hashlib

    import tenancy

    auth = request.headers.get("authorization") or ""
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not token:
        return ""
    try:  # an unverified token must not buy a fresh bucket
        if tenancy.parse_token(token):
            return "t" + hashlib.sha256(token.encode()).hexdigest()[:16]
    except Exception:
        return ""
    return ""


def install_security(app, allowed_origins: list[str] | None = None) -> None:
    app.add_middleware(SecurityMiddleware, allowed_origins=allowed_origins)
