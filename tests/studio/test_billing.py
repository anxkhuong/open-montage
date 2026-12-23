"""Billing skeleton: plans from platform.yaml, balanced ledger, mock provider."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studio" / "server"))

import billing_plans as bp  # noqa: E402
from billing_ledger import InsufficientCredits, Ledger  # noqa: E402
from payment_provider import (MockPaymentProvider, apply_payment_event,  # noqa: E402
                              get_provider, start_checkout)


def test_plans_from_yaml_and_locale_keys():
    import json
    plans = {p.id: p for p in bp.list_plans()}
    assert set(plans) == {"free", "payg", "pro", "team"}
    assert plans["free"].price_monthly == 0 and plans["team"].seats > 1
    for l in ("en", "vi"):
        d = json.loads((ROOT / "studio/config/locales" / f"{l}.json").read_text())
        for p in plans.values():
            assert p.name_key in d and p.desc_key in d
    assert bp.default_plan_id() == "free"
    with pytest.raises(KeyError):
        bp.get_plan("nope")


def test_ledger_balanced_and_no_overdraft():
    lg = Ledger()
    lg.grant("a", 100)
    lg.purchase("a", 50, payment_ref="p1")
    lg.spend("a", 30)
    assert lg.tenant_balance("a") == 120
    with pytest.raises(InsufficientCredits):
        lg.spend("a", 121)
    assert lg.tenant_balance("a") == 120  # rolled back
    lg.refund("a", 10)
    assert lg.tenant_balance("a") == 130
    assert lg.verify_balanced()
    with pytest.raises(ValueError):
        lg.post("bad", [("tenant:a", 5), ("system:grant", -4)])


def test_idempotency():
    lg = Ledger()
    t1 = lg.grant("a", 10, idempotency_key="k")
    t2 = lg.grant("a", 10, idempotency_key="k")
    assert t2.replayed and t1.id == t2.id and lg.tenant_balance("a") == 10


def test_concurrent_spend_never_negative():
    lg = Ledger()
    lg.grant("a", 50)
    def go():
        try:
            lg.spend("a", 10)
        except InsufficientCredits:
            pass
    ts = [threading.Thread(target=go) for _ in range(20)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert lg.tenant_balance("a") == 0 and lg.verify_balanced()


def test_mock_checkout_flow_and_webhook_replay():
    lg = Ledger()
    prov = get_provider()
    assert isinstance(prov, MockPaymentProvider)
    s = start_checkout(prov, "t1", "subscription", "pro")
    assert s.credits == 1000 and s.amount == 199000
    ev = prov.complete(s.id)
    assert apply_payment_event(lg, ev) is True
    assert apply_payment_event(lg, ev) is False  # replay
    assert lg.tenant_balance("t1") == 1000
    s2 = start_checkout(prov, "t1", "topup", "topup_500")
    assert apply_payment_event(lg, prov.complete(s2.id)) is True
    assert lg.tenant_balance("t1") == 1500
    assert apply_payment_event(lg, prov.fail(s2.id)) is False
    assert prov.cancel_subscription("t1") and lg.verify_balanced()
