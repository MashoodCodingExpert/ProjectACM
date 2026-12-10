"""API v1 for Phase 4: housing paste-in, listings, ranking, details and admin review."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from fractions import Fraction
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import ApiError
from app.models import (
    CommuteEstimate,
    ExpenseInputRow,
    HousingListing,
    HousingPost,
    Profile,
    Property,
    SourceRegistry,
    UniversityProperty,
)
from app.schemas.profile import HousingSection
from app.security.auth import CurrentUser, DbSession
from app.services.housing.intake import (
    IntakeError,
    remove_post,
)
from app.services.housing.ranking import (
    DEFAULT_WEIGHTS,
    RankInputs,
    minimum_occupants,
    popularity,
    rank_housing,
    roommate_split,
)
from app.services.profile_budget import load_campus_defaults

router = APIRouter(prefix="/api/v1")
MAX_PAGE = 100


def _intake_error(exc: IntakeError) -> ApiError:
    fields = {exc.field: exc.message} if exc.field else {}
    status = 422 if exc.code not in ("source_disabled", "feed_disabled") else 503
    return ApiError(status, exc.code, exc.message, fields)


def _profile_or_404(db: Session, user_id: uuid.UUID) -> Profile:
    profile = db.get(Profile, user_id)
    if profile is None:
        raise ApiError(404, "profile_not_found", "Fill in your answers first.")
    return profile


def _iso(d: datetime | None) -> str | None:
    return d.date().isoformat() if d else None


def remove_user_housing_data(db: Session, user_id: uuid.UUID) -> None:
    """Called on account deletion: remove the user's submissions, keeping only hashes."""
    for post in db.scalars(select(HousingPost).where(HousingPost.submitted_by == user_id)):
        remove_post(db, post)
        post.submitted_by = None


# ------------------------------------------------------------------ listings and ranking


def _listing_out(lst: HousingListing, prop: Property | None) -> dict[str, Any]:
    return {
        "id": str(lst.id),
        "property_id": str(prop.id) if prop else None,
        "property_name": prop.canonical_name if prop else None,
        "status": lst.status,
        "rent_cents": lst.rent_cents,
        "rent_high_cents": lst.rent_high_cents,
        "rent_basis": lst.rent_basis,
        "rent_converted_from_weekly": lst.rent_converted_from_weekly,
        "room_type": lst.room_type,
        "bedrooms": lst.bedrooms,
        "bathrooms": float(lst.bathrooms) if lst.bathrooms is not None else None,
        "occupancy": lst.occupancy,
        "utilities_status": lst.utilities_status,
        "utilities_estimate_cents": lst.utilities_estimate_cents,
        "available_from": _iso(lst.available_from),
        "available_until": _iso(lst.available_until),
        "expires_at": _iso(lst.expires_at),
        "confidence": float(lst.confidence),
    }


@router.get("/housing")
def list_housing(
    user: CurrentUser,
    db: DbSession,
    room_type: str | None = None,
    max_rent_cents: int | None = Query(default=None, ge=0),
    move_in_date: date | None = None,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE),
) -> dict[str, Any]:
    profile = _profile_or_404(db, user.id)
    now = datetime.now(UTC)
    q = (
        select(HousingListing, Property)
        .join(Property, Property.id == HousingListing.property_id)
        .join(HousingPost, HousingPost.id == HousingListing.post_id)
        .where(
            HousingListing.university_id == profile.university_id,
            HousingListing.status.in_(("active", "lead")),
            HousingPost.review_status == "approved",
            Property.approved.is_(True),
            (HousingListing.expires_at.is_(None)) | (HousingListing.expires_at >= now),
        )
        .order_by(HousingListing.id)
    )
    if room_type:
        q = q.where(HousingListing.room_type == room_type)
    if max_rent_cents is not None:
        q = q.where(HousingListing.rent_cents <= max_rent_cents)
    if move_in_date is not None:
        start = datetime(move_in_date.year, move_in_date.month, move_in_date.day, tzinfo=UTC)
        q = q.where(
            (HousingListing.available_until.is_(None)) | (HousingListing.available_until >= start)
        )
    if cursor:
        try:
            q = q.where(HousingListing.id > uuid.UUID(cursor))
        except ValueError as exc:
            raise ApiError(400, "bad_cursor", "This page link is invalid.") from exc
    rows = db.execute(q.limit(limit + 1)).all()
    items = [_listing_out(lst, prop) for lst, prop in rows[:limit]]
    return {
        "items": items,
        "next_cursor": str(rows[limit - 1][0].id) if len(rows) > limit else None,
        "label": "Approved student-reported listings. Confirm availability with the property.",
    }


class RankIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weights: dict[str, float] | None = None
    housing: HousingSection | None = None  # unsaved wizard answers; defaults to the profile
    prefer_utilities_included: bool = False


def _utilities_estimate(db: Session, profile: Profile) -> tuple[int | None, str]:
    row = db.scalar(
        select(ExpenseInputRow).where(
            ExpenseInputRow.user_id == profile.user_id, ExpenseInputRow.category == "utilities"
        )
    )
    if row is not None and row.status in ("fixed", "estimated"):
        amount = row.upper_cents if row.upper_cents is not None else row.amount_cents
        if amount is not None:
            return int(amount), "your utilities estimate"
    if row is not None and row.status == "not_applicable":
        return 0, "you said utilities don't apply"
    defaults, _ = load_campus_defaults(db, profile.university_id)
    d = defaults.get("utilities")
    if d is not None:
        if d.typical_cents is not None:
            return d.typical_cents, "typical " + d.source_label
        return d.high_cents, d.source_label + " (upper end)"
    return None, "unknown"


