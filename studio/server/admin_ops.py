"""Platform-admin operations: dashboard stats, user / workspace management, sign-in log,
projects, social jobs, system status, and "view as user" (impersonation).

Every function returns ``(http_status, body)`` and starts with the administrator check
(``admin_console.is_admin``); every mutating action is written to the audit trail.
"""

from __future__ import annotations

import os
import platform
import time
from pathlib import Path
from typing import Any, Callable

import admin_console as ac
import admin_store
import tenancy

IMPERSONATION_TTL = 30 * 60
PAGE_MAX = 100

_store_ref: Callable[[], Any] = lambda: None
_root_ref: Callable[[], Path | None] = lambda: None


def configure(store_ref: Callable[[], Any], root_ref: Callable[[], Path | None]) -> None:
    """app.py passes late-bound getters (tests monkeypatch STORE / PROJECTS_ROOT)."""
    global _store_ref, _root_ref
    _store_ref, _root_ref = store_ref, root_ref


# --------------------------------------------------------------------------- helpers


def _deny(user: dict[str, Any] | None) -> tuple[int, dict[str, Any]] | None:
    return None if ac.is_admin(user) else ac._forbidden()


def _page(query: dict[str, Any], default: int = 25) -> tuple[int, int]:
    try:
        size = max(1, min(PAGE_MAX, int(query.get("limit") or default)))
    except (TypeError, ValueError):
        size = default
    try:
        page = max(1, int(query.get("page") or 1))
    except (TypeError, ValueError):
        page = 1
    return size, (page - 1) * size


def _all_orgs(store: Any) -> list[dict[str, Any]]:
    if hasattr(store, "orgs"):
        return [dict(o) for o in store.orgs.values()]
    return store._all("SELECT id,name,EXTRACT(EPOCH FROM created_at)::bigint FROM saas_orgs ORDER BY created_at DESC",
                      (), ["id", "name", "created_at"])


def _is_verified(store: Any, uid: str) -> bool:
    try:
        return bool(store.is_email_verified(uid))
    except Exception:  # noqa: BLE001
        return False


def _mfa_on(store: Any, uid: str) -> bool:
    try:
        t = store.get_totp(uid)
        return bool(t and t.get("enabled"))
    except Exception:  # noqa: BLE001
        return False


def _pending(uid: str) -> dict[str, Any] | None:
    root = _root_ref()
    if not root:
        return None
    try:
        import privacy_data

        return privacy_data.pending_deletions(root).get(uid)
    except Exception:  # noqa: BLE001
        return None


_CAP = admin_store.COUNT_CAP


def _is_pg(store: Any) -> bool:
    return not hasattr(store, "users")


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _default_plan() -> str:
    return ac.default_plan()


def _owned_counts(uids: list[str]) -> dict[str, int]:
    try:
        import activity

        return activity.get_store().index_counts(uids)
    except Exception:  # noqa: BLE001
        return {}


def _project_row(r: dict[str, Any]) -> dict[str, Any]:
    return {"id": r["project_id"], "title": r["title"], "tenantId": r["tenant_id"], "ownerId": r["owner_id"],
            "updatedAt": r["updated_at"], "createdAt": r["created_at"], "deleted": bool(r["deleted"]), "public": bool(r["is_public"])}


def _user_projects(uid: str = "", tenant_id: str = "", limit: int = 100) -> list[dict[str, Any]]:
    try:
        import activity

        return [_project_row(r) for r in activity.get_store().index_query(owner_id=uid, tenant_id=tenant_id, limit=limit)]
    except Exception:  # noqa: BLE001
        return []


