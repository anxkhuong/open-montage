"""Billing plan catalogue, read from platform.yaml (`billing:` section)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Plan:
    id: str
    name_key: str
    desc_key: str
    price_monthly: float
    monthly_credits: int
    seats: int
    features: tuple[str, ...]
    name: dict | None = None
    desc: dict | None = None


def _cfg() -> dict[str, Any]:
    from platform_config import load_platform_config

    return load_platform_config().get("billing") or {}


def list_plans(cfg: dict[str, Any] | None = None) -> list[Plan]:
    cfg = cfg if cfg is not None else _cfg()
    return [
        Plan(
            id=str(p["id"]),
            name_key=str(p.get("nameKey", "")),
            desc_key=str(p.get("descKey", "")),
            price_monthly=float(p.get("priceMonthly", 0)),
            monthly_credits=int(p.get("monthlyCredits", 0)),
            seats=int(p.get("seats", 1)),
            features=tuple(p.get("features") or ()),
            name=p.get("name") if isinstance(p.get("name"), dict) else None,
            desc=p.get("desc") if isinstance(p.get("desc"), dict) else None,
        )
        for p in cfg.get("plans") or []
    ]


def get_plan(plan_id: str, cfg: dict[str, Any] | None = None) -> Plan:
    for p in list_plans(cfg):
        if p.id == plan_id:
            return p
    raise KeyError(f"unknown plan: {plan_id}")


def default_plan_id(cfg: dict[str, Any] | None = None) -> str:
    cfg = cfg if cfg is not None else _cfg()
    return str(cfg.get("defaultPlan") or "free")


def get_topup(topup_id: str, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg if cfg is not None else _cfg()
    for t in cfg.get("topups") or []:
        if t.get("id") == topup_id:
            return dict(t)
    raise KeyError(f"unknown topup: {topup_id}")
