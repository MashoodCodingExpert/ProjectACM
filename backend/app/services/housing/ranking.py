"""Popularity, housing ranking and the roommate calculator (spec 4.2 and 5). Integer cents.

Scores are shown with their parts and the underlying cost and time. Popularity is never
treated as availability, safety or quality.
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CommuteEstimate,
    HousingListing,
    HousingPost,
    Property,
    PropertyMention,
    SourceRegistry,
    UniversityProperty,
)
from app.services.money import round_half_up

ALGORITHM_VERSION = "1.1-housing"
WINDOW_DAYS = 180
HALF_LIFE_DAYS = 90
DEFAULT_WEIGHTS = {
    "affordability": 0.45,
    "commute": 0.25,
    "popularity": 0.15,
    "preference": 0.10,
    "reliability": 0.05,
}
MOVE_IN_GRACE_DAYS = 14
RENT_REASONS = {
    "rent_unknown": "The post doesn't give a rent.",
    "occupancy_unconfirmed": "Whole-unit rent, but the number of people isn't confirmed.",
    "occupancy_over_lease_limit": "More people than the lease allows.",
    "rent_basis_unknown": "It isn't clear if the rent is per person or for the whole unit.",
}
LISTING_FRESH_DAYS = 30


# ------------------------------------------------------------------ popularity


@dataclass
class Popularity:
    recommendations: int = 0
    complaints: int = 0
    neutral: int = 0
    advertisements: int = 0
    weighted_discussion: float = 0.0
    weighted_ads: float = 0.0

    @property
    def sample_size(self) -> int:
        return self.recommendations + self.complaints + self.neutral

    @property
    def label(self) -> str:
        if self.sample_size:
            return "popularity"
        return "listing_activity" if self.advertisements else "none"

    def to_dict(self) -> dict[str, Any]:
        return {
            "recommendations": self.recommendations,
            "complaints": self.complaints,
            "discussion": self.neutral,
            "advertisements": self.advertisements,
            "sample_size": self.sample_size,
            "weighted_mentions": round(self.weighted_discussion, 3),
            "label": self.label,
            "window_days": WINDOW_DAYS,
            "half_life_days": HALF_LIFE_DAYS,
            "limitations": (
                "Counts come from approved posts only. They show how often students talk about "
                "a place, not whether it is available, safe or good."
            ),
        }


def popularity(
    db: Session, university_id: uuid.UUID, now: datetime | None = None
) -> dict[uuid.UUID, Popularity]:
    """Distinct approved, non-duplicate mentions in the last 180 days, 90-day half-life.

    Repeated ads in one dedupe cluster count once. Ads are tracked apart from discussion.
    """
    now = now or datetime.now(UTC)
    since = now - timedelta(days=WINDOW_DAYS)
    rows = db.execute(
        select(PropertyMention)
        .join(HousingPost, HousingPost.id == PropertyMention.post_id)
        .where(
            HousingPost.university_id == university_id,
            HousingPost.review_status == "approved",
            PropertyMention.published_at >= since,
        )
    ).scalars()
    seen: set[tuple[uuid.UUID, str, str]] = set()
    out: dict[uuid.UUID, Popularity] = defaultdict(Popularity)
    for m in sorted(rows, key=lambda r: r.published_at, reverse=True):
        key = (m.property_id, m.dedupe_cluster, m.mention_type)
        if key in seen:
            continue
        seen.add(key)
        age = max(0.0, (now - m.published_at).total_seconds() / 86_400)
        w = 0.5 ** (age / HALF_LIFE_DAYS)
        p = out[m.property_id]
        if m.mention_type == "advertisement":
            p.advertisements += 1
            p.weighted_ads += w
        else:
            if m.mention_type == "recommendation":
                p.recommendations += 1
            elif m.mention_type == "complaint":
                p.complaints += 1
            else:
                p.neutral += 1
            p.weighted_discussion += w
    return dict(out)


# ------------------------------------------------------------------ ranking


@dataclass
class RankInputs:
    university_id: uuid.UUID
    max_rent_cents: int | None = None
    housing_cap_cents: int | None = None  # affordability denominator; defaults to max rent
    room_types: list[str] = field(default_factory=list)
    max_occupants: int | None = None
    max_commute_minutes: int | None = None
    transport_modes: list[str] = field(default_factory=list)
    move_in_date: date | None = None
    utilities_estimate_cents: int | None = None  # user-approved estimate for unknown utilities
    prefer_utilities_included: bool = False
    weights: dict[str, float] | None = None
    existing_rent_cents: int | None = None  # locked current home, when already housed
    existing_utilities_cents: int | None = None


def normalized_weights(weights: dict[str, float] | None) -> dict[str, float]:
    w = {k: max(0.0, float((weights or DEFAULT_WEIGHTS).get(k, 0.0))) for k in DEFAULT_WEIGHTS}
    total = sum(w.values())
    if total <= 0:
        return dict(DEFAULT_WEIGHTS)
    return {k: v / total for k, v in w.items()}


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def per_person_rent(listing: HousingListing, permitted: int | None) -> tuple[int | None, str]:
    """Individual monthly rent (upper value of a range) or None with the reason."""
    rent = listing.rent_high_cents if listing.rent_high_cents is not None else listing.rent_cents
    if rent is None:
        return None, "rent_unknown"
    if listing.rent_basis == "per_person":
        return rent, ""
    if listing.rent_basis == "whole_unit":
        occ = listing.occupancy
        if occ is None:
            return None, "occupancy_unconfirmed"
        if permitted is not None and occ > permitted:
            return None, "occupancy_over_lease_limit"
        return round_half_up(Fraction(rent, occ)), ""
    return None, "rent_basis_unknown"


def rank_housing(db: Session, inp: RankInputs, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    weights = normalized_weights(inp.weights)
    pops = popularity(db, inp.university_id, now)
    max_w = max((p.weighted_discussion for p in pops.values()), default=0.0)
    cap = inp.housing_cap_cents or inp.max_rent_cents

    rows = db.execute(
        select(HousingListing, Property, HousingPost)
        .join(Property, Property.id == HousingListing.property_id)
        .join(HousingPost, HousingPost.id == HousingListing.post_id)
        .join(
            UniversityProperty,
            (UniversityProperty.property_id == Property.id)
            & (UniversityProperty.university_id == inp.university_id),
        )
        .where(
            HousingListing.university_id == inp.university_id,
            HousingListing.status.in_(("active", "lead")),
            HousingPost.review_status == "approved",
            Property.approved.is_(True),
            Property.merged_into_id.is_(None),
        )
    ).all()
    commutes: dict[uuid.UUID, list[CommuteEstimate]] = defaultdict(list)
    for ce in db.scalars(
        select(CommuteEstimate).where(CommuteEstimate.university_id == inp.university_id)
    ):
        commutes[ce.property_id].append(ce)
    src_fixture = {s.id: s.is_fixture for s in db.scalars(select(SourceRegistry))}

    candidates: list[dict[str, Any]] = []
    exclusions: list[dict[str, Any]] = []
    leads: dict[uuid.UUID, dict[str, Any]] = {}

    def exclude(listing: HousingListing, prop: Property, code: str, message: str) -> None:
        exclusions.append(
            {
                "listing_id": str(listing.id),
                "property_id": str(prop.id),
                "property_name": prop.canonical_name,
                "code": code,
                "message": message,
            }
        )

    def lead(prop: Property, why: str) -> None:
        leads.setdefault(
            prop.id,
            {
                "property_id": str(prop.id),
                "property_name": prop.canonical_name,
                "why": why,
                "popularity": pops.get(prop.id, Popularity()).to_dict(),
            },
        )

    for listing, prop, post in rows:
        if listing.expires_at is not None and listing.expires_at < now:
            exclude(listing, prop, "expired", "This listing is older than 30 days or has ended.")
            continue
        if listing.status == "lead" or post.listing_type != "offer":
            lead(prop, "Mentioned by students, but no confirmed vacancy.")
            continue
        # Move-in compatibility; unknown availability is a discovery lead, not a vacancy.
        if inp.move_in_date is not None:
            if listing.available_from is None:
                lead(prop, "A listing exists, but its start date is unknown. Confirm availability.")
                continue
            start = listing.available_from.date()
            if start > inp.move_in_date + timedelta(days=MOVE_IN_GRACE_DAYS):
                exclude(
                    listing,
                    prop,
                    "move_in",
                    f"Available from {start.isoformat()}, after your move-in date.",
                )
                continue
            if (
                listing.available_until is not None
                and listing.available_until.date() < inp.move_in_date
            ):
                exclude(listing, prop, "move_in", "Ends before your move-in date.")
                continue
        rent, why = per_person_rent(listing, prop.permitted_occupants)
        if rent is None:
            msg = RENT_REASONS[why]
            exclude(listing, prop, why, msg)
            continue
        if listing.rent_high_cents is not None and listing.rent_basis == "unknown":
            exclude(listing, prop, "ambiguous_range", "A rent range without a clear basis.")
            continue
        if inp.max_rent_cents is not None and rent > inp.max_rent_cents:
            exclude(listing, prop, "over_max_rent", "Rent is above your maximum.")
            continue
        if inp.room_types:
            if listing.room_type == "unknown":
                exclude(listing, prop, "room_type_unknown", "Room type isn't stated.")
                continue
            if listing.room_type not in inp.room_types:
                exclude(listing, prop, "room_type", "Not the room type you asked for.")
                continue
        if inp.max_occupants is not None:
            if listing.occupancy is None:
                exclude(listing, prop, "occupancy_unknown", "Number of people isn't stated.")
                continue
            if listing.occupancy > inp.max_occupants:
                exclude(
                    listing, prop, "too_many_occupants", "More people than you want to live with."
                )
                continue

        # Commute: best verified estimate among the student's modes.
        options = [
            c
            for c in commutes.get(prop.id, [])
            if (not inp.transport_modes or c.mode in inp.transport_modes) and c.minutes is not None
        ]
        best = min(options, key=lambda c: (c.minutes, c.mode)) if options else None
        if inp.max_commute_minutes is not None:
            if best is None:
                exclude(
                    listing,
                    prop,
                    "commute_unknown",
                    "No verified commute time for your travel modes.",
                )
                continue
            if best.minutes > inp.max_commute_minutes:  # type: ignore[operator]
                exclude(listing, prop, "commute_too_long", "Commute is longer than your limit.")
                continue

        # Effective monthly cost (ranking only; the dashboard counts each expense once).
        utilities: int | None
        util_basis: str
        if listing.utilities_status == "yes":
            utilities, util_basis = 0, "included"
        elif listing.utilities_estimate_cents is not None:
            utilities, util_basis = listing.utilities_estimate_cents, "listing_estimate"
        elif inp.utilities_estimate_cents is not None:
            utilities, util_basis = inp.utilities_estimate_cents, "your_estimate"
        else:
            utilities, util_basis = None, "unknown"
        fees = listing.fees_cents or 0
        commute_cost = best.monthly_cost_cents if best is not None else None
        effective = rent + (utilities or 0) + fees + (commute_cost or 0)

        components: dict[str, float | None] = {}
        missing: list[str] = []
        components["affordability"] = _clamp(1 - effective / cap) if cap else None
        components["commute"] = (
            _clamp(1 - best.minutes / inp.max_commute_minutes)  # type: ignore[operator]
            if best is not None and inp.max_commute_minutes
            else None
        )
        pop = pops.get(prop.id, Popularity())
        components["popularity"] = (
            math.log(1 + pop.weighted_discussion) / math.log(1 + max_w) if max_w > 0 else None
        )
        prefs: list[bool] = []
        if inp.prefer_utilities_included and listing.utilities_status != "unknown":
            prefs.append(listing.utilities_status == "yes")
        if inp.room_types and len(inp.room_types) > 1:
            prefs.append(listing.room_type == inp.room_types[0])
        components["preference"] = sum(prefs) / len(prefs) if prefs else None
        observed = post.published_at or post.imported_at
        age_days = max(0.0, (now - observed).total_seconds() / 86_400)
        fields_known = [
            listing.rent_basis != "unknown",
            listing.utilities_status != "unknown",
            listing.room_type != "unknown",
            listing.available_from is not None,
            listing.occupancy is not None,
        ]
        components["reliability"] = (
            _clamp(1 - age_days / LISTING_FRESH_DAYS)
            + (1.0 if prop.address_verified else 0.0)
            + sum(fields_known) / len(fields_known)
        ) / 3
        for k, v in components.items():
            if v is None:
                missing.append(k)
        known = {k: v for k, v in components.items() if v is not None}
        live = {k: weights[k] for k in known}
        total_w = sum(live.values())
        score = sum(known[k] * w for k, w in live.items()) / total_w if total_w else 0.0
        fixture = src_fixture.get(post.source_id, False)
        candidates.append(
            {
                "listing_id": str(listing.id),
                "property_id": str(prop.id),
                "property_name": prop.canonical_name,
                "locked": False,
                "score": round(score, 4),
                "components": {
                    k: (None if v is None else round(v, 4)) for k, v in components.items()
                },
                "weights_used": {k: round(w / total_w, 4) for k, w in live.items()}
                if total_w
                else {},
                "missing_factors": missing,
                "rent_cents": rent,
                "rent_listed_cents": listing.rent_cents,
                "rent_high_cents": listing.rent_high_cents,
                "rent_basis": listing.rent_basis,
                "rent_converted_from_weekly": listing.rent_converted_from_weekly,
                "occupancy": listing.occupancy,
                "room_type": listing.room_type,
                "utilities_status": listing.utilities_status,
                "utilities_cents": utilities,
                "utilities_basis": util_basis,
                "fees_cents": fees,
                "commute": None
                if best is None
                else {
                    "mode": best.mode,
                    "minutes": best.minutes,
                    "distance_meters": best.distance_meters,
                    "monthly_cost_cents": best.monthly_cost_cents,
                    "observed_at": best.observed_at.date().isoformat(),
                    "confidence": float(best.confidence),
                },
                "effective_cost_cents": effective,
                "available_from": listing.available_from.date().isoformat()
                if listing.available_from
                else None,
                "available_until": listing.available_until.date().isoformat()
                if listing.available_until
                else None,
                "observed_at": observed.date().isoformat(),
                "confidence": float(listing.confidence),
                "popularity": pop.to_dict(),
                "is_fixture": fixture or prop.is_fixture,
            }
        )

    # Tie-break: higher score, lower effective cost, fresher observation, property id.
    candidates.sort(
        key=lambda c: (
            -c["score"],
            c["effective_cost_cents"],
            -date.fromisoformat(c["observed_at"]).toordinal(),
            c["property_id"],
        )
    )
    for i, cand in enumerate(candidates, start=1):
        cand["rank"] = i
    ranked_props = {c["property_id"] for c in candidates}
    # Discovery list: talked-about places with no confirmed listing meeting the constraints.
    for pid in pops:
        if str(pid) in ranked_props or pid in leads:
            continue
        maybe = db.get(Property, pid)
        if maybe is not None and maybe.approved and maybe.merged_into_id is None:
            lead(maybe, "Students mention it, but there's no current listing that fits.")
    discovery = [v for k, v in leads.items() if str(k) not in ranked_props]
    discovery.sort(key=lambda d: (-d["popularity"]["weighted_mentions"], d["property_name"]))

    existing = None
    if inp.existing_rent_cents is not None:
        existing = {
            "property_name": "Your current home",
            "locked": True,
            "rent_cents": inp.existing_rent_cents,
            "utilities_cents": inp.existing_utilities_cents,
            "effective_cost_cents": inp.existing_rent_cents + (inp.existing_utilities_cents or 0),
        }
    return {
        "algorithm_version": ALGORITHM_VERSION,
        "weights": weights,
        "housing_cap_cents": cap,
        "existing": existing,
        "candidates": candidates,
        "exclusions": exclusions,
        "discovery": discovery,
        "notes": [
            "Effective cost = rent share + utilities + recurring fees + commute cost. It is used "
            "for ranking only; your budget counts each expense once.",
            "Popularity shows how often students mention a place, not availability, safety or "
            "quality.",
            "Factors with no data are left out and the other weights are scaled up to match.",
        ],
    }


# ------------------------------------------------------------------ roommate calculator


def roommate_split(
    *,
    shared_monthly_cents: int,
    occupants: int,
    individual_cents: int = 0,
    shares_percent: list[Fraction] | None = None,
) -> dict[str, Any]:
    """Per-person cost of shared expenses. Custom shares must total 100%."""
    if occupants < 1:
        raise ValueError("At least one person must live there.")
    if shared_monthly_cents < 0 or individual_cents < 0:
        raise ValueError("Amounts can't be negative.")
    if shares_percent is not None:
        if len(shares_percent) != occupants:
            raise ValueError("Give one share per person.")
        if any(s < 0 for s in shares_percent) or sum(shares_percent) != 100:
            raise ValueError("Shares must add up to 100%.")
        raw = [Fraction(shared_monthly_cents) * s / 100 for s in shares_percent]
    else:
        raw = [Fraction(shared_monthly_cents, occupants)] * occupants
    # Round each share, then fix the last cent so the parts add up exactly.
    parts = [round_half_up(x) for x in raw]
    parts[-1] += shared_monthly_cents - sum(parts)
    return {
        "per_person_cents": [p + individual_cents for p in parts],
        "shared_total_cents": shared_monthly_cents,
    }


def minimum_occupants(
    *, shared_monthly_cents: int, per_person_budget_cents: int, permitted_occupants: int | None
) -> dict[str, Any]:
    if per_person_budget_cents <= 0:
        return {"feasible": False, "minimum": None, "reason": "budget_zero"}
    need = math.ceil(shared_monthly_cents / per_person_budget_cents)
    need = max(need, 1)
    if permitted_occupants is not None and need > permitted_occupants:
        return {
            "feasible": False,
            "minimum": need,
            "reason": "over_permitted_occupancy",
            "message": f"You'd need {need} people, but the lease allows {permitted_occupants}.",
        }
    return {"feasible": True, "minimum": need}
