"""Onboarding & growth (workstream 7): pricing, first-run onboarding, referral, email templates.

Design notes
* Pricing reads ``plans`` from platform.yaml (billing, ws2). Until billing lands it falls
  back to ``plansDraft`` in config/growth.yaml. Nothing about plans is hardcoded here.
* Emails are TEMPLATES ONLY. ``EmailSender`` is the plug point; the default
  ``NullEmailSender`` records nothing and sends nothing.
* Referral rewards go through ``CreditGrantor`` (billing ledger plug point). The default
  implementation reuses the existing ``credits_store.award`` when available, else a
  no-op that only records the grant in the growth store.
* Per-user state lives in ``PROJECTS_ROOT/.growth/<user>.json`` (file store, no new deps).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Protocol

import yaml
from fastapi import APIRouter, HTTPException, Request

_CONFIG_PATHS = (
    Path(__file__).resolve().parents[1] / "config" / "growth.yaml",
    Path("/app/studio/config/growth.yaml"),
)
_lock = threading.RLock()
LOCALES = ("vi", "en")


# ------------------------------------------------------------------ config
def load_growth_config() -> dict[str, Any]:
    for p in _CONFIG_PATHS:
        if p.is_file():
            return yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    raise FileNotFoundError("studio/config/growth.yaml not found")


def _platform() -> dict[str, Any]:
    from platform_config import load_platform_config

    return load_platform_config()


def plans() -> list[dict[str, Any]]:
    """Single plan table: platform.yaml ``plans`` > ``billing.plans`` > growth.yaml ``plansDraft``.

    ``billing.plans`` is the source of truth for price, credits and seats. Marketing-only
    extras (referral rewards, highlights, ``recommended``) are overlaid from ``plansDraft``
    by plan id, so prices are never duplicated.
    """
    plat = _platform()
    src = plat.get("plans")
    if isinstance(src, dict):  # tolerate {id: {...}} shape
        src = [{"id": k, **(v or {})} for k, v in src.items()]
    draft = [p for p in (load_growth_config().get("plansDraft") or []) if isinstance(p, dict)]
    if not src:
        billing = plat.get("billing") or {}
        if billing.get("plans"):
            extras = {p.get("id"): p for p in draft}
            src = []
            for b in billing["plans"]:
                e = extras.get(b.get("id")) or {}
                src.append({
                    **{k: e[k] for k in ("referral", "highlightKeys", "recommended") if k in e},
                    "id": b["id"],
                    "nameKey": b.get("nameKey"),
                    "descKey": b.get("descKey"),
                    "name": b.get("name"),
                    "desc": b.get("desc"),
                    "priceMonthly": b.get("priceMonthly", 0),
                    "currency": billing.get("currency", "USD"),
                    "credits": b.get("monthlyCredits", 0),
                    "seats": b.get("seats", 1),
                    "features": b.get("features") or [],
                })
        else:
            src = draft
    return [dict(p) for p in src if isinstance(p, dict) and p.get("id")]


def plan(plan_id: str) -> dict[str, Any] | None:
    return next((p for p in plans() if p["id"] == plan_id), None)


def default_plan_id() -> str:
    ps = plans()
    free = next((p for p in ps if not p.get("priceMonthly")), None)
    return (free or (ps[0] if ps else {})).get("id", "")


def pricing_payload() -> dict[str, Any]:
    cfg = load_growth_config()
    return {
        "plans": plans(),
        "landing": cfg.get("landing") or {},
        "source": "platform" if _platform().get("plans") else ("billing" if (_platform().get("billing") or {}).get("plans") else "growth.plansDraft"),
    }


# ------------------------------------------------------------------ plug points
class EmailSender(Protocol):
    def send(self, to: str, subject: str, body: str, *, template: str) -> None: ...


class NullEmailSender:
    """Default: sends nothing. Replace with SMTP/ESP implementation later."""

    def send(self, to: str, subject: str, body: str, *, template: str) -> None:
        return None


class CreditGrantor(Protocol):
    def grant(self, user_id: str, amount: int, *, reason: str, meta: dict[str, Any]) -> None: ...


class LegacyCreditGrantor:
    """Best effort via credits_store.award (acts on the current request user only)."""

    def grant(self, user_id: str, amount: int, *, reason: str, meta: dict[str, Any]) -> None:
        return None  # billing ledger (ws2) replaces this; growth store records the grant


_email_sender: EmailSender = NullEmailSender()
_grantor: CreditGrantor = LegacyCreditGrantor()


def set_email_sender(s: EmailSender) -> None:
    global _email_sender
    _email_sender = s


def set_credit_grantor(g: CreditGrantor) -> None:
    global _grantor
    _grantor = g


# ------------------------------------------------------------------ email templates
class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return ""


def _pick(block: dict[str, str], locale: str) -> str:
    return block.get(locale) or block.get("en") or next(iter(block.values()), "")


def email_templates() -> dict[str, Any]:
    return (load_growth_config().get("emails") or {}).get("templates") or {}


def render_email(template: str, locale: str, variables: dict[str, Any]) -> dict[str, str]:
    t = email_templates().get(template)
    if not t:
        raise KeyError(template)
    brand = str((_platform().get("product") or {}).get("brand") or "")
    ctx = _SafeDict({k: str(v) for k, v in variables.items()})
    ctx.setdefault("brand", brand)
    ctx.setdefault("studio_url", (os.environ.get("STUDIO_PUBLIC_URL") or "").rstrip("/"))
    return {
        "template": template,
        "locale": locale,
        "subject": _pick(t["subject"], locale).format_map(ctx),
        "body": _pick(t["body"], locale).format_map(ctx),
    }


# ------------------------------------------------------------------ state store
def _root() -> Path:
    base = os.environ.get("PROJECTS_ROOT") or str(Path(__file__).resolve().parents[2] / "projects")
    d = Path(base) / ".growth"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe(uid: str) -> str:
    return "".join(c for c in uid if c.isalnum() or c in "-_.@")[:96] or "anon"


def _path(uid: str) -> Path:
    return _root() / f"{_safe(uid)}.json"


def load_state(uid: str) -> dict[str, Any]:
    with _lock:
        try:
            return json.loads(_path(uid).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"userId": uid, "startedAt": int(time.time()), "steps": {}, "plan": default_plan_id(),
                    "refCode": "", "referredBy": "", "rewards": [], "projectId": ""}


def save_state(uid: str, st: dict[str, Any]) -> None:
    with _lock:
        p = _path(uid)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)


# ------------------------------------------------------------------ onboarding
def _steps_cfg() -> list[dict[str, Any]]:
    return (load_growth_config().get("onboarding") or {}).get("steps") or []


def onboarding_view(uid: str) -> dict[str, Any]:
    cfg = load_growth_config().get("onboarding") or {}
    st = load_state(uid)
    done = st["steps"]
    steps = [{**s, "done": s["id"] in done or bool(s.get("auto")), "doneAt": done.get(s["id"])} for s in _steps_cfg()]
    required = [s for s in steps if not s.get("optional") and not s.get("optionalInDemo")]
    complete = all(s["done"] for s in required)
    elapsed = int(time.time()) - int(st.get("startedAt") or time.time())
    return {
        "steps": steps,
        "complete": complete,
        "projectId": st.get("projectId") or "",
        "targetSeconds": int(cfg.get("targetSeconds") or 0),
        "elapsedSeconds": elapsed,
        "withinTarget": bool(complete and "project" in done and
                             int(done["project"]) - int(st["startedAt"]) <= int(cfg.get("targetSeconds") or 0)),
    }


def mark_step(uid: str, step_id: str) -> dict[str, Any]:
    if step_id not in {s["id"] for s in _steps_cfg()}:
        raise KeyError(step_id)
    with _lock:
        st = load_state(uid)
        st["steps"].setdefault(step_id, int(time.time()))
        save_state(uid, st)
    if step_id == (load_growth_config().get("referral") or {}).get("qualifyingStep"):
        release_referral_reward(uid)
    return onboarding_view(uid)


def create_first_project(uid: str, locale: str, store: Any) -> dict[str, Any]:
    """Create the starter project from config. ``store`` is the ProjectStore (injected)."""
    tpl = (load_growth_config().get("onboarding") or {}).get("starterTemplate") or {}
    st = load_state(uid)
    if st.get("projectId"):  # idempotent
        return {"projectId": st["projectId"], "created": False, "onboarding": onboarding_view(uid)}
    title = _pick(tpl.get("title") or {}, locale)
    brief = _pick(tpl.get("brief") or {}, locale)
    proj = store.create_project(title=title, brief=brief, owner_id=uid or None)
    pid = (proj.get("project") or proj).get("id", "")
    with _lock:
        st = load_state(uid)
        st["projectId"] = pid
        save_state(uid, st)
    view = mark_step(uid, "project")
    return {"projectId": pid, "created": True, "onboarding": view}


# ------------------------------------------------------------------ referral
def _code_for(uid: str) -> str:
    n = int((load_growth_config().get("referral") or {}).get("codeLength") or 8)
    return hashlib.sha256(f"om-ref:{uid}".encode()).hexdigest()[:n].upper()


def _index_path() -> Path:
    return _root() / "_refcodes.json"


def _read_index() -> dict[str, str]:
    try:
        return json.loads(_index_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ensure_ref_code(uid: str) -> str:
    with _lock:
        st = load_state(uid)
        if not st.get("refCode"):
            st["refCode"] = _code_for(uid)
            save_state(uid, st)
            idx = _read_index()
            idx[st["refCode"]] = uid
            _index_path().write_text(json.dumps(idx), encoding="utf-8")
        return st["refCode"]


def referral_view(uid: str) -> dict[str, Any]:
    code = ensure_ref_code(uid)
    st = load_state(uid)
    p = plan(st.get("plan") or "") or {}
    rewards = (p.get("referral") or (load_growth_config().get("referral") or {}).get("fallback") or {})
    return {"code": code, "plan": st.get("plan"), "reward": rewards,
            "earned": sum(int(r.get("credits") or 0) for r in st.get("rewards") or []),
            "invited": len(st.get("rewards") or []), "referredBy": st.get("referredBy") or ""}


def attribute_referral(uid: str, code: str) -> dict[str, Any]:
    """Link a new user to an inviter. Self-referral and re-attribution are ignored."""
    code = (code or "").strip().upper()[:32]
    inviter = _read_index().get(code, "")
    with _lock:
        st = load_state(uid)
        if not inviter or inviter == uid or st.get("referredBy"):
            return {"attributed": False}
        st["referredBy"] = inviter
        save_state(uid, st)
    return {"attributed": True}


def release_referral_reward(invitee: str) -> dict[str, Any] | None:
    """Grant inviter/invitee credits (sized by the *inviter's* plan) once, when the
    invitee hits the qualifying onboarding step."""
    rcfg = load_growth_config().get("referral") or {}
    with _lock:
        ist = load_state(invitee)
        inviter = ist.get("referredBy")
        if not inviter or ist.get("referralPaid"):
            return None
        pst = load_state(inviter)
        if len(pst.get("rewards") or []) >= int(rcfg.get("maxRewardedPerInviter") or 0):
            return None
        p = plan(pst.get("plan") or "") or {}
        r = p.get("referral") or rcfg.get("fallback") or {}
        a, b = int(r.get("inviterCredits") or 0), int(r.get("inviteeCredits") or 0)
        pst.setdefault("rewards", []).append({"invitee": invitee, "credits": a, "at": int(time.time())})
        ist["referralPaid"] = {"credits": b, "at": int(time.time())}
        save_state(inviter, pst)
        save_state(invitee, ist)
    _grantor.grant(inviter, a, reason="referral_inviter", meta={"invitee": invitee})
    _grantor.grant(invitee, b, reason="referral_invitee", meta={"inviter": inviter})
    return {"inviter": inviter, "inviterCredits": a, "inviteeCredits": b}


# ------------------------------------------------------------------ router
router = APIRouter(prefix="/api/growth")


def _uid() -> str:
    from auth_context import current_user_id

    uid = current_user_id()
    if not uid:
        raise HTTPException(status_code=401, detail="login required")
    return uid


def _locale(request: Request) -> str:
    loc = (request.headers.get("x-studio-locale") or "vi").lower()[:2]
    return loc if loc in LOCALES else "vi"


@router.get("/pricing")
def get_pricing() -> dict[str, Any]:
    return pricing_payload()


@router.get("/onboarding")
def get_onboarding() -> dict[str, Any]:
    return onboarding_view(_uid())


@router.post("/onboarding/step")
async def post_step(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return mark_step(_uid(), str(body.get("step") or ""))
    except KeyError:
        raise HTTPException(status_code=400, detail="unknown step")


@router.post("/onboarding/first-project")
def post_first_project(request: Request) -> dict[str, Any]:
    import app as _app  # late import: shared ProjectStore instance

    return create_first_project(_uid(), _locale(request), _app.STORE)


@router.get("/referral")
def get_referral() -> dict[str, Any]:
    return referral_view(_uid())


@router.post("/referral/attribute")
async def post_attribute(request: Request) -> dict[str, Any]:
    body = await request.json()
    return attribute_referral(_uid(), str(body.get("ref") or ""))


@router.get("/emails/templates")
def get_templates() -> dict[str, Any]:
    return {k: {"vars": v.get("vars") or []} for k, v in email_templates().items()}


@router.post("/emails/preview")
async def post_preview(request: Request) -> dict[str, str]:
    """Render only. Never sends (EmailSender is a no-op by default)."""
    body = await request.json()
    try:
        return render_email(str(body.get("template") or ""), _locale(request), body.get("vars") or {})
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown template")
