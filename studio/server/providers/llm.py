"""Unified LLM JSON chat — routes to DeepSeek / OpenAI / Claude / Gemini / Cursor / etc."""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
from contextvars import ContextVar
from typing import Any

from .llm_catalog import LLM_PROVIDERS, provider_by_id


class LlmError(RuntimeError):
    pass


def _strip_json_fences(text: str) -> str:
    trimmed = (text or "").strip()
    trimmed = re.sub(r"^```(?:json)?\s*", "", trimmed, flags=re.I)
    trimmed = re.sub(r"\s*```$", "", trimmed)
    return trimmed.strip()


def _repair_json_text(text: str) -> str:
    """Best-effort fixes for common LLM JSON slips (trailing commas, smart quotes)."""
    s = text
    s = s.replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    # Remove trailing commas before } or ]
    s = re.sub(r",(\s*[}\]])", r"\1", s)
    return s


def _close_truncated_json(text: str) -> str:
    """If the model cut off mid-object, close open braces/brackets when possible."""
    s = text.rstrip()
    if not s or s[-1] in "{}]":
        return s
    # Drop a trailing incomplete string fragment after the last comma/colon.
    cut = max(s.rfind(","), s.rfind(":"), s.rfind("{"), s.rfind("["))
    if cut > 0:
        s = s[: cut + 1].rstrip(",: \n\t")
    opens = s.count("{") - s.count("}")
    opens_b = s.count("[") - s.count("]")
    if opens < 0 or opens_b < 0 or opens + opens_b > 12:
        return text
    return s + ("]" * max(0, opens_b)) + ("}" * max(0, opens))


def extract_json(text: str) -> Any:
    trimmed = _strip_json_fences(text)
    candidates: list[str] = [trimmed]
    start = trimmed.find("{")
    end = trimmed.rfind("}")
    if start >= 0 and end > start:
        candidates.append(trimmed[start : end + 1])
    a0 = trimmed.find("[")
    a1 = trimmed.rfind("]")
    if a0 >= 0 and a1 > a0:
        candidates.append(trimmed[a0 : a1 + 1])
    if start >= 0:
        candidates.append(_close_truncated_json(trimmed[start:]))

    last_err: Exception | None = None
    seen: set[str] = set()
    for raw in candidates:
        for variant in (raw, _repair_json_text(raw), _repair_json_text(_close_truncated_json(raw))):
            if not variant or variant in seen:
                continue
            seen.add(variant)
            try:
                data = json.loads(variant)
            except json.JSONDecodeError as exc:
                last_err = exc
                continue
            if isinstance(data, list):
                return {"shots": data}
            return data
    detail = f"：{last_err}" if last_err else ""
    raise LlmError(f"Mô hình không trả về JSON hợp lệ{detail}")


def _secret(name: str, default: str = "") -> str:
    """Dynamically read from secrets store (file), with env fallback."""
    try:
        from settings_store import get_secret

        return get_secret(name, default)
    except Exception:
        return (os.environ.get(name) or default or "").strip()


def _user_metas() -> list[dict[str, Any]]:
    """Caller's own custom models (per user / workspace scope)."""
    from settings_store import byok_enabled

    if not byok_enabled():
        return []
    try:
        from custom_models import provider_metas

        return provider_metas()
    except Exception:
        return []


def _meta_by_id(pid: str) -> dict[str, Any] | None:
    if pid.startswith("user:"):
        return next((m for m in _user_metas() if m["id"] == pid), None)
    return provider_by_id(pid)


def provider_configured(meta: dict[str, Any]) -> bool:
    if meta.get("inline"):
        return bool(meta["inline"].get("key") and meta["inline"].get("base"))
    if meta.get("id") == "pollinations":
        from .pollinations_image import allowed

        return allowed("POLLINATIONS_TEXT")
    if meta.get("keyOptional"):
        return True
    return bool(_secret(str(meta.get("keyEnv") or "")))


