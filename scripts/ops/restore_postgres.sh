#!/usr/bin/env bash
# Restore a dump into TARGET_DATABASE_URL (use a scratch DB first!).
# Usage: restore_postgres.sh file.dump   (CONFIRM=yes required)
set -euo pipefail
: "${TARGET_DATABASE_URL:?TARGET_DATABASE_URL required}"
[ "${CONFIRM:-}" = yes ] || { echo "set CONFIRM=yes (destructive: --clean)"; exit 2; }
pg_restore --clean --if-exists --no-owner -d "$TARGET_DATABASE_URL" "$1"
