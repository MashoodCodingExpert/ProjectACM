"""Units, freshness tiers, price precedence, CSV import and the demo catalog (spec 4.3, 13)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ImportRun, PriceObservation, Product, Store, University
from app.services import meal_solver as ms
from app.services.food_catalog import build_catalog, load_demo_food_catalog, primary_store
from app.services.price_import import import_prices, parse_rows
from app.services.pricing import (
    DEFAULT_RULES,
    Freshness,
    Observation,
    classify,
    select_price,
)
from app.services.units import AmbiguousPackSize, dollars_to_cents, pack_grams

NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)

# ------------------------------------------------------------------ units


@pytest.mark.parametrize(
    ("qty", "unit", "grams"),
    [
        ("1", "lb", Decimal("453.59237")),
        ("2", "lbs", Decimal("907.18474")),
        ("16", "oz", Decimal("453.59237")),
        ("1.5", "kg", Decimal("1500")),
        ("500", "g", Decimal("500")),
        ("12", "Ounces", Decimal("340.1942775")),
    ],
)
def test_mass_conversions_are_exact(qty: str, unit: str, grams: Decimal) -> None:
    assert pack_grams(qty, unit) == grams


def test_liquids_need_product_density() -> None:
    with pytest.raises(AmbiguousPackSize):
        pack_grams("1", "gal")  # never grams = mL
    assert pack_grams("1", "l", density_g_per_ml=Decimal("1.03")) == Decimal("1030.00")
    assert pack_grams("1", "gal", density_g_per_ml=Decimal("1.03")) == Decimal(
        "3.785411784"
    ) * 1000 * Decimal("1.03")


def test_count_units_need_label_grams_and_unknown_units_are_rejected() -> None:
    with pytest.raises(AmbiguousPackSize):
        pack_grams("12", "ct")
    assert pack_grams("12", "ct", edible_grams=Decimal("600")) == Decimal("600")
    for bad_qty, bad_unit in (("1", "bag"), ("0", "g"), ("-2", "lb"), ("abc", "g")):
        with pytest.raises(AmbiguousPackSize):
            pack_grams(bad_qty, bad_unit)


def test_dollars_to_cents_is_exact() -> None:
    assert dollars_to_cents("3.49") == 349
    assert dollars_to_cents("$12") == 1200
    for bad in ("3.499", "-1", "abc"):
        with pytest.raises(ValueError):
            dollars_to_cents(bad)


# ------------------------------------------------------------------ freshness and precedence


@pytest.mark.parametrize(
    ("category", "age", "expected"),
    [
        ("staples", 13, Freshness.fresh),
        ("staples", 14, Freshness.stale_warning),
        ("staples", 28, Freshness.stale_warning),
        ("staples", 29, Freshness.outdated),
        ("staples", 61, Freshness.excluded),
        ("fresh", 6, Freshness.fresh),
        ("fresh", 7, Freshness.stale_warning),
        ("fresh", 15, Freshness.outdated),
        ("fresh", 31, Freshness.excluded),
        ("protein", 31, Freshness.excluded),
    ],
)
def test_freshness_tiers(category: str, age: int, expected: Freshness) -> None:
    assert classify(NOW - timedelta(days=age), NOW, DEFAULT_RULES[category]) == expected


PID, SID = uuid.uuid4(), uuid.uuid4()
ME, OTHER = uuid.uuid4(), uuid.uuid4()


def obs(kind: str, cents: int, age: int = 1, **kw: object) -> Observation:
    base: dict[str, object] = {
        "id": uuid.uuid4(),
        "product_id": PID,
        "store_id": SID,
        "cents": cents,
        "observed_at": NOW - timedelta(days=age),
        "source_kind": kind,
        "availability": "in_stock",
        "review_state": "approved",
        "status": "active",
    }
    base.update(kw)
    return Observation(**base)  # type: ignore[arg-type]


def pick(observations: list[Observation], **kw: object) -> int | None:
    args: dict[str, object] = {
        "category": "staples",
        "now": NOW,
        "user_id": ME,
        "allow_fixture": False,
    }
    args.update(kw)
    sel = select_price(observations, **args)  # type: ignore[arg-type]
    return None if sel is None else sel.observation.cents


def test_source_kind_precedence() -> None:
    o = [obs("ai_estimate", 100), obs("admin_csv", 200), obs("verified_official", 300)]
    assert pick(o) == 300
    assert pick(o[:2]) == 200
    assert pick(o[:1]) == 100


def test_users_own_price_wins_and_others_are_ignored() -> None:
    o = [
        obs("verified_official", 300),
        obs("user_reported", 250, user_id=ME, age=20),
        obs("user_reported", 10, user_id=OTHER),
    ]
    assert pick(o) == 250
    assert pick(o, user_id=OTHER) == 10
    assert pick(o, user_id=None) == 300


def test_newest_within_kind_and_current_beats_outdated() -> None:
    assert pick([obs("admin_csv", 200, age=5), obs("admin_csv", 220, age=2)]) == 220
    # A fresh AI estimate is preferred over an outdated admin price.
    assert pick([obs("admin_csv", 200, age=40), obs("ai_estimate", 210, age=2)]) == 210


def test_excluded_pending_out_of_stock_and_fixture_rules() -> None:
    assert pick([obs("admin_csv", 200, age=61)]) is None
    assert pick([obs("admin_csv", 200, age=61)], allow_outdated_estimates=True) == 200
    assert pick([obs("ai_estimate", 200, review_state="pending")]) is None
    assert pick([obs("admin_csv", 200, availability="out_of_stock")]) is None
    assert pick([obs("admin_csv", 200, status="rejected")]) is None
    assert pick([obs("fixture", 200)]) is None
    assert pick([obs("fixture", 200)], allow_fixture=True) == 200


# ------------------------------------------------------------------ CSV parsing

HEADER = (
    "sku,store_id,product_name,brand,category,package_quantity,package_unit,edible_grams,"
    "price_cents,currency,observed_at,availability,source_url,source_kind,dietary_tags,"
    "certification_evidence,allergen_tags,nutrition_ref,ingredient_group,shelf_life_days,"
    "density_g_per_ml"
)


def row(**kw: str) -> str:
    base = {
        "sku": "S-1",
        "store_id": "demo-store-1",
        "product_name": "Rice",
        "brand": "B",
        "category": "staples",
        "package_quantity": "2",
        "package_unit": "lb",
        "edible_grams": "",
        "price_cents": "249",
        "currency": "USD",
        "observed_at": "2026-12-01",
        "availability": "in_stock",
        "source_url": "",
        "source_kind": "admin_csv",
        "dietary_tags": "vegan",
        "certification_evidence": "",
        "allergen_tags": "none",
        "nutrition_ref": "rice_white_dry",
        "ingredient_group": "rice_white_dry",
        "shelf_life_days": "",
        "density_g_per_ml": "",
    }
    base.update(kw)
    return ",".join(base[c] for c in HEADER.split(","))


def parse(*rows: str, allow_fixture: bool = False) -> tuple[list[object], list[str]]:
    parsed, errors, _n = parse_rows(
        "\n".join([HEADER, *rows]), allow_fixture=allow_fixture, today=date(2026, 12, 8)
    )
    return list(parsed), [f"{e.field}: {e.message}" for e in errors]


def test_csv_valid_row_and_allergen_semantics() -> None:
    parsed, errors = parse(
        row(), row(sku="S-2", allergen_tags=""), row(sku="S-3", allergen_tags="egg;milk")
    )
    assert errors == []
    rows = {p.sku: p for p in parsed}  # type: ignore[attr-defined]
    assert rows["S-1"].allergens == [] and rows["S-1"].edible_grams == Decimal("907.18474")
    assert rows["S-2"].allergens is None  # empty means unknown, not "none"
    assert rows["S-3"].allergens == ["egg", "milk"]


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"sku": "=HYPERLINK(1)"}, "sku"),
        ({"price_cents": "2.49"}, "price_cents"),
        ({"price_cents": "-1"}, "price_cents"),
        ({"package_unit": "bag"}, "package_unit"),
        ({"package_unit": "fl_oz"}, "package_unit"),  # liquid without density
        ({"observed_at": "2027-01-01"}, "observed_at"),
        ({"observed_at": "12/01/2026"}, "observed_at"),
        ({"currency": "CAD"}, "currency"),
        ({"source_kind": "ai_estimate"}, "source_kind"),
        ({"source_kind": "fixture"}, "source_kind"),
        ({"dietary_tags": "halal"}, "certification_evidence"),
        ({"allergen_tags": "gluten"}, "allergen_tags"),
        ({"category": "snacks"}, "category"),
        ({"edible_grams": "5000"}, "edible_grams"),
    ],
)
def test_csv_rejections(override: dict[str, str], field: str) -> None:
    parsed, errors = parse(row(**override))
    assert parsed == []
    assert any(e.startswith(field) for e in errors), errors


def test_csv_duplicate_rows_and_missing_columns() -> None:
    _p, errors = parse(row(), row())
    assert any("Duplicate" in e for e in errors)
    parsed, errors, _n = parse_rows("sku,store_id\nA,B", allow_fixture=False)
    assert parsed == [] and any("Missing column" in e.message for e in errors)


# ------------------------------------------------------------------ DB import and demo catalog


def _uni(db: Session, utd_id: str) -> University:
    uni = db.get(University, uuid.UUID(utd_id))
    assert uni is not None
    return uni


def test_demo_catalog_loads_and_builds_solver_catalog(db: Session, utd_id: str) -> None:
    uni = _uni(db, utd_id)
    report = load_demo_food_catalog(db, uni.id, today=NOW.date())
    db.commit()
    assert report.errors == [] and report.observations_new >= 30
    assert primary_store(db, uni.id, allow_fixture=False) is None  # never silently a fixture
    store = primary_store(db, uni.id, allow_fixture=True)
    assert store is not None and store.is_fixture
    cat = build_catalog(db, store, user_id=None, allow_fixture=True, now=NOW)
    assert len(cat.products) >= 30 and len(cat.recipes) >= 30
    assert not any(r.approved for r in cat.recipes)  # drafts until a human approves
    # Without demo mode the fixture prices are invisible.
    assert build_catalog(db, store, user_id=None, allow_fixture=False, now=NOW).products == ()
    ms.clear_cache()
    plan = ms.solve_food_plan(
        cat, ms.FoodRequest(include_unapproved_recipes=True, use_general_targets=True)
    )
    assert plan.status == "feasible", plan.reason_codes


def test_price_import_dry_run_then_commit_is_idempotent(db: Session, utd_id: str) -> None:
    uni = _uni(db, utd_id)
    load_demo_food_catalog(db, uni.id, today=NOW.date())
    db.add(
        Store(
            university_id=uni.id,
            provider="admin",
            external_store_id="store-a",
            name="Admin verified store",
            zip="75080",
            is_fixture=False,
            verified=True,
            active=True,
        )
    )
    db.commit()
    text = "\n".join([HEADER, row(store_id="store-a"), row(sku="S-2", store_id="store-a")])

    dry = import_prices(db, text, university_id=uni.id, dry_run=True, allow_fixture=False)
    db.rollback()
    assert dry.errors == [] and dry.products_new == 2 and dry.observations_new == 2
    assert (
        db.scalar(select(func.count()).select_from(Product).where(Product.provider == "admin")) == 0
    )

    first = import_prices(db, text, university_id=uni.id, dry_run=False, allow_fixture=False)
    db.commit()
    assert first.observations_new == 2 and first.import_run_id
    again = import_prices(db, text, university_id=uni.id, dry_run=False, allow_fixture=False)
    db.commit()
    assert again.observations_new == 0 and again.observations_existing == 2
    assert again.products_updated == 2
    n_obs = db.scalar(
        select(func.count())
        .select_from(PriceObservation)
        .join(Product)
        .where(Product.provider == "admin")
    )
    assert n_obs == 2
    assert (
        db.scalar(select(func.count()).select_from(ImportRun).where(ImportRun.kind == "prices"))
        >= 2
    )


def test_price_import_with_any_error_commits_nothing(db: Session, utd_id: str) -> None:
    uni = _uni(db, utd_id)
    load_demo_food_catalog(db, uni.id, today=NOW.date())
    db.commit()
    before = db.scalar(select(func.count()).select_from(PriceObservation))
    text = "\n".join([HEADER, row(store_id="unknown-store"), row(sku="S-2", price_cents="x")])
    report = import_prices(db, text, university_id=uni.id, dry_run=False, allow_fixture=False)
    db.commit()
    fields = {e.field for e in report.errors}
    assert {"store_id", "price_cents"} <= fields
    assert db.scalar(select(func.count()).select_from(PriceObservation)) == before
    # Demo store rows are refused outside demo mode.
    report = import_prices(
        db, "\n".join([HEADER, row()]), university_id=uni.id, dry_run=True, allow_fixture=False
    )
    assert any(e.field == "store_id" for e in report.errors)
