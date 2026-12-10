"""Meal solver tests on a small synthetic catalog with known feasible and infeasible cases."""

from __future__ import annotations

import socket
from fractions import Fraction
from typing import Any

import pytest

from app.services import meal_solver as ms
from app.services.meal_solver import (
    Catalog,
    CatalogGroup,
    CatalogProduct,
    CatalogRecipe,
    FoodRequest,
    solve_food_plan,
    validate_plan,
)

NUT = {
    "rice": {"energy_kcal": 360, "protein_g": 7, "fiber_g": 1, "vitamin_d_mcg": 0},
    "beans": {"energy_kcal": 90, "protein_g": 6, "fiber_g": 7, "vitamin_d_mcg": 0},
    "chicken": {"energy_kcal": 120, "protein_g": 22.5, "fiber_g": 0, "vitamin_d_mcg": 0.1},
    "eggs": {"energy_kcal": 143, "protein_g": 12.6, "fiber_g": 0},  # vitamin D unknown
    "oil": {"energy_kcal": 884, "protein_g": 0, "fiber_g": 0, "vitamin_d_mcg": 0},
}
TAGS = {
    "rice": {"vegan"},
    "beans": {"vegan"},
    "chicken": set(),
    "eggs": {"vegetarian"},
    "oil": {"vegan"},
}


def group(key: str, **kw: Any) -> CatalogGroup:
    return CatalogGroup(
        key=key,
        name=key.title(),
        nutrients_per_100g=kw.get("nut", NUT[key]),
        diet_tags=frozenset(TAGS[key]),
        requires_certification_for=frozenset({"halal", "kosher"} if key == "chicken" else set()),
    )


def product(
    pid: str,
    grp: str,
    grams: int,
    cents: int,
    *,
    allergens: frozenset[str] | None = frozenset(),
    certs: frozenset[str] = frozenset(),
    shelf: int | None = None,
) -> CatalogProduct:
    return CatalogProduct(
        id=pid,
        group=grp,
        name=pid,
        brand=None,
        pack_label=f"{grams} g",
        pack_grams=grams,
        price_cents=cents,
        observation_id=f"obs-{pid}",
        observed_at="2026-12-01",
        source_kind="fixture",
        freshness="fresh",
        is_users_own=False,
        shelf_life_days=shelf,
        allergens=allergens,
        certifications=certs,
    )


def recipe(rid: str, slots: set[str], ings: dict[str, int], **kw: Any) -> CatalogRecipe:
    return CatalogRecipe(
        id=rid,
        key=rid,
        name=rid.replace("_", " "),
        slots=frozenset(slots),
        prep_minutes=kw.get("prep", 15),
        equipment=frozenset(kw.get("equipment", {"stove"})),
        ingredients=tuple(sorted(ings.items())),
        cuisine_tags=frozenset(),
        approved=kw.get("approved", True),
    )


def catalog(
    *,
    products: list[CatalogProduct] | None = None,
    recipes: list[CatalogRecipe] | None = None,
    groups: dict[str, CatalogGroup] | None = None,
) -> Catalog:
    groups = groups or {k: group(k) for k in NUT}
    products = products or [
        product("rice-1kg", "rice", 1000, 200),
        product("beans-400", "beans", 400, 100),
        product("chicken-500", "chicken", 500, 400, shelf=10),
        product("chicken-halal-500", "chicken", 500, 550, certs=frozenset({"halal"}), shelf=10),
        product("eggs-600", "eggs", 600, 300, allergens=frozenset({"egg"})),
        product("oil-500", "oil", 500, 300),
    ]
    recipes = recipes or [
        recipe("egg_rice", {"breakfast"}, {"eggs": 150, "rice": 60, "oil": 5}),
        recipe("bean_rice_breakfast", {"breakfast"}, {"beans": 200, "rice": 70}),
        recipe("chicken_rice", {"main"}, {"chicken": 150, "rice": 90, "oil": 10}),
        recipe("bean_rice", {"main"}, {"beans": 250, "rice": 90, "oil": 5}),
        recipe("bean_egg", {"main"}, {"beans": 200, "eggs": 100}),
    ]
    return Catalog(groups=groups, products=tuple(products), recipes=tuple(recipes))


