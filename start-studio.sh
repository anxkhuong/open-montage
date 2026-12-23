#!/usr/bin/env bash
# Chạy Drama Studio (không Docker). Dùng Postgres/Redis có sẵn qua .env
cd "$(dirname "$0")"
set -a; . ./.env; set +a
export PYTHONPATH="$PWD/studio/server:$PWD"
exec .venv/bin/uvicorn app:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8787}" --app-dir studio/server
