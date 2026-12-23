"""Money wallet: top-ups, prepaid/postpaid, pay-as-you-go, overage, plan fees, BYOK switch."""

import uuid

import pytest

import admin_store
import metering
import tenancy
import wallet


@pytest.fixture
def org(monkeypatch):
    monkeypatch.setenv("STUDIO_WALLET", "1")
    name = f"org-{uuid.uuid4().hex[:12]}"
    monkeypatch.setattr(metering, "current_tenant", lambda: f"t:{name}")
    return name


def test_topup_is_credited_exactly_once(org):
    row = wallet.request_topup(org, 100000, "u", "u@x.test")
    wallet.decide_topup(row["id"], True, "boss")
    with pytest.raises(wallet.WalletError):
        wallet.decide_topup(row["id"], True, "boss")
    assert wallet.info(org)["balance"] == 100000
    with pytest.raises(wallet.WalletError):
        wallet.request_topup(org, 10, "u", "u@x.test")


def test_prepaid_stops_at_zero_postpaid_at_credit_limit(org):
    with pytest.raises(wallet.WalletError):
        wallet.charge(org, 1)
    wallet.set_terms(org, "postpaid", 5000)
    assert wallet.charge(org, 5000) == -5000
    with pytest.raises(wallet.WalletError):
        wallet.charge(org, 1)
    assert wallet.info(org)["debt"] == 5000 and wallet.info(org)["spendable"] == 0


def test_payg_charges_each_unit_and_refuses_when_empty(org):
    admin_store.get().set_plan(org, "payg")
    with pytest.raises(metering.MeteringError) as ei:
        metering.enforce("image")
    assert ei.value.code == "insufficient_balance"
    wallet.credit(org, 10000)
    metering.enforce("image")
    assert wallet.info(org)["balance"] == 10000 - wallet.unit_price("images")
    metering.record_tokens(2000)
    assert wallet.info(org)["balance"] == 10000 - wallet.unit_price("images") - wallet.cost("tokens", 2000)


def test_subscription_is_free_inside_limits_then_paid_overage(org):
    cap = metering.plan_limits("free")["day"]["images"]
    for _ in range(cap):
        metering.enforce("image")
    assert wallet.info(org)["balance"] == 0
    with pytest.raises(metering.MeteringError):
        metering.enforce("image")
    wallet.credit(org, wallet.unit_price("images"))
    metering.enforce("image")
    assert wallet.info(org)["balance"] == 0


def test_plan_fee_renewal_and_downgrade(org):
    with pytest.raises(wallet.WalletError):
        wallet.subscribe(org, "pro", "u")
    price = int(wallet.plan_entry("pro")["priceMonthly"])
    wallet.credit(org, price * 2)
    wallet.subscribe(org, "pro", "u")
    assert wallet.info(org)["balance"] == price and wallet.effective_plan(org) == "pro"
    wallet.store().set_fields(org, plan_until=1)
    assert wallet.effective_plan(org) == "pro" and wallet.info(org)["balance"] == 0
    wallet.store().set_fields(org, plan_until=1)
    assert wallet.effective_plan(org) == wallet.default_plan()
