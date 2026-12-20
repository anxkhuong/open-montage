#!/usr/bin/env python3
"""Versioned SQL migration runner (stdlib only; psycopg is imported lazily).

  migrate.py --check    offline: validate file names, ordering, no gaps
  migrate.py --status   show applied / pending (needs DATABASE_URL)
  migrate.py --apply    apply pending migrations, each in one transaction
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "migrations"
NAME_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")
LEDGER_SQL = (
    "CREATE TABLE IF NOT EXISTS schema_migrations ("
    "version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, "
    "applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
)
LOCK_KEY = 74_210_001  # pg_advisory_lock key, serialises concurrent deployers


def discover(directory: Path = DEFAULT_DIR) -> list[tuple[int, str, str, str]]:
    """Return [(version, name, sql, sha256)] sorted; raise ValueError on bad layout."""
    out = []
    for p in sorted(directory.glob("*.sql")):
        m = NAME_RE.match(p.name)
        if not m:
            raise ValueError(f"bad migration filename: {p.name}")
        sql = p.read_text(encoding="utf-8")
        if not sql.strip():
            raise ValueError(f"empty migration: {p.name}")
        out.append((int(m.group(1)), p.name, sql, hashlib.sha256(sql.encode()).hexdigest()))
    for i, (v, name, _, _) in enumerate(out, start=1):
        if v != i:
            raise ValueError(f"migration versions must be gap-free from 1; got {v} at position {i} ({name})")
    return out


def _connect():
    url = os.environ.get("STUDIO_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL not set")
    try:
        import psycopg2 as drv  # type: ignore
    except ImportError:
        raise SystemExit("psycopg2 not installed")
    return drv.connect(url)


def applied(cur) -> dict[int, str]:
    cur.execute(LEDGER_SQL)
    cur.execute("SELECT version, checksum FROM schema_migrations ORDER BY version")
    return {int(v): c for v, c in cur.fetchall()}


def apply_all(conn, migrations, *, dry_run: bool = False) -> list[str]:
    done: list[str] = []
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
        try:
            have = applied(cur)
            conn.commit()
            for v, name, sql, sha in migrations:
                if v in have:
                    if have[v] != sha:
                        raise SystemExit(f"checksum drift on applied migration {name}")
                    continue
                if dry_run:
                    done.append(name)
                    continue
                try:
                    cur.execute(sql)
                    cur.execute(
                        "INSERT INTO schema_migrations(version,name,checksum) VALUES (%s,%s,%s)",
                        (v, name, sha),
                    )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                done.append(name)
        finally:
            cur.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
            conn.commit()
    return done


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--status", action="store_true")
    g.add_argument("--apply", action="store_true")
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    a = ap.parse_args(argv)
    try:
        migs = discover(a.dir)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if a.check:
        print(f"OK: {len(migs)} migration(s), latest {migs[-1][1] if migs else '-'}")
        return 0
    conn = _connect()
    if a.status:
        with conn.cursor() as cur:
            have = applied(cur)
        conn.commit()
        for v, name, _, _ in migs:
            print(("applied " if v in have else "pending ") + name)
        return 0
    print("applied:", apply_all(conn, migs) or "nothing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
