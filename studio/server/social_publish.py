"""Publish finished videos to the TikTok / YouTube accounts the USER linked, and report the outcome to that user.

Flow: ``enqueue`` (manual API or the auto-publish hook) -> job ``queued`` -> a background worker uploads
(``uploading`` is internal; the job sits in ``processing`` while the platform transcodes/moderates it) ->
``published`` or ``failed``. Policy rejections, expired authorisation, quota, bad media... all end as a
``failed`` job with a *category* + the provider's short code, and an in-app notification (+ optional
email through ``set_mailer``) addressed ONLY to the owner of the account. Transient errors are retried
with back-off; policy/auth/media errors are not (retrying would only repeat the violation).

Isolation: a job carries (tenant, user, account); every read/mutation re-checks that triple.
Dedup: the same (account, project, file fingerprint) is never posted twice unless the user retries.
No real network is used by the tests: the transport is injected (``social_connect.set_transport``).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import social_connect
import social_providers
from social_providers import PublishError

log = logging.getLogger("studio.social.publish")

ACTIVE = ("queued", "processing")
DEFAULTS = {"pollIntervalSec": 20, "maxPolls": 90, "maxAttempts": 3, "retryBackoffSec": 60, "maxPending": 20,
            "maxBytes": 4 * 1024 ** 3, "extensions": [".mp4", ".mov", ".webm", ".m4v"], "leaseSec": 900}


def cfg() -> dict[str, Any]:
    try:
        from platform_config import load_platform_config

        return {**DEFAULTS, **((load_platform_config().get("socialPublish")) or {})}
    except Exception:  # noqa: BLE001
        return dict(DEFAULTS)


# --------------------------------------------------------------------------- hooks wired by app.py

_resolver: Callable[[str, str], Path | None] | None = None  # (project_id, rel) -> local file
_project_info: Callable[[str], dict[str, Any] | None] | None = None  # project_id -> {"title","ownerId","tenantId"}
_mailer: Callable[[dict[str, Any]], None] | None = None


def configure(resolver: Callable[[str, str], Path | None], project_info: Callable[[str], dict[str, Any] | None]) -> None:
    global _resolver, _project_info
    _resolver, _project_info = resolver, project_info


def set_mailer(fn: Callable[[dict[str, Any]], None] | None) -> None:
    """``fn({"to","template","jobId","provider","status","category","code"})`` — default: nothing is sent."""
    global _mailer
    _mailer = fn


# --------------------------------------------------------------------------- store (jobs + notifications)


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.notes: dict[str, dict[str, Any]] = {}

    def put_job(self, job: dict[str, Any]) -> None:
        with self._lock:
            self.jobs[job["id"]] = json.loads(json.dumps(job))

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            j = self.jobs.get(job_id)
            return json.loads(json.dumps(j)) if j else None

    def list_jobs(self, tenant_id: str, user_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = [j for j in self.jobs.values() if j["tenant_id"] == tenant_id and j["user_id"] == user_id]
        rows.sort(key=lambda j: j["created_at"], reverse=True)
        return [json.loads(json.dumps(j)) for j in rows[:limit]]

    def jobs_for_account(self, conn_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [json.loads(json.dumps(j)) for j in self.jobs.values() if j["conn_id"] == conn_id]

    def list_all(self, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = [j for j in self.jobs.values() if not status or j["status"] == status]
        rows.sort(key=lambda j: j["created_at"], reverse=True)
        return [json.loads(json.dumps(j)) for j in rows[:limit]]

    def claim_due(self, now: float, lease: int, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for j in sorted(self.jobs.values(), key=lambda j: j["next_run_at"]):
                if j["status"] in ACTIVE and j["next_run_at"] <= now and j.get("lease_until", 0) <= now:
                    j["lease_until"] = now + lease
                    out.append(json.loads(json.dumps(j)))
                    if len(out) >= limit:
                        break
            return out

    def put_note(self, note: dict[str, Any]) -> None:
        with self._lock:
            self.notes[note["id"]] = dict(note)

    def list_notes(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = [dict(n) for n in self.notes.values() if n["user_id"] == user_id]
        rows.sort(key=lambda n: n["created_at"], reverse=True)
        return rows[:limit]

    def mark_read(self, user_id: str) -> None:
        with self._lock:
            for n in self.notes.values():
                if n["user_id"] == user_id:
                    n["read"] = True


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS social_publish_jobs (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    conn_id TEXT NOT NULL,
    status TEXT NOT NULL,
    next_run_at DOUBLE PRECISION NOT NULL DEFAULT 0,
    lease_until DOUBLE PRECISION NOT NULL DEFAULT 0,
    created_at BIGINT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS social_publish_jobs_user ON social_publish_jobs (tenant_id, user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS social_publish_jobs_due ON social_publish_jobs (status, next_run_at);
CREATE TABLE IF NOT EXISTS social_notifications (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at BIGINT NOT NULL,
    read BOOLEAN NOT NULL DEFAULT FALSE,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS social_notifications_user ON social_notifications (user_id, created_at DESC);
"""
_INDEXED = ("id", "tenant_id", "user_id", "conn_id", "status", "next_run_at", "lease_until", "created_at")


