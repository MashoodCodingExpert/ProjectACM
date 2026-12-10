"""Freshness tiers and price-observation selection (spec 4.3). Pure functions."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Freshness(StrEnum):
    fresh = "fresh"  # younger than the warning age
    stale_warning = "stale_warning"  # still reusable as current, but flagged
    outdated = "outdated"  # past reuse limit, still below exclusion
    excluded = "excluded"  # past exclusion limit: not used unless the user opts in


@dataclass(frozen=True)
class FreshnessRule:
    reuse_days: int
    warn_days: int
    exclude_days: int


DEFAULT_RULES: dict[str, FreshnessRule] = {
    "staples": FreshnessRule(28, 14, 60),
    "fresh": FreshnessRule(14, 7, 30),
    "protein": FreshnessRule(14, 7, 30),
}

# Descending trust (spec 4.3). A user's own price is handled separately: it always wins
# in that user's plans.
TRUST_ORDER: dict[str, int] = {
    "verified_official": 0,
    "user_reported": 1,
    "admin_csv": 2,
    "ai_estimate": 3,
    "fixture": 4,
}


def classify(observed_at: datetime, now: datetime, rule: FreshnessRule) -> Freshness:
    age_days = (now - observed_at).total_seconds() / 86_400
    if age_days > rule.exclude_days:
        return Freshness.excluded
    if age_days > rule.reuse_days:
        return Freshness.outdated
    if age_days >= rule.warn_days:
        return Freshness.stale_warning
    return Freshness.fresh


@dataclass(frozen=True)
class Observation:
    id: uuid.UUID
    product_id: uuid.UUID
    store_id: uuid.UUID
    cents: int
    observed_at: datetime
    source_kind: str
    availability: str
    review_state: str
    status: str
    user_id: uuid.UUID | None = None


@dataclass(frozen=True)
class SelectedPrice:
    observation: Observation
    freshness: Freshness
    is_users_own: bool


def select_price(
    observations: Iterable[Observation],
    *,
    category: str,
    now: datetime,
    user_id: uuid.UUID | None,
    allow_fixture: bool,
    allow_outdated_estimates: bool = False,
    rules: dict[str, FreshnessRule] | None = None,
) -> SelectedPrice | None:
    """Pick the price a plan should use for one product at one store, or None.

    1. The user's own reported price always wins in their plans (if not excluded by age).
    2. Otherwise: highest-trust kind that is still usable, newest within that kind.
    Rejected, pending and out-of-stock observations never count. Fixtures only in demo mode.
    Other users' reported prices are never used.
    """
    rule = (rules or DEFAULT_RULES).get(category, DEFAULT_RULES["staples"])
    usable: list[tuple[Observation, Freshness]] = []
    for o in observations:
        if o.review_state != "approved" or o.status not in ("active", "estimated"):
            continue
        if o.availability == "out_of_stock":
            continue
        if o.source_kind == "fixture" and not allow_fixture:
            continue
        if o.source_kind == "user_reported" and (user_id is None or o.user_id != user_id):
            continue
        f = classify(o.observed_at, now, rule)
        if f == Freshness.excluded and not allow_outdated_estimates:
            continue
        usable.append((o, f))
    if not usable:
        return None

    own = [(o, f) for o, f in usable if o.source_kind == "user_reported"]
    if own:
        o, f = max(own, key=lambda x: (x[0].observed_at, str(x[0].id)))
        return SelectedPrice(o, f, True)

    # Prefer anything still current (fresh or warning) over outdated or excluded ones.
    def rank(item: tuple[Observation, Freshness]) -> tuple[int, int, float, str]:
        o, f = item
        current = 0 if f in (Freshness.fresh, Freshness.stale_warning) else 1
        return (current, TRUST_ORDER[o.source_kind], -o.observed_at.timestamp(), str(o.id))

    o, f = min(usable, key=rank)
    return SelectedPrice(o, f, False)
