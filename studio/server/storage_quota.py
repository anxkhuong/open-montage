"""Disk quota per workspace: the plan's ``storageMb``, unless an administrator set one for the workspace.

0 means unlimited. A workspace's use is its own media library plus the media of its projects
that are not deleted.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

MB = 1024 * 1024
FOLLOW_PLAN = -1


def default_root() -> Path:
    """Same folder the app serves projects from."""
    return Path(os.environ.get("PROJECTS_ROOT") or Path(__file__).resolve().parents[2] / "projects").resolve()


def _cfg() -> dict[str, Any]:
    from platform_config import load_platform_config

    return load_platform_config().get("storage") or {}


def plan_mb(plan_id: str, entry: dict[str, Any] | None = None) -> int:
    """The plan's quota; plans saved before quotas existed take the configured default."""
    if entry is None:
        import wallet

        entry = wallet.plan_entry(plan_id)
    value = entry.get("storageMb")
    if value is None:
        value = (_cfg().get("planMb") or {}).get(plan_id, _cfg().get("fallbackMb", 0))
    return max(0, int(value or 0))


def override_mb(org: str) -> int:
    import wallet

    value = wallet.store().get(org).get("storage_mb")
    return FOLLOW_PLAN if value is None else int(value)


def limit_mb(org: str) -> int:
    import wallet

    own = override_mb(org)
    return own if own >= 0 else plan_mb(wallet.effective_plan(org))


def _project_ids(org: str) -> list[str]:
    import activity
    import asset_library

    ids = [asset_library.library_id_for(org)]
    cursor = None
    while True:
        rows = activity.get_store().index_query(tenant_id=org, cursor=cursor, limit=500)
        ids += [r["project_id"] for r in rows if not r.get("deleted") and not asset_library.is_library(r["project_id"])]
        if len(rows) < 500:
            return ids
        cursor = (rows[-1]["updated_at"], rows[-1]["project_id"])


def used_bytes(org: str, projects_root: Path) -> int:
    import pg_backend

    ids = _project_ids(org)
    if pg_backend.enabled() and not pg_backend.media_disk_only():
        # The database is the source of truth; the disk is only a cache.
        with pg_backend.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT COALESCE(SUM(byte_size),0) FROM studio_media WHERE project_id = ANY(%s)", (ids,))
            return int(cur.fetchone()[0])
    total = 0
    for pid in ids:
        for path in (projects_root / pid / "media").rglob("*"):
            try:
                if path.is_file():
                    total += path.stat().st_size
            except OSError:
                continue
    return total


def status(org: str, projects_root: Path) -> dict[str, Any]:
    return {"usedBytes": used_bytes(org, projects_root), "limitMb": limit_mb(org)}


def fits(org: str, projects_root: Path, adding: int = 0) -> bool:
    """Room for ``adding`` more bytes? With 0, is there any room left at all."""
    cap = limit_mb(org) * MB
    if not cap:
        return True
    used = used_bytes(org, projects_root)
    return used + adding <= cap if adding else used < cap
