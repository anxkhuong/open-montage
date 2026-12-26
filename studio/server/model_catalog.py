"""Models the platform sells through its own router (any OpenAI-compatible gateway).

The administrator keeps the list and the prices; a customer picks only from it.  The gateway's address
and key are the "custom" text provider (``CUSTOM_LLM_BASE_URL`` / ``CUSTOM_LLM_API_KEY``).
Text is priced per 1000 tokens in and out.  Pictures and video are priced from the token price:
``tokens-equivalent / 1000 * flat token price * (1 + margin %)`` per picture or per video second, so
changing the token price moves them all.  0 = the flat rate.  A video entry is named after its engine
(``comfyui``, ``seedance``) or one of the engine's model names.
"""

from __future__ import annotations

import json
import math
from typing import Any

TYPES = ("text", "image", "video")
MAX_MODELS = 100
MAX_PRICE = 10**7
MAX_MARKUP = 10_000  # percent
_KV = "model_catalog"
_PREF = {"text": "STUDIO_TEXT_MODEL", "image": "STUDIO_IMAGE_MODEL"}


class CatalogError(ValueError):
    pass


def _path():
    import settings_store

    root = settings_store._projects_root  # noqa: SLF001 - one data folder for all platform settings
    return None if root is None else root / ".model_catalog.json"


def _stored() -> dict[str, Any]:
    try:
        import pg_backend

        if pg_backend.enabled():
            data = pg_backend.load_kv(_KV)
        else:
            path = _path()
            data = json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else None
    except Exception:  # noqa: BLE001 - an unreadable list means "no router models"
        return {}
    return data if isinstance(data, dict) else {}


def load() -> list[dict[str, Any]]:
    return list(_stored().get("models") or [])


def markup() -> int:
    """Margin added on top of pictures and video, percent."""
    try:
        return max(0, min(MAX_MARKUP, int(_stored().get("markup") or 0)))
    except (TypeError, ValueError):
        return 0


def _price(value: Any) -> int:
    try:
        price = int(value or 0)
    except (TypeError, ValueError) as exc:
        raise CatalogError("price") from exc
    if not 0 <= price <= MAX_PRICE:
        raise CatalogError("price")
    return price


def clean(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list) or len(items) > MAX_MODELS:
        raise CatalogError("models")
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    defaulted: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise CatalogError("models")
        kind = str(item.get("type") or "text")
        model = str(item.get("id") or "").strip()
        if kind not in TYPES:
            raise CatalogError("type")
        if not model or len(model) > 200 or any(c.isspace() for c in model):
            raise CatalogError("id")
        if (kind, model) in seen:
            raise CatalogError("duplicate")
        seen.add((kind, model))
        row = {"type": kind, "id": model, "label": str(item.get("label") or model).strip()[:100],
               "default": bool(item.get("default")) and kind not in defaulted}
        if row["default"]:
            defaulted.add(kind)
        if kind == "text":
            row.update(priceIn=_price(item.get("priceIn")), priceOut=_price(item.get("priceOut")))
        else:
            row.update(tokens=_price(item.get("tokens")))
        out.append(row)
    return out


def save(items: Any, margin: Any = 0) -> list[dict[str, Any]]:
    models = clean(items)
    percent = _price(margin)
    if percent > MAX_MARKUP:
        raise CatalogError("price")
    data = {"models": models, "markup": percent}
    import pg_backend

    if pg_backend.enabled():
        pg_backend.upsert_kv(_KV, data)
    else:
        path = _path()
        if path is None:
            raise CatalogError("storage")
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return models


def unit_price_of(model: dict[str, Any] | None) -> int:
    """Wallet price of one picture, or one second of video, for this entry (0 = use the flat rate)."""
    if not model or not model.get("tokens"):
        return 0
    import wallet

    return -(-model["tokens"] * wallet.unit_price("tokens") * (100 + markup()) // 100_000)


def video_price(engine: str, model: str, seconds: int) -> int | None:
    """Price of one clip: an entry for the exact model wins over one for the whole engine."""
    rows = [m for m in load() if m.get("type") == "video"]
    row = (next((m for m in rows if m["id"] == model), None)
           or next((m for m in rows if m["id"] == engine), None))
    return unit_price_of(row) * max(1, seconds) or None


def price_list() -> list[dict[str, Any]]:
    """What a pay-per-use customer is charged, under the names they know.  No engines, no tokens."""
    out: list[dict[str, Any]] = []
    for kind in ("image", "video"):
        rows = offered(kind) if kind == "image" else [m for m in load() if m.get("type") == kind]
        for n, row in enumerate(rows, 1):
            price = unit_price_of(row)
            if price:
                named = row.get("label") if row.get("label") != row["id"] else ""
                out.append({"kind": kind, "label": named, "n": n, "price": price})
    return out


def router() -> tuple[str, str]:
    """(base url, key) of the gateway, or two empty strings."""
    from settings_store import get_secret

    base, key = get_secret("CUSTOM_LLM_BASE_URL"), get_secret("CUSTOM_LLM_API_KEY")
    return (base.rstrip("/"), key) if base and key else ("", "")


def offered(kind: str) -> list[dict[str, Any]]:
    """What a customer can choose right now (nothing until the gateway has an address and a key)."""
    models = [m for m in load() if m.get("type") == kind]
    return models if models and router()[0] else []


def selected(kind: str) -> dict[str, Any] | None:
    """The caller's choice if it is still on sale, else the default, else the first."""
    models = offered(kind)
    if not models:
        return None
    from settings_store import get_secret

    want = get_secret(_PREF[kind])
    return (next((m for m in models if m["id"] == want), None)
            or next((m for m in models if m.get("default")), None) or models[0])


def billable_tokens(model: dict[str, Any] | None, tokens_in: int, tokens_out: int) -> int:
    """Tokens to count against quota and wallet, weighted so a dearer model uses them up faster.

    ``billable * flat price / 1000`` equals the model's own price for this request.
    """
    total = max(0, tokens_in) + max(0, tokens_out)
    if not model or not (model.get("priceIn") or model.get("priceOut")):
        return total
    import wallet

    flat = wallet.unit_price("tokens")
    if not flat:
        return total
    return math.ceil((tokens_in * model["priceIn"] + tokens_out * model["priceOut"]) / flat)


def public() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for kind in ("text", "image"):
        out[kind] = offered(kind)
        choice = selected(kind)
        out[f"{kind}Selected"] = choice["id"] if choice else ""
    return out
