"""Keep file paths that come from project data or requests inside their folder."""

from __future__ import annotations

from pathlib import Path

IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif"}


def inside(base: Path | None, rel: object) -> Path | None:
    """``base / rel`` resolved, or None when it would leave ``base`` (absolute, ``..``, symlink)."""
    text = str(rel or "").strip()
    if not base or not text or "\x00" in text:
        return None
    root = Path(base).resolve()
    path = (root / text).resolve()
    return path if path != root and path.is_relative_to(root) else None


def image_ext(ext: object, default: str = "png") -> str:
    """An upload's extension, restricted to images so it can never be served as a web page."""
    clean = str(ext or "").strip().lstrip(".").lower()
    return clean if clean in IMAGE_EXTS else default


def client_metadata(payload: dict) -> dict:
    """Drop server-owned file references from entity metadata sent by a browser."""
    meta = payload.get("metadata")
    if not isinstance(meta, dict):
        return payload
    return {**payload, "metadata": {k: v for k, v in meta.items() if not str(k).lower().endswith("path")}}


def require_web_url(url: object) -> str:
    """A URL handed back by a provider may be fetched only over http(s), never file:// and friends."""
    text = str(url or "").strip()
    if not text.lower().startswith(("https://", "http://")):
        raise ValueError("unsupported download address")
    return text
