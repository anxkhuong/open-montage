"""User data export (portability) and erasure (right to be forgotten).

Scope = everything keyed to a user id:
  * projects whose ``project.ownerId`` == uid (state + media files)
  * ``<PROJECTS_ROOT>/.users/<uid>/`` (credits, secrets) and its Postgres KV mirrors
Secrets are NEVER exported (only the names of configured keys) and are
destroyed on erasure. Usage events are aggregate and not keyed to a user id.

Pure functions taking ``store``/``projects_root`` so they are testable without FastAPI.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import asset_library
from auth_context import get_current_user

from security_config import security_config


def _valid_uid(uid: str) -> str:
    uid = (uid or "").strip()
    if not uid or uid in {".", ".."} or "/" in uid or "\\" in uid:
        raise ValueError("invalid user id")
    return uid


def _pg():
    try:
        import pg_backend as pg

        return pg if pg.enabled() else None
    except Exception:
        return None


def owned_project_ids(store, uid: str) -> list[str]:
    ids = []
    for pid in store.list_ids():
        try:
            state = store.load(pid)
        except Exception:
            continue
        if state and str((state.get("project") or {}).get("ownerId") or "").strip() == uid:
            ids.append(pid)
    return ids


def kv_keys_for_user(uid: str) -> list[str]:
    return [f"secrets:.users/{uid}/secrets.json", f"credits:user:{uid}"]


def _user_dir(projects_root: Path, uid: str) -> Path:
    return Path(projects_root) / ".users" / uid


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def export_user_data(store, projects_root: Path, uid: str, *, include_media: bool = True) -> bytes:
    """Return a ZIP (bytes): account.json, credits.json, projects/<id>/state.json (+media/)."""
    uid = _valid_uid(uid)
    root = Path(projects_root)
    max_projects = int(security_config().get("privacy", {}).get("exportMaxProjects", 500))
    buf = io.BytesIO()
    pg = _pg()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        ids = owned_project_ids(store, uid)[:max_projects]
        user = get_current_user() or {}
        if user.get("saas") and user.get("role") == "owner" and user.get("tenantId"):
            lib = asset_library.library_id_for(str(user["tenantId"]))
            if store.load(lib):
                ids.append(lib)
        secrets = _read_json(_user_dir(root, uid) / "secrets.json")
        if pg and not secrets:
            secrets = pg.load_kv(kv_keys_for_user(uid)[0])
        credits = _read_json(_user_dir(root, uid) / "credits.json")
        if pg and not credits:
            credits = pg.load_kv(kv_keys_for_user(uid)[1])
        z.writestr(
            "account.json",
            json.dumps(
                {
                    "userId": uid,
                    "exportedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "projectIds": ids,
                    # names only: key values are never exported
                    "configuredKeyNames": sorted(secrets.keys()) if isinstance(secrets, dict) else [],
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
        z.writestr("credits.json", json.dumps(credits or {}, ensure_ascii=False, indent=2))
        for pid in ids:
            state = store.load(pid)
            z.writestr(f"projects/{pid}/state.json", json.dumps(state, ensure_ascii=False, indent=2))
            if not include_media:
                continue
            pdir = store._dir(pid)
            seen: set[str] = set()
            if pdir and (pdir / "media").is_dir():
                for f in sorted((pdir / "media").rglob("*")):
                    if f.is_file():
                        rel = f.relative_to(pdir).as_posix()
                        seen.add(rel)
                        z.write(f, f"projects/{pid}/{rel}")
            if pg:
                try:
                    for rel in pg.list_media_paths(pid):
                        if rel in seen:
                            continue
                        hit = pg.load_media(pid, rel)
                        if hit:
                            z.writestr(f"projects/{pid}/{rel}", hit[0])
                except Exception:
                    pass
    return buf.getvalue()


def audit(projects_root: Path, event: str, uid: str, detail: dict[str, Any] | None = None) -> None:
    """Append-only audit line. The uid is hashed so the log itself holds no identifier."""
    name = security_config().get("privacy", {}).get("auditFile", ".studio_privacy_audit.jsonl")
    line = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "event": event,
        "uidHash": hashlib.sha256(uid.encode()).hexdigest()[:16],
        **(detail or {}),
    }
    path = Path(projects_root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")


def delete_user_data(store, projects_root: Path, uid: str, tenant_ids: list[str] | None = None) -> dict[str, Any]:
    """Irreversibly erase the user's projects, media, credits and stored keys
    (plus the shared data of workspaces they solely owned: ``.users/t_<tenantId>``)."""
    uid = _valid_uid(uid)
    root = Path(projects_root)
    report: dict[str, Any] = {"projects": 0, "userDir": False, "kvKeys": 0}
    for pid in owned_project_ids(store, uid):
        if store.delete(pid):
            report["projects"] += 1
    scopes = [uid] + [f"t_{_valid_uid(t)}" for t in (tenant_ids or [])]
    for tid in tenant_ids or []:
        lib = asset_library.library_id_for(_valid_uid(tid))
        store.delete(lib)
        if pg_lib := _pg():
            try:
                pg_lib.delete_kv(f"prompts:{lib}")
            except Exception:
                pass
    for scope in scopes:
        udir = _user_dir(root, scope)
        if udir.resolve().parent == (root / ".users").resolve() and udir.is_dir():
            shutil.rmtree(udir)
            report["userDir"] = True
    pg = _pg()
    if pg:
        for key in [k for sc in scopes for k in kv_keys_for_user(sc)]:
            try:
                if pg.delete_kv(key):
                    report["kvKeys"] += 1
            except Exception:
                pass
    try:
        from settings_store import _invalidate_cache

        _invalidate_cache()
    except Exception:
        pass
    audit(root, "user_data_deleted", uid, report)
    return report


# --------------------------------------------------------------------------- soft delete
#
# "Delete my data" is a soft delete: nothing is erased at request time. The user's projects are
# hidden (``project.hidden`` + ``project.deletedAt``; they vanish from listings and every access
# check answers 404), sessions are revoked, and the request is recorded in a registry file with a
# purge date ``privacy.retentionDays`` away (default 30). Signing in again (SaaS) or an admin
# restore within that window undoes it. After the window ``purge_due`` runs the irreversible
# ``delete_user_data`` (projects, media, ``.users/<uid>``, KV mirrors, sole-owned workspace data).

_reg_lock = threading.Lock()


def retention_days() -> int:
    try:
        return max(0, int(security_config().get("privacy", {}).get("retentionDays", 30)))
    except Exception:
        return 30


def _registry_path(root: Path) -> Path:
    name = security_config().get("privacy", {}).get("deletionRegistry", ".studio_deletions.json")
    return Path(root) / name


def _read_registry(root: Path) -> dict[str, Any]:
    data = _read_json(_registry_path(root))
    return data if isinstance(data, dict) else {}


def _write_registry(root: Path, data: dict[str, Any]) -> None:
    path = _registry_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _set_project_flags(store, pid: str, deleted: bool, ts: int | None = None) -> None:
    with store.transaction(pid) as state:
        if not state:
            return
        p = state.setdefault("project", {})
        if deleted:
            p["deletedAt"] = ts
            p["hidden"] = True
            p["wasPublic"] = bool(p.get("public"))
            p["public"] = False
        else:
            p.pop("deletedAt", None)
            p.pop("hidden", None)
            p["public"] = bool(p.pop("wasPublic", False))


def pending_deletions(root: Path) -> dict[str, Any]:
    return _read_registry(root)


def is_pending(root: Path, uid: str) -> bool:
    return uid in _read_registry(root)


def soft_delete_user_data(store, projects_root: Path, uid: str, tenant_ids: list[str] | None = None) -> dict[str, Any]:
    """Hide the user's data and schedule its erasure. Idempotent; returns the schedule."""
    uid = _valid_uid(uid)
    root = Path(projects_root)
    now = int(time.time())
    with _reg_lock:
        reg = _read_registry(root)
        if uid in reg:
            return {**reg[uid], "alreadyPending": True}
        pids = owned_project_ids(store, uid)
        for pid in pids:
            _set_project_flags(store, pid, True, now)
        entry = {
            "requestedAt": now,
            "purgeAfter": now + retention_days() * 86400,
            "retentionDays": retention_days(),
            "projects": pids,
            "tenants": [t for t in (tenant_ids or []) if t],
        }
        reg[uid] = entry
        _write_registry(root, reg)
    audit(root, "user_data_soft_deleted", uid, {"projects": len(pids), "purgeAfter": entry["purgeAfter"]})
    return entry