@router.post("/housing/rank")
def rank(body: RankIn, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    profile = _profile_or_404(db, user.id)
    housing = body.housing or HousingSection.model_validate(
        (profile.preferences or {}).get("housing", {})
    )
    if body.weights is not None:
        bad = [k for k in body.weights if k not in DEFAULT_WEIGHTS]
        if bad or any(v < 0 for v in body.weights.values()):
            raise ApiError(
                422,
                "validation_error",
                "Weights must be 0 or more, for known factors only.",
                {"weights": "Use affordability, commute, popularity, preference, reliability."},
            )
    util, util_label = _utilities_estimate(db, profile)
    result = rank_housing(
        db,
        RankInputs(
            university_id=profile.university_id,
            max_rent_cents=housing.max_rent_cents,
            housing_cap_cents=housing.max_rent_cents,
            room_types=[str(r) for r in housing.room_types],
            max_occupants=housing.max_occupants,
            max_commute_minutes=housing.max_commute_minutes,
            transport_modes=[str(m) for m in housing.transport_modes],
            move_in_date=housing.move_in_date,
            utilities_estimate_cents=util,
            prefer_utilities_included=body.prefer_utilities_included,
            weights=body.weights,
            existing_rent_cents=housing.current_rent_cents if housing.mode == "existing" else None,
        ),
    )
    result["utilities_estimate"] = {"cents": util, "label": util_label}
    result["demo_data"] = any(c["is_fixture"] for c in result["candidates"])
    return result


@router.get("/housing/properties/{property_id}")
def property_details(property_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    profile = _profile_or_404(db, user.id)
    prop = db.get(Property, property_id)
    linked = db.get(UniversityProperty, (profile.university_id, property_id))
    if prop is None or linked is None or not prop.approved or prop.merged_into_id is not None:
        raise ApiError(404, "not_found", "This property isn't listed.")
    now = datetime.now(UTC)
    rows = db.execute(
        select(HousingListing, HousingPost, SourceRegistry)
        .join(HousingPost, HousingPost.id == HousingListing.post_id)
        .join(SourceRegistry, SourceRegistry.id == HousingPost.source_id)
        .where(
            HousingListing.property_id == prop.id,
            HousingPost.review_status == "approved",
            HousingListing.status.in_(("active", "lead", "expired")),
        )
        .order_by(HousingPost.published_at.desc().nullslast())
    ).all()
    listings = []
    for lst, post, src in rows:
        item = _listing_out(lst, prop)
        item["current"] = lst.status in ("active", "lead") and (
            lst.expires_at is None or lst.expires_at >= now
        )
        item["published_at"] = _iso(post.published_at)
        item["source"] = {
            "label": src.label,
            "kind": src.kind,
            "is_fixture": src.is_fixture,
            # A source link only when stored (https only) and the source permits sharing.
            "url": post.source_url if src.kind != "housing_paste" else None,
        }
        listings.append(item)
    commutes = [
        {
            "mode": c.mode,
            "minutes": c.minutes,
            "distance_meters": c.distance_meters,
            "monthly_cost_cents": c.monthly_cost_cents,
            "observed_at": _iso(c.observed_at),
            "confidence": float(c.confidence),
        }
        for c in db.scalars(
            select(CommuteEstimate)
            .where(CommuteEstimate.property_id == prop.id)
            .order_by(CommuteEstimate.mode)
        )
    ]
    pop = popularity(db, profile.university_id, now).get(prop.id)
    return {
        "id": str(prop.id),
        "name": prop.canonical_name,
        "address": prop.address,
        "address_verified": prop.address_verified,
        "permitted_occupants": prop.permitted_occupants,
        "is_fixture": prop.is_fixture,
        "listings": listings,
        "commutes": commutes,
        "popularity": (pop.to_dict() if pop else None),
        "notes": [
            "Listings come from student posts with contact details removed. Confirm rent, "
            "availability and lease rules with the property before you commit.",
            "Commute times are estimates entered by an administrator, not live routes.",
        ],
    }


class RoommateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shared_monthly_cents: int = Field(ge=0, le=2_000_000)
    occupants: int = Field(ge=1, le=12)
    individual_cents: int = Field(default=0, ge=0, le=2_000_000)
    shares_percent: list[float] | None = None
    per_person_budget_cents: int | None = Field(default=None, ge=0, le=2_000_000)
    permitted_occupants: int | None = Field(default=None, ge=1, le=12)


@router.post("/housing/roommates")
def roommates(body: RoommateIn, user: CurrentUser) -> dict[str, Any]:
    del user
    try:
        shares = (
            [Fraction(str(s)) for s in body.shares_percent]
            if body.shares_percent is not None
            else None
        )
        if body.permitted_occupants is not None and body.occupants > body.permitted_occupants:
            raise ValueError(
                f"The lease allows {body.permitted_occupants} people, not {body.occupants}."
            )
        out = roommate_split(
            shared_monthly_cents=body.shared_monthly_cents,
            occupants=body.occupants,
            individual_cents=body.individual_cents,
            shares_percent=shares,
        )
    except ValueError as exc:
        raise ApiError(422, "validation_error", str(exc)) from exc
    if body.per_person_budget_cents is not None:
        out["minimum_occupants"] = minimum_occupants(
            shared_monthly_cents=body.shared_monthly_cents,
            per_person_budget_cents=body.per_person_budget_cents,
            permitted_occupants=body.permitted_occupants,
        )
    return out