def req(**kw: Any) -> FoodRequest:
    base: dict[str, Any] = {
        "calorie_target": 1800,
        "protein_target_g": 50,
        "time_limit_s": 10,
        "repeat_tolerance": "high",
    }
    base.update(kw)
    return FoodRequest(**base)


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    ms.clear_cache()


def selection(r: ms.FoodPlanResult) -> tuple[list[tuple[int, int, str, Fraction]], dict[str, int]]:
    meals = [(m["day"] - 1, m["slot"] - 1, m["recipe_id"], Fraction(m["portion"])) for m in r.meals]
    packs = {s["product_id"]: s["pack_count"] for s in r.shopping}
    return meals, packs


def assert_valid(cat: Catalog, rq: FoodRequest, r: ms.FoodPlanResult) -> None:
    assert r.status == "feasible", (r.reason_codes, r.reason_messages)
    meals, packs = selection(r)
    assert validate_plan(cat, rq, meals, packs) == []
    assert r.checkout_cents == sum(s["cost_cents"] for s in r.shopping)
    assert all(isinstance(s["pack_count"], int) and s["pack_count"] > 0 for s in r.shopping)
    assert all(left["grams"] > 0 for left in r.leftovers)
    lo, hi = r.targets["calorie_range"]
    for day in r.daily_nutrition:
        assert lo - 1 <= day["energy_kcal"] <= hi + 1


@pytest.mark.parametrize(
    ("meals_per_day", "days", "kcal"),
    [(2, 5, 1600), (3, 5, 1800), (4, 5, 2400), (3, 7, 1800)],
)
def test_feasible_profiles(meals_per_day: int, days: int, kcal: int) -> None:
    cat = catalog()
    rq = req(meals_per_day=meals_per_day, plan_days=days, calorie_target=kcal)
    r = solve_food_plan(cat, rq)
    assert_valid(cat, rq, r)
    assert len(r.meals) == meals_per_day * days
    assert r.monthly_food_cents == (r.checkout_cents * 52 * 2 + 12) // 24


def test_vegetarian_never_gets_chicken() -> None:
    cat = catalog()
    rq = req(dietary_rules=frozenset({"vegetarian"}))
    r = solve_food_plan(cat, rq)
    assert_valid(cat, rq, r)
    assert all("chicken" not in m["recipe_key"] for m in r.meals)
    assert all("chicken" not in s["product_id"] for s in r.shopping)


def test_halal_uses_only_certified_chicken() -> None:
    cat = catalog(
        recipes=[
            recipe("egg_rice", {"breakfast"}, {"eggs": 150, "rice": 60, "oil": 5}),
            recipe("chicken_rice", {"main"}, {"chicken": 150, "rice": 90, "oil": 10}),
            recipe("bean_rice", {"main"}, {"beans": 250, "rice": 90, "oil": 5}),
        ]
    )
    rq = req(dietary_rules=frozenset({"halal"}))
    r = solve_food_plan(cat, rq)
    assert_valid(cat, rq, r)
    chicken = [s for s in r.shopping if s["product_id"].startswith("chicken")]
    assert chicken and all(s["product_id"] == "chicken-halal-500" for s in chicken)


def test_strict_halal_without_certified_protein_is_infeasible_with_reason() -> None:
    cat = catalog(
        products=[
            product("rice-1kg", "rice", 1000, 200),
            product("chicken-500", "chicken", 500, 400),
            product("eggs-600", "eggs", 600, 300, allergens=frozenset({"egg"})),
            product("oil-500", "oil", 500, 300),
        ],
        recipes=[
            recipe("egg_rice", {"breakfast"}, {"eggs": 150, "rice": 60, "oil": 5}),
            recipe("chicken_rice", {"main"}, {"chicken": 150, "rice": 90, "oil": 10}),
        ],
    )
    r = solve_food_plan(cat, req(dietary_rules=frozenset({"halal"})))
    assert r.status == "infeasible"
    assert "no_verified_halal_protein" in r.reason_codes
    assert r.meals == [] and r.shopping == []  # never a fabricated plan


