"""Load the synthetic demo food catalog, and build the solver's in-memory catalog from the DB."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    IngredientGroup,
    NutritionRef,
    PriceFreshnessRule,
    PriceObservation,
    Product,
    Recipe,
    RecipeIngredient,
    SourceRegistry,
    Store,
)
from app.services.meal_solver import Catalog, CatalogGroup, CatalogProduct, CatalogRecipe
from app.services.price_import import ImportReport, import_prices
from app.services.pricing import FreshnessRule, Observation, select_price

FIXTURE_DIR = Path(__file__).resolve().parents[3] / "data" / "fixtures"
DEMO_STORE = {
    "provider": "fixture",
    "external_store_id": "demo-store-1",
    "name": "Demo Grocery (synthetic store)",
    "zip": "75080",
}


def _source(
    db: Session, external_id: str, label: str, basis: str, uni_id: uuid.UUID
) -> SourceRegistry:
    src = db.scalar(
        select(SourceRegistry).where(
            SourceRegistry.kind == "fixture", SourceRegistry.external_id == external_id
        )
    )
    if src is None:
        src = SourceRegistry(
            university_id=uni_id,
            kind="fixture",
            external_id=external_id,
            label=label,
            access_basis=basis,
            is_fixture=True,
            enabled=True,
        )
        db.add(src)
        db.flush()
    return src


def load_demo_food_catalog(
    db: Session, university_id: uuid.UUID, *, today: date | None = None
) -> ImportReport:
    """Load synthetic ingredients, nutrition, draft recipes, a demo store and demo prices.

    Price dates are shifted so the newest fixture price is dated today; the gaps between
    dates (which exercise the freshness tiers) are kept.
    """
    today = today or datetime.now(UTC).date()
    data: dict[str, Any] = json.loads(
        (FIXTURE_DIR / "synthetic_utd_food_catalog.json").read_text(encoding="utf-8")
    )
    nut_src = _source(
        db,
        "demo-nutrition",
        "Approximate nutrition reference values (synthetic, verify against USDA FoodData Central)",
        "Synthetic data written for local development and demos.",
        university_id,
    )
    price_src = _source(
        db,
        "demo-prices",
        "Synthetic demo prices (not real store prices)",
        "Synthetic data written for local development and demos.",
        university_id,
    )
    now = datetime.now(UTC)
    groups: dict[str, IngredientGroup] = {}
    for g in data["ingredient_groups"]:
        ref = db.scalar(
            select(NutritionRef).where(
                NutritionRef.external_ref == f"demo:{g['key']}",
                NutritionRef.preparation_state == g["preparation_state"],
            )
        )
        if ref is None:
            ref = NutritionRef(
                external_ref=f"demo:{g['key']}", preparation_state=g["preparation_state"]
            )
            db.add(ref)
        ref.description = g["name"]
        ref.nutrients_per_100g = g["nutrients_per_100g"]
        ref.source_id = nut_src.id
        ref.observed_at = now
        db.flush()
        grp = db.scalar(select(IngredientGroup).where(IngredientGroup.key == g["key"]))
        if grp is None:
            grp = IngredientGroup(key=g["key"])
            db.add(grp)
        grp.name = g["name"]
        grp.preparation_state = g["preparation_state"]
        grp.nutrition_id = ref.id
        grp.diet_tags = g["diet_tags"]
        grp.requires_certification_for = g["requires_certification_for"]
        db.flush()
        groups[g["key"]] = grp

    for r in data["recipes"]:
        rec = db.scalar(select(Recipe).where(Recipe.key == r["key"], Recipe.version == 1))
        if rec is None:
            rec = Recipe(key=r["key"], version=1)
            db.add(rec)
        rec.name = r["name"]
        rec.allowed_slots = r["allowed_slots"]
        rec.cuisine_tags = r["cuisine_tags"]
        rec.prep_minutes = r["prep_minutes"]
        rec.equipment = r["equipment"]
        rec.instructions = r["instructions"]
        rec.storage_note = r["storage_note"]
        rec.is_fixture = True
        # Drafts: never auto-approved. A person approves recipes (spec 4.4).
        db.flush()
        existing = {
            ri.ingredient_group_id: ri
            for ri in db.scalars(
                select(RecipeIngredient).where(RecipeIngredient.recipe_id == rec.id)
            )
        }
        for ing in r["ingredients"]:
            gid = groups[ing["group"]].id
            ri = existing.get(gid) or RecipeIngredient(recipe_id=rec.id, ingredient_group_id=gid)
            ri.edible_grams = ing["edible_grams"]
            ri.preparation_state = "raw"
            if gid not in existing:
                db.add(ri)
        db.flush()

    store = db.scalar(
        select(Store).where(
            Store.provider == DEMO_STORE["provider"],
            Store.external_store_id == DEMO_STORE["external_store_id"],
        )
    )
    if store is None:
        store = Store(university_id=university_id, is_fixture=True, verified=False, **DEMO_STORE)
        db.add(store)
        db.flush()

    text = (FIXTURE_DIR / "synthetic_utd_prices.csv").read_text(encoding="utf-8")
    lines = text.splitlines()
    header = lines[0].split(",")
    idx = header.index("observed_at")
    import csv as _csv
    import io

    rows = list(_csv.reader(io.StringIO(text)))
    dates = [date.fromisoformat(r[idx]) for r in rows[1:]]
    shift = today - max(dates)
    for r in rows[1:]:
        r[idx] = (date.fromisoformat(r[idx]) + shift).isoformat()
    buf = io.StringIO()
    _csv.writer(buf, lineterminator="\n").writerows(rows)
    report = import_prices(
        db,
        buf.getvalue(),
        university_id=university_id,
        dry_run=False,
        allow_fixture=True,
        source_id=price_src.id,
        today=today + timedelta(days=1),
    )
    return report


# ------------------------------------------------------------------ DB -> solver catalog


def primary_store(db: Session, university_id: uuid.UUID, *, allow_fixture: bool) -> Store | None:
    q = select(Store).where(Store.university_id == university_id, Store.active.is_(True))
    stores = list(db.scalars(q.order_by(Store.name)))
    real = [s for s in stores if not s.is_fixture and s.verified]
    if real:
        return real[0]
    if allow_fixture:
        demo = [s for s in stores if s.is_fixture]
        return demo[0] if demo else None
    return None


def freshness_rules(db: Session) -> dict[str, FreshnessRule]:
    return {
        r.category: FreshnessRule(r.reuse_days, r.warn_days, r.exclude_days)
        for r in db.scalars(select(PriceFreshnessRule))
    }


def build_catalog(
    db: Session,
    store: Store,
    *,
    user_id: uuid.UUID | None,
    allow_fixture: bool,
    allow_outdated: bool = False,
    now: datetime | None = None,
) -> Catalog:
    now = now or datetime.now(UTC)
    rules = freshness_rules(db)
    groups_db = list(db.scalars(select(IngredientGroup)))
    nut = {n.id: n for n in db.scalars(select(NutritionRef))}
    groups = {
        g.key: CatalogGroup(
            key=g.key,
            name=g.name,
            nutrients_per_100g=dict(nut[g.nutrition_id].nutrients_per_100g)
            if g.nutrition_id
            else {},
            diet_tags=frozenset(g.diet_tags),
            requires_certification_for=frozenset(g.requires_certification_for),
        )
        for g in groups_db
    }
    key_by_gid = {g.id: g.key for g in groups_db}

    obs_by_product: dict[uuid.UUID, list[Observation]] = {}
    for o in db.scalars(select(PriceObservation).where(PriceObservation.store_id == store.id)):
        obs_by_product.setdefault(o.product_id, []).append(
            Observation(
                id=o.id,
                product_id=o.product_id,
                store_id=o.store_id,
                cents=o.cents,
                observed_at=o.observed_at,
                source_kind=o.source_kind,
                availability=o.availability,
                review_state=o.review_state,
                status=o.status,
                user_id=o.user_id,
            )
        )
    products: list[CatalogProduct] = []
    for p in db.scalars(select(Product).where(Product.provider == store.provider)):
        if p.ingredient_group_id is None:
            continue
        sel = select_price(
            obs_by_product.get(p.id, []),
            category=p.category,
            now=now,
            user_id=user_id,
            allow_fixture=allow_fixture,
            allow_outdated_estimates=allow_outdated,
            rules=rules or None,
        )
        if sel is None:
            continue
        unit = p.pack_unit
        qty = float(p.pack_quantity)
        qty_text = f"{qty:g}"
        products.append(
            CatalogProduct(
                id=str(p.id),
                group=key_by_gid[p.ingredient_group_id],
                name=p.name,
                brand=p.brand,
                pack_label=f"{qty_text} {unit.replace('_', ' ')}",
                pack_grams=int(float(p.edible_grams)),
                price_cents=sel.observation.cents,
                observation_id=str(sel.observation.id),
                observed_at=sel.observation.observed_at.date().isoformat(),
                source_kind=sel.observation.source_kind,
                freshness=sel.freshness.value,
                is_users_own=sel.is_users_own,
                shelf_life_days=p.shelf_life_days,
                allergens=None if p.allergen_tags is None else frozenset(p.allergen_tags),
                certifications=frozenset(p.certifications or []),
            )
        )
    recipes: list[CatalogRecipe] = []
    for r in db.scalars(select(Recipe).order_by(Recipe.key)):
        ings = list(db.scalars(select(RecipeIngredient).where(RecipeIngredient.recipe_id == r.id)))
        recipes.append(
            CatalogRecipe(
                id=str(r.id),
                key=r.key,
                name=r.name,
                slots=frozenset(r.allowed_slots),
                prep_minutes=r.prep_minutes,
                equipment=frozenset(r.equipment),
                ingredients=tuple(
                    sorted(
                        (key_by_gid[i.ingredient_group_id], int(float(i.edible_grams)))
                        for i in ings
                    )
                ),
                cuisine_tags=frozenset(r.cuisine_tags),
                approved=r.approved,
            )
        )
    return Catalog(
        groups=groups, products=tuple(sorted(products, key=lambda p: p.id)), recipes=tuple(recipes)
    )
