"""Scheduled backups of the database and the projects folder.

Each backup is a folder ``<BACKUP_DIR>/<UTC time>/`` holding ``db.dump`` (pg_dump custom format),
``files/`` (a copy of the projects folder; unchanged files are hard links to the previous backup,
so they cost no extra space) and ``manifest.json``. A folder gets its final name only when complete.

Command line (load .env first)::

    python studio/server/backup.py run
    python studio/server/backup.py list
    python studio/server/backup.py restore <name> --yes [--files DIR]   # database: RESTORE_DATABASE_URL
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, unquote, urlparse

_MANIFEST = "manifest.json"
_ERROR = "last_error.json"
_RETRY_AFTER_ERROR = 3600
_CHECK_EVERY = 300


class BackupError(RuntimeError):
    pass


def config() -> dict[str, Any]:
    from platform_config import load_platform_config

    c = load_platform_config().get("backup") or {}
    return {"enabled": bool(c.get("enabled", True)), "intervalHours": max(1, int(c.get("intervalHours") or 24)),
            "keep": max(1, int(c.get("keep") or 14)), "includeFiles": bool(c.get("includeFiles", True))}


def projects_root() -> Path:
    import storage_quota

    return storage_quota.default_root()


def backup_dir() -> Path:
    """Never inside the projects folder: that folder is served to browsers."""
    root = projects_root()
    raw = (os.environ.get("BACKUP_DIR") or "").strip()
    target = Path(raw).expanduser().resolve() if raw else root.parent / "backups"
    if target == root or root in target.parents:
        raise BackupError("BACKUP_DIR must be outside PROJECTS_ROOT")
    return target


def _database_url() -> str:
    import pg_backend

    return pg_backend.database_url()


def _pg_tool(tool: str, url: str, args: list[str]) -> None:
    """Run pg_dump / pg_restore. The password goes in the environment, not on the command line."""
    if not shutil.which(tool):
        raise BackupError(f"{tool} is not installed (package postgresql-client)")
    # pg_restore takes the archive file last, after the connection options.
    archive = [args[-1]] if tool == "pg_restore" else []
    cmd = [tool, *(args[:-1] if archive else args)]
    env = dict(os.environ)
    if url:
        u = urlparse(url)
        for flag, value in (("-h", u.hostname), ("-p", u.port), ("-U", unquote(u.username or ""))):
            if value:
                cmd += [flag, str(value)]
        cmd += ["-d", unquote(u.path.lstrip("/")) or "postgres", "--no-password"]
        if u.password:
            env["PGPASSWORD"] = unquote(u.password)
        for key, value in parse_qs(u.query).items():
            if key == "sslmode":
                env["PGSSLMODE"] = value[0]
    cmd += archive
    done = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=6 * 3600)
    if done.returncode != 0:
        raise BackupError(f"{tool}: {done.stderr.strip()[-400:]}")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_tree(source: Path, target: Path, previous: Path | None) -> tuple[int, int]:
    count = size = 0
    for folder, _dirs, names in os.walk(source):
        rel = Path(folder).relative_to(source)
        (target / rel).mkdir(parents=True, exist_ok=True)
        for name in names:
            src = Path(folder) / name
            if src.is_symlink():
                continue
            dst = target / rel / name
            try:
                st = src.stat()
                old = previous / rel / name if previous else None
                linked = False
                if old and old.is_file():
                    ot = old.stat()
                    if ot.st_size == st.st_size and ot.st_mtime_ns == st.st_mtime_ns:
                        try:
                            os.link(old, dst)
                            linked = True
                        except OSError:  # filesystem without hard links
                            pass
                if not linked:
                    shutil.copy2(src, dst)
            except FileNotFoundError:  # removed while we were copying
                continue
            count += 1
            size += st.st_size
    return count, size


def list_backups() -> list[dict[str, Any]]:
    """Complete backups, newest first."""
    out = []
    base = backup_dir()
    for folder in sorted(base.iterdir(), reverse=True) if base.is_dir() else []:
        try:
            out.append(json.loads((folder / _MANIFEST).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def last_error() -> dict[str, Any] | None:
    try:
        return json.loads((backup_dir() / _ERROR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


@contextmanager
def _lock() -> Iterator[bool]:
    """One backup at a time across all server processes."""
    base = backup_dir()
    base.mkdir(parents=True, exist_ok=True)
    os.chmod(base, 0o700)  # holds password hashes and keys
    with (base / ".lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def running() -> bool:
    with _lock() as free:
        return not free


def run_backup() -> dict[str, Any] | None:
    """Make one backup now; None when another one is already running."""
    with _lock() as free:
        if not free:
            return None
        base = backup_dir()
        try:
            manifest = _make(base)
        except Exception as exc:  # noqa: BLE001
            message = str(exc)[:500]
            (base / _ERROR).write_text(json.dumps({"ts": int(time.time()), "error": message}), encoding="utf-8")
            import bank_payments

            bank_payments.alert(f"Backup failed: {message[:200]}")
            raise BackupError(message) from exc
        (base / _ERROR).unlink(missing_ok=True)
        for old in list_backups()[config()["keep"]:]:
            shutil.rmtree(base / old["name"], ignore_errors=True)
        return manifest


def _make(base: Path) -> dict[str, Any]:
    for stale in base.glob("*.partial"):
        shutil.rmtree(stale, ignore_errors=True)
    previous = next((base / b["name"] for b in list_backups()), None)
    name = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    while (base / name).exists():
        name += "x"
    work = base / f"{name}.partial"
    work.mkdir(mode=0o700)
    manifest: dict[str, Any] = {"name": name, "createdAt": int(time.time()), "database": None, "files": None}
    url = _database_url()
    if url:
        dump = work / "db.dump"
        _pg_tool("pg_dump", url, ["-Fc", "-f", str(dump)])
        _pg_tool("pg_restore", "", ["--list", str(dump)])  # the file must be readable
        manifest["database"] = {"bytes": dump.stat().st_size, "sha256": _sha256(dump)}
    if config()["includeFiles"]:
        count, size = _copy_tree(projects_root(), work / "files", previous / "files" if previous else None)
        manifest["files"] = {"count": count, "bytes": size}
    if not manifest["database"] and not manifest["files"]:
        raise BackupError("nothing to back up: no database and files are switched off")
    (work / _MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    work.rename(base / name)
    return manifest


def due(now: float | None = None) -> bool:
    c = config()
    if not c["enabled"]:
        return False
    now = now or time.time()
    failed = last_error()
    if failed and now - failed["ts"] < _RETRY_AFTER_ERROR:
        return False
    newest = next(iter(list_backups()), None)
    return not newest or now - newest["createdAt"] >= c["intervalHours"] * 3600


def status() -> dict[str, Any]:
    items = list_backups()
    return {**config(), "dir": str(backup_dir()), "running": running(), "count": len(items),
            "items": items[:10], "lastError": last_error()}


def run_in_background() -> None:
    def work() -> None:
        try:
            run_backup()
        except BackupError as exc:
            print(f"[backup] failed: {exc}", flush=True)

    threading.Thread(target=work, name="backup", daemon=True).start()


def start_scheduler() -> None:
    """Only with a database: a server without one (tests, demo) has nothing worth a schedule."""
    if not _database_url():
        return

    def loop() -> None:
        time.sleep(60)  # let the server start
        while True:
            try:
                if due():
                    run_backup()
            except Exception as exc:  # noqa: BLE001
                print(f"[backup] failed: {exc}", flush=True)
            time.sleep(_CHECK_EVERY)

    threading.Thread(target=loop, name="backup-scheduler", daemon=True).start()


def restore(name: str, database_url: str, files_to: Path | None) -> list[str]:
    """Put one backup back. The database is replaced in a single transaction."""
    folder = backup_dir() / name
    manifest = next((b for b in list_backups() if b["name"] == name), None)
    if not manifest:
        raise BackupError(f"no such backup: {name}")
    done = []
    if database_url and manifest["database"]:
        dump = folder / "db.dump"
        if _sha256(dump) != manifest["database"]["sha256"]:
            raise BackupError("db.dump is damaged (checksum differs)")
        _pg_tool("pg_restore", database_url,
                 ["--clean", "--if-exists", "--no-owner", "--no-privileges", "--single-transaction", str(dump)])
        done.append("database")
    if files_to and manifest["files"]:
        shutil.copytree(folder / "files", files_to, dirs_exist_ok=True)
        done.append("files")
    if not done:
        raise BackupError("nothing restored: set RESTORE_DATABASE_URL and/or --files")
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Back up and restore the studio.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run")
    sub.add_parser("list")
    r = sub.add_parser("restore")
    r.add_argument("name")
    r.add_argument("--files", type=Path, help="folder to copy the project files back into")
    r.add_argument("--yes", action="store_true", help="confirm that the target may be overwritten")
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            made = run_backup()
            print(json.dumps(made, indent=2) if made else "a backup is already running")
        elif args.command == "list":
            for b in list_backups():
                print(b["name"], (b["database"] or {}).get("bytes", "-"), (b["files"] or {}).get("count", "-"))
        else:
            if not args.yes:
                raise BackupError("restoring overwrites data: add --yes")
            # Deliberately not DATABASE_URL: the live database is only touched when named explicitly.
            print("restored:", ", ".join(restore(args.name, os.environ.get("RESTORE_DATABASE_URL", ""), args.files)))
    except BackupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
