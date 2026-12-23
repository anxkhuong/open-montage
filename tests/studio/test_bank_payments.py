"""Webhook from the payment Worker: signature, idempotency, limits and manual matching."""

from __future__ import annotations

import base64
import json
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import bank_payments
import wallet

KEY = Ed25519PrivateKey.generate()


@pytest.fixture
def bank(monkeypatch):
    cfg = {"enabled": True, "minTopup": 1000, "refPrefix": "XP", "bankSiteId": "site", "bankBin": "963388",
           "bankAccount": "0000", "autoApprove": True, "autoMax": 500_000, "autoDailyCap": 1_000_000,
           "autoOrgDailyCap": 600_000}
    ws = wallet.MemoryStore()
    monkeypatch.setattr(wallet, "store", lambda: ws)
    monkeypatch.setattr(wallet, "_cfg", lambda: cfg)
    monkeypatch.setenv("BANK_WEBHOOK_PUBLIC_KEY",
                       base64.b64encode(KEY.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).decode())
    return cfg


def _event(code="", amount=100_000, n=1, **extra):
    return {"id": f"FT0000000000{n}-abc", "direction": "in", "amount": amount, "balance": 9_000_000,
            "occurredAt": int(time.time()) - 30, "memo": code, "code": code, "balanceOk": True, **extra}


def _order(org="org1", amount=100_000):
    return wallet.request_topup(org, amount, "u", f"{org}@x.test")


def _send(event):
    return bank_payments.receive(bank_payments.parse_event(event))


def test_credits_once_and_adds_a_second_transfer(bank):
    order = _order()
    assert order["ref_code"].startswith("XP") and "addInfo=" + order["ref_code"] in bank_payments.qr_url(1, order["ref_code"])
    assert _send(_event(order["ref_code"])) == "credited"
    assert _send(_event(order["ref_code"])) == "duplicate"
    assert wallet.info("org1")["balance"] == 100_000
    assert wallet.store().list_topups(org="org1")[0]["status"] == "approved"
    assert _send(_event(order["ref_code"], amount=50_000, n=2)) == "credited"
    assert wallet.info("org1")["balance"] == 150_000


@pytest.mark.parametrize("change,reason", [
    ({"balanceOk": False}, "balance_unverified"),
    ({"occurredAt": 1_000_000}, "stale"),
    ({"amount": 500_001}, "over_limit"),
])
def test_doubtful_transfers_are_held(bank, change, reason):
    order = _order()
    assert _send({**_event(order["ref_code"]), **change}) == "held"
    assert bank_payments.list_rows("open")[0]["reason"] == reason
    assert wallet.info("org1")["balance"] == 0


def test_switch_off_and_daily_caps(bank):
    order = _order()
    bank["autoApprove"] = False
    assert _send(_event(order["ref_code"])) == "held"
    bank["autoApprove"] = True
    assert _send(_event(order["ref_code"], amount=400_000, n=2)) == "credited"
    assert _send(_event(order["ref_code"], amount=400_000, n=3)) == "held"  # workspace cap
    other = _order("org2")
    assert _send(_event(other["ref_code"], amount=500_000, n=4)) == "credited"
    assert _send(_event(_order("org3")["ref_code"], amount=200_000, n=5)) == "held"  # system cap


def test_admin_matches_unknown_transfer_once(bank):
    order = _order()
    assert _send(_event("", n=7)) == "unmatched"
    with pytest.raises(wallet.WalletError):
        bank_payments.resolve("FT00000000007-abc", "admin", ref="XPNOPE")
    assert bank_payments.resolve("FT00000000007-abc", "admin", ref=order["ref_code"].lower())["status"] == "manual"
    with pytest.raises(wallet.WalletError, match="bank_tx_not_open"):
        bank_payments.resolve("FT00000000007-abc", "admin", ref=order["ref_code"])
    assert wallet.info("org1")["balance"] == 100_000
    assert _send(_event("", n=8)) == "unmatched"
    with pytest.raises(wallet.WalletError, match="bank_tx_order_settled"):
        bank_payments.resolve("FT00000000008-abc", "admin", ref=order["ref_code"])
    bank_payments.resolve("FT00000000008-abc", "admin", ref=order["ref_code"], confirm_extra=True)
    assert wallet.info("org1")["balance"] == 200_000


