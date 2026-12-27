"""Sliding-window rate limiter + Starlette middleware (rules in config/security.yaml)."""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from typing import Any

from security_config import security_config


class SlidingWindowLimiter:
    """In-process limiter. Swap `hit` for a Redis-backed one for multi-worker precision."""

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._last_gc = clock()

    def hit(self, key: str, limit: int, window: float) -> tuple[bool, int]:
        """Record a hit. Returns (allowed, retry_after_seconds)."""
        now = self._clock()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return False, max(1, int(q[0] + window - now) + 1)
            q.append(now)
            if now - self._last_gc > 300:
                self._last_gc = now
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= now - 3600]:
                    self._hits.pop(k, None)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def match_rule(path: str, method: str, cfg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    cfg = cfg if cfg is not None else security_config().get("rateLimit", {})
    if any(path.startswith(p) for p in cfg.get("exemptPrefixes", [])):
        return None
    m = method.upper()
    for rule in cfg.get("rules", []):
        if m in rule.get("methods", []) and any(path.startswith(p) for p in rule.get("prefixes", [])):
            return rule
    return None


def client_key(headers, peer: str, user_id: str = "", trust_proxy: bool = False) -> str:
    if user_id:
        return f"u:{user_id}"
    ip = peer or "unknown"
    if trust_proxy or os.environ.get("STUDIO_TRUST_PROXY", "").strip().lower() in {"1", "true", "yes"}:
        # Cloudflare states the visitor outright; otherwise the last hop of X-Forwarded-For is the one
        # our own proxy appended.
        fwd = (headers.get("cf-connecting-ip") or "").strip() or (headers.get("x-forwarded-for") or "").split(",")[-1].strip()
        if fwd:
            ip = fwd
    return f"ip:{ip}"


LIMITER = SlidingWindowLimiter()


def check_request(path: str, method: str, headers, peer: str, user_id: str = "",
                  limiter: SlidingWindowLimiter | None = None) -> tuple[bool, int, str]:
    """Returns (allowed, retry_after, rule_id)."""
    cfg = security_config().get("rateLimit", {})
    if not cfg.get("enabled", True):
        return True, 0, ""
    rule = match_rule(path, method, cfg)
    if not rule:
        return True, 0, ""
    if rule.get("by") == "ip":
        user_id = ""
    key = f"{rule['id']}|{client_key(headers, peer, user_id, bool(cfg.get('trustProxy')))}"
    ok, retry = (limiter or LIMITER).hit(key, int(rule["limit"]), float(rule["windowSec"]))
    return ok, retry, str(rule["id"])
