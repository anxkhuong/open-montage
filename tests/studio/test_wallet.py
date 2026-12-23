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


def test_admin_manages_balance_plan_and_topup_amount(org, monkeypatch):
    import admin_console
    import admin_ext

    monkeypatch.setattr(admin_ext, "_deny", lambda user: None)
    monkeypatch.setattr(admin_console, "is_admin", lambda user: True)
    monkeypatch.setattr(admin_console, "_billing", admin_console.StoreBilling())  # other tests install a mock
    org_id = tenancy.get_store().create_org("Acme")["id"]
    boss = {"id": "boss", "email": "boss@x.test"}

    def money(op, amount, reason="test"):
        return admin_ext.wallet_money(boss, org_id, {"op": op, "amount": amount, "reason": reason})

    assert money("topup", 100000)[1]["balance"] == 100000
    assert money("deduct", 30000)[1]["balance"] == 70000
    assert money("set", 5000)[1]["balance"] == 5000
    assert money("deduct", 6000)[0] == 400  # prepaid cannot go below zero
    assert money("topup", 1000, reason="")[0] == 400
    assert money("topup", -5)[0] == 400

    row = wallet.request_topup(org_id, 100000, "u1", "u@x.test")
    status, _ = admin_ext.topup_decide(boss, row["id"], "approve", {"amount": 80000})
    assert status == 200 and wallet.info(org_id)["balance"] == 85000

    status, view = admin_ext.wallet_plan(boss, org_id, {"plan": "pro", "renewAt": 0})
    assert status == 200 and view["plan"] == "pro" and view["balance"] == 85000
    assert admin_ext.wallet_plan(boss, org_id, {"plan": "pro", "renewAt": 1})[0] == 400