class PgStore:
    def __init__(self) -> None:
        import pg_backend

        self._pg = pg_backend
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)

    def _q(self, sql: str, args: tuple = (), fetch: str = "") -> Any:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, args)
            if fetch == "one":
                return cur.fetchone()
            if fetch == "all":
                return cur.fetchall()
            return cur.rowcount

    @staticmethod
    def _job(row: Any) -> dict[str, Any]:
        data = json.loads(row[-1])
        data.update(dict(zip(_INDEXED, row[:-1])))
        return data

    def put_job(self, job: dict[str, Any]) -> None:
        rest = {k: v for k, v in job.items() if k not in _INDEXED}
        vals = [job.get(k, 0) for k in _INDEXED]
        self._q("INSERT INTO social_publish_jobs (id,tenant_id,user_id,conn_id,status,next_run_at,lease_until,created_at,data) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO UPDATE SET status=EXCLUDED.status,"
                "next_run_at=EXCLUDED.next_run_at,lease_until=EXCLUDED.lease_until,data=EXCLUDED.data",
                (*vals, json.dumps(rest)))

    _SEL = "SELECT id,tenant_id,user_id,conn_id,status,next_run_at,lease_until,created_at,data FROM social_publish_jobs"

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self._q(f"{self._SEL} WHERE id=%s", (job_id,), "one")
        return self._job(row) if row else None

    def list_jobs(self, tenant_id: str, user_id: str, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._q(f"{self._SEL} WHERE tenant_id=%s AND user_id=%s ORDER BY created_at DESC LIMIT %s",
                       (tenant_id, user_id, limit), "all")
        return [self._job(r) for r in rows]

    def jobs_for_account(self, conn_id: str) -> list[dict[str, Any]]:
        return [self._job(r) for r in self._q(f"{self._SEL} WHERE conn_id=%s", (conn_id,), "all")]

    def list_all(self, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        if status:
            rows = self._q(f"{self._SEL} WHERE status=%s ORDER BY created_at DESC LIMIT %s", (status, limit), "all")
        else:
            rows = self._q(f"{self._SEL} ORDER BY created_at DESC LIMIT %s", (limit,), "all")
        return [self._job(r) for r in rows]

    def claim_due(self, now: float, lease: int, limit: int) -> list[dict[str, Any]]:
        rows = self._q(
            "UPDATE social_publish_jobs SET lease_until=%s WHERE id IN (SELECT id FROM social_publish_jobs "
            "WHERE status IN ('queued','processing') AND next_run_at<=%s AND lease_until<=%s "
            "ORDER BY next_run_at LIMIT %s FOR UPDATE SKIP LOCKED) "
            "RETURNING id,tenant_id,user_id,conn_id,status,next_run_at,lease_until,created_at,data",
            (now + lease, now, now, limit), "all")
        return [self._job(r) for r in rows]

    def put_note(self, note: dict[str, Any]) -> None:
        rest = {k: v for k, v in note.items() if k not in ("id", "user_id", "created_at", "read")}
        self._q("INSERT INTO social_notifications (id,user_id,created_at,read,data) VALUES (%s,%s,%s,%s,%s) "
                "ON CONFLICT (id) DO UPDATE SET read=EXCLUDED.read",
                (note["id"], note["user_id"], note["created_at"], bool(note.get("read")), json.dumps(rest)))

    def list_notes(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._q("SELECT id,user_id,created_at,read,data FROM social_notifications WHERE user_id=%s "
                       "ORDER BY created_at DESC LIMIT %s", (user_id, limit), "all")
        return [{**json.loads(r[4]), "id": r[0], "user_id": r[1], "created_at": r[2], "read": r[3]} for r in rows]

    def mark_read(self, user_id: str) -> None:
        self._q("UPDATE social_notifications SET read=TRUE WHERE user_id=%s", (user_id,))


_store: Any = None
_store_lock = threading.Lock()


def get_store() -> Any:
    global _store
    with _store_lock:
        if _store is None:
            try:
                import pg_backend

                _store = PgStore() if pg_backend.enabled() else MemoryStore()
            except ImportError:
                _store = MemoryStore()
        return _store


def set_store(s: Any) -> None:
    global _store
    with _store_lock:
        _store = s


# --------------------------------------------------------------------------- views


def _err(status: int, code: str) -> tuple[int, dict[str, Any]]:
    return status, {"ok": False, "error": code}


def job_view(job: dict[str, Any]) -> dict[str, Any]:
    """Whitelist for the API: no upload URLs, no provider refs beyond the public link."""
    conn = social_connect.get_store().get_conn(job["conn_id"])
    return {
        "id": job["id"], "provider": job["provider"], "accountId": job["conn_id"],
        "accountName": (conn or {}).get("account_name") or job.get("account_name", ""),
        "projectId": job.get("project_id", ""), "videoPath": job.get("video_rel", ""), "title": job.get("title", ""),
        "status": job["status"], "privacy": job.get("privacy", "private"), "privacyAdjusted": bool(job.get("privacy_adjusted")),
        "errorCategory": job.get("error_category", ""), "errorCode": job.get("error_code", ""),
        "errorDetail": job.get("error_detail", ""), "retryable": job["status"] == "failed",
        "postUrl": job.get("post_url", ""), "inbox": bool(job.get("inbox")), "attempts": job.get("attempts", 0),
        "createdAt": job["created_at"], "updatedAt": job.get("updated_at", job["created_at"]),
        "auto": bool(job.get("auto")),
    }


def _own_job(user: dict[str, Any], job_id: str) -> dict[str, Any] | None:
    j = get_store().get_job(job_id)
    if j and j["tenant_id"] == str(user.get("tenantId")) and j["user_id"] == str(user.get("id")):
        return j
    return None


# --------------------------------------------------------------------------- enqueue


def _fingerprint(path: Path) -> str:
    st = path.stat()
    return f"{st.st_size}:{int(st.st_mtime)}"


def _enqueue_one(user_id: str, tenant_id: str, conn: dict[str, Any], project_id: str, rel: str, path: Path,
                 meta: dict[str, Any], auto: bool, force: bool = False) -> dict[str, Any]:
    fp = _fingerprint(path)
    store = get_store()
    if not force:
        for j in store.jobs_for_account(conn["id"]):
            if j.get("project_id") == project_id and j.get("video_rel") == rel and j.get("fingerprint") == fp \
                    and j["status"] in (*ACTIVE, "published"):
                return j  # already on its way / already posted
    now = int(time.time())
    job = {
        "id": uuid.uuid4().hex, "tenant_id": tenant_id, "user_id": user_id, "conn_id": conn["id"],
        "provider": conn["provider"], "account_name": conn["account_name"], "project_id": project_id,
        "video_rel": rel, "fingerprint": fp, "title": str(meta.get("title") or "")[:200],
        "description": str(meta.get("description") or "")[:5000], "tags": list(meta.get("tags") or [])[:30],
        "privacy": meta.get("privacy") if meta.get("privacy") in ("public", "friends", "private") else "private",
        "status": "queued", "next_run_at": 0, "lease_until": 0, "created_at": now, "updated_at": now,
        "attempts": 0, "polls": 0, "auto": auto,
    }
    store.put_job(job)
    return job


def _pending_count(tenant_id: str, user_id: str) -> int:
    return sum(1 for j in get_store().list_jobs(tenant_id, user_id, 500) if j["status"] in ACTIVE)


def enqueue(user: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Manual publish: ``{accountIds:[...], projectId, videoPath, title, description, tags, privacy}``."""
    if not user.get("saas") or not user.get("tenantId"):
        return _err(401, "login required")
    if user.get("role") not in social_connect.CONNECT_ROLES:
        return _err(403, "forbidden")
    ids = [str(x) for x in (body.get("accountIds") or [])][:20]
    if not ids:
        return _err(400, "no_accounts")
    conns = []
    for cid in ids:
        c = social_connect.own_conn(user, cid)  # someone else's account answers exactly like a missing one
        if not c:
            return _err(404, "account_not_found")
        conns.append(c)
    project_id, rel = str(body.get("projectId") or ""), str(body.get("videoPath") or "").replace("\\", "/").lstrip("/")
    if not project_id or not rel or ".." in Path(rel).parts or _resolver is None:
        return _err(400, "invalid_video")
    if Path(rel).suffix.lower() not in cfg()["extensions"]:
        return _err(400, "unsupported_video")
    path = _resolver(project_id, rel)
    if not path or not path.is_file() or path.stat().st_size <= 0:
        return _err(404, "video_not_found")
    if path.stat().st_size > cfg()["maxBytes"]:
        return _err(413, "video_too_large")
    if _pending_count(user["tenantId"], str(user["id"])) + len(conns) > cfg()["maxPending"]:
        return _err(429, "too_many_pending")
    info = (_project_info(project_id) if _project_info else None) or {}
    meta = {"title": body.get("title") or info.get("title") or "", "description": body.get("description") or "",
            "tags": body.get("tags") or [], "privacy": body.get("privacy")}
    jobs = [_enqueue_one(str(user["id"]), str(user["tenantId"]), c, project_id, rel, path, meta, auto=False,
                         force=bool(body.get("force"))) for c in conns]
    return 202, {"ok": True, "data": {"jobs": [job_view(j) for j in jobs]}}


def on_video_ready(project_id: str, rel: str) -> None:
    """Auto-publish: a render finished -> post to the owner's accounts that have it switched on."""
    if _resolver is None or _project_info is None:
        return
    info = _project_info(project_id) or {}
    owner, tenant = str(info.get("ownerId") or ""), str(info.get("tenantId") or "")
    if not owner or not tenant or Path(rel).suffix.lower() not in cfg()["extensions"]:
        return
    path = _resolver(project_id, rel)
    if not path or not path.is_file() or path.stat().st_size <= 0 or path.stat().st_size > cfg()["maxBytes"]:
        return
    for conn in social_connect.get_store().list_conns(tenant, owner):
        if not conn["auto_publish"] or conn["status"] != "connected":
            continue
        try:
            d = json.loads(conn.get("defaults") or "{}")
        except Exception:  # noqa: BLE001
            d = {}
        if _pending_count(tenant, owner) >= cfg()["maxPending"]:
            break
        _enqueue_one(owner, tenant, conn, project_id, rel, path,
                     {"title": info.get("title") or "", "description": d.get("description", ""),
                      "tags": d.get("tags", []), "privacy": d.get("privacy", "private")}, auto=True)


def list_jobs(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if not user.get("saas") or not user.get("tenantId"):
        return _err(401, "login required")
    return 200, {"ok": True, "data": {"jobs": [job_view(j) for j in get_store().list_jobs(user["tenantId"], str(user["id"]))]}}


def retry(user: dict[str, Any], job_id: str) -> tuple[int, dict[str, Any]]:
    j = _own_job(user, job_id)
    if not j:
        return _err(404, "not_found")
    if j["status"] != "failed":
        return _err(409, "not_failed")
    j.update(status="queued", attempts=0, polls=0, next_run_at=0, lease_until=0, updated_at=int(time.time()),
             error_category="", error_code="", error_detail="", ref="")
    get_store().put_job(j)
    return 200, {"ok": True, "data": job_view(j)}


def cancel(user: dict[str, Any], job_id: str) -> tuple[int, dict[str, Any]]:
    j = _own_job(user, job_id)
    if not j:
        return _err(404, "not_found")
    if j["status"] != "queued":
        return _err(409, "not_cancellable")
    _finish(j, "cancelled", notify=False)
    return 200, {"ok": True, "data": job_view(j)}


def admin_list(status: str = "", limit: int = 100) -> list[dict[str, Any]]:
    """Platform admin: jobs of every tenant (view only exposes the safe fields + owner ids)."""
    return [{**job_view(j), "tenantId": j["tenant_id"], "userId": j["user_id"]} for j in get_store().list_all(status, limit)]


def admin_retry(job_id: str) -> bool:
    j = get_store().get_job(job_id)
    if not j or j["status"] != "failed":
        return False
    j.update(status="queued", attempts=0, polls=0, next_run_at=0, lease_until=0, updated_at=int(time.time()),
             error_category="", error_code="", error_detail="", ref="")
    get_store().put_job(j)
    return True


def admin_cancel(job_id: str) -> bool:
    j = get_store().get_job(job_id)
    if not j or j["status"] != "queued":
        return False
    _finish(j, "cancelled", notify=False)
    return True


def cancel_for_account(conn_id: str) -> None:
    """Account unlinked: its waiting jobs are cancelled (published/failed history stays)."""
    for j in get_store().jobs_for_account(conn_id):
        if j["status"] in ACTIVE:
            _finish(j, "cancelled", notify=False)


# --------------------------------------------------------------------------- notifications


def _notify(job: dict[str, Any]) -> None:
    ok = job["status"] == "published"
    note = {
        "id": uuid.uuid4().hex, "user_id": job["user_id"], "created_at": int(time.time()), "read": False,
        "kind": "published" if ok else "failed", "jobId": job["id"], "provider": job["provider"],
        "accountName": job.get("account_name", ""), "title": job.get("title", ""),
        "category": job.get("error_category", ""), "code": job.get("error_code", ""), "detail": job.get("error_detail", ""),
        "postUrl": job.get("post_url", ""),
    }
    get_store().put_note(note)
    if _mailer is not None and not ok:
        try:
            import tenancy

            u = tenancy.get_store().get_user(job["user_id"])
            if u:
                _mailer({"to": u["email"], "template": "publish_failed", "jobId": job["id"], "provider": job["provider"],
                         "status": job["status"], "category": note["category"], "code": note["code"]})
        except Exception:  # noqa: BLE001
            log.warning("publish mailer failed")


def list_notifications(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if not user.get("saas"):
        return _err(401, "login required")
    notes = get_store().list_notes(str(user["id"]))
    return 200, {"ok": True, "data": {"notifications": [{k: v for k, v in n.items() if k != "user_id"} for n in notes],
                                       "unread": sum(1 for n in notes if not n["read"])}}


def mark_notifications_read(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if not user.get("saas"):
        return _err(401, "login required")
    get_store().mark_read(str(user["id"]))
    return 200, {"ok": True}


# --------------------------------------------------------------------------- worker


def _finish(job: dict[str, Any], status: str, err: PublishError | None = None, notify: bool = True) -> None:
    job.update(status=status, updated_at=int(time.time()), lease_until=0)
    if err:
        job.update(error_category=err.category, error_code=err.code, error_detail=err.detail)
    get_store().put_job(job)
    if notify and status in ("published", "failed"):
        _notify(job)


def _step(job: dict[str, Any]) -> None:
    c = cfg()
    conn = social_connect.get_store().get_conn(job["conn_id"])
    if not conn or conn["user_id"] != job["user_id"] or conn["tenant_id"] != job["tenant_id"]:
        return _finish(job, "failed", PublishError("auth", "account_disconnected"))
    client = social_providers.get_client(job["provider"])
    if client is None:
        return _finish(job, "failed", PublishError("config", "provider_not_supported"))
    token = social_connect.get_access_token(conn["id"])
    if not token:
        social_connect.mark_needs_reauth(conn["id"]) if conn["status"] == "connected" else None
        return _finish(job, "failed", PublishError("auth", "needs_reauth"))
    transport = social_connect.get_transport()
    meta = {k: job.get(k) for k in ("title", "description", "tags", "privacy")}
    try:
        if job["status"] == "queued":
            path = _resolver(job["project_id"], job["video_rel"]) if _resolver else None
            if not path or not path.is_file():
                raise PublishError("media", "video_missing")
            with path.open("rb") as fh:
                res = client.upload(token, transport, fh, path.stat().st_size, meta, conn.get("scope", ""))
            job.update(status="processing", ref=res["ref"], privacy_adjusted=bool(res.get("privacyAdjusted")), polls=0,
                       next_run_at=time.time() + 3, lease_until=0, updated_at=int(time.time()))
            get_store().put_job(job)
            return
        res = client.poll(token, transport, job["ref"], meta)
        if res["state"] == "published":
            job.update(post_url=res.get("url", ""), inbox=bool(res.get("inbox")))
            return _finish(job, "published")
        job["polls"] = job.get("polls", 0) + 1
        if job["polls"] >= c["maxPolls"]:
            raise PublishError("transient", "processing_timeout")
        job.update(next_run_at=time.time() + c["pollIntervalSec"], lease_until=0, updated_at=int(time.time()))
        get_store().put_job(job)
    except PublishError as exc:
        if exc.category == "auth":
            social_connect.mark_needs_reauth(conn["id"])
        job["attempts"] = job.get("attempts", 0) + 1
        if exc.retryable and job["attempts"] < c["maxAttempts"]:
            # restart from scratch for upload failures, keep polling for processing failures
            job.update(next_run_at=time.time() + c["retryBackoffSec"] * job["attempts"], lease_until=0,
                       updated_at=int(time.time()), error_code=exc.code)
            get_store().put_job(job)
        else:
            _finish(job, "failed", exc)


def run_pending(limit: int = 5) -> int:
    """One worker tick: advance every due job one step. Returns how many were handled."""
    jobs = get_store().claim_due(time.time(), cfg()["leaseSec"], limit)
    for j in jobs:
        try:
            _step(j)
        except Exception:  # noqa: BLE001 - never let one job kill the worker, and never leak internals
            log.exception("publish job crashed id=%s", j.get("id"))
            _finish(j, "failed", PublishError("unknown", "internal_error"))
    return len(jobs)


_worker: threading.Thread | None = None


def start_worker(interval: float = 5.0) -> None:
    global _worker
    if _worker and _worker.is_alive():
        return

    def loop() -> None:
        while True:
            try:
                run_pending()
            except Exception:  # noqa: BLE001
                log.exception("publish worker tick failed")
            time.sleep(interval)

    _worker = threading.Thread(target=loop, name="social-publish", daemon=True)
    _worker.start()