def _users_sql(store: Any, q: str, status: str, plan: str, sort: str, pending: list[str], size: int, off: int) -> tuple[list[dict[str, Any]], int]:
    w, a = ["TRUE"], []
    if q:
        w.append("(u.email ILIKE %s OR u.name ILIKE %s OR u.id = %s)")
        a += [_like(q), _like(q), q]
    if status == "disabled":
        w.append("u.disabled")
    elif status == "active":
        w.append("NOT u.disabled")
    elif status == "pending_deletion":
        w.append("u.id = ANY(%s)")
        a.append(pending or [""])
    if plan:
        w.append("EXISTS (SELECT 1 FROM saas_members m LEFT JOIN saas_org_plans p ON p.org_id=m.org_id "
                 "WHERE m.user_id=u.id AND COALESCE(p.plan,%s)=%s)")
        a += [_default_plan(), plan]
    where = " AND ".join(w)
    total = store._all(f"SELECT COUNT(*) FROM (SELECT 1 FROM saas_users u WHERE {where} LIMIT {_CAP + 1}) t", tuple(a), ["n"])[0]["n"]
    order = "u.email" if sort == "email" else "u.created_at DESC"
    rows = store._all(
        f"SELECT u.id,u.email,u.name,u.token_version,u.disabled,EXTRACT(EPOCH FROM u.created_at)::bigint FROM saas_users u "
        f"WHERE {where} ORDER BY {order} LIMIT %s OFFSET %s", tuple(a + [size, off]),
        ["id", "email", "name", "token_version", "disabled", "created_at"])
    return rows, int(total)


def _user_stats(store: Any, now: int) -> dict[str, Any]:
    day = 86400
    if _is_pg(store):
        r = store._all(
            "SELECT COUNT(*), COUNT(*) FILTER (WHERE disabled), COUNT(*) FILTER (WHERE created_at >= to_timestamp(%s)), "
            "COUNT(*) FILTER (WHERE created_at >= to_timestamp(%s)) FROM saas_users", (now - 7 * day, now - 30 * day),
            ["total", "disabled", "new7", "new30"])[0]
        by = {k: int(n) for k, n in (tuple(x.values()) for x in store._all(
            "SELECT to_char(created_at AT TIME ZONE 'UTC','YYYY-MM-DD'), COUNT(*) FROM saas_users WHERE created_at >= to_timestamp(%s) GROUP BY 1",
            (now - 29 * day,), ["d", "n"]))}
        orgs = int(store._all("SELECT COUNT(*) FROM saas_orgs", (), ["n"])[0]["n"])
        plans = {k: int(n) for k, n in (tuple(x.values()) for x in store._all(
            "SELECT COALESCE(p.plan,%s), COUNT(*) FROM saas_orgs o LEFT JOIN saas_org_plans p ON p.org_id=o.id GROUP BY 1",
            (_default_plan(),), ["p", "n"]))}
        return {"total": int(r["total"]), "disabled": int(r["disabled"]), "new7": int(r["new7"]), "new30": int(r["new30"]),
                "byDay": by, "orgs": orgs, "plans": plans}
    users = ac._all_users(store)
    created = [int(u.get("created_at") or 0) for u in users]
    by: dict[str, int] = {}
    for t in created:
        if t >= now - 29 * day:
            k = time.strftime("%Y-%m-%d", time.gmtime(t))
            by[k] = by.get(k, 0) + 1
    orgs_l = _all_orgs(store)
    plans: dict[str, int] = {}
    for o in orgs_l:
        pl = ac._billing.get_plan(o["id"])
        plans[pl] = plans.get(pl, 0) + 1
    return {"total": len(users), "disabled": sum(1 for u in users if u.get("disabled")),
            "new7": sum(1 for t in created if t >= now - 7 * day), "new30": sum(1 for t in created if t >= now - 30 * day),
            "byDay": by, "orgs": len(orgs_l), "plans": plans}


_dash_cache: list[Any] = [0.0, None]


def _org_view(store: Any, o: dict[str, Any]) -> dict[str, Any]:
    members = store.list_members(o["id"])
    return {"id": o["id"], "name": o["name"], "createdAt": o.get("created_at"), "members": len(members),
            "plan": ac._billing.get_plan(o["id"]), "credits": ac._billing.balance(o["id"])}


