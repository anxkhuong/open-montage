"""PaymentProvider interface + mock stub. No real gateway is integrated.

To plug a real gateway (Stripe etc.): subclass PaymentProvider, implement the
three methods, and register it in `_REGISTRY` (or via `register_provider`).
Settlement flows through `apply_payment_event`, which credits the ledger
idempotently by provider event id.
"""

from __future__ import annotations

import abc
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from billing_ledger import Ledger


@dataclass(frozen=True)
class CheckoutSession:
    id: str
    url: str
    tenant_id: str
    kind: str            # "subscription" | "topup"
    item_id: str         # plan id or topup id
    credits: int
    amount: float
    currency: str


@dataclass(frozen=True)
class PaymentEvent:
    id: str              # provider event id (idempotency key)
    type: str            # "checkout.completed" | "payment.failed" | ...
    session_id: str
    tenant_id: str = ""
    kind: str = ""
    item_id: str = ""
    credits: int = 0


class PaymentProvider(abc.ABC):
    name: str = "base"

    @abc.abstractmethod
    def create_checkout(self, tenant_id: str, kind: str, item_id: str, *,
                        credits: int, amount: float, currency: str) -> CheckoutSession: ...

    @abc.abstractmethod
    def parse_webhook(self, payload: bytes, headers: dict[str, str]) -> PaymentEvent:
        """Verify signature and normalise a gateway webhook into PaymentEvent."""

    @abc.abstractmethod
    def cancel_subscription(self, tenant_id: str) -> bool: ...


@dataclass
class MockPaymentProvider(PaymentProvider):
    """In-memory stub; `complete(session_id)` simulates a successful payment."""
    name: str = "mock"
    sessions: dict[str, CheckoutSession] = field(default_factory=dict)
    cancelled: set[str] = field(default_factory=set)

    def create_checkout(self, tenant_id, kind, item_id, *, credits, amount, currency):
        sid = "mock_" + uuid.uuid4().hex[:12]
        s = CheckoutSession(sid, f"mock://checkout/{sid}", tenant_id, kind, item_id,
                            credits, amount, currency)
        self.sessions[sid] = s
        return s

    def complete(self, session_id: str, *, event_id: str | None = None) -> PaymentEvent:
        s = self.sessions[session_id]
        return PaymentEvent(event_id or f"evt_{session_id}", "checkout.completed",
                            s.id, s.tenant_id, s.kind, s.item_id, s.credits)

    def fail(self, session_id: str) -> PaymentEvent:
        s = self.sessions[session_id]
        return PaymentEvent(f"evt_fail_{session_id}", "payment.failed", s.id, s.tenant_id)

    def parse_webhook(self, payload, headers):
        import json
        d = json.loads(payload)
        return PaymentEvent(**d)

    def cancel_subscription(self, tenant_id):
        self.cancelled.add(tenant_id)
        return True


_REGISTRY: dict[str, Callable[[], PaymentProvider]] = {"mock": MockPaymentProvider}


def register_provider(name: str, factory: Callable[[], PaymentProvider]) -> None:
    _REGISTRY[name] = factory


def get_provider(name: str | None = None, cfg: dict[str, Any] | None = None) -> PaymentProvider:
    if name is None:
        if cfg is None:
            from platform_config import load_platform_config
            cfg = load_platform_config().get("billing") or {}
        name = str(cfg.get("provider") or "mock")
    if name not in _REGISTRY:
        raise KeyError(f"payment provider not registered: {name}")
    return _REGISTRY[name]()


def start_checkout(provider: PaymentProvider, tenant_id: str, kind: str, item_id: str,
                   cfg: dict[str, Any] | None = None) -> CheckoutSession:
    import billing_plans as bp
    cur = str((cfg or {}).get("currency") or "USD")
    if cfg is None:
        from platform_config import load_platform_config
        cfg = load_platform_config().get("billing") or {}
        cur = str(cfg.get("currency") or "USD")
    if kind == "subscription":
        p = bp.get_plan(item_id, cfg)
        return provider.create_checkout(tenant_id, kind, item_id, credits=p.monthly_credits,
                                        amount=p.price_monthly, currency=cur)
    if kind == "topup":
        t = bp.get_topup(item_id, cfg)
        return provider.create_checkout(tenant_id, kind, item_id, credits=int(t["credits"]),
                                        amount=float(t["price"]), currency=cur)
    raise ValueError(f"unknown checkout kind: {kind}")


def apply_payment_event(ledger: Ledger, event: PaymentEvent) -> bool:
    """Settle a verified event into the ledger. Returns True if credits applied.
    Replays of the same event id are no-ops (idempotent)."""
    if event.type != "checkout.completed" or event.credits <= 0:
        return False
    key = f"pay:{event.id}"
    if event.kind == "subscription":
        txn = ledger.grant(event.tenant_id, event.credits,
                           reason=f"plan:{event.item_id}", idempotency_key=key)
    else:
        txn = ledger.purchase(event.tenant_id, event.credits,
                              payment_ref=event.session_id, idempotency_key=key)
    return not txn.replayed
