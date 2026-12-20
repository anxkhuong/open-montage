#!/usr/bin/env bash
# pg_dump (custom format) with retention. Usage: backup_postgres.sh [outdir]
# Env: DATABASE_URL (required), BACKUP_RETENTION_DAYS (default 14).
set -euo pipefail
: "${DATABASE_URL:?DATABASE_URL required}"
OUT="${1:-${BACKUP_DIR:-./backups}/postgres}"
mkdir -p "$OUT"
F="$OUT/studio-$(date -u +%Y%m%dT%H%M%SZ).dump"
pg_dump --format=custom --no-owner "$DATABASE_URL" -f "$F.partial"
mv "$F.partial" "$F"
pg_restore --list "$F" >/dev/null   # integrity smoke check
find "$OUT" -name 'studio-*.dump' -mtime +"${BACKUP_RETENTION_DAYS:-14}" -delete
echo "$F"