def configured_providers() -> list[str]:
    return [p["id"] for p in LLM_PROVIDERS if provider_configured(p)]


# Free / free-tier hosts first — platform default when LLM_PROVIDER is unset.
# Fast / reliable first; NVIDIA last among free (cold start often 1–3 minutes).
_FREE_FIRST_LLM_IDS: tuple[str, ...] = (
    "groq",
    "cloudflare",
    "openrouter",
    "pollinations",
    "gemini",
    "sambanova",
    "cohere",
    "mistral",
    "nvidia",
)

_PAID_FALLBACK_LLM_IDS: tuple[str, ...] = (
    "gpuhome",
    "suanqiao",
    "deepseek",
    "openai",
    "anthropic",
    "qwen",
    "moonshot",
    "doubao",
    "zhipu",
    "grok",
    "minimax",
    "custom",
    "cursor",
)


def _free_first_enabled() -> bool:
    return (_secret("STUDIO_FREE_FIRST") or "1").lower() not in {"0", "false", "off", "no"}


def _llm_provider_pref() -> str:
    """Raw LLM_PROVIDER. Empty / auto / free → free-pool routing."""
    return (_secret("LLM_PROVIDER") or "").strip().lower()


def llm_free_pool_active() -> bool:
    """True when platform/user wants all free LLMs available (not a single pin)."""
    pref = _llm_provider_pref()
    return _free_first_enabled() and pref in {"", "auto", "free"}


def _provider_order() -> tuple[str, ...]:
    if _free_first_enabled():
        return _FREE_FIRST_LLM_IDS + _PAID_FALLBACK_LLM_IDS
    return _PAID_FALLBACK_LLM_IDS + _FREE_FIRST_LLM_IDS


def _router_meta() -> dict[str, Any] | None:
    import model_catalog

    model = model_catalog.selected("text")
    if not model:
        return None
    return {**(provider_by_id("custom") or {}), "routerModel": model}


def resolve_provider() -> dict[str, Any]:
    if router := _router_meta():
        return router
    preferred = _llm_provider_pref()
    if preferred and preferred not in {"auto", "free"}:
        meta = _meta_by_id(preferred)
        if meta and provider_configured(meta):
            # Explicit user/platform pick always wins (BYOK / paid pin).
            return meta
        if meta and not provider_configured(meta):
            raise LlmError(f"Đã chọn {meta['label']} nhưng chưa cấu hình API Key")
    # Free pool / unset: the user's own models first, then free hosts, then paid fallbacks
    for meta in _user_metas():
        if provider_configured(meta):
            return meta
    for pid in _provider_order():
        meta = provider_by_id(pid)
        if meta and provider_configured(meta):
            return meta
    raise LlmError("Chưa cấu hình khóa mô hình văn bản")


def provider_candidates() -> list[dict[str, Any]]:
    """Providers to try for chat. Free-pool: full cascade; pinned: single provider."""
    if router := _router_meta():
        return [router]
    preferred = _llm_provider_pref()
    if preferred and preferred not in {"auto", "free"}:
        meta = _meta_by_id(preferred)
        if meta and provider_configured(meta):
            return [meta]
        if meta and not provider_configured(meta):
            raise LlmError(f"Đã chọn {meta['label']} nhưng chưa cấu hình API Key")
        raise LlmError(f"Nhà cung cấp LLM không xác định: {preferred}")
    out: list[dict[str, Any]] = [m for m in _user_metas() if provider_configured(m)]
    for pid in _provider_order():
        meta = provider_by_id(pid)
        if meta and provider_configured(meta):
            out.append(meta)
    if not out:
        raise LlmError("Chưa cấu hình khóa mô hình văn bản")
    return out


def llm_backend_id() -> str:
    try:
        return resolve_provider()["id"]
    except LlmError:
        return "none"


def llm_ready() -> bool:
    return bool(configured_providers())


