"""Pictures from the platform's own gateway: the OpenAI ``/images/generations`` call."""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from pathlib import Path

from safe_paths import require_web_url

MAX_BYTES = 20 * 1024 * 1024
_SIZES = {"9:16": "1024x1792", "16:9": "1792x1024"}


def _read(req: urllib.request.Request, limit: int) -> bytes:
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = resp.read(limit + 1)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Router tạo ảnh lỗi {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"Không gọi được router tạo ảnh: {exc}") from exc
    if len(data) > limit:
        raise RuntimeError("Ảnh router trả về quá lớn")
    return data


def generate_image(*, prompt: str, ratio: str, out_path: Path) -> Path:
    import model_catalog

    model = model_catalog.selected("image")
    base, key = model_catalog.router()
    if not model or not base:
        raise RuntimeError("Chưa có mô hình ảnh nào trên router")
    body = {"model": model["id"], "prompt": prompt, "n": 1, "size": _SIZES.get(ratio, "1024x1024")}
    req = urllib.request.Request(
        f"{base}/images/generations", data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}",
                 "User-Agent": "OpenMontage-DramaStudio/1.0"})
    # base64 inflates the picture by a third
    reply = json.loads(_read(req, MAX_BYTES * 2) or b"{}")
    item = ((reply.get("data") or [{}])[0]) or {}
    if item.get("b64_json"):
        blob = base64.b64decode(item["b64_json"])
    elif item.get("url"):
        blob = _read(urllib.request.Request(require_web_url(item["url"]),
                                            headers={"User-Agent": "OpenMontage-DramaStudio/1.0"}), MAX_BYTES)
    else:
        raise RuntimeError("Router không trả về ảnh")
    if not (blob.startswith((b"\x89PNG", b"\xff\xd8\xff")) or (blob[:4] == b"RIFF" and blob[8:12] == b"WEBP")):
        raise RuntimeError("Router trả về dữ liệu không phải ảnh")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(blob)
    return out_path
