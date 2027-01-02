"""Admin console, part 2: activity log, project media (watch users' videos), settings, pricing.

Same conventions as ``admin_ops``: every function returns ``(http_status, body)``, starts with the
administrator check and audits each mutation.  Reads are bounded (time window, page size, file
count) so they stay cheap on a very large installation.
"""

from __future__ import annotations

import hashlib
import hmac
import mimetypes
import os
import time
from pathlib import Path
from typing import Any

import activity
import backup
import bank_payments
import model_catalog
import storage_quota
import admin_console as ac
import admin_ops as ops
import admin_store
import runtime_settings as rs
import tenancy
import wallet

SIGN_TTL = 600
MAX_FILES = 400
_MEDIA_KINDS = {"videos": "video", "exports": "video", "images": "image", "covers": "image", "audio": "audio"}
_EXT_KIND = {".mp4": "video", ".webm": "video", ".mov": "video", ".m4v": "video", ".png": "image", ".jpg": "image", ".jpeg": "image",
             ".webp": "image", ".gif": "image", ".mp3": "audio", ".wav": "audio", ".m4a": "audio", ".ogg": "audio"}


def _deny(user: dict[str, Any] | None) -> tuple[int, dict[str, Any]] | None:
    return ops._deny(user)


def _lim(query: dict[str, Any], default: int = 0) -> int:
    cfg_max = int(activity.rules_config().get("maxPageSize", 100))
    try:
        n = int(query.get("limit") or default or activity.rules_config().get("pageSize", 50))
    except (TypeError, ValueError):
        n = 50
    return max(1, min(cfg_max, n))


# --------------------------------------------------------------------------- activity


