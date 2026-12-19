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
import time
import zipfile
from pathlib import Path
from typing import Any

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


def delete_user_data(store, projects_root: Path, uid: str) -> dict[str, Any]:
    """Irreversibly erase the user's projects, media, credits and stored keys."""
    uid = _valid_uid(uid)
    root = Path(projects_root)
    report: dict[str, Any] = {"projects": 0, "userDir": False, "kvKeys": 0}
    for pid in owned_project_ids(store, uid):
        if store.delete(pid):
            report["projects"] += 1
    udir = _user_dir(root, uid)
    if udir.resolve().parent == (root / ".users").resolve() and udir.is_dir():
        shutil.rmtree(udir)
        report["userDir"] = True
    pg = _pg()
    if pg:
        for key in kv_keys_for_user(uid):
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
