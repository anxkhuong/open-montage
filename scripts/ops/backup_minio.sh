#!/usr/bin/env bash
# Mirror the MinIO bucket to a backup target using the MinIO client (mc).
# Env: MINIO_ENDPOINT, MINIO_ACCESS_KEY, MINIO_SECRET_KEY, MINIO_BUCKET,
#      BACKUP_TARGET (an mc alias path, e.g. offsite/om-backup, or a local dir).
set -euo pipefail
: "${MINIO_ENDPOINT:?}" "${MINIO_ACCESS_KEY:?}" "${MINIO_SECRET_KEY:?}" "${MINIO_BUCKET:?}" "${BACKUP_TARGET:?}"
command -v mc >/dev/null || { echo "mc (MinIO client) not installed"; exit 3; }
mc alias set omsrc "$MINIO_ENDPOINT" "$MINIO_ACCESS_KEY" "$MINIO_SECRET_KEY" >/dev/null
mc mirror --overwrite --preserve "omsrc/$MINIO_BUCKET" "$BACKUP_TARGET"