def test_kosher_rule_is_never_relaxed() -> None:
    cat = catalog()
    r = solve_food_plan(cat, req(dietary_rules=frozenset({"kosher"})))
    assert all("chicken" not in m["recipe_key"] for m in r.meals)


def test_allergy_excludes_recipes_and_unknown_allergen_products() -> None:
    products = list(catalog().products) + [
        product("beans-cheap-unknown", "beans", 400, 50, allergens=None)
    ]
    cat = catalog(products=products)
    rq = req(allergies=frozenset({"egg"}))
    r = solve_food_plan(cat, rq)
    assert_valid(cat, rq, r)
    assert all("egg" not in m["recipe_key"] for m in r.meals)
    assert all(s["product_id"] != "beans-cheap-unknown" for s in r.shopping)
    assert any("Cross-contact" in w for w in r.warnings)


def test_low_budget_is_infeasible_with_minimum_cost_and_gap() -> None:
    cat = catalog()
    r = solve_food_plan(cat, req(weekly_cap_cents=300))
    assert r.status == "infeasible"
    assert r.reason_codes == ["grocery_cap_too_low"]
    assert r.minimum_known_cost_cents is not None and r.minimum_known_cost_cents > 300
    assert r.shortfall_cents == r.minimum_known_cost_cents - 300
    assert r.suggested_input_changes


def test_cap_is_respected_when_feasible() -> None:
    cat = catalog()
    free = solve_food_plan(cat, req())
    assert free.checkout_cents is not None
    ms.clear_cache()
    rq = req(weekly_cap_cents=free.checkout_cents + 100)
    capped = solve_food_plan(cat, rq)
    assert_valid(cat, rq, capped)
    assert capped.checkout_cents is not None
    assert capped.checkout_cents <= free.checkout_cents + 100


def test_pantry_is_used_before_buying() -> None:
    cat = catalog()
    rq = req(pantry_grams=(("rice", 10_000), ("oil", 1_000)))
    r = solve_food_plan(cat, rq)
    assert_valid(cat, rq, r)
    assert all(s["product_id"] not in ("rice-1kg", "oil-500") for s in r.shopping)
    assert {p["group"] for p in r.pantry_used} >= {"rice"}


def test_missing_nutrient_is_reported_not_zero() -> None:
    cat = catalog()
    r = solve_food_plan(cat, req())
    assert "vitamin_d_mcg" in r.nutrients_missing_data or not any(
        "eggs" in [i["group"] for i in m["ingredients"]] for m in r.meals
    )
    assert "carbs_g" in r.nutrients_missing_data  # never provided in this catalog
    assert all(day["carbs_g"] is None for day in r.daily_nutrition)
    assert any("not labeled nutritionally complete" in w for w in r.warnings)


def test_recipe_without_calorie_data_is_excluded() -> None:
    groups = {k: group(k) for k in NUT}
    groups["beans"] = group("beans", nut={"protein_g": 6})
    cat = catalog(groups=groups)
    r = solve_food_plan(cat, req())
    assert all("bean" not in m["recipe_key"] for m in r.meals)
    assert r.excluded_counts.get("nutrition_unknown", 0) >= 1


