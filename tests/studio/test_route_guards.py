"""Static guard (no fastapi needed): every route addressing a project must tenant-check it."""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "studio" / "server" / "app.py"

# Routes that legitimately take a project id without _assert_project_access.
ALLOWED_UNGUARDED = {
    "legacy_generate",  # always raises 400, touches nothing
    "media_file",  # public by design for now; see docs/saas/auth-tenancy-review.md (fixed in the next commit)
}
GUARD_NAMES = {"_assert_project_access", "_assert_media_access"}


def _routes():
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr in {
                "get", "post", "patch", "put", "delete",
            }:
                path = dec.args[0].value if dec.args and isinstance(dec.args[0], ast.Constant) else ""
                yield node, dec.func.attr, str(path)


def _calls(node) -> set[str]:
    return {n.func.id for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}


def test_every_project_route_calls_the_tenant_guard():
    missing = []
    for fn, method, path in _routes():
        if "{project_id}" not in path or fn.name in ALLOWED_UNGUARDED:
            continue
        if not (_calls(fn) & GUARD_NAMES):
            missing.append(f"{method.upper()} {path} ({fn.name})")
    assert not missing, "project routes without a tenant check: " + ", ".join(missing)


def test_routes_reading_project_id_from_body_are_guarded():
    missing = []
    for fn, method, path in _routes():
        src = ast.get_source_segment(APP.read_text(encoding="utf-8"), fn) or ""
        if ('get("projectId"' in src or "get('projectId'" in src) and "{project_id}" not in path:
            if not (_calls(fn) & (GUARD_NAMES | {"_assert_asset_delete_allowed", "_assert_x_share_allowed"})):
                missing.append(f"{method.upper()} {path} ({fn.name})")
    assert not missing, "body-addressed project routes without a tenant check: " + ", ".join(missing)
