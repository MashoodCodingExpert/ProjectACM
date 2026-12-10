"""API v1 for Phase 3: stores, products and prices, pantry, food plans, price imports."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, or_, select, tuple_, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ApiError
from app.models import (
    FoodPlan,
    IngredientGroup,
    PantryItem,
    PriceObservation,
    Product,
    Profile,
    Recipe,
    Store,
    University,
)
from app.schemas.profile import DietSection
from app.security.auth import CurrentUser, DbSession
from app.services import ai_meals
from app.services import meal_solver as ms
from app.services.food_catalog import build_catalog, primary_store
from app.services.food_requests import freeze_request, request_from_profile
from app.services.plan_builder import food_alternatives
from app.workers import handlers as _handlers  # noqa: F401  (registers job kinds)
from app.workers import jobs

router = APIRouter(prefix="/api/v1")
log = logging.getLogger("app.food")

MAX_PAGE = 100


def _uni(db: Session, university_id: uuid.UUID) -> University:
    uni = db.get(University, university_id)
    if uni is None or not uni.active:
        raise ApiError(
            404,
            "unsupported_university",
            "This campus is not supported yet. UT Dallas is the only campus in this release.",
        )
    return uni


def _store_out(s: Store) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "name": s.name,
        "zip": s.zip,
        "provider": s.provider,
        "is_fixture": s.is_fixture,
        "verified": s.verified,
    }


@router.get("/universities/{university_id}/stores")
def list_stores(university_id: uuid.UUID, db: DbSession) -> dict[str, Any]:
    _uni(db, university_id)
    demo = get_settings().demo_mode
    stores = db.scalars(
        select(Store)
        .where(Store.university_id == university_id, Store.active.is_(True))
        .order_by(Store.name)
    ).all()
    visible = [s for s in stores if (s.verified and not s.is_fixture) or (s.is_fixture and demo)]
    primary = primary_store(db, university_id, allow_fixture=demo)
    return {
        "items": [_store_out(s) for s in visible],
        "primary_store_id": str(primary.id) if primary else None,
        "status": "available" if primary else "unavailable",
        "message": None
        if primary
        else "Grocery prices aren't available yet. An administrator must verify a store first.",
    }


# ------------------------------------------------------------------ products and prices


@router.get("/products")
def list_products(
    user: CurrentUser,
    db: DbSession,
    store_id: uuid.UUID,
    category: str | None = None,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE),
) -> dict[str, Any]:
    """Products with the price a plan would use (age and source kind) and nutrition provenance."""
    store = db.get(Store, store_id)
    demo = get_settings().demo_mode
    if store is None or not store.active or (store.is_fixture and not demo):
        raise ApiError(404, "store_not_found", "This store isn't available.")
    cat = build_catalog(db, store, user_id=user.id, allow_fixture=demo)
    priced = {p.id: p for p in cat.products}
    q = select(Product).where(Product.provider == store.provider)
    if category:
        q = q.where(Product.category == category)
    if cursor:
        name, _, last_id = cursor.rpartition("|")
        try:
            q = q.where(tuple_(Product.name, Product.id) > (name, uuid.UUID(last_id)))
        except ValueError as exc:
            raise ApiError(400, "bad_cursor", "This page link is invalid.") from exc
    rows = db.scalars(q.order_by(Product.name, Product.id).limit(limit + 1)).all()
    groups = {g.id: g for g in db.scalars(select(IngredientGroup))}
    items = []
    for p in rows[:limit]:
        cp = priced.get(str(p.id))
        g = groups.get(p.ingredient_group_id) if p.ingredient_group_id else None
        items.append(
            {
                "id": str(p.id),
                "name": p.name,
                "brand": p.brand,
                "category": p.category,
                "pack_label": f"{float(p.pack_quantity):g} {p.pack_unit.replace('_', ' ')}",
                "edible_grams": float(p.edible_grams),
                "ingredient": g.key if g else None,
                "allergens": p.allergen_tags,  # null means unknown
                "certification_status": p.certification_status,
                "certifications": p.certifications,
                "price": None
                if cp is None
                else {
                    "cents": cp.price_cents,
                    "observed_at": cp.observed_at,
                    "source_kind": cp.source_kind,
                    "freshness": cp.freshness,
                    "is_users_own": cp.is_users_own,
                    "label": "Estimate. Verify at checkout.",
                },
                "price_status": "available" if cp else "unavailable",
                "nutrition_ref": g.nutrition_id and str(g.nutrition_id) if g else None,
            }
        )
    next_cursor = f"{rows[limit - 1].name}|{rows[limit - 1].id}" if len(rows) > limit else None
    return {"items": items, "next_cursor": next_cursor}


class UserPriceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store_id: uuid.UUID
    price_cents: int = Field(ge=1, le=100_000)
    observed_at: date | None = None
    share_for_review: bool = False


@router.post("/products/{product_id}/price", status_code=201)
def report_price(
    product_id: uuid.UUID, body: UserPriceIn, user: CurrentUser, db: DbSession
) -> dict[str, Any]:
    """Your own price: used only in your plans, always ahead of catalog prices there."""
    product = db.get(Product, product_id)
    store = db.get(Store, body.store_id)
    if product is None or store is None or product.provider != store.provider:
        raise ApiError(404, "product_not_found", "This product isn't in the store's catalog.")
    today = datetime.now(UTC).date()
    d = body.observed_at or today
    if d > today:
        raise ApiError(
            422, "validation_error", "Some answers need fixing.", {"observed_at": "Date is ahead."}
        )
    observed = datetime(d.year, d.month, d.day, 12, tzinfo=UTC)
    existing = db.scalar(
        select(PriceObservation).where(
            PriceObservation.product_id == product.id,
            PriceObservation.store_id == store.id,
            PriceObservation.user_id == user.id,
            PriceObservation.observed_at == observed,
            PriceObservation.source_kind == "user_reported",
        )
    )
    obs = existing or PriceObservation(
        product_id=product.id,
        store_id=store.id,
        user_id=user.id,
        observed_at=observed,
        source_kind="user_reported",
        availability="unknown",
        status="active",
        review_state="approved",  # approved for this user's own plans only
    )
    obs.cents = body.price_cents
    obs.share_for_review = body.share_for_review
    db.add(obs)
    db.commit()
    ms.clear_cache()
    return {
        "id": str(obs.id),
        "cents": obs.cents,
        "observed_at": d.isoformat(),
        "source_kind": "user_reported",
        "label": "Your price",
    }


# ------------------------------------------------------------------ pantry


class PantryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ingredient: str = Field(min_length=1, max_length=64)
    edible_grams: int = Field(ge=1, le=50_000)
    expiry_date: date | None = None


class PantryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PantryEntry] = Field(default_factory=list, max_length=100)


def _day(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 23, 59, tzinfo=UTC)


def _pantry_out(db: Session, user_id: uuid.UUID) -> dict[str, Any]:
    rows = db.execute(
        select(PantryItem, IngredientGroup)
        .join(IngredientGroup, IngredientGroup.id == PantryItem.ingredient_group_id)
        .where(PantryItem.user_id == user_id)
        .order_by(IngredientGroup.name)
    ).all()
    return {
        "items": [
            {
                "ingredient": g.key,
                "name": g.name,
                "edible_grams": int(float(p.edible_grams)),
                "expiry_date": p.expiry_date.date().isoformat() if p.expiry_date else None,
            }
            for p, g in rows
        ]
    }


@router.get("/ingredients")
def list_ingredients(db: DbSession) -> dict[str, Any]:
    groups = db.scalars(select(IngredientGroup).order_by(IngredientGroup.name)).all()
    return {"items": [{"key": g.key, "name": g.name} for g in groups]}


@router.get("/pantry")
def get_pantry(user: CurrentUser, db: DbSession) -> dict[str, Any]:
    return _pantry_out(db, user.id)


@router.put("/pantry")
def put_pantry(body: PantryIn, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    groups = {g.key: g for g in db.scalars(select(IngredientGroup))}
    errors = {
        f"items.{i}.ingredient": "Unknown ingredient."
        for i, e in enumerate(body.items)
        if e.ingredient not in groups
    }
    keys = [e.ingredient for e in body.items]
    if len(set(keys)) != len(keys):
        errors["items"] = "Each ingredient can appear once."
    if errors:
        raise ApiError(422, "validation_error", "Some pantry items need fixing.", errors)
    db.execute(delete(PantryItem).where(PantryItem.user_id == user.id))
    for e in body.items:
        db.add(
            PantryItem(
                user_id=user.id,
                ingredient_group_id=groups[e.ingredient].id,
                edible_grams=e.edible_grams,
                expiry_date=_day(e.expiry_date) if e.expiry_date else None,
            )
        )
    db.commit()
    return _pantry_out(db, user.id)


# ------------------------------------------------------------------ food plans


class FoodPlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["savings", "balanced", "comfort"] = "balanced"
    weekly_cap_cents: int | None = Field(default=None, ge=0, le=200_000)


def _plan_out(db: Session, plan: FoodPlan) -> dict[str, Any]:
    result = dict(plan.result or {})
    recipes: dict[str, Any] = {}
    ids = {m["recipe_id"] for m in result.get("meals", [])}
    if ids:
        for r in db.scalars(select(Recipe).where(Recipe.id.in_([uuid.UUID(i) for i in ids]))):
            recipes[str(r.id)] = {
                "name": r.name,
                "instructions": r.instructions,
                "storage_note": r.storage_note,
                "equipment": r.equipment,
                "approved": r.approved,
            }
    store = db.get(Store, uuid.UUID(plan.inputs["store_id"]))
    return {
        "id": str(plan.id),
        "status": plan.status,
        "selected": plan.selected,
        "created_at": plan.created_at.isoformat() if plan.created_at else None,
        "mode": plan.inputs.get("request", {}).get("mode"),
        "weekly_cap_cents": plan.inputs.get("request", {}).get("weekly_cap_cents"),
        "store": _store_out(store) if store else None,
        "algorithm_version": plan.algorithm_version,
        "result": result if plan.status not in ("queued", "running") else None,
        "recipes": recipes,
        "progress": {
            "queued": "Waiting to start",
            "running": "Checking prices and choosing meals",
        }.get(plan.status, "Done"),
        "replaced": plan.inputs.get("replace"),
    }


@router.post("/food-plans", status_code=202)
def create_food_plan(body: FoodPlanIn, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    profile = db.get(Profile, user.id)
    if profile is None:
        raise ApiError(404, "profile_not_found", "Fill in your answers first.")
    diet = DietSection.model_validate((profile.preferences or {}).get("diet", {}))
    store = primary_store(db, profile.university_id, allow_fixture=get_settings().demo_mode)
    if store is None:
        raise ApiError(
            503,
            "prices_unavailable",
            "Grocery prices aren't available yet, so a meal plan can't be built.",
            retryable=False,
        )
    req = request_from_profile(
        db, user.id, diet, mode=body.mode, weekly_cap_cents=body.weekly_cap_cents
    )
    plan = FoodPlan(
        user_id=user.id,
        status="queued",
        inputs={
            "profile_version": profile.version,
            "store_id": str(store.id),
            "request": freeze_request(req),
        },
        result={},
        algorithm_version=ms.ALGORITHM_VERSION,
    )
    db.add(plan)
    db.flush()
    job, _ = jobs.enqueue(
        db,
        kind="food_plan",
        user_id=user.id,
        payload={"food_plan_id": str(plan.id)},
        profile_version=profile.version,
    )
    plan.inputs = {**plan.inputs, "job_id": str(job.id)}
    db.commit()
    return {"id": str(plan.id), "status": "queued", "job_id": str(job.id)}


def _own_plan(db: Session, user_id: uuid.UUID, plan_id: uuid.UUID) -> FoodPlan:
    plan = db.get(FoodPlan, plan_id)
    if plan is None or plan.user_id != user_id:
        raise ApiError(404, "plan_not_found", "This plan doesn't exist.")
    return plan


@router.get("/food-plans/latest")
def latest_food_plan(user: CurrentUser, db: DbSession) -> dict[str, Any]:
    plan = db.scalar(
        select(FoodPlan)
        .where(
            FoodPlan.user_id == user.id,
            or_(FoodPlan.selected.is_(True), FoodPlan.inputs["origin"].astext.is_(None)),
        )
        .order_by(FoodPlan.selected.desc(), FoodPlan.created_at.desc())
        .limit(1)
    )
    if plan is None:
        raise ApiError(404, "plan_not_found", "You haven't built a meal plan yet.")
    return _plan_out(db, plan)


@router.get("/food-plans/{plan_id}")
def get_food_plan(plan_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    return _plan_out(db, _own_plan(db, user.id, plan_id))


@router.post("/food-plans/{plan_id}/select")
def select_food_plan(plan_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    """Use this plan's grocery checkout as the groceries line in the budget."""
    plan = _own_plan(db, user.id, plan_id)
    if plan.status != "feasible":
        raise ApiError(409, "plan_not_feasible", "Only a finished, valid plan can be used.")
    db.execute(update(FoodPlan).where(FoodPlan.user_id == user.id).values(selected=False))
    plan.selected = True
    db.commit()
    return _plan_out(db, plan)


class ReplaceMealIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day: int = Field(ge=1, le=7)
    slot: int = Field(ge=1, le=5)
    selected_recipe_id: uuid.UUID


@router.get("/food-plans/{plan_id}/alternatives")
def food_plan_alternatives(
    plan_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    day: int = Query(ge=1, le=7),
    slot: int = Query(ge=1, le=5),
) -> dict[str, Any]:
    plan = _own_plan(db, user.id, plan_id)
    items = food_alternatives(db, plan, day, slot)
    return {
        "day": day,
        "slot": slot,
        "current_checkout_cents": plan.result.get("checkout_cents"),
        "items": items,
        "label": "Estimate. Verify at checkout.",
    }


@router.post("/food-plans/{plan_id}/replace-meal", status_code=202)
def replace_food_meal(
    plan_id: uuid.UUID, body: ReplaceMealIn, user: CurrentUser, db: DbSession
) -> dict[str, Any]:
    """Swap one meal: a new plan snapshot re-solves the groceries; other meals stay."""
    base = _own_plan(db, user.id, plan_id)
    if base.status != "feasible":
        raise ApiError(409, "plan_not_feasible", "Only a finished, valid plan can be changed.")
    plan = FoodPlan(
        user_id=user.id,
        status="queued",
        inputs={
            **{k: v for k, v in base.inputs.items() if k not in ("job_id", "replace")},
            "replace": {
                "base_plan_id": str(base.id),
                "day": body.day,
                "slot": body.slot,
                "recipe_id": str(body.selected_recipe_id),
                "carry_selection": base.selected,
            },
        },
        result={},
        algorithm_version=ms.ALGORITHM_VERSION,
    )
    db.add(plan)
    db.flush()
    job, _ = jobs.enqueue(
        db, kind="food_plan", user_id=user.id, payload={"food_plan_id": str(plan.id)}
    )
    plan.inputs = {**plan.inputs, "job_id": str(job.id)}
    db.commit()
    return {"id": str(plan.id), "status": "queued", "job_id": str(job.id)}