# Token counts the providers reported during the current chat_json call: (input, output).
_usage: ContextVar[list[tuple[int, int]] | None] = ContextVar("llm_usage", default=None)


def _reported_usage(raw: Any) -> tuple[int, int] | None:
    """OpenAI-compatible, Anthropic and Gemini replies each say what they will invoice."""
    if not isinstance(raw, dict):
        return None
    u = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
    g = raw.get("usageMetadata") if isinstance(raw.get("usageMetadata"), dict) else {}

    def num(source: dict, *names: str) -> int:
        total = 0
        for name in names:
            try:
                total += max(0, int(source.get(name) or 0))
            except (TypeError, ValueError):
                pass
        return total

    tin = (num(u, "prompt_tokens") or num(u, "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
           or num(g, "promptTokenCount"))
    tout = num(u, "completion_tokens") or num(u, "output_tokens") or num(g, "candidatesTokenCount", "thoughtsTokenCount")
    return (tin, tout) if tin or tout else None


def _http_json(method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None, timeout: int = 120) -> Any:
    data = None if body is None else json.dumps(body).encode("utf-8")
    # Groq / some edges return Cloudflare 1010 without a browser-like UA.
    merged = {
        "User-Agent": "Mozilla/5.0 (compatible; OpenMontageStudio/1.0)",
        **(headers or {}),
    }
    req = urllib.request.Request(url, data=data, method=method, headers=merged)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8") or "{}")
            seen, used = _usage.get(), _reported_usage(raw)
            if seen is not None and used:
                seen.append(used)  # counted even if the reply turns out unusable: it was still invoiced
            return raw
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:800]
        raise LlmError(f"Lỗi API mô hình ({exc.code}): {detail}") from exc
    except urllib.error.URLError as exc:
        raise LlmError(f"Lỗi mạng khi gọi mô hình: {exc.reason}") from exc
    except TimeoutError as exc:
        raise LlmError("Mô hình phản hồi quá thời gian") from exc


def _chat_openai_compat(
    *,
    key: str,
    base: str,
    model: str,
    system: str,
    user: str,
    temperature: float,
    max_tokens: int,
    timeout: int = 120,
) -> str:
    base = base.rstrip("/")
    if base.endswith("/chat/completions"):
        url = base
    else:
        url = f"{base}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "OpenMontage-DramaStudio/1.0",
    }
    if key:
        headers["Authorization"] = f"Bearer {key}"

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    try:
        raw = _http_json("POST", url, headers, body, timeout=timeout)
    except LlmError as exc:
        # Some OpenAI-compatible gateways reject response_format
        if "response_format" in str(exc).lower() or "400" in str(exc):
            body.pop("response_format", None)
            raw = _http_json("POST", url, headers, body, timeout=timeout)
        else:
            raise
    message = ((raw.get("choices") or [{}])[0].get("message") or {})
    content = message.get("content") or ""
    # Free / OSS gateways (Groq gpt-oss, some OpenRouter :free) often put the
    # final answer in reasoning* while leaving content empty. Only adopt that
    # text when it already looks like JSON — raw chain-of-thought is not usable.
    if not str(content).strip():
        for key in ("reasoning", "reasoning_content", "reasoning_text"):
            alt = message.get(key)
            if not isinstance(alt, str) or not alt.strip():
                continue
            stripped = alt.strip()
            if stripped.startswith("{") or stripped.startswith("["):
                content = stripped
                break
            # Prefer a JSON object embedded in the reasoning trailer.
            brace = stripped.rfind("{")
            if brace >= 0 and "}" in stripped[brace:]:
                content = stripped[brace:]
                break
    if not str(content).strip():
        raise LlmError("Mô hình trả về nội dung rỗng")
    return str(content)


