"""SQLAlchemy models. Milestone 1 covers the registry, users, profiles and expense inputs.

Later phases add housing, grocery, nutrition, recipe and plan tables (spec section 8).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=utcnow
    )


class University(TimestampMixin, Base):
    __tablename__ = "universities"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    state: Mapped[str] = mapped_column(String(2), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    campus_address: Mapped[str | None] = mapped_column(String(300))
    lat: Mapped[float | None] = mapped_column(Numeric(9, 6))
    lng: Mapped[float | None] = mapped_column(Numeric(9, 6))
    anchor_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class SourceRegistry(TimestampMixin, Base):
    __tablename__ = "source_registry"
    __table_args__ = (UniqueConstraint("kind", "external_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    university_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("universities.id"))
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    external_id: Mapped[str] = mapped_column(String(200), nullable=False)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    url: Mapped[str | None] = mapped_column(String(500))
    access_basis: Mapped[str] = mapped_column(String(300), nullable=False)
    is_fixture: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    retention_days: Mapped[int | None] = mapped_column(Integer)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('student','admin')", name="ck_users_role"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    auth_subject: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="student")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Profile(TimestampMixin, Base):
    __tablename__ = "profiles"
    __table_args__ = (
        CheckConstraint("monthly_budget_cents IS NULL OR monthly_budget_cents > 0"),
        CheckConstraint("scope IN ('living_only','all_expenses')"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    university_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("universities.id"), nullable=False)
    monthly_budget_cents: Mapped[int | None] = mapped_column(BigInteger)
    scope: Mapped[str] = mapped_column(String(16), nullable=False, default="living_only")
    savings_target_cents: Mapped[int | None] = mapped_column(BigInteger)
    preferences: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    completed_steps: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class ExpenseInputRow(TimestampMixin, Base):
    __tablename__ = "expense_inputs"
    __table_args__ = (
        UniqueConstraint("user_id", "category"),
        CheckConstraint(
            "status IN ('fixed','estimated','unknown','not_applicable')", name="ck_expense_status"
        ),
        CheckConstraint("period IN ('monthly','weekly')", name="ck_expense_period"),
        CheckConstraint("amount_cents IS NULL OR amount_cents >= 0"),
        CheckConstraint("lower_cents IS NULL OR lower_cents >= 0"),
        CheckConstraint("upper_cents IS NULL OR upper_cents >= lower_cents"),
        CheckConstraint("status <> 'unknown' OR amount_cents IS NULL", name="ck_unknown_is_null"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    amount_cents: Mapped[int | None] = mapped_column(BigInteger)
    lower_cents: Mapped[int | None] = mapped_column(BigInteger)
    upper_cents: Mapped[int | None] = mapped_column(BigInteger)
    period: Mapped[str] = mapped_column(String(8), nullable=False, default="monthly")
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="user")
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_registry.id"))


class CampusCostDefault(TimestampMixin, Base):
    """Editable campus estimates shown as "typical for UTD". Every row carries its source."""

    __tablename__ = "campus_cost_defaults"
    __table_args__ = (
        UniqueConstraint("university_id", "category"),
        CheckConstraint("low_cents >= 0 AND high_cents >= low_cents"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    university_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("universities.id"), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    low_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    typical_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    high_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_registry.id"), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="estimate")
    note: Mapped[str | None] = mapped_column(Text)


class ImportRun(Base):
    __tablename__ = "import_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_registry.id"))
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error_summary: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------- Phase 3: groceries and meals


class Store(TimestampMixin, Base):
    __tablename__ = "stores"
    __table_args__ = (UniqueConstraint("provider", "external_store_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    university_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("universities.id"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    external_store_id: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    zip: Mapped[str | None] = mapped_column(String(10))
    is_fixture: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class PriceFreshnessRule(Base):
    __tablename__ = "price_freshness_rules"
    __table_args__ = (CheckConstraint("warn_days <= reuse_days AND reuse_days <= exclude_days"),)

    category: Mapped[str] = mapped_column(String(32), primary_key=True)
    reuse_days: Mapped[int] = mapped_column(Integer, nullable=False)
    warn_days: Mapped[int] = mapped_column(Integer, nullable=False)
    exclude_days: Mapped[int] = mapped_column(Integer, nullable=False)


class NutritionRef(TimestampMixin, Base):
    __tablename__ = "nutrition_refs"
    __table_args__ = (UniqueConstraint("external_ref", "preparation_state"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    external_ref: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(200), nullable=False)
    preparation_state: Mapped[str] = mapped_column(String(16), nullable=False)
    # Per 100 g edible portion. A missing key means unknown, never zero.
    nutrients_per_100g: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_registry.id"), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IngredientGroup(TimestampMixin, Base):
    """A recipe ingredient (e.g. "dry rice") that one or more products can supply."""

    __tablename__ = "ingredient_groups"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    preparation_state: Mapped[str] = mapped_column(String(16), nullable=False, default="raw")
    nutrition_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("nutrition_refs.id"))
    diet_tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    # Dietary rules (halal, kosher) for which a product needs verified certification.
    requires_certification_for: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )


class Product(TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("provider", "sku"),
        CheckConstraint("edible_grams > 0"),
        CheckConstraint("certification_status IN ('certified','none','unknown')"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sku: Mapped[str] = mapped_column(String(100), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    brand: Mapped[str | None] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(32), nullable=False)  # freshness category
    ingredient_group_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingredient_groups.id"), index=True
    )
    pack_quantity: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)
    pack_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    edible_grams: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)
    shelf_life_days: Mapped[int | None] = mapped_column(Integer)
    dietary_tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    # None = allergen status unknown (excluded for users with allergies).
    allergen_tags: Mapped[list[str] | None] = mapped_column(JSONB)
    certification_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    certifications: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    certification_ref: Mapped[str | None] = mapped_column(String(300))
    nutrition_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("nutrition_refs.id"))


class PriceObservation(Base):
    __tablename__ = "price_observations"
    __table_args__ = (
        UniqueConstraint(
            "product_id",
            "store_id",
            "observed_at",
            "source_kind",
            "user_id",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("cents >= 0"),
        CheckConstraint(
            "source_kind IN ('verified_official','user_reported','admin_csv','ai_estimate',"
            "'fixture')",
            name="ck_price_source_kind",
        ),
        CheckConstraint("availability IN ('in_stock','out_of_stock','unknown')"),
        CheckConstraint("review_state IN ('approved','pending','rejected')"),
        CheckConstraint("source_kind <> 'user_reported' OR user_id IS NOT NULL"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    availability: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    source_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_registry.id"))
    source_ref: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 4))
    review_state: Mapped[str] = mapped_column(String(16), nullable=False, default="approved")
    share_for_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Phase 5: why an observation waits for review, and the moderator's decision.
    flag_reason: Mapped[str | None] = mapped_column(String(300))
    review_reason: Mapped[str | None] = mapped_column(String(500))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "ix_price_obs_store_product_observed",
    PriceObservation.store_id,
    PriceObservation.product_id,
    PriceObservation.observed_at.desc(),
)


class Recipe(TimestampMixin, Base):
    __tablename__ = "recipes"
    __table_args__ = (UniqueConstraint("key", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    allowed_slots: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    cuisine_tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    prep_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    equipment: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    instructions: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    storage_note: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    approved_by: Mapped[str | None] = mapped_column(String(200))
    is_fixture: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class RecipeIngredient(Base):
    __tablename__ = "recipe_ingredients"
    __table_args__ = (UniqueConstraint("recipe_id", "ingredient_group_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    recipe_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ingredient_group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ingredient_groups.id"), nullable=False
    )
    edible_grams: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)
    preparation_state: Mapped[str] = mapped_column(String(16), nullable=False, default="raw")


class PantryItem(TimestampMixin, Base):
    __tablename__ = "pantry_items"
    __table_args__ = (
        UniqueConstraint("user_id", "ingredient_group_id"),
        CheckConstraint("edible_grams >= 0"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ingredient_group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ingredient_groups.id"), nullable=False
    )
    edible_grams: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)
    expiry_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FoodPlan(Base):
    """Immutable snapshot of a solved food plan: inputs, price observation IDs and result."""

    __tablename__ = "food_plans"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    price_observation_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    algorithm_version: Mapped[str] = mapped_column(String(16), nullable=False)
    selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# ---------------------------------------------------------------- Phase 4: housing


class Property(TimestampMixin, Base):
    __tablename__ = "properties"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    canonical_name: Mapped[str] = mapped_column(String(200), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    address: Mapped[str | None] = mapped_column(String(300))
    normalized_address: Mapped[str | None] = mapped_column(String(300), index=True)
    lat: Mapped[float | None] = mapped_column(Numeric(9, 6))
    lng: Mapped[float | None] = mapped_column(Numeric(9, 6))
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    address_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    permitted_occupants: Mapped[int | None] = mapped_column(Integer)
    is_fixture: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("properties.id"))


class UniversityProperty(Base):
    __tablename__ = "university_properties"

    university_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("universities.id"), primary_key=True
    )
    property_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("properties.id", ondelete="CASCADE"), primary_key=True
    )


class PropertyAlias(Base):
    __tablename__ = "property_aliases"
    __table_args__ = (UniqueConstraint("market_id", "normalized_alias"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    property_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    market_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("universities.id"), nullable=False)
    normalized_alias: Mapped[str] = mapped_column(String(200), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="admin")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class HousingPost(TimestampMixin, Base):
    """A redacted post. The original text is never stored; redacted text is purged after
    the source's retention period, leaving only derived records, metadata and the hash."""

    __tablename__ = "housing_posts"
    __table_args__ = (
        UniqueConstraint("source_id", "external_post_id"),
        Index("ix_housing_posts_source_hash", "source_id", "content_hash"),
        CheckConstraint("review_status IN ('pending','approved','rejected','duplicate','removed')"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_registry.id"), nullable=False)
    university_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("universities.id"), nullable=False)
    external_post_id: Mapped[str | None] = mapped_column(String(200))
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    redacted_text: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(String(500))
    consent_basis: Mapped[str] = mapped_column(String(300), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    review_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    review_reason: Mapped[str | None] = mapped_column(String(500))
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("housing_posts.id"))
    listing_type: Mapped[str | None] = mapped_column(String(16))
    mention_type: Mapped[str | None] = mapped_column(String(16))
    extraction: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    match_candidates: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    property_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("properties.id"))
    redacted_text_purge_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HousingListing(TimestampMixin, Base):
    __tablename__ = "housing_listings"
    __table_args__ = (
        Index("ix_housing_listings_lookup", "university_id", "property_id", "status", "expires_at"),
        CheckConstraint("rent_basis IN ('per_person','whole_unit','unknown')"),
        CheckConstraint("room_type IN ('private_bedroom','shared_bedroom','other','unknown')"),
        CheckConstraint("utilities_status IN ('yes','no','unknown')"),
        CheckConstraint("rent_cents IS NULL OR rent_cents >= 0"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    post_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("housing_posts.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    university_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("universities.id"), nullable=False)
    property_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("properties.id"))
    rent_cents: Mapped[int | None] = mapped_column(BigInteger)
    rent_high_cents: Mapped[int | None] = mapped_column(BigInteger)
    rent_basis: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    rent_converted_from_weekly: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    room_type: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    bedrooms: Mapped[int | None] = mapped_column(Integer)
    bathrooms: Mapped[float | None] = mapped_column(Numeric(3, 1))
    occupancy: Mapped[int | None] = mapped_column(Integer)
    utilities_status: Mapped[str] = mapped_column(String(8), nullable=False, default="unknown")
    utilities_estimate_cents: Mapped[int | None] = mapped_column(BigInteger)
    fees_cents: Mapped[int | None] = mapped_column(BigInteger)
    available_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    confidence: Mapped[float] = mapped_column(Numeric(5, 4), nullable=False, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PropertyMention(Base):
    __tablename__ = "property_mentions"
    __table_args__ = (UniqueConstraint("post_id", "property_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    post_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("housing_posts.id", ondelete="CASCADE"), nullable=False
    )
    property_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    mention_type: Mapped[str] = mapped_column(String(16), nullable=False)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    dedupe_cluster: Mapped[str] = mapped_column(String(64), nullable=False)


class CommuteEstimate(TimestampMixin, Base):
    __tablename__ = "commute_estimates"
    __table_args__ = (
        CheckConstraint("mode IN ('walk','bike','transit','car','rideshare')"),
        CheckConstraint("minutes IS NULL OR minutes >= 0"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    university_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("universities.id"), nullable=False)
    property_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    minutes: Mapped[int | None] = mapped_column(Integer)
    distance_meters: Mapped[int | None] = mapped_column(Integer)
    monthly_cost_cents: Mapped[int | None] = mapped_column(BigInteger)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_registry.id"))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confidence: Mapped[float] = mapped_column(Numeric(5, 4), nullable=False, default=0)


# ---------------------------------------------------------------- Phase 5: jobs and plans

JOB_STATUSES = (
    "queued",
    "running",
    "succeeded",
    "infeasible",
    "failed",
    "timed_out",
    "cancelled",
)


class PlanJob(TimestampMixin, Base):
    """A durable unit of background work, claimed by a worker with FOR UPDATE SKIP LOCKED."""

    __tablename__ = "plan_jobs"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key"),
        CheckConstraint(
            "status IN (" + ",".join(f"'{s}'" for s in JOB_STATUSES) + ")",
            name="ck_plan_jobs_status",
        ),
        CheckConstraint("attempts >= 0 AND max_attempts >= 1"),
        Index("ix_plan_jobs_user_status", "user_id", "status"),
        Index("ix_plan_jobs_claim", "status", "run_after"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    stage: Mapped[str | None] = mapped_column(String(64))
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    profile_version: Mapped[int | None] = mapped_column(Integer)
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(500))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    locked_by: Mapped[str | None] = mapped_column(String(100))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class BudgetPlan(Base):
    """One immutable plan alternative (savings, balanced or comfort) from a plan job."""

    __tablename__ = "budget_plans"
    __table_args__ = (
        CheckConstraint("mode IN ('savings','balanced','comfort')", name="ck_budget_plans_mode"),
        Index("ix_budget_plans_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("plan_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    also_modes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    food_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("food_plans.id", ondelete="SET NULL")
    )
    housing: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    expenses: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    totals: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    assumptions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    replaced_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("budget_plans.id", ondelete="SET NULL")
    )
    algorithm_version: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MealPlanItem(Base):
    __tablename__ = "meal_plan_items"
    __table_args__ = (UniqueConstraint("plan_id", "day", "slot"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("budget_plans.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    slot: Mapped[int] = mapped_column(Integer, nullable=False)
    recipe_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("recipes.id"), nullable=False)
    portions: Mapped[float] = mapped_column(Numeric(6, 4), nullable=False)
    nutrients: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class ShoppingItem(Base):
    __tablename__ = "shopping_items"
    __table_args__ = (CheckConstraint("pack_count > 0"), CheckConstraint("cost_cents >= 0"))

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("budget_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"), nullable=False)
    price_observation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("price_observations.id"), nullable=False
    )
    pack_count: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)


class AiPriceRun(Base):
    __tablename__ = "ai_price_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("plan_jobs.id", ondelete="SET NULL")
    )
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"))
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    products_requested: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    accepted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    queued_for_review: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    error_summary: Mapped[str | None] = mapped_column(Text)
    rejections: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
