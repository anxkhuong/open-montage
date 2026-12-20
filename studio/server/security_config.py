"""Loader for studio/config/security.yaml (cached)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "security.yaml"


@lru_cache(maxsize=1)
def security_config() -> dict[str, Any]:
    try:
        import yaml

        data = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        data = {}
    return data if isinstance(data, dict) else {}