def _chat_anthropic(
    *,
    key: str,
    base: str,
    model: str,
    system: str,
    user: str,
    temperature: float,
    max_tokens: int,
    timeout: int = 120,
) -> str:
    base = base.rstrip("/")
    url = f"{base}/v1/messages" if not base.endswith("/messages") else base
    raw = _http_json(
        "POST",
        url,
        {
            "Content-Type": "application/json",
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        },
        {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": system + "\n\n只输出合法 JSON 对象，不要 Markdown。",
            "messages": [{"role": "user", "content": user}],
        },
        timeout=timeout,
    )
    parts = raw.get("content") or []
    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
    if not text.strip():
        raise LlmError("Claude trả về nội dung rỗng")
    return text


def _chat_gemini(
    *,
    key: str,
    base: str,
    model: str,
    system: str,
    user: str,
    temperature: float,
    max_tokens: int,
    timeout: int = 120,
) -> str:
    base = base.rstrip("/")
    url = f"{base}/models/{model}:generateContent?key={key}"
    raw = _http_json(
        "POST",
        url,
        {"Content-Type": "application/json"},
        {
            "systemInstruction": {"parts": [{"text": system + "\n只输出合法 JSON 对象。"}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
                "responseMimeType": "application/json",
            },
        },
        timeout=timeout,
    )
    cands = raw.get("candidates") or []
    parts = (((cands[0] if cands else {}).get("content") or {}).get("parts")) or []
    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
    if not text.strip():
        raise LlmError("Gemini trả về nội dung rỗng")
    return text


def _approx_tokens(text: str) -> int:
    # Rough bilingual estimate: ~2 chars / token for CJK-heavy prompts
    return max(1, len(text or "") // 2)


def _prepare_provider_endpoint(meta: dict[str, Any]) -> tuple[str, str, str, str]:
    """Return provider_id, key, base, model for a catalog entry."""
    provider_id = str(meta.get("id") or "unknown")
    if meta.get("inline"):
        inl = meta["inline"]
        from custom_models import validate_base_url

        validate_base_url(inl["base"])  # re-check at call time (SSRF guard)
        return provider_id, inl["key"], inl["base"], inl["model"]
    key = _secret(str(meta.get("keyEnv") or ""))
    base = _secret(str(meta.get("baseEnv") or ""), str(meta.get("defaultBase") or ""))
    model = _secret(str(meta.get("modelEnv") or ""), str(meta.get("defaultModel") or ""))
    if meta.get("routerModel"):
        model = meta["routerModel"]["id"]
    if provider_id == "cloudflare" and not base:
        account = _secret("CF_ACCOUNT_ID")
        if not account:
            raise LlmError("Cloudflare Workers AI cần CF_ACCOUNT_ID hoặc CLOUDFLARE_AI_BASE_URL")
        base = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1"
    if provider_id == "nvidia" and not base:
        base = "https://integrate.api.nvidia.com/v1"
    return provider_id, key, base, model


def _record_prompt(provider: str, model: str, system: str, user: str, output: str, ok: bool, secs: float) -> None:
    """Admin activity log: what was sent to which model (bounded + redacted in activity.record)."""
    try:
        import activity

        d: dict[str, Any] = {"provider": provider, "model": model, "ms": int(secs * 1000),
                             "chars_in": len(system) + len(user), "chars_out": len(output)}
        if activity.cfg("capturePrompts", True):
            d.update({"system": system, "prompt": user, "output" if ok else "error": output})
        activity.record("llm.call", category="prompt", ok=ok, detail=d)
    except Exception:  # noqa: BLE001
        pass


def output_language_rule() -> str:
    """Every generated title/script/line is written in the product language, whatever language the
    internal prompt template uses."""
    from ui_messages import get_request_locale

    name = {"vi": "Vietnamese (tiếng Việt, full diacritics)", "en": "English"}[get_request_locale()]
    return (
        f"OUTPUT LANGUAGE (overrides any other language instruction): write every human-readable string value "
        f"(titles, synopsis, dialogue, narration, names, descriptions) in {name}. Never output Chinese. Write shot marks as 【Cảnh N】. "
        f"Keep JSON keys and enum values exactly as specified. Image/video generation prompts may be in English."
    )


def chat_json(
    *,
    system: str,
    user: str,
    temperature: float = 0.7,
    max_tokens: int = 8192,
    retries: int = 2,
) -> Any:
    import time

    from github_star import assert_github_star_or_raise

    assert_github_star_or_raise()

    system = f"{system}\n\n{output_language_rule()}"
    try:
        candidates = provider_candidates()
    except LlmError as exc:
        from ui_messages import hide_engine_errors, ui_msg

        if not hide_engine_errors():
            raise
        logging.getLogger("studio.llm").warning("no text model: %s", exc)
        raise LlmError(ui_msg("ai_busy")) from exc
    # Free-pool: short per-provider timeout so a cold NVIDIA does not block the product.
    pool = llm_free_pool_active() and not any(m.get("routerModel") for m in candidates)
    per_timeout = 45 if pool else 120
    last_err: Exception | None = None
    t0 = time.time()
    tried: list[str] = []
    reported: list[tuple[int, int]] = []
    _usage.set(reported)

    for meta in candidates:
        provider_id, key, base, model = _prepare_provider_endpoint(meta)
        kind = str(meta.get("kind") or "openai")
        tried.append(provider_id)
        for attempt in range(max(1, retries if not pool else 1)):
            extra = ""
            if attempt > 0:
                extra = "\n\n【JSON 输出重试】只输出一个完整 JSON 对象，不要 Markdown 代码块。"
            sys_prompt = system
            user_prompt = user + extra
            try:
                from .llm_transports import transport_for

                transport = transport_for(kind)
                payload = transport.complete(
                    key=key,
                    base=base,
                    model=model,
                    system=sys_prompt,
                    user=user_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout=per_timeout,
                )
                if transport.returns_parsed:
                    _record_prompt(provider_id, model, sys_prompt, user_prompt, json.dumps(payload, ensure_ascii=False)[:4000], True, time.time() - t0)
                    return payload
                text = payload
                data = extract_json(text)
                _record_prompt(provider_id, model, sys_prompt, user_prompt, text, True, time.time() - t0)
                try:
                    from usage_store import record_usage

                    import model_catalog

                    # What the provider says it used; the estimate only when it says nothing.
                    tin = sum(u[0] for u in reported) or _approx_tokens(sys_prompt + user_prompt)
                    tout = sum(u[1] for u in reported) or _approx_tokens(text)
                    record_usage(
                        provider=provider_id,
                        model=model,
                        kind="text",
                        ok=True,
                        status=200,
                        tokens_in=tin,
                        tokens_out=tout,
                        billable_tokens=model_catalog.billable_tokens(meta.get("routerModel"), tin, tout),
                        latency_ms=int((time.time() - t0) * 1000),
                    )
                except Exception:
                    pass
                return data
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                continue
        # Free pool: try next provider. Pinned: stop after retries on that one.
        if not pool:
            break

    _record_prompt(tried[-1] if tried else "unknown", "", system, user, str(last_err or ""), False, time.time() - t0)
    try:
        from usage_store import record_usage

        record_usage(
            provider=tried[-1] if tried else "unknown",
            model="",
            kind="text",
            ok=False,
            status=500,
            tokens_in=sum(u[0] for u in reported) or _approx_tokens(system + user),
            tokens_out=sum(u[1] for u in reported),
            latency_ms=int((time.time() - t0) * 1000),
            error=str(last_err or ""),
        )
    except Exception:
        pass
    detail = str(last_err) if last_err else "Gọi mô hình văn bản thất bại"
    if pool and len(tried) > 1:
        detail = f"{detail} (đã thử: {', '.join(tried)})"
    from ui_messages import hide_engine_errors, ui_msg

    if hide_engine_errors():
        logging.getLogger("studio.llm").warning("text generation failed: %s", detail)
        raise LlmError(ui_msg("ai_busy"))
    raise LlmError(detail)