def test_webhook_needs_a_fresh_signature_for_this_site(bank):
    body = json.dumps(_event("")).encode()
    now = str(int(time.time()))
    sign = lambda ts, site: base64.b64encode(KEY.sign(f"{ts}.{site}.".encode() + body)).decode()
    assert bank_payments.verify_signature(body, now, sign(now, "site"))
    assert not bank_payments.verify_signature(body, now, sign(now, "other-site"))
    assert not bank_payments.verify_signature(body + b" ", now, sign(now, "site"))
    assert not bank_payments.verify_signature(body, "1000", sign("1000", "site"))
    assert bank_payments.parse_event({**_event(""), "amount": "100"}) is None
    assert bank_payments.parse_event({**_event(""), "direction": "out"}) is None


def test_webhook_route_is_public_but_signed(bank):
    from fastapi.testclient import TestClient

    import app as appmod

    c = TestClient(appmod.app)
    body = json.dumps(_event("", n=9)).encode()
    now = str(int(time.time()))
    url = "/api/payments/bank/webhook"
    assert c.post(url, content=body).status_code == 401
    sig = base64.b64encode(KEY.sign(f"{now}.site.".encode() + body)).decode()
    r = c.post(url, content=body, headers={"x-bank-timestamp": now, "x-bank-signature": sig})
    assert r.status_code == 200 and r.json()["status"] == "unmatched"


def test_reverse_even_when_spent_then_reopen_and_reassign(bank):
    order, right = _order(), _order("org2")
    _send(_event(order["ref_code"]))
    wallet.charge("org1", 80_000)
    bank_payments.reverse("FT00000000001-abc", "admin")
    assert wallet.info("org1")["balance"] == -80_000  # spent money becomes debt
    with pytest.raises(wallet.WalletError, match="bank_tx_not_credited"):
        bank_payments.reverse("FT00000000001-abc", "admin")
    bank_payments.reopen("FT00000000001-abc", "admin")
    bank_payments.resolve("FT00000000001-abc", "admin", ref=right["ref_code"])
    assert wallet.info("org2")["balance"] == 100_000


def test_dismiss_can_be_reopened_and_history_is_searchable(bank):
    _send(_event("", memo="hello there"))
    bank_payments.resolve("FT00000000001-abc", "admin", dismiss=True)
    assert bank_payments.summary()["open"] == 0
    assert [r["status"] for r in bank_payments.list_rows(q="HELLO")] == ["dismissed"]
    assert bank_payments.list_rows(q="nothing") == []
    bank_payments.reopen("FT00000000001-abc", "admin")
    assert bank_payments.summary()["open"] == 1


def test_blocked_workspace_is_never_credited_automatically(bank):
    order = _order()
    bank_payments.set_blocked("org1", True, "admin")
    assert _send(_event(order["ref_code"])) == "held"
    assert bank_payments.list_rows("open")[0]["reason"] == "workspace_blocked"
    bank_payments.set_blocked("org1", False, "admin")
    assert not bank_payments.is_blocked("org1")


def test_reconcile_matches_by_the_website_code(bank):
    now = int(time.time())
    orders = [wallet.request_topup("org1", 100_000, "u", "a@a.test") for _ in range(3)]
    codes = [o["ref_code"] for o in orders]
    assert all(wallet.find_codes(c) == [c] and len(c) == 8 for c in codes) and len(set(codes)) == 3
    for n, (code, age) in enumerate(zip(codes, (300, 200, 100)), start=1):
        _send({**_event(code, n=n), "id": f"FT0000000000{n}-abc", "occurredAt": now - age})
    statement = f"100000 NGUYEN VAN A{codes[0].lower()}FT00000000099\n100000 {codes[2]}\n100000 {codes[2]}\n50000 quen ghi ma"
    result = bank_payments.reconcile(statement)
    assert result["checked"] == 3 and result["matched"] == 2
    assert [(m["code"], m["times"]) for m in result["missing"]] == [(codes[2], 1)]
    assert [r["code"] for r in result["extra"]] == [codes[1]]
    assert result["noCode"] == ["50000 quen ghi ma"]
    with pytest.raises(wallet.WalletError):
        bank_payments.reconcile("nothing here")
