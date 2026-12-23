#!/usr/bin/env bash
# Run the SaaS CI steps locally using only what is already installed.
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1
rc=0
step() { echo "== $1"; shift; "$@" || { echo "FAIL: $*"; rc=1; }; }
step "py_compile studio/server" python3 -m compileall -q studio/server
step "migrations lint" python3 studio/server/migrate.py --check
step "ops tests" python3 -m unittest tests/studio/test_ops.py
# shellcheck disable=SC2016  # $f must expand in the inner bash, not here
step "bash -n scripts" bash -c 'for f in scripts/ops/*.sh studio/deploy/entrypoint.sh; do bash -n "$f" || exit 1; done'
step "json validity" python3 -c "import json;json.load(open('studio/deploy/observability/signoz-dashboard.json'))"
if command -v shellcheck >/dev/null; then step shellcheck shellcheck scripts/ops/*.sh; else echo "skip shellcheck (not installed)"; fi
if command -v ruff >/dev/null; then step ruff ruff check --select E9,F63,F7,F82 studio/server/migrate.py studio/server/ops_health.py tests/studio/test_ops.py; fi
exit $rc