# ------------------------------------------------------------------ AI meal ideas


@router.get("/ai-meals/status")
def ai_meals_status(user: CurrentUser) -> dict[str, Any]:
    which = ai_meals.provider()
    return {"available": which is not None, "provider": which}


@router.post("/ai-meals", status_code=201)
def suggest_ai_meals(user: CurrentUser, db: DbSession) -> dict[str, Any]:
    """Ask the AI for new recipe ideas from catalog ingredients; the app checks and prices them."""
    settings = get_settings()
    if ai_meals.provider() is None:
        raise ApiError(
            503,
            "ai_not_configured",
            "AI meal ideas are off. Add GEMINI_API_KEY (or ANTHROPIC_API_KEY) to backend/.env "
            "and restart the app.",
            retryable=False,
        )
    profile = db.get(Profile, user.id)
    if profile is None:
        raise ApiError(404, "profile_not_found", "Fill in your answers first.")
    diet = DietSection.model_validate((profile.preferences or {}).get("diet", {}))
    store = primary_store(db, profile.university_id, allow_fixture=settings.demo_mode)
    if store is None:
        raise ApiError(
            503,
            "prices_unavailable",
            "Grocery prices aren't available yet, so meal ideas can't be priced.",
            retryable=False,
        )
    req = request_from_profile(db, user.id, diet, mode="balanced", weekly_cap_cents=None)
    catalog = build_catalog(db, store, user_id=user.id, allow_fixture=settings.demo_mode)
    try:
        result = ai_meals.suggest_meals(db, catalog, req)
    except ai_meals.AiFailed as e:
        db.rollback()
        raise ApiError(502, "ai_failed", str(e), retryable=True) from e
    db.commit()
    log.info("ai_meals added=%d rejected=%d", len(result.added), len(result.rejected))
    return {
        "added": result.added,
        "rejected": result.rejected,
        "used_in_plans": settings.demo_mode,
    }