def activity_page(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Keyset-paged, time-windowed feed.  ``nextCursor`` is empty on the last page."""
    if (d := _deny(user)):
        return d
    size = _lim(query)
    since, until = activity.window(query)
    ok_raw = str(query.get("ok") or "")
    rows = activity.get_store().query(
        since=since, until=until, user_id=str(query.get("userId") or ""), tenant_id=str(query.get("tenantId") or ""),
        category=str(query.get("category") or ""), action=str(query.get("action") or ""), target=str(query.get("target") or ""),
        q=str(query.get("q") or "").strip(), ok=True if ok_raw == "1" else False if ok_raw == "0" else None,
        cursor=activity.decode_cursor(str(query.get("cursor") or "")), limit=size + 1)
    more = len(rows) > size
    rows = rows[:size]
    tstore = tenancy.get_store()
    emails: dict[str, str] = {}
    for r in rows:
        if not r["email"] and r["user_id"]:
            if r["user_id"] not in emails:
                u = tstore.get_user(r["user_id"])
                emails[r["user_id"]] = u["email"] if u else ""
            r["email"] = emails[r["user_id"]]
    nxt = activity.encode_cursor(rows[-1]["ts"], rows[-1]["id"]) if more and rows else ""
    return 200, {"ok": True, "events": rows, "nextCursor": nxt, "since": since, "until": until}


def activity_summary(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Counters from the daily rollup (no scan of raw events)."""
    if (d := _deny(user)):
        return d
    try:
        days = max(1, min(int(activity.cfg("maxWindowDays", 92)), int(query.get("days") or 7)))
    except (TypeError, ValueError):
        days = 7
    since_day = int(time.strftime("%Y%m%d", time.gmtime(time.time() - (days - 1) * 86400)))
    rows = activity.get_store().rollup(since_day, str(query.get("tenantId") or ""))
    by_day: dict[int, int] = {}
    by_cat: dict[str, dict[str, int]] = {}
    by_action: dict[str, dict[str, Any]] = {}
    for r in rows:
        by_day[r["day"]] = by_day.get(r["day"], 0) + r["n"]
        c = by_cat.setdefault(r["category"], {"n": 0, "fails": 0})
        c["n"] += r["n"]
        c["fails"] += r["fails"]
        a = by_action.setdefault(r["action"], {"action": r["action"], "category": r["category"], "n": 0, "fails": 0})
        a["n"] += r["n"]
        a["fails"] += r["fails"]
    top = sorted(by_action.values(), key=lambda x: x["n"], reverse=True)[:15]
    series = []
    for i in range(days):
        t = time.time() - (days - 1 - i) * 86400
        k = int(time.strftime("%Y%m%d", time.gmtime(t)))
        series.append({"date": time.strftime("%Y-%m-%d", time.gmtime(t)), "n": by_day.get(k, 0)})
    return 200, {"ok": True, "days": days, "series": series, "categories": by_cat, "top": top,
                 "writer": activity.stats(), "retentionDays": int(activity.cfg("retentionDays", 90))}


# --------------------------------------------------------------------------- project media


def _project_dir(rel_root: Any, pid: str) -> Path | None:
    store = ops._store_ref()
    return store._dir(pid) if store is not None else None  # noqa: SLF001 - same validation as the app


def _scan_media(pdir: Path) -> list[dict[str, Any]]:
    """Newest files first, bounded by MAX_FILES; stat() only, no content reads."""
    base = pdir / "media"
    out: list[dict[str, Any]] = []
    if not base.is_dir():
        return out
    stack = [base]
    while stack and len(out) < MAX_FILES * 4:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(Path(e.path))
                    elif e.is_file(follow_symlinks=False):
                        st = e.stat()
                        rel = Path(e.path).relative_to(pdir).as_posix()
                        ext = Path(e.name).suffix.lower()
                        folder = rel.split("/")[1] if rel.count("/") >= 2 else ""
                        kind = _EXT_KIND.get(ext) or _MEDIA_KINDS.get(folder, "file")
                        out.append({"rel": rel, "name": e.name, "kind": kind, "folder": folder, "bytes": st.st_size, "mtime": int(st.st_mtime)})
        except OSError:
            continue
    out.sort(key=lambda f: f["mtime"], reverse=True)
    return out[:MAX_FILES]


def project_detail(user: dict[str, Any], pid: str) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    store = ops._store_ref()
    pdir = _project_dir(None, pid)
    if store is None or pdir is None or not pdir.is_dir():
        return ac._err(404, "admin_project_not_found", "project not found")
    state = store.load(pid) or {}
    p = state.get("project") or {}
    tstore = tenancy.get_store()
    owner = str(p.get("ownerId") or "")
    u = tstore.get_user(owner) if owner else None
    files = _scan_media(pdir)
    totals: dict[str, int] = {}
    for f in files:
        totals[f["kind"]] = totals.get(f["kind"], 0) + 1
    since, until = activity.window({"days": activity.cfg("maxWindowDays", 92)})
    recent = activity.get_store().query(since=since, until=until, target=pid, limit=30)
    return 200, {"ok": True, "project": {
        "id": pid, "title": p.get("title") or pid, "ownerId": owner, "ownerEmail": u["email"] if u else "",
        "tenantId": str(p.get("tenantId") or ""), "createdAt": p.get("createdAt"), "updatedAt": p.get("updatedAt"),
        "public": bool(p.get("public")), "deleted": bool(p.get("deletedAt")), "genre": p.get("genre") or "",
        "ratio": p.get("ratio") or ""}, "files": files, "totals": totals, "activity": recent}


def _secret() -> bytes:
    return tenancy._secret()  # noqa: SLF001 - same server secret as session tokens


def _sig(pid: str, rel: str, exp: int) -> str:
    return hmac.new(_secret(), f"media|{pid}|{rel}|{exp}".encode(), hashlib.sha256).hexdigest()[:40]


def _safe_rel(pdir: Path, rel: str) -> str | None:
    rel = rel.replace("\\", "/").lstrip("/")
    if not rel or ".." in Path(rel).parts or not rel.startswith("media/"):
        return None
    try:
        (pdir / rel).resolve().relative_to(pdir.resolve())
    except ValueError:
        return None
    return rel


def media_sign(user: dict[str, Any], pid: str, rel: str) -> tuple[int, dict[str, Any]]:
    """Short-lived signed URL: ``<video src>`` cannot send the Authorization header."""
    if (d := _deny(user)):
        return d
    pdir = _project_dir(None, pid)
    safe = _safe_rel(pdir, rel) if pdir else None
    if not safe:
        return ac._err(400, "admin_bad_media_path", "invalid media path")
    exp = int(time.time()) + SIGN_TTL
    ac.audit().record(user, "media.view", pid, {"rel": safe})
    return 200, {"ok": True, "url": f"/api/admin/media-file/{pid}/{safe}?exp={exp}&sig={_sig(pid, safe, exp)}", "expires": exp}


def media_path(pid: str, rel: str, exp: str, sig: str) -> tuple[Path | None, str]:
    """Verify the signature and return the file path (``None`` -> 404)."""
    try:
        e = int(exp)
    except (TypeError, ValueError):
        return None, ""
    pdir = _project_dir(None, pid)
    safe = _safe_rel(pdir, rel) if pdir else None
    if not safe or e < time.time() or not hmac.compare_digest(_sig(pid, safe, e), str(sig)):
        return None, ""
    store = ops._store_ref()
    path = store.ensure_media(pid, safe) if store is not None else None
    if path is None or not Path(path).is_file():
        return None, ""
    return Path(path), mimetypes.guess_type(str(path))[0] or "application/octet-stream"


def reindex(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Rebuild the project index from the project store in a background thread."""
    if (d := _deny(user)):
        return d
    import threading

    store = ops._store_ref()
    if store is None:
        return ac._err(503, "admin_unavailable", "project store unavailable")
    threading.Thread(target=activity.reindex_projects, args=(store,), name="project-reindex", daemon=True).start()
    ac.audit().record(user, "projects.reindex", "", {})
    return 200, {"ok": True}


# --------------------------------------------------------------------------- settings + pricing


def _err(e: rs.SettingError) -> tuple[int, dict[str, Any]]:
    return ac._err(400, e.code, f"{e.code}: {e.key}")


def settings_get(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    return 200, {"ok": True, **rs.catalog()}


def settings_update(user: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    changes = body.get("changes")
    if not isinstance(changes, dict) or not changes:
        return ac._err(400, "setting_invalid", "no changes")
    try:
        res = rs.update(user, changes)
    except rs.SettingError as e:
        return _err(e)
    ac.audit().record(user, "settings.update", ",".join(sorted(changes)), res)
    return 200, {"ok": True, **rs.catalog()}


def pricing_get(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    return 200, {"ok": True, **rs.plans_view()}


def pricing_save(user: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    try:
        res = rs.plans_save(user, body)
    except rs.SettingError as e:
        return _err(e)
    ac.audit().record(user, "pricing.update", "plans", res)
    return 200, {"ok": True, **rs.plans_view()}


# --------------------------------------------------------------------------- router models


def models_get(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    return 200, {"ok": True, "models": model_catalog.load(), "routerReady": bool(model_catalog.router()[0]),
                 "markup": model_catalog.markup(), "tokenPrice": wallet.unit_price("tokens")}


def models_save(user: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    try:
        models = model_catalog.save(body.get("models"), body.get("markup"))
    except model_catalog.CatalogError as e:
        return 400, {"error": f"invalid model list: {e}", "errorKey": f"adm_models_err_{e}"}
    ac.audit().record(user, "models.update", "router", {"models": models, "markup": model_catalog.markup()})
    return models_get(user)


# --------------------------------------------------------------------------- money


def topups_page(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    size = _lim(query, 30)
    try:
        before = int(query.get("before") or 0)
    except (TypeError, ValueError):
        before = 0
    rows = wallet.store().list_topups(status=str(query.get("status") or ""), before=before, limit=size + 1)
    more = len(rows) > size
    rows = rows[:size]
    tstore = tenancy.get_store()
    debtors = []
    for w in wallet.store().debtors(50):
        o = tstore.get_org(w["org_id"])
        debtors.append({"orgId": w["org_id"], "name": o["name"] if o else w["org_id"], "balance": w["balance"],
                        "creditLimit": w["credit_limit"], "mode": w["mode"]})
    return 200, {"ok": True, "items": rows, "nextBefore": rows[-1]["id"] if more else 0, "debtors": debtors,
                 "currency": rs.plans_view()["currency"]}


def topup_decide(user: dict[str, Any], tid: int, action: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    if action not in {"approve", "reject"}:
        return ac._err(400, "setting_invalid", "bad action")
    try:
        amount = int((body or {}).get("amount") or 0)
        row = wallet.decide_topup(tid, action == "approve", str(user.get("email") or ""), amount)
    except wallet.WalletError as e:
        return ac._err(409, e.code, e.code)
    except (TypeError, ValueError):
        return ac._err(400, "admin_invalid_amount", "invalid amount")
    ac.audit().record(user, f"topup.{action}", row["org_id"], {"amount": row["amount"], "ref": row["ref_code"]})
    return 200, {"ok": True, "topup": row}


def bank_page(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Bank transfers received from the payment Worker: waiting ones or the searchable history."""
    if (d := _deny(user)):
        return d
    try:
        before = int(query.get("before") or 0)
    except (TypeError, ValueError):
        before = 0
    size = _lim(query, 30)
    rows = bank_payments.list_rows(str(query.get("status") or ""), size + 1, str(query.get("q") or "")[:100], before)
    more = len(rows) > size
    rows = rows[:size]
    return 200, {"ok": True, "items": rows, "nextBefore": rows[-1]["received_at"] if more else 0,
                 "configured": bool(bank_payments.public_key()), "summary": bank_payments.summary(),
                 "currency": rs.plans_view()["currency"]}


def bank_resolve(user: dict[str, Any], event_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """``action``: credit (default), dismiss, reverse, reopen.  Reversing needs a written reason."""
    if (d := _deny(user)):
        return d
    action = str(body.get("action") or "credit")
    reason = str(body.get("reason") or "").strip()[:200]
    actor = str(user.get("email") or "")
    if action == "reverse" and not reason:
        return ac._err(400, "admin_reason_required", "reason required")
    try:
        if action == "reverse":
            row = bank_payments.reverse(event_id, actor, reason)
        elif action == "delete":
            row = bank_payments.delete(event_id, actor)
        elif action == "reopen":
            row = bank_payments.reopen(event_id, actor)
        elif action in {"credit", "dismiss"}:
            row = bank_payments.resolve(event_id, actor, ref=str(body.get("ref") or ""),
                                        confirm_extra=body.get("confirmExtra") is True, dismiss=action == "dismiss")
        else:
            return ac._err(400, "setting_invalid", "bad action")
    except wallet.WalletError as e:
        return ac._err(409, e.code, e.code)
    ac.audit().record(user, f"bank.{action}", row["org_id"] or "-",
                      {"amount": row["amount"], "ref": row["code"], "event": event_id, "reason": reason})
    return 200, {"ok": True, "tx": row}


def bank_detail(user: dict[str, Any], event_id: str) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    row = bank_payments.detail(event_id)
    if not row:
        return ac._err(404, "bank_tx_not_open", "transfer not found")
    return 200, {"ok": True, "tx": row, "currency": rs.plans_view()["currency"]}


def bank_hooks(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Every call the webhook received, newest first, refused ones included."""
    if (d := _deny(user)):
        return d
    try:
        before = int(query.get("before") or 0)
    except (TypeError, ValueError):
        before = 0
    size = _lim(query, 20)
    rows = bank_payments.hook_page(before, size + 1)
    more = len(rows) > size
    rows = rows[:size]
    return 200, {"ok": True, "items": rows, "nextBefore": rows[-1]["id"] if more else 0}


def bank_hook_delete(user: dict[str, Any], hook_id: int) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    if not bank_payments.delete_hook(hook_id):
        return ac._err(404, "bank_hook_not_found", "log entry not found")
    ac.audit().record(user, "bank.hook_delete", "-", {"id": hook_id})
    return 200, {"ok": True}


def bank_reconcile(user: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    try:
        result = bank_payments.reconcile(str(body.get("statement") or "")[:500_000])
    except wallet.WalletError as e:
        return ac._err(400, e.code, e.code)
    return 200, {"ok": True, **result, "currency": rs.plans_view()["currency"]}


def bank_worker(user: dict[str, Any], retry: bool = False) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    if retry:
        ac.audit().record(user, "bank.retry_deliveries", "-", {})
        return 200, {"ok": True, "worker": bank_payments.worker_call("/retry", "POST")}
    return 200, {"ok": True, "worker": bank_payments.worker_call("/status")}


def bank_block(user: dict[str, Any], org_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Stop (or resume) automatic approval for one workspace."""
    if (d := _deny(user)):
        return d
    if not tenancy.get_store().get_org(org_id):
        return ac._err(404, "admin_user_not_found", "organization not found")
    on = body.get("blocked") is True
    bank_payments.set_blocked(org_id, on, str(user.get("email") or ""))
    ac.audit().record(user, "bank.block" if on else "bank.unblock", org_id, {})
    return wallet_view(user, org_id)


def wallet_terms(user: dict[str, Any], org_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    if not tenancy.get_store().get_org(org_id):
        return ac._err(404, "admin_user_not_found", "organization not found")
    try:
        wallet.set_terms(org_id, str(body.get("mode") or ""), int(body.get("creditLimit") or 0))
    except (wallet.WalletError, TypeError, ValueError) as e:
        return ac._err(400, getattr(e, "code", "wallet_bad_limit"), str(e))
    ac.audit().record(user, "wallet.terms", org_id, {"mode": body.get("mode"), "creditLimit": body.get("creditLimit")})
    return 200, {"ok": True, **wallet.info(org_id)}


def wallet_view(user: dict[str, Any], org_id: str) -> tuple[int, dict[str, Any]]:
    """Everything an administrator needs to manage one workspace's money and plan."""
    if (d := _deny(user)):
        return d
    org = tenancy.get_store().get_org(org_id)
    if not org:
        return ac._err(404, "admin_user_not_found", "organization not found")
    plans = rs.plans_view()
    return 200, {"ok": True, "org": {"id": org_id, "name": org["name"]}, **wallet.info(org_id),
                 "currency": plans["currency"], "plan": wallet.effective_plan(org_id),
                 "plans": [{"id": p["id"], "name": p.get("name"), "priceMonthly": p.get("priceMonthly")} for p in plans["plans"]],
                 "transactions": wallet.store().list_tx(org_id, 0, 20),
                 "topups": wallet.store().list_topups(org=org_id, limit=10),
                 "bankBlocked": bank_payments.is_blocked(org_id),
                 "storage": {**storage_quota.status(org_id, storage_quota.default_root()),
                             "overrideMb": storage_quota.override_mb(org_id),
                             "planMb": storage_quota.plan_mb(wallet.effective_plan(org_id))}}


def backup_status(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    try:
        return 200, {"ok": True, **backup.status()}
    except (backup.BackupError, OSError) as e:
        return ac._err(400, "admin_backup_failed", str(e))


def backup_now(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Start a backup; the page polls ``backup_status`` for the outcome."""
    if (d := _deny(user)):
        return d
    backup.run_in_background()
    ac.audit().record(user, "backup.run", "backup", {})
    return 200, {"ok": True}


def wallet_storage(user: dict[str, Any], org_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """``storageMb``: this workspace's own quota (0 = unlimited), or null to follow its plan."""
    if (d := _deny(user)):
        return d
    if not tenancy.get_store().get_org(org_id):
        return ac._err(404, "admin_user_not_found", "organization not found")
    value = body.get("storageMb")
    if value is None:
        value = storage_quota.FOLLOW_PLAN
    elif isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100_000_000:
        return ac._err(400, "setting_invalid", "bad storage quota")
    before = storage_quota.override_mb(org_id)
    wallet.store().set_fields(org_id, storage_mb=value)
    ac.audit().record(user, "wallet.storage", org_id, {"from": before, "to": value})
    return wallet_view(user, org_id)


def wallet_money(user: dict[str, Any], org_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """``op``: topup (money received), deduct, or set (make the balance equal ``amount``)."""
    if (d := _deny(user)):
        return d
    if not tenancy.get_store().get_org(org_id):
        return ac._err(404, "admin_user_not_found", "organization not found")
    reason = str(body.get("reason") or "").strip()
    if not reason:
        return ac._err(400, "admin_reason_required", "reason required")
    op = str(body.get("op") or "")
    raw = body.get("amount")
    try:
        amount = int(raw)
    except (TypeError, ValueError):
        return ac._err(400, "admin_invalid_amount", "invalid amount")
    limit = int(ac.config()["maxCreditAdjust"])
    if op not in {"topup", "deduct", "set"} or isinstance(raw, bool) or abs(amount) > limit or (op != "set" and amount <= 0):
        return ac._err(400, "admin_invalid_amount", "invalid amount")
    before = int(wallet.info(org_id)["balance"])
    delta = amount if op == "topup" else -amount if op == "deduct" else amount - before
    if delta == 0:
        return ac._err(400, "admin_invalid_amount", "nothing to change")
    try:
        balance = wallet.credit(org_id, delta, kind="topup" if op == "topup" else "adjust", note=reason,
                                actor=str(user.get("email") or ""))
    except wallet.WalletError:
        return ac._err(400, "admin_balance_negative", "balance cannot go below the credit limit")
    ac.audit().record(user, f"wallet.{op}", org_id, {"delta": delta, "from": before, "balance": balance, "reason": reason})
    return wallet_view(user, org_id)


def wallet_plan(user: dict[str, Any], org_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Grant a plan. ``renewAt`` (epoch seconds) is when its fee is next taken; 0 = never charged."""
    if (d := _deny(user)):
        return d
    try:
        renew_at = int(body.get("renewAt") or 0)
    except (TypeError, ValueError):
        return ac._err(400, "setting_invalid", "bad date")
    if renew_at and not time.time() < renew_at < time.time() + 10 * 365 * 86400:
        return ac._err(400, "setting_invalid", "date must be in the future")
    status, payload = ac.set_org_plan(user, org_id, str(body.get("plan") or ""))
    if status != 200:
        return status, payload
    wallet.store().set_fields(org_id, plan_until=renew_at)
    ac.audit().record(user, "wallet.plan_renewal", org_id, {"renewAt": renew_at})
    return wallet_view(user, org_id)