def test_unapproved_recipes_need_opt_in() -> None:
    cat = catalog(
        recipes=[
            recipe("egg_rice", {"breakfast"}, {"eggs": 150, "rice": 60, "oil": 5}, approved=False),
            recipe("bean_rice", {"main"}, {"beans": 250, "rice": 90, "oil": 5}, approved=False),
            recipe("bean_egg", {"main"}, {"beans": 200, "eggs": 100}, approved=False),
        ]
    )
    r = solve_food_plan(cat, req())
    assert r.status == "infeasible"
    ms.clear_cache()
    r2 = solve_food_plan(cat, req(include_unapproved_recipes=True))
    assert r2.status == "feasible"
    assert any("drafts" in w for w in r2.warnings)


def test_perishables_not_scheduled_past_shelf_life() -> None:
    products = [p for p in catalog().products if not p.id.startswith("chicken")] + [
        product("chicken-500", "chicken", 500, 100, shelf=2)  # very cheap, short shelf life
    ]
    cat = catalog(products=products)
    rq = req()
    r = solve_food_plan(cat, rq)
    assert_valid(cat, rq, r)
    assert all(m["day"] <= 2 for m in r.meals if m["recipe_key"] == "chicken_rice")


def test_validator_catches_tampering() -> None:
    cat = catalog()
    rq = req()
    r = solve_food_plan(cat, rq)
    meals, packs = selection(r)
    biggest = max(packs, key=lambda k: packs[k])
    packs[biggest] = 0
    assert validate_plan(cat, rq, meals, packs)
    assert validate_plan(cat, rq, meals[:-1], selection(r)[1])


def test_no_network_during_solve(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: Any, **_k: Any) -> None:
        raise AssertionError("network access during plan generation")

    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    r = solve_food_plan(catalog(), req())
    assert r.status == "feasible"


def test_deterministic() -> None:
    a = solve_food_plan(catalog(), req())
    ms.clear_cache()
    b = solve_food_plan(catalog(), req())
    assert selection(a) == selection(b)


def test_short_time_limit_never_returns_unvalidated_plan() -> None:
    cat = catalog()
    rq = req(time_limit_s=0.5, plan_days=7, meals_per_day=3, calorie_target=1800)
    r = solve_food_plan(cat, rq)
    assert r.status in ("feasible", "timed_out")
    if r.status == "feasible":
        meals, packs = selection(r)
        assert validate_plan(cat, rq, meals, packs) == []
    else:
        assert r.meals == []


def test_invalid_horizon() -> None:
    assert solve_food_plan(catalog(), req(plan_days=8)).status == "invalid_request"
    assert solve_food_plan(catalog(), req(meals_per_day=6)).status == "invalid_request"


def test_too_few_recipes_for_repeat_limit_reports_variety() -> None:
    cat = catalog()
    r = solve_food_plan(cat, req(plan_days=7, meals_per_day=4, calorie_target=2400))
    assert r.status == "infeasible"
    assert r.reason_codes == ["not_enough_variety"]
    assert r.meals == []


def test_day_menu_and_slot_models_both_return_valid_plans(monkeypatch: pytest.MonkeyPatch) -> None:
    cat = catalog()
    rq = req()
    fast = solve_food_plan(cat, rq)
    assert_valid(cat, rq, fast)
    assert fast.solver_status.startswith("day menus")
    ms.clear_cache()
    monkeypatch.setattr(ms, "USE_MENU_MODEL", False)
    slow = solve_food_plan(cat, rq)
    assert_valid(cat, rq, slow)
    assert not slow.solver_status.startswith("day menus")


def test_no_main_recipes_explains_which_answers_removed_them() -> None:
    r = ms.solve_food_plan(catalog(), req(appliances=frozenset({"fridge"}), max_cooking_minutes=10))
    assert r.status == "infeasible"
    assert "no_recipes_for_main" in r.reason_codes
    text = " ".join(r.reason_messages)
    assert "All 3 main recipes were ruled out" in text
    assert "3 need kitchen equipment you didn't tick: a stove (3)." in text
    assert "3 take longer than your 10-minute cooking limit. The quickest takes 15" in text
    fixes = " ".join(r.suggested_input_changes)
    assert "If you have a stove, tick it" in fixes
    assert "at least 15 minutes" in fixes
