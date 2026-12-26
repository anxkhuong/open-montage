"""Selling through the platform's router: real token counts, per-model prices, a fixed menu, pictures."""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import github_star
import metering
import model_catalog
import pg_backend
import settings_store
import usage_store
import wallet
from providers import image_factory, llm

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
USAGE = {"prompt_tokens": 900, "completion_tokens": 5000}


@pytest.fixture()
def router(monkeypatch, tmp_path):
    seen: list[tuple[str, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, body))
            if self.path.endswith("/images/generations"):
                reply = {"data": [{"b64_json": base64.b64encode(PNG).decode()}]}
            else:
                reply = {"choices": [{"message": {"content": '{"ok": true}'}}], "usage": USAGE}
            out = json.dumps(reply).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(pg_backend, "enabled", lambda: False)
    monkeypatch.setattr(settings_store, "_projects_root", tmp_path)
    monkeypatch.setattr(settings_store, "_cache", None)
    monkeypatch.setenv("CUSTOM_LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("CUSTOM_LLM_API_KEY", "k")
    monkeypatch.setattr(github_star, "assert_github_star_or_raise", lambda *a, **k: None)
    monkeypatch.setattr(wallet, "unit_price", lambda metric: {"tokens": 100, "images": 500}.get(metric, 0))
    model_catalog.save([
        {"type": "text", "id": "vendor/small", "priceIn": 100, "priceOut": 100, "default": True},
        {"type": "text", "id": "vendor/big", "priceIn": 200, "priceOut": 1000},
        {"type": "image", "id": "vendor/pic", "tokens": 12000},
        {"type": "video", "id": "seedance", "label": "Phim đẹp", "tokens": 30000},
        {"type": "video", "id": "seedance-pro", "tokens": 50000},
    ], 30)
    yield seen
    server.shutdown()


def _bill(monkeypatch):
    billed: list[int] = []
    monkeypatch.setattr(metering, "record_tokens", billed.append)
    llm.chat_json(system="s", user="u")
    return billed


def test_billing_uses_the_routers_counts_and_the_models_price(router, monkeypatch):
    assert _bill(monkeypatch) == [5900]
    assert router[-1][1]["model"] == "vendor/small"
    monkeypatch.setenv("STUDIO_TEXT_MODEL", "vendor/big")
    billed = _bill(monkeypatch)
    assert router[-1][1]["model"] == "vendor/big"
    assert billed == [51800]  # (900*200 + 5000*1000) / 100
    assert wallet.cost("tokens", billed[0]) == (900 * 200 + 5000 * 1000) // 1000


def test_a_model_that_is_not_on_the_menu_falls_back_to_the_default(router, monkeypatch):
    monkeypatch.setenv("STUDIO_TEXT_MODEL", "vendor/secret-expensive")
    _bill(monkeypatch)
    assert router[-1][1]["model"] == "vendor/small"


def test_customers_cannot_name_the_provider_or_model_directly():
    for key in ("OPENAI_MODEL", "CUSTOM_LLM_MODEL", "DEEPSEEK_MODEL", "LLM_PROVIDER", "STUDIO_FREE_FIRST"):
        assert not settings_store.is_preference_key(key), key
    for key in ("STUDIO_TEXT_MODEL", "STUDIO_IMAGE_MODEL", "STUDIO_IMAGE_BACKEND"):
        assert settings_store.is_preference_key(key), key


def test_pictures_come_from_the_router_at_the_models_price(router, monkeypatch, tmp_path):
    charged = []
    monkeypatch.setattr(github_star, "assert_github_star_or_raise", lambda *a, **k: charged.append(k.get("price")))
    out = image_factory.generate_image(prompt="a cat", ratio="9:16", out_path=tmp_path / "a.png")
    assert out.read_bytes() == PNG and charged == [1560]
    assert router[-1][1] == {"model": "vendor/pic", "prompt": "a cat", "n": 1, "size": "1024x1792"}


@pytest.mark.parametrize("bad", [
    [{"id": "a b"}], [{"id": "a", "priceIn": -1}], [{"id": "a"}, {"id": "a"}], [{"id": "a", "type": "audio"}], "x",
])
def test_the_menu_is_validated(bad):
    with pytest.raises(model_catalog.CatalogError):
        model_catalog.clean(bad)


def test_only_an_administrator_edits_the_menu():
    import admin_ext

    assert admin_ext.models_get(None)[0] in (401, 403, 404)
    assert admin_ext.models_save({"saas": True, "email": "x@example.test"}, {"models": []})[0] in (401, 403, 404)


@pytest.mark.parametrize("price,charged", [(1200, 1200), (None, 500)])
def test_the_wallet_pays_the_pictures_own_price(monkeypatch, price, charged):
    taken: list[int] = []
    monkeypatch.setattr(metering, "current_tenant", lambda: "t:org-price")
    monkeypatch.setattr(metering, "_require_storage", lambda *a: None)
    monkeypatch.setattr(wallet, "enabled", lambda: True)
    monkeypatch.setattr(wallet, "effective_plan", lambda org: "payg")
    monkeypatch.setattr(wallet, "is_payg", lambda plan: True)
    monkeypatch.setattr(wallet, "unit_price", lambda metric: 500)
    monkeypatch.setattr(wallet, "charge", lambda org, amount, **k: taken.append(amount))
    metering.enforce("image", price=price)
    assert taken == [charged]


def test_a_customer_is_not_shown_engine_names_prices_or_errors(router, monkeypatch):
    import app as studio_app
    import auth_context
    import tenancy

    monkeypatch.setattr(tenancy, "enabled", lambda: True)
    status = studio_app._for_customers({
        "router": model_catalog.public(),
        "imageModels": [{"id": "router:vendor/pic", "backend": "router", "model": "vendor/pic", "label": "vendor/pic", "group": "Router"},
                        {"id": "nvidia:x", "backend": "nvidia", "model": "x", "label": "FLUX", "group": "NVIDIA"}],
        "videoModels": [{"id": "comfyui:h3", "backend": "comfyui", "label": "H3"}],
        "audioModels": [{"id": "edge:multi", "backend": "edge", "label": "Edge · x", "group": "Edge TTS"},
                        {"id": "openai:tts-1", "backend": "openai", "label": "tts-1", "group": "OpenAI TTS"}],
    })
    assert all(set(m) == {"id", "label"} and "vendor" not in m["label"] for m in status["router"]["text"])
    assert [m["id"] for m in status["imageModels"]] == ["router:vendor/pic"]
    assert status["videoModels"] == [] and [m["label"] for m in status["audioModels"]] == ["x"]

    monkeypatch.setenv("CUSTOM_LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setattr(auth_context, "get_current_user", lambda: {"saas": True, "email": "khach@example.test", "tenantId": "t"})
    with pytest.raises(llm.LlmError) as failure:
        llm.chat_json(system="s", user="u")
    assert "127.0.0.1" not in str(failure.value)


def test_pictures_and_video_are_priced_from_the_token_price(router):
    assert model_catalog.unit_price_of(model_catalog.selected("image")) == 1560  # 12000/1000 * 100 * 1.3
    assert model_catalog.video_price("seedance", "seedance-lite", 10) == 39000  # the engine's row
    assert model_catalog.video_price("seedance", "seedance-pro", 10) == 65000  # the model's own row wins
    assert model_catalog.video_price("comfyui", "h3", 10) is None  # no row: the flat rate per second
    assert [(m["kind"], m["price"]) for m in model_catalog.price_list()] == [("image", 1560), ("video", 3900), ("video", 6500)]
    assert "tokens" not in str(model_catalog.price_list()) and "seedance" not in str(model_catalog.price_list())


def test_only_what_a_customer_can_act_on_is_shown_on_a_shot():
    from ui_messages import customer_error, ui_msg

    for kept in (ui_msg("insufficient_balance"), ui_msg("quota_exceeded", metric="x", period="y", limit=1, plan="z")):
        assert customer_error(kept) == kept
    for engine in ("ComfyUI HTTP 500: boom", "missing seedance task id", "Không đạt kiểm tra: mismatch"):
        assert customer_error(engine) == ui_msg("shot_failed")


def test_the_project_a_customer_reads_hides_engine_errors_without_losing_them(monkeypatch, tmp_path):
    import ui_messages
    from store import ProjectStore

    store = ProjectStore(tmp_path)
    pid = store.create_project(title="Phim", owner_id="u")["project"]["id"]
    state = store.load(pid)
    state["shots"] = [{"id": "s1", "shotOrder": 1, "error": "ComfyUI HTTP 500"}]
    store.save(state)
    monkeypatch.setattr(ui_messages, "hide_engine_errors", lambda: True)
    assert store.bundle(pid)["shots"][0]["error"] == ui_messages.ui_msg("shot_failed")
    assert store.load(pid)["shots"][0]["error"] == "ComfyUI HTTP 500"