def _user_row(store: Any, u: dict[str, Any], last: dict[str, int], owned: dict[str, int]) -> dict[str, Any]:
    orgs = store.list_user_orgs(u["id"])
    return {
        "id": u["id"], "email": u["email"], "name": u.get("name", ""), "disabled": bool(u.get("disabled")),
        "createdAt": u.get("created_at"), "lastLoginAt": last.get(u["id"]),
        "emailVerified": _is_verified(store, u["id"]), "mfa": _mfa_on(store, u["id"]),
        "isAdmin": u["email"].lower() in ac.admin_emails(), "pendingDeletion": bool(_pending(u["id"])),
        "projects": int(owned.get(u["id"], 0)),
        "orgs": [{"id": o["id"], "name": o["name"], "role": o["role"], "plan": ac._billing.get_plan(o["id"])} for o in orgs],
    }


# --------------------------------------------------------------------------- dashboard


def dashboard(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    store = tenancy.get_store()
    pg = _is_pg(store)
    ttl = float(ac.config().get("dashboardCacheSec", 30))
    if pg and _dash_cache[1] is not None and time.time() - _dash_cache[0] < ttl:
        return 200, _dash_cache[1]
    st = admin_store.get()
    now = int(time.time())
    day = 86400
    us = _user_stats(store, now)
    agg = st.login_aggregate(now, 30)
    series = []
    for i in range(30):
        key = time.strftime("%Y-%m-%d", time.gmtime(now - (29 - i) * day))
        series.append({"date": key, "signups": us["byDay"].get(key, 0), "logins": agg["byDay"].get(key, {}).get("logins", 0),
                       "failed": agg["byDay"].get(key, {}).get("failed", 0)})
    try:
        import social_publish

        sj = social_publish.admin_list("", 1000)
        social = {s: sum(1 for j in sj if j["status"] == s) for s in ("queued", "processing", "published", "failed", "cancelled")}
    except Exception:  # noqa: BLE001
        social = {}
    try:
        from job_queue import queue_stats

        queue = queue_stats()
    except Exception:  # noqa: BLE001
        queue = {}
    try:
        import activity

        owned_total = activity.get_store().index_count()
    except Exception:  # noqa: BLE001
        owned_total = 0
    root = _root_ref()
    pend = 0
    if root:
        try:
            import privacy_data

            pend = len(privacy_data.pending_deletions(root))
        except Exception:  # noqa: BLE001
            pass
    body = {
        "ok": True,
        "totals": {"users": us["total"], "disabled": us["disabled"], "orgs": us["orgs"], "projects": owned_total,
                   "new7d": us["new7"], "new30d": us["new30"], "active24h": agg["active1"], "active7d": agg["active7"],
                   "failedLogins24h": agg["failed24h"], "pendingDeletions": pend},
        "series": series, "plans": us["plans"], "social": social, "queue": queue,
    }
    if pg:
        _dash_cache[0], _dash_cache[1] = time.time(), body
    return 200, body


# --------------------------------------------------------------------------- users


def users_page(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    store = tenancy.get_store()
    q = str(query.get("q") or "").strip()
    status = str(query.get("status") or "")
    plan = str(query.get("plan") or "")
    sort = str(query.get("sort") or "created")
    size, off = _page(query)
    if _is_pg(store):  # SQL paging: only one page of rows ever leaves the database
        pend: list[str] = []
        if status == "pending_deletion" and _root_ref():
            import privacy_data

            pend = list(privacy_data.pending_deletions(_root_ref()).keys())
        page, total = _users_sql(store, q, status, plan, sort, pend, size, off)
        capped = total > _CAP
        total = min(total, _CAP)
    else:
        ql = q.lower()
        rows = [u for u in ac._all_users(store) if not ql or ql in u["email"].lower() or ql in (u.get("name") or "").lower() or ql == u["id"]]
        if status == "disabled":
            rows = [u for u in rows if u.get("disabled")]
        elif status == "active":
            rows = [u for u in rows if not u.get("disabled")]
        elif status == "pending_deletion":
            rows = [u for u in rows if _pending(u["id"])]
        if plan:
            rows = [u for u in rows if any(ac._billing.get_plan(o["id"]) == plan for o in store.list_user_orgs(u["id"]))]
        if sort == "last_login":
            last_all = admin_store.get().last_logins([u["id"] for u in rows])
            rows.sort(key=lambda u: last_all.get(u["id"], 0), reverse=True)
        elif sort == "email":
            rows.sort(key=lambda u: u["email"])
        else:
            rows.sort(key=lambda u: u.get("created_at") or 0, reverse=True)
        total, capped, page = len(rows), False, rows[off:off + size]
    ids = [u["id"] for u in page]
    last = admin_store.get().last_logins(ids)
    owned = _owned_counts(ids)
    return 200, {"ok": True, "total": total, "capped": capped, "page": off // size + 1, "limit": size,
                 "users": [_user_row(store, u, last, owned) for u in page]}


def user_detail(user: dict[str, Any], uid: str) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    store = tenancy.get_store()
    u = store.get_user(uid)
    if not u:
        return ac._err(404, "admin_user_not_found", "user not found")
    last = admin_store.get().last_logins([uid])
    if not u.get("created_at"):  # PgStore.get_user omits it
        if _is_pg(store):
            r = store._all("SELECT EXTRACT(EPOCH FROM created_at)::bigint FROM saas_users WHERE id=%s", (uid,), ["c"])
            created = r[0]["c"] if r else None
        else:
            created = next((x.get("created_at") for x in ac._all_users(store) if x["id"] == uid), None)
        u = {**u, "created_at": created}
    row = _user_row(store, u, last, _owned_counts([uid]))
    events, _ = admin_store.get().query_events(user_id=uid, limit=30)
    audit_rows, _ = admin_store.get().query_audit(target=uid, limit=30)
    orgs = []
    for o in store.list_user_orgs(uid):
        ms = store.list_members(o["id"])
        orgs.append({**o, "plan": ac._billing.get_plan(o["id"]), "credits": ac._billing.balance(o["id"]),
                     "members": [{"userId": m["user_id"], "email": m["email"], "name": m.get("name", ""), "role": m["role"]} for m in ms]})
    social = []
    try:
        import social_connect

        for o in store.list_user_orgs(uid):
            social += [social_connect.public_view(c) for c in social_connect.get_store().list_conns(o["id"], uid)]
    except Exception:  # noqa: BLE001
        social = []
    return 200, {"ok": True, "user": row, "orgs": orgs, "events": events, "audit": audit_rows,
                 "projects": _user_projects(uid=uid), "social": social, "pending": _pending(uid),
                 "tokenVersion": u.get("token_version")}


def _target_guard(actor: dict[str, Any], target: dict[str, Any], action: str) -> tuple[int, dict[str, Any]] | None:
    is_other_admin = target["email"].lower() in ac.admin_emails() and target["id"] != actor["id"]
    if action == "impersonate" and target["email"].lower() in ac.admin_emails():
        return ac._err(400, "admin_cannot_target_admin", "cannot do that to an administrator")
    if action in {"disable", "soft_delete", "impersonate", "reset_password", "revoke_sessions", "reset_mfa", "purge"} and is_other_admin:
        return ac._err(400, "admin_cannot_target_admin", "cannot do that to another administrator")
    if action in {"disable", "soft_delete", "impersonate"} and target["id"] == actor["id"]:
        return ac._err(400, "admin_cannot_disable_self", "cannot do that to yourself")
    return None


def user_action(user: dict[str, Any], uid: str, action: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    store = tenancy.get_store()
    target = store.get_user(uid)
    if not target:
        return ac._err(404, "admin_user_not_found", "user not found")
    if (g := _target_guard(user, target, action)):
        return g
    reason = str(body.get("reason") or "").strip()[:300]
    log = lambda a, extra=None: ac.audit().record(user, a, uid, {"email": target["email"], "reason": reason, **(extra or {})})  # noqa: E731
    if action in {"disable", "enable"}:
        return ac.set_user_disabled(user, uid, action == "disable", reason)
    if action == "revoke_sessions":
        store.bump_token_version(uid)
        log("user.sessions_revoked")
        return 200, {"ok": True}
    if action == "reset_mfa":
        store.delete_totp(uid)
        store.bump_token_version(uid)
        log("user.mfa_reset")
        return 200, {"ok": True}
    if action == "verify_email":
        store.set_email_verified(uid)
        log("user.email_verified")
        return 200, {"ok": True}
    if action == "reset_password":
        import account_security

        raw = account_security._new_token(store, uid, "reset", account_security.RESET_TTL)
        log("user.password_reset_link")
        base = (os.environ.get("STUDIO_PUBLIC_URL") or "").rstrip("/")
        return 200, {"ok": True, "link": f"{base}/#/reset-password?token={raw}", "token": raw,
                     "expiresIn": account_security.RESET_TTL}
    if action == "soft_delete":
        import privacy_data

        root, st = _root_ref(), _store_ref()
        tenants = [o["id"] for o in store.list_user_orgs(uid)
                   if all(m["user_id"] == uid for m in store.list_members(o["id"]))]
        store.bump_token_version(uid)
        sched = privacy_data.soft_delete_user_data(st, root, uid, tenants)
        log("user.soft_delete", {"purgeAfter": sched.get("purgeAfter")})
        return 200, {"ok": True, "schedule": sched}
    if action == "purge":
        import privacy_data

        if not _pending(uid):
            return ac._err(409, "admin_not_pending", "user is not pending deletion")
        done = privacy_data.purge_due(_store_ref(), _root_ref(), now=time.time() + 10 * 365 * 86400, uid=uid)
        log("user.purge", {"purged": done})
        return 200, {"ok": True, "purged": done}
    if action == "restore":
        import privacy_data

        ok = privacy_data.restore_user_data(_store_ref(), _root_ref(), uid)
        log("user.restore")
        return 200, {"ok": True, "restored": bool(ok)}
    if action == "impersonate":
        if target.get("disabled"):
            return ac._err(400, "admin_user_disabled", "user is disabled")
        orgs = store.list_user_orgs(uid)
        if not orgs:
            return ac._err(400, "admin_no_workspace", "user has no workspace")
        tid = str(body.get("tenantId") or orgs[0]["id"])
        member = store.get_member(tid, uid)
        if not member:
            return ac._err(400, "admin_no_workspace", "user is not in that workspace")
        token = tenancy.issue_token(target, tid, IMPERSONATION_TTL, imp=user["id"])
        log("user.impersonate", {"tenantId": tid, "ttl": IMPERSONATION_TTL})
        admin_store.log_event("admin_impersonation", user_id=uid, email=target["email"], detail={"by": user.get("email")})
        return 200, {"ok": True, "data": {
            "token": token, "accessToken": token, "expiresIn": IMPERSONATION_TTL, "userId": uid, "username": target["name"] or target["email"],
            "email": target["email"], "tenantId": tid, "role": member["role"], "saas": True,
            "orgs": store.list_user_orgs(uid), "impersonatedBy": user.get("email")}}
    return ac._err(400, "admin_unknown_action", "unknown action")


def set_member_role(user: dict[str, Any], org_id: str, uid: str, role: str) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    store = tenancy.get_store()
    if role not in {"owner", "admin", "member", "viewer"}:
        return ac._err(400, "admin_unknown_action", "invalid role")
    if not store.get_member(org_id, uid):
        return ac._err(404, "admin_user_not_found", "member not found")
    store.set_member_role(org_id, uid, role)
    ac.audit().record(user, "member.role", uid, {"orgId": org_id, "role": role})
    return 200, {"ok": True}


# --------------------------------------------------------------------------- workspaces


def orgs_page(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    store = tenancy.get_store()
    q = str(query.get("q") or "").strip()
    plan = str(query.get("plan") or "")
    size, off = _page(query)
    if _is_pg(store):
        w, a = ["TRUE"], [_default_plan()]
        if q:
            w.append("(o.name ILIKE %s OR o.id = %s)")
            a += [_like(q), q]
        if plan:
            w.append("COALESCE(p.plan,%s)=%s")
            a += [_default_plan(), plan]
        frm = "FROM saas_orgs o LEFT JOIN saas_org_plans p ON p.org_id=o.id WHERE " + " AND ".join(w)
        total = int(store._all(f"SELECT COUNT(*) FROM (SELECT 1 {frm.replace('FROM', 'FROM', 1)} LIMIT {_CAP + 1}) t", tuple(a[1:]), ["n"])[0]["n"])
        page = store._all(f"SELECT o.id,o.name,EXTRACT(EPOCH FROM o.created_at)::bigint {frm} ORDER BY o.created_at DESC LIMIT %s OFFSET %s",
                          tuple(a[1:] + [size, off]), ["id", "name", "created_at"])
    else:
        ql = q.lower()
        rows = [o for o in _all_orgs(store) if not ql or ql in o["name"].lower() or ql == o["id"]]
        rows.sort(key=lambda o: o.get("created_at") or 0, reverse=True)
        if plan:
            rows = [o for o in rows if ac._billing.get_plan(o["id"]) == plan]
        total, page = len(rows), rows[off:off + size]
    return 200, {"ok": True, "total": min(total, _CAP), "capped": total > _CAP, "page": off // size + 1, "limit": size,
                 "orgs": [_org_view(store, o) for o in page], "plans": ac.plan_ids()}


def org_detail(user: dict[str, Any], org_id: str) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    store = tenancy.get_store()
    o = store.get_org(org_id)
    if not o:
        return ac._err(404, "admin_user_not_found", "organization not found")
    members = store.list_members(org_id)
    projects = _user_projects(tenant_id=org_id)
    audit_rows, _ = admin_store.get().query_audit(target=org_id, limit=30)
    usage: dict[str, Any] = {}
    try:
        import metering

        plan = ac._billing.get_plan(org_id)
        lim = metering.plan_limits(plan)
        t = f"t:{org_id}"
        usage = {period: {m: {"used": metering.used(t, period, m), "limit": lim[period][m]} for m in lim[period]} for period in lim}
    except Exception:  # noqa: BLE001
        usage = {}
    return 200, {"ok": True, "org": _org_view(store, {**o}), "members": [
        {"userId": m["user_id"], "email": m["email"], "name": m.get("name", ""), "role": m["role"]} for m in members],
        "projects": projects[:100], "ledger": admin_store.get().list_ledger(org_id, 50), "audit": audit_rows,
        "usage": usage, "wallet": _wallet_info(org_id), "plans": ac.plan_ids(), "meteringEnabled": _metering_on()}


def _wallet_info(org_id: str) -> dict[str, Any]:
    import wallet

    return wallet.info(org_id)


def _metering_on() -> bool:
    try:
        import metering

        return metering.enabled()
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- logs, projects, social, system


def events_page(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    size, off = _page(query, 50)
    ok_raw = str(query.get("ok") or "")
    ok = True if ok_raw == "1" else False if ok_raw == "0" else None
    try:
        since = int(query.get("since") or 0)
    except (TypeError, ValueError):
        since = 0
    if not since and not query.get("userId"):  # unbounded scans of a big log would lag the database
        since = int(time.time()) - int(ac.config().get("eventsWindowDays", 30)) * 86400
    rows, total = admin_store.get().query_events(q=str(query.get("q") or "").strip(), event=str(query.get("event") or ""),
                                                 ok=ok, user_id=str(query.get("userId") or ""), since=since, limit=size, offset=off)
    return 200, {"ok": True, "total": total, "page": off // size + 1, "limit": size, "events": rows}


def audit_page(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    size, off = _page(query, 50)
    rows, total = ac.audit().page(size, off, str(query.get("action") or ""), str(query.get("target") or ""), str(query.get("q") or ""))
    return 200, {"ok": True, "total": total, "page": off // size + 1, "limit": size, "entries": rows}


def projects_page(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Keyset-paged over the project index (one narrow table), never the project files."""
    if (d := _deny(user)):
        return d
    import activity

    ix = activity.get_store()
    size = max(1, min(PAGE_MAX, int(query.get("limit") or 30) if str(query.get("limit") or "30").isdigit() else 30))
    cur = None
    raw = str(query.get("cursor") or "")
    if "." in raw:
        a, _, b = raw.partition(".")
        if a.isdigit():
            cur = (int(a), b)
    rows = ix.index_query(q=str(query.get("q") or "").strip(), owner_id=str(query.get("ownerId") or ""),
                          tenant_id=str(query.get("tenantId") or ""), cursor=cur, limit=size + 1)
    more = len(rows) > size
    rows = rows[:size]
    tstore = tenancy.get_store()
    emails: dict[str, str] = {}
    out = []
    for r in rows:
        o = r["owner_id"]
        if o and o not in emails:
            u = tstore.get_user(o)
            emails[o] = u["email"] if u else ""
        out.append({**_project_row(r), "ownerEmail": emails.get(o, "")})
    nxt = f"{rows[-1]['updated_at']}.{rows[-1]['project_id']}" if more and rows else ""
    return 200, {"ok": True, "total": ix.index_count(), "limit": size, "projects": out, "nextCursor": nxt}


def social_page(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    import social_publish

    tstore = tenancy.get_store()
    jobs = social_publish.admin_list(str(query.get("status") or ""), 200)
    cache: dict[str, str] = {}
    for j in jobs:
        uid = j["userId"]
        if uid not in cache:
            u = tstore.get_user(uid)
            cache[uid] = u["email"] if u else ""
        j["userEmail"] = cache[uid]
    return 200, {"ok": True, "jobs": jobs}


def _activity_health() -> dict[str, Any]:
    try:
        import activity

        return {**activity.stats(), "enabled": activity.enabled(), "retentionDays": int(activity.cfg("retentionDays", 90)),
                "projectsIndexed": activity.get_store().index_count()}
    except Exception:  # noqa: BLE001
        return {}


def system_info(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if (d := _deny(user)):
        return d
    pg: dict[str, Any] = {"enabled": False}
    try:
        import pg_backend

        pg = pg_backend.ping()
    except Exception as exc:  # noqa: BLE001
        pg = {"enabled": False, "error": str(exc)[:120]}
    redis_ok = None
    try:
        from job_queue import get_redis, queue_stats

        r = get_redis()
        redis_ok = bool(r and r.ping())
        queue = queue_stats()
    except Exception:  # noqa: BLE001
        queue = {}
    root = _root_ref()
    disk: dict[str, Any] = {}
    if root and Path(root).exists():
        import shutil

        u = shutil.disk_usage(root)
        disk = {"total": u.total, "used": u.used, "free": u.free, "root": str(root)}
    env = lambda k: bool((os.environ.get(k) or "").strip())  # noqa: E731
    return 200, {"ok": True, "python": platform.python_version(), "host": platform.node(), "time": int(time.time()),
                 "postgres": {k: pg.get(k) for k in ("enabled", "ok", "projects", "media", "kv") if k in pg},
                 "redis": redis_ok, "queue": queue, "disk": disk,
                 "flags": {"saasMode": tenancy.enabled(), "metering": _metering_on(), "mediaStorage": os.environ.get("STUDIO_MEDIA_STORAGE") or "default",
                           "secretsKey": env("STUDIO_SECRETS_KEY"), "adminAllowlist": env("STUDIO_ADMIN_ALLOWED_IPS"),
                           "tiktok": env("SOCIAL_TIKTOK_CLIENT_KEY"), "youtube": env("SOCIAL_YOUTUBE_CLIENT_ID"),
                           "objectStore": env("MINIO_ENDPOINT")},
                 "admins": sorted(ac.admin_emails()), "activity": _activity_health()}