def restore_user_data(store, projects_root: Path, uid: str) -> bool:
    """Cancel a pending deletion. False when nothing was pending."""
    uid = _valid_uid(uid)
    root = Path(projects_root)
    with _reg_lock:
        reg = _read_registry(root)
        entry = reg.pop(uid, None)
        if not entry:
            return False
        for pid in entry.get("projects", []):
            _set_project_flags(store, pid, False)
        _write_registry(root, reg)
    audit(root, "user_data_restored", uid, {"projects": len(entry.get("projects", []))})
    return True


def purge_due(store, projects_root: Path, now: float | None = None, uid: str | None = None) -> list[str]:
    """Irreversibly erase deletions whose window has passed (or ``uid`` immediately). Returns purged uid hashes."""
    root = Path(projects_root)
    now = time.time() if now is None else now
    with _reg_lock:
        reg = _read_registry(root)
        due = [u for u, e in reg.items() if (u == uid) or (uid is None and e.get("purgeAfter", 0) <= now)]
    purged = []
    for u in due:
        entry = reg.get(u) or {}
        report = delete_user_data(store, root, u, tenant_ids=entry.get("tenants") or [])
        with _reg_lock:
            cur = _read_registry(root)
            cur.pop(u, None)
            _write_registry(root, cur)
        purged.append(hashlib.sha256(u.encode()).hexdigest()[:16])
        audit(root, "user_data_purged", u, report)
    return purged
