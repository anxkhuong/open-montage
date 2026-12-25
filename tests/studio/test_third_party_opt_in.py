"""Pollinations needs no key, so it must not receive customers' text unless the administrator allows it."""

from __future__ import annotations

import pytest

import tenancy
from providers import llm, pollinations_image
from providers.llm_catalog import provider_by_id


def _secrets(monkeypatch, **values):
    monkeypatch.setattr(pollinations_image, "_secret", lambda name, default="": values.get(name, default))


@pytest.mark.parametrize("saas,values,expected", [
    (True, {}, False),
    (False, {}, True),
    (True, {"POLLINATIONS_TEXT": "1"}, True),
    (True, {"POLLINATIONS_API_KEY": "k"}, True),
    (True, {"POLLINATIONS_API_KEY": "k", "POLLINATIONS_TEXT": "0"}, False),
    (False, {"POLLINATIONS_TEXT": "0"}, False),
])
def test_text_provider_is_opt_in_for_saas(monkeypatch, saas, values, expected):
    monkeypatch.setattr(tenancy, "enabled", lambda: saas)
    _secrets(monkeypatch, **values)
    assert llm.provider_configured(provider_by_id("pollinations")) is expected


def test_images_follow_the_same_rule(monkeypatch):
    monkeypatch.setattr(tenancy, "enabled", lambda: True)
    _secrets(monkeypatch)
    assert pollinations_image.configured() is False
    _secrets(monkeypatch, POLLINATIONS_IMAGE="1")
    assert pollinations_image.configured() is True


def test_keys_saved_for_the_platform_reach_customers(monkeypatch, tmp_path):
    """user_id="" is the shared scope even while an administrator's own workspace is the caller."""
    import auth_context
    import pg_backend
    import settings_store

    monkeypatch.setattr(pg_backend, "enabled", lambda: False)
    monkeypatch.setattr(settings_store, "_projects_root", tmp_path)
    monkeypatch.setattr(settings_store, "_cache", None)
    monkeypatch.setattr(auth_context, "current_scope_id", lambda: "t_admin")
    settings_store.save_secrets(tmp_path, {"DEEPSEEK_MODEL": "old"})  # an older copy of the administrator's own
    settings_store.save_secrets(tmp_path, {"DEEPSEEK_API_KEY": "sk-platform", "DEEPSEEK_MODEL": "new"}, user_id="")
    assert settings_store.get_secret("DEEPSEEK_MODEL") == "new"

    monkeypatch.setattr(auth_context, "current_scope_id", lambda: "t_customer")
    settings_store._invalidate_cache()
    assert settings_store.get_secret("DEEPSEEK_API_KEY") == "sk-platform"
    settings_store._invalidate_cache()
