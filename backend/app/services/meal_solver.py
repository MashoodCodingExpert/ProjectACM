"""Grocery and meal optimizer (spec section 6) using scipy.optimize.milp.

Pure and deterministic: it reads only the in-memory catalog it is given, never the network or an
LLM. Every returned plan is re-checked by `validate_plan`, which recomputes all totals from
canonical quantities without trusting solver output.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import time
from collections import Counter, OrderedDict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from typing import Any, Literal

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix, lil_matrix

from app.services.money import round_half_up, weekly_to_monthly_cents

ALGORITHM_VERSION = "1.1-meal"
PORTIONS: tuple[Fraction, ...] = (Fraction(3, 4), Fraction(1), Fraction(5, 4), Fraction(3, 2))
GENERAL_CALORIES = 2000  # general adult planning reference, not advice
GENERAL_PROTEIN_G = 50  # FDA Daily Value for protein
CALORIE_BAND = (Fraction(9, 10), Fraction(11, 10))
# Stop within 1% of the proven optimum: days are interchangeable, so proving exact optimality
# is slow, and a 1% gap on a ~$40 basket is under 50 cents.
MIP_REL_GAP = 0.01
DEBUG_SOLVER = False
USE_MENU_MODEL = True  # set False to compare against the slot model
DIAGNOSIS_TIME_S = 5.0
REPEAT_CENTS = 400  # how much a repeated meal "costs" in balanced mode
PREP_CENTS_PER_MIN = 3
REPEAT_LIMITS = {"low": 2, "medium": 3, "high": 5}
TRACKED_NUTRIENTS = (
    "energy_kcal",
    "protein_g",
    "carbs_g",
    "fat_g",
    "fiber_g",
    "sodium_mg",
    "calcium_mg",
    "iron_mg",
    "potassium_mg",
    "vitamin_c_mg",
    "vitamin_d_mcg",
)
MODE_WEIGHTS: dict[str, dict[str, float]] = {
    "savings": {"cost": 0.80, "waste": 0.10, "repeat": 0.05, "prep": 0.05},
    "balanced": {"cost": 0.65, "waste": 0.15, "repeat": 0.10, "prep": 0.10},
    "comfort": {"cost": 0.45, "waste": 0.10, "repeat": 0.25, "prep": 0.20},
}
SLOT_NAMES = {
    2: ("Lunch", "Dinner"),
    3: ("Breakfast", "Lunch", "Dinner"),
    4: ("Breakfast", "Lunch", "Afternoon meal", "Dinner"),
    5: ("Breakfast", "Mid-morning meal", "Lunch", "Afternoon meal", "Dinner"),
}


# ------------------------------------------------------------------ inputs


@dataclass(frozen=True)
class CatalogProduct:
    id: str
    group: str
    name: str
    brand: str | None
    pack_label: str
    pack_grams: int
    price_cents: int
    observation_id: str
    observed_at: str  # ISO date
    source_kind: str
    freshness: str
    is_users_own: bool
    shelf_life_days: int | None
    allergens: frozenset[str] | None  # None = unknown
    certifications: frozenset[str]


@dataclass(frozen=True)
class CatalogGroup:
    key: str
    name: str
    nutrients_per_100g: dict[str, float]
    diet_tags: frozenset[str]
    requires_certification_for: frozenset[str]


@dataclass(frozen=True)
class CatalogRecipe:
    id: str
    key: str
    name: str
    slots: frozenset[str]  # {"breakfast", "main"}
    prep_minutes: int
    equipment: frozenset[str]
    ingredients: tuple[tuple[str, int], ...]  # (group key, edible grams per base portion)
    cuisine_tags: frozenset[str]
    approved: bool


@dataclass(frozen=True)
class FoodRequest:
    plan_days: int = 5
    meals_per_day: int = 3
    dietary_rules: frozenset[str] = frozenset()
    allergies: frozenset[str] = frozenset()
    disliked: frozenset[str] = frozenset()
    appliances: frozenset[str] = frozenset()
    max_cooking_minutes: int | None = None
    calorie_target: int | None = None
    protein_target_g: int | None = None
    use_general_targets: bool = False
    repeat_tolerance: str = "medium"
    weekly_cap_cents: int | None = None
    pantry_grams: tuple[tuple[str, int], ...] = ()
    mode: str = "balanced"
    include_unapproved_recipes: bool = False
    time_limit_s: float = 15.0


@dataclass(frozen=True)
class Catalog:
    groups: dict[str, CatalogGroup]
    products: tuple[CatalogProduct, ...]
    recipes: tuple[CatalogRecipe, ...]


# ------------------------------------------------------------------ outputs


@dataclass
class FoodPlanResult:
    status: Literal["feasible", "infeasible", "timed_out", "invalid_request"]
    algorithm_version: str = ALGORITHM_VERSION
    solver_status: str = ""
    solve_ms: int = 0
    optimality_gap: float | None = None  # 0.01 = proven within 1% of the cheapest objective
    plan_days: int = 0
    meals_per_day: int = 0
    mode: str = "balanced"
    targets: dict[str, Any] = field(default_factory=dict)
    meals: list[dict[str, Any]] = field(default_factory=list)
    shopping: list[dict[str, Any]] = field(default_factory=list)
    checkout_cents: int | None = None
    consumed_value_cents: int | None = None
    monthly_food_cents: int | None = None
    leftovers: list[dict[str, Any]] = field(default_factory=list)
    pantry_used: list[dict[str, Any]] = field(default_factory=list)
    daily_nutrition: list[dict[str, Any]] = field(default_factory=list)
    nutrients_missing_data: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    reason_codes: list[str] = field(default_factory=list)
    reason_messages: list[str] = field(default_factory=list)
    minimum_known_cost_cents: int | None = None
    shortfall_cents: int | None = None
    suggested_input_changes: list[str] = field(default_factory=list)
    excluded_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ------------------------------------------------------------------ helpers


def slot_types(meals_per_day: int) -> list[str]:
    return ["breakfast" if n == "Breakfast" else "main" for n in SLOT_NAMES[meals_per_day]]


def targets_for(req: FoodRequest) -> tuple[int, int, bool]:
    """(calorie target, protein target g, uses general reference)."""
    general = req.calorie_target is None
    kcal = req.calorie_target if req.calorie_target is not None else GENERAL_CALORIES
    protein = req.protein_target_g if req.protein_target_g is not None else GENERAL_PROTEIN_G
    return kcal, protein, general or req.protein_target_g is None


def recipe_nutrients(
    recipe: CatalogRecipe, portion: Fraction, groups: dict[str, CatalogGroup]
) -> tuple[dict[str, float], set[str]]:
    """Nutrients for one portion variant; second value lists nutrients with missing data."""
    totals = dict.fromkeys(TRACKED_NUTRIENTS, 0.0)
    missing: set[str] = set()
    for gkey, grams in recipe.ingredients:
        g = groups[gkey]
        used = float(grams * portion)
        for n in TRACKED_NUTRIENTS:
            per100 = g.nutrients_per_100g.get(n)
            if per100 is None:
                missing.add(n)
            else:
                totals[n] += used * float(per100) / 100.0
    return totals, missing


def portion_grams(grams: int, portion: Fraction) -> int:
    return round_half_up(Fraction(grams) * portion)


@dataclass
class _Filtered:
    recipes: list[CatalogRecipe]
    products: list[CatalogProduct]
    counts: dict[str, int]
    reasons: dict[str, str]
    dropped: list[tuple[CatalogRecipe, str]] = field(default_factory=list)


def filter_catalog(catalog: Catalog, req: FoodRequest) -> _Filtered:
    """Apply hard rules before optimization: allergies, diet, certification, equipment, time."""
    counts: dict[str, int] = {}
    reasons: dict[str, str] = {}

    def bump(code: str, message: str) -> None:
        counts[code] = counts.get(code, 0) + 1
        reasons.setdefault(code, message)

    strict = req.dietary_rules & {"halal", "kosher"}
    products: list[CatalogProduct] = []
    for p in catalog.products:
        group = catalog.groups[p.group]
        if req.allergies:
            if p.allergens is None:
                bump("allergen_status_unknown", "Some products have unknown allergen status")
                continue
            if p.allergens & req.allergies:
                bump("allergen", "Some products contain your allergens")
                continue
        needs = group.requires_certification_for & strict
        if needs and not needs <= p.certifications:
            bump(
                "certification_unknown",
                "Some products lack verified " + "/".join(sorted(needs)) + " certification",
            )
            continue
        products.append(p)
    groups_with_products = {p.group for p in products}
    pantry = {g for g, grams in req.pantry_grams if grams > 0}

    recipes: list[CatalogRecipe] = []
    dropped: list[tuple[CatalogRecipe, str]] = []
    for r in catalog.recipes:
        code = _recipe_block(r, catalog, req, groups_with_products, pantry)
        if code is not None:
            bump(code, _RECIPE_REASONS[code])
            dropped.append((r, code))
            continue
        recipes.append(r)
    used_groups = {g for r in recipes for g, _ in r.ingredients}
    products = [p for p in products if p.group in used_groups]
    return _Filtered(recipes, products, counts, reasons, dropped)


_RECIPE_REASONS = {
    "recipe_not_approved": "Recipes awaiting human review are not used",
    "diet_vegan": "Not vegan",
    "diet_vegetarian": "Not vegetarian",
    "disliked": "Contains an ingredient you dislike",
    "equipment": "Needs kitchen equipment you don't have",
    "prep_time": "Takes longer than your cooking time limit",
    "no_allowed_product": "An ingredient has no allowed, priced product",
    "nutrition_unknown": "Calorie or protein data is missing",
}


def _recipe_block(
    r: CatalogRecipe,
    catalog: Catalog,
    req: FoodRequest,
    groups_with_products: set[str],
    pantry: set[str],
) -> str | None:
    """The first hard rule that rules this recipe out, or None if it is allowed."""
    if not r.approved and not req.include_unapproved_recipes:
        return "recipe_not_approved"
    rgroups = [catalog.groups[g] for g, _ in r.ingredients]
    if "vegan" in req.dietary_rules and not all("vegan" in g.diet_tags for g in rgroups):
        return "diet_vegan"
    if "vegetarian" in req.dietary_rules and not all(
        "vegetarian" in g.diet_tags or "vegan" in g.diet_tags for g in rgroups
    ):
        return "diet_vegetarian"
    if req.disliked and any(
        d.lower() in g.name.lower() or d.lower() == g.key for g in rgroups for d in req.disliked
    ):
        return "disliked"
    if req.appliances and not r.equipment <= req.appliances:
        return "equipment"
    if req.max_cooking_minutes is not None and r.prep_minutes > req.max_cooking_minutes:
        return "prep_time"
    missing_groups = [
        g for g, _ in r.ingredients if g not in groups_with_products and g not in pantry
    ]
    if missing_groups:
        return "no_allowed_product"
    _, missing = recipe_nutrients(r, Fraction(1), catalog.groups)
    if {"energy_kcal", "protein_g"} & missing:
        return "nutrition_unknown"
    return None


# ------------------------------------------------------------------ the MILP


@dataclass
class _Model:
    cand: list[tuple[int, int, int, Fraction]]  # (day, slot, recipe index, portion)
    products: list[CatalogProduct]
    recipes: list[CatalogRecipe]
    res_x: np.ndarray | None = None
    status: int = -1
    message: str = ""
    gap: float | None = None


def _solve(
    f: _Filtered,
    catalog: Catalog,
    req: FoodRequest,
    *,
    enforce_cap: bool = True,
    enforce_nutrition: bool = True,
    time_limit: float,
) -> _Model:
    days, spd = req.plan_days, req.meals_per_day
    stypes = slot_types(spd)
    kcal_t, protein_t, _ = targets_for(req)
    has_freezer = "freezer" in req.appliances
    shelf: dict[str, int] = {}
    for p in f.products:
        if p.shelf_life_days is not None:
            shelf[p.group] = min(shelf.get(p.group, 10_000), p.shelf_life_days)

    cand: list[tuple[int, int, int, Fraction]] = []
    for d in range(days):
        for s in range(spd):
            for ri, r in enumerate(f.recipes):
                if stypes[s] not in r.slots:
                    continue
                # No perishables beyond safe storage: shopping happens on day 1.
                if not has_freezer and any(
                    g in shelf and d + 1 > shelf[g] for g, _ in r.ingredients
                ):
                    continue
                for portion in PORTIONS:
                    cand.append((d, s, ri, portion))
    model = _Model(cand, f.products, f.recipes)
    if not cand:
        model.status = 2
        model.message = "no candidates"
        return model

    nx, npd, nr = len(cand), len(f.products), len(f.recipes)
    pantry = dict(req.pantry_grams)
    groups_used = sorted({g for r in f.recipes for g, _ in r.ingredients})
    n = nx + npd + nr  # x (meal choices), q (packs), y (recipe used at all)
    xi, qi, yi = 0, nx, nx + npd

    weights = MODE_WEIGHTS.get(req.mode, MODE_WEIGHTS["balanced"])
    # Objective in cents-equivalent units so the relative MIP gap is meaningful:
    #   cost      = checkout cents
    #   waste     = value of purchased food that is not eaten this week
    #   repeat    = REPEAT_CENTS per meal that repeats an earlier recipe
    #   prep      = PREP_CENTS_PER_MIN of cooking time
    cpg: dict[str, float] = {}
    for p in f.products:
        cpg[p.group] = min(cpg.get(p.group, math.inf), p.price_cents / p.pack_grams)

    c = np.zeros(n)
    for k, (_d, _s, ri, portion) in enumerate(cand):
        r = f.recipes[ri]
        used_value = sum(cpg.get(g, 0.0) * portion_grams(gr, portion) for g, gr in r.ingredients)
        c[xi + k] = (
            weights["prep"] / weights["cost"] * PREP_CENTS_PER_MIN * r.prep_minutes
            - weights["waste"] / weights["cost"] * used_value
            + 1e-6 * k  # deterministic tie-break
        )
    for j, p in enumerate(f.products):
        c[qi + j] = (1 + weights["waste"] / weights["cost"]) * p.price_cents + 1e-6 * j
    for ri in range(nr):
        c[yi + ri] = -weights["repeat"] / weights["cost"] * REPEAT_CENTS  # reward variety

    rows: list[tuple[dict[int, float], float, float]] = []
    # 1. exactly one recipe variant per slot
    by_slot: dict[tuple[int, int], list[int]] = {}
    for k, (d, s, _ri, _p) in enumerate(cand):
        by_slot.setdefault((d, s), []).append(k)
    for d in range(days):
        for s in range(spd):
            ks = by_slot.get((d, s), [])
            if not ks:
                model.status = 2
                model.message = f"no candidate for day {d + 1} slot {s + 1}"
                return model
            rows.append(({xi + k: 1.0 for k in ks}, 1.0, 1.0))
    # 2. ingredient coverage per group: purchased + pantry - used >= 0
    for g in groups_used:
        row: dict[int, float] = {}
        for k, (_d, _s, ri, portion) in enumerate(cand):
            for gk, gr in f.recipes[ri].ingredients:
                if gk == g:
                    row[xi + k] = row.get(xi + k, 0.0) - portion_grams(gr, portion)
        for j, p in enumerate(f.products):
            if p.group == g:
                row[qi + j] = float(p.pack_grams)
        rows.append((row, -float(pantry.get(g, 0)), math.inf))
    # 2c. symmetry breaking: interchangeable days (same candidate set) and interchangeable
    # slots in a day (same slot type) are kept in non-decreasing order of a signature.
    sig = {
        k: float(ri * len(PORTIONS) + PORTIONS.index(p) + 1)
        for k, (_d, _s, ri, p) in enumerate(cand)
    }
    tmp: dict[tuple[int, int], set[tuple[int, Fraction]]] = {}
    for d, s_, ri, por in cand:
        tmp.setdefault((d, s_), set()).add((ri, por))
    cand_set = {key: frozenset(v) for key, v in tmp.items()}
    for d in range(days - 1):
        if all(cand_set.get((d, t)) == cand_set.get((d + 1, t)) for t in range(spd)):
            row = {xi + k: sig[k] for k in by_slot[(d + 1, 0)]}
            for k in by_slot[(d, 0)]:
                row[xi + k] = row.get(xi + k, 0.0) - sig[k]
            rows.append((row, 0.0, math.inf))
    for d in range(days):
        for s_ in range(spd - 1):
            t = s_ + 1
            if stypes[s_] == stypes[t] and cand_set.get((d, s_)) == cand_set.get((d, t)):
                row = {xi + k: sig[k] for k in by_slot[(d, t)]}
                for k in by_slot[(d, s_)]:
                    row[xi + k] = row.get(xi + k, 0.0) - sig[k]
                rows.append((row, 0.0, math.inf))
    # 3. daily nutrition
    if enforce_nutrition:
        lo = float(kcal_t * CALORIE_BAND[0])
        hi = float(kcal_t * CALORIE_BAND[1])
        nut_cache: dict[tuple[int, Fraction], dict[str, float]] = {}
        for d in range(days):
            kcal_row: dict[int, float] = {}
            prot_row: dict[int, float] = {}
            for k, (dd, _s, ri, portion) in enumerate(cand):
                if dd != d:
                    continue
                key = (ri, portion)
                if key not in nut_cache:
                    nut_cache[key] = recipe_nutrients(f.recipes[ri], portion, catalog.groups)[0]
                kcal_row[xi + k] = nut_cache[key]["energy_kcal"]
                prot_row[xi + k] = nut_cache[key]["protein_g"]
            rows.append((kcal_row, lo, hi))
            rows.append((prot_row, float(protein_t), math.inf))
    # 4. repetition: uses_r <= limit, y_r <= uses_r
    limit = REPEAT_LIMITS.get(req.repeat_tolerance, 3)
    for ri in range(nr):
        uses = {xi + k: 1.0 for k, (_d, _s, r2, _p) in enumerate(cand) if r2 == ri}
        rows.append((uses, -math.inf, float(limit)))
        row = dict(uses)
        row[yi + ri] = -1.0
        rows.append((row, 0.0, math.inf))
    # 5. weekly grocery cap on checkout
    if enforce_cap and req.weekly_cap_cents is not None:
        rows.append(
            (
                {qi + j: float(p.price_cents) for j, p in enumerate(f.products)},
                0,
                req.weekly_cap_cents,
            )
        )

    a = lil_matrix((len(rows), n))
    lb = np.empty(len(rows))
    ub = np.empty(len(rows))
    for i, (row, lo_, hi_) in enumerate(rows):
        for col, v in row.items():
            a[i, col] = v
        lb[i], ub[i] = lo_, hi_
    upper = np.ones(n)
    for j, p in enumerate(f.products):
        upper[qi + j] = max(1, math.ceil(days * spd * 600 / p.pack_grams) + 1)
    res = milp(
        c,
        constraints=LinearConstraint(a.tocsr(), lb, ub),
        integrality=np.ones(n),
        bounds=Bounds(np.zeros(n), upper),
        options={
            "time_limit": max(0.5, time_limit),
            "disp": DEBUG_SOLVER,
            "presolve": True,
            "mip_rel_gap": MIP_REL_GAP,
        },
    )
    model.status = int(res.status)
    model.message = str(res.message)
    model.res_x = None if res.x is None else np.asarray(res.x)
    gap = getattr(res, "mip_gap", None)
    model.gap = None if gap is None or not math.isfinite(gap) else float(gap)
    return model


# ------------------------------------------------------------------ day-menu model (fast path)

# Days are interchangeable, which makes the slot model above slow to prove optimal. The menu
# model lists valid single-day menus (one recipe and portion per slot, inside the daily calorie
# band and protein target) and lets the solver choose how many days use each menu. That removes
# the day symmetry. To keep the list small, breakfast slots share one portion size and main slots
# share another, and each recipe combination keeps only its MENUS_PER_COMBO best portion choices.
# Anything the menu model can't find falls back to the slot model, so no valid plan is lost.
MENUS_PER_COMBO = 1
MAX_MENU_COMBOS = 60_000
# Above this many menus, keep for each recipe its MENUS_PER_RECIPE cheapest menus (by ingredient
# value), so every recipe stays available while the model stays small.
MAX_MENUS = 3_000
# Good plans appear within a few seconds; the rest of the time only tightens the proof.
MENU_TIME_S = 9.0
# With 4+ meals a day the shared-portion menus are too coarse; the slot model does better there.
MENU_MAX_MEALS_PER_DAY = 3
MENUS_PER_RECIPE = 120


@dataclass
class _MenuResult:
    meals: list[tuple[int, int, str, Fraction]] | None = None
    packs: dict[str, int] | None = None
    status: int = -1
    message: str = ""
    gap: float | None = None


def _day_classes(f: _Filtered, req: FoodRequest) -> list[tuple[frozenset[str], list[int]]]:
    """Group days by which perishable ingredients are still safe to eat (shopping on day 1)."""
    shelf: dict[str, int] = {}
    for p in f.products:
        if p.shelf_life_days is not None:
            shelf[p.group] = min(shelf.get(p.group, 10_000), p.shelf_life_days)
    has_freezer = "freezer" in req.appliances
    classes: dict[frozenset[str], list[int]] = {}
    for d in range(req.plan_days):
        blocked = (
            frozenset() if has_freezer else frozenset(g for g, n in shelf.items() if d + 1 > n)
        )
        classes.setdefault(blocked, []).append(d)
    return sorted(classes.items(), key=lambda kv: kv[1][0])


def _enumerate_menus(
    f: _Filtered, catalog: Catalog, req: FoodRequest, cpg: dict[str, float]
) -> list[tuple[tuple[tuple[int, Fraction], ...], float]] | None:
    """Valid day menus as ((recipe index, portion) per slot, cost proxy). None if too many."""
    stypes = slot_types(req.meals_per_day)
    n_b = stypes.count("breakfast")
    n_m = len(stypes) - n_b
    kcal_t, protein_t, _ = targets_for(req)
    lo, hi = float(kcal_t * CALORIE_BAND[0]), float(kcal_t * CALORIE_BAND[1])
    breakfasts = [i for i, r in enumerate(f.recipes) if "breakfast" in r.slots]
    mains = [i for i, r in enumerate(f.recipes) if "main" in r.slots]
    b_combos = list(itertools.combinations_with_replacement(breakfasts, n_b))
    m_combos = list(itertools.combinations_with_replacement(mains, n_m))
    if not b_combos or not m_combos or len(b_combos) * len(m_combos) > MAX_MENU_COMBOS:
        return None
    base = {i: recipe_nutrients(r, Fraction(1), catalog.groups)[0] for i, r in enumerate(f.recipes)}
    value = {
        i: sum(cpg.get(g, 0.0) * gr for g, gr in r.ingredients) for i, r in enumerate(f.recipes)
    }
    limit = REPEAT_LIMITS.get(req.repeat_tolerance, 3)
    menus: list[tuple[tuple[tuple[int, Fraction], ...], float]] = []
    for bc in b_combos:
        bk = sum(base[i]["energy_kcal"] for i in bc)
        bp = sum(base[i]["protein_g"] for i in bc)
        bv = sum(value[i] for i in bc)
        for mc in m_combos:
            if max(Counter(bc + mc).values()) > limit:
                continue
            mk = sum(base[i]["energy_kcal"] for i in mc)
            mp = sum(base[i]["protein_g"] for i in mc)
            mv = sum(value[i] for i in mc)
            options = []
            for pb in PORTIONS:
                for pm in PORTIONS:
                    k = bk * float(pb) + mk * float(pm)
                    if lo <= k <= hi and bp * float(pb) + mp * float(pm) >= protein_t:
                        options.append((bv * float(pb) + mv * float(pm), pb, pm))
            for v, pb, pm in sorted(options)[:MENUS_PER_COMBO]:
                slots = [(i, pb) for i in bc] + [(i, pm) for i in mc]
                menus.append((tuple(slots), v))
    if len(menus) > MAX_MENUS:
        order = sorted(range(len(menus)), key=lambda i: (menus[i][1], i))
        keep: set[int] = set()
        taken: Counter[int] = Counter()
        for i in order:
            recipes_in = {ri for ri, _p in menus[i][0]}
            if any(taken[ri] < MENUS_PER_RECIPE for ri in recipes_in):
                keep.add(i)
                for ri in recipes_in:
                    taken[ri] += 1
        menus = [menus[i] for i in sorted(keep)]
    return menus


def _solve_menus(
    f: _Filtered, catalog: Catalog, req: FoodRequest, *, time_limit: float
) -> _MenuResult:
    out = _MenuResult()
    cpg: dict[str, float] = {}
    for p in f.products:
        cpg[p.group] = min(cpg.get(p.group, math.inf), p.price_cents / p.pack_grams)
    menus = _enumerate_menus(f, catalog, req, cpg)
    if not menus:
        out.message = "no day menus" if menus is not None else "too many day menus"
        return out
    classes = _day_classes(f, req)
    cols: list[tuple[int, int]] = []  # (menu index, class index)
    for mi, (slots, _v) in enumerate(menus):
        groups = {g for ri, _p in slots for g, _ in f.recipes[ri].ingredients}
        for ci, (blocked, _days) in enumerate(classes):
            if not groups & blocked:
                cols.append((mi, ci))
    if not cols:
        out.message = "no day menus fit shelf life"
        return out

    nc, npd, nr = len(cols), len(f.products), len(f.recipes)
    n = nc + npd + nr
    ni, qi, yi = 0, nc, nc + npd
    weights = MODE_WEIGHTS.get(req.mode, MODE_WEIGHTS["balanced"])
    pantry = dict(req.pantry_grams)
    c = np.zeros(n)
    for k, (mi, _ci) in enumerate(cols):
        slots, _v = menus[mi]
        prep = sum(f.recipes[ri].prep_minutes for ri, _p in slots)
        used_value = sum(
            cpg.get(g, 0.0) * portion_grams(gr, por)
            for ri, por in slots
            for g, gr in f.recipes[ri].ingredients
        )
        c[ni + k] = (
            weights["prep"] / weights["cost"] * PREP_CENTS_PER_MIN * prep
            - weights["waste"] / weights["cost"] * used_value
            + 1e-6 * k
        )
    for j, p in enumerate(f.products):
        c[qi + j] = (1 + weights["waste"] / weights["cost"]) * p.price_cents + 1e-6 * j
    for ri in range(nr):
        c[yi + ri] = -weights["repeat"] / weights["cost"] * REPEAT_CENTS

    rows: list[tuple[dict[int, float], float, float]] = []
    for ci, (_b, days) in enumerate(classes):  # each day gets exactly one menu
        row = {ni + k: 1.0 for k, (_m, c2) in enumerate(cols) if c2 == ci}
        if not row:
            out.message = "no day menus fit shelf life"
            return out
        rows.append((row, float(len(days)), float(len(days))))
    grams_by_col: list[dict[str, int]] = []
    uses_by_col: list[Counter[int]] = []
    for mi, _ci in cols:
        slots, _v = menus[mi]
        gb: dict[str, int] = {}
        for ri, por in slots:
            for g, gr in f.recipes[ri].ingredients:
                gb[g] = gb.get(g, 0) + portion_grams(gr, por)
        grams_by_col.append(gb)
        uses_by_col.append(Counter(ri for ri, _p in slots))
    cover: dict[str, dict[int, float]] = {}
    for k, gb in enumerate(grams_by_col):
        for g, grams in gb.items():
            cover.setdefault(g, {})[ni + k] = -float(grams)
    for g in sorted({g for r in f.recipes for g, _ in r.ingredients}):
        row = dict(cover.get(g, {}))
        for j, p in enumerate(f.products):
            if p.group == g:
                row[qi + j] = float(p.pack_grams)
        rows.append((row, -float(pantry.get(g, 0)), math.inf))
    limit = REPEAT_LIMITS.get(req.repeat_tolerance, 3)
    uses_rows: dict[int, dict[int, float]] = {ri: {} for ri in range(nr)}
    for k, u in enumerate(uses_by_col):
        for ri, cnt in u.items():
            uses_rows[ri][ni + k] = float(cnt)
    for ri in range(nr):
        uses = uses_rows[ri]
        rows.append((uses, -math.inf, float(limit)))
        row = dict(uses)
        row[yi + ri] = -1.0
        rows.append((row, 0.0, math.inf))
    if req.weekly_cap_cents is not None:
        rows.append(
            (
                {qi + j: float(p.price_cents) for j, p in enumerate(f.products)},
                0,
                req.weekly_cap_cents,
            )
        )
    ri_idx: list[int] = []
    ci_idx: list[int] = []
    vals: list[float] = []
    lb = np.empty(len(rows))
    ub = np.empty(len(rows))
    for i, (row, lo_, hi_) in enumerate(rows):
        ri_idx.extend([i] * len(row))
        ci_idx.extend(row.keys())
        vals.extend(row.values())
        lb[i], ub[i] = lo_, hi_
    a = coo_matrix((vals, (ri_idx, ci_idx)), shape=(len(rows), n))
    upper = np.ones(n)
    for k in range(nc):
        upper[ni + k] = len(classes[cols[k][1]][1])
    for j, p in enumerate(f.products):
        upper[qi + j] = max(
            1, math.ceil(req.plan_days * req.meals_per_day * 600 / p.pack_grams) + 1
        )
    res = milp(
        c,
        constraints=LinearConstraint(a.tocsr(), lb, ub),
        integrality=np.ones(n),
        bounds=Bounds(np.zeros(n), upper),
        options={
            "time_limit": max(0.5, time_limit),
            "disp": DEBUG_SOLVER,
            "presolve": True,
            "mip_rel_gap": MIP_REL_GAP,
        },
    )
    out.status = int(res.status)
    out.message = str(res.message)
    gap = getattr(res, "mip_gap", None)
    out.gap = None if gap is None or not math.isfinite(gap) else float(gap)
    if res.x is None or out.status not in (0, 1):
        return out
    x = np.asarray(res.x)
    # Expand counts into days. Within a class, spread repeated menus apart (round-robin).
    meals: list[tuple[int, int, str, Fraction]] = []
    for ci, (_b, days) in enumerate(classes):
        counts = [
            [mi, int(round(x[ni + k]))]
            for k, (mi, c2) in enumerate(cols)
            if c2 == ci and int(round(x[ni + k])) > 0
        ]
        order: list[int] = []
        while any(cnt for _m, cnt in counts):
            for item in counts:
                if item[1]:
                    order.append(item[0])
                    item[1] -= 1
        for d, mi in zip(days, order, strict=False):
            for s, (ri, por) in enumerate(menus[mi][0]):
                meals.append((d, s, f.recipes[ri].id, por))
    out.meals = meals
    out.packs = {
        p.id: int(round(x[qi + j])) for j, p in enumerate(f.products) if int(round(x[qi + j])) > 0
    }
    return out


# ------------------------------------------------------------------ independent validator


def validate_plan(
    catalog: Catalog,
    req: FoodRequest,
    meals: Sequence[tuple[int, int, str, Fraction]],  # (day, slot, recipe id, portion)
    packs: dict[str, int],  # product id -> pack count
    *,
    enforce_cap: bool = True,
) -> list[str]:
    """Recompute everything from canonical quantities. Returns problems; empty means valid."""
    problems: list[str] = []
    recipes = {r.id: r for r in catalog.recipes}
    products = {p.id: p for p in catalog.products}
    filt = filter_catalog(catalog, req)
    allowed_recipes = {r.id for r in filt.recipes}
    allowed_products = {p.id for p in filt.products}

    seen = {(d, s) for d, s, _r, _p in meals}
    expected = {(d, s) for d in range(req.plan_days) for s in range(req.meals_per_day)}
    if seen != expected or len(meals) != len(expected):
        problems.append("Not exactly one meal per slot")
    stypes = slot_types(req.meals_per_day)
    used: dict[str, int] = {}
    kcal_day = [0.0] * req.plan_days
    prot_day = [0.0] * req.plan_days
    for d, s, rid, portion in meals:
        r = recipes.get(rid)
        if r is None or rid not in allowed_recipes:
            problems.append(f"Recipe {rid} is not allowed for this profile")
            continue
        if stypes[s] not in r.slots:
            problems.append(f"Recipe {r.name} not allowed in slot {s + 1}")
        nut, _ = recipe_nutrients(r, portion, catalog.groups)
        kcal_day[d] += nut["energy_kcal"]
        prot_day[d] += nut["protein_g"]
        for g, gr in r.ingredients:
            used[g] = used.get(g, 0) + portion_grams(gr, portion)
    for pid, count in packs.items():
        if count < 0 or int(count) != count:
            problems.append("Pack counts must be whole, non-negative numbers")
        if count and pid not in allowed_products:
            problems.append(f"Product {pid} is not allowed for this profile")
    pantry = dict(req.pantry_grams)
    for g, grams in used.items():
        bought = sum(
            products[pid].pack_grams * c for pid, c in packs.items() if products[pid].group == g
        )
        if bought + pantry.get(g, 0) < grams:
            problems.append(f"Not enough {catalog.groups[g].name} purchased")
    kcal_t, protein_t, _ = targets_for(req)
    for d in range(req.plan_days):
        if not (kcal_t * 0.9 - 1e-6 <= kcal_day[d] <= kcal_t * 1.1 + 1e-6):
            problems.append(f"Day {d + 1} calories outside target range")
        if prot_day[d] < protein_t - 1e-6:
            problems.append(f"Day {d + 1} protein below target")
    checkout = sum(products[pid].price_cents * c for pid, c in packs.items())
    if enforce_cap and req.weekly_cap_cents is not None and checkout > req.weekly_cap_cents:
        problems.append("Checkout is over the weekly grocery cap")
    return problems


# ------------------------------------------------------------------ public entry point

_CACHE: OrderedDict[str, FoodPlanResult] = OrderedDict()
_CACHE_MAX = 64


def _cache_key(catalog: Catalog, req: FoodRequest) -> str:
    payload = json.dumps(
        {
            "req": asdict(req) | {"time_limit_s": None},
            "obs": sorted(p.observation_id for p in catalog.products),
            "recipes": sorted((r.id, r.approved) for r in catalog.recipes),
        },
        default=lambda o: sorted(o) if isinstance(o, frozenset) else str(o),
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def clear_cache() -> None:
    _CACHE.clear()


def solve_food_plan(catalog: Catalog, req: FoodRequest) -> FoodPlanResult:
    if not (1 <= req.plan_days <= 7) or req.meals_per_day not in SLOT_NAMES:
        return FoodPlanResult(status="invalid_request", reason_codes=["invalid_horizon"])
    key = _cache_key(catalog, req)
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    result = _solve_uncached(catalog, req)
    _CACHE[key] = result
    if len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return result


def _solve_uncached(catalog: Catalog, req: FoodRequest) -> FoodPlanResult:
    started = time.perf_counter()
    kcal_t, protein_t, general = targets_for(req)
    out = FoodPlanResult(
        status="infeasible",
        plan_days=req.plan_days,
        meals_per_day=req.meals_per_day,
        mode=req.mode,
        targets={
            "calories_per_day": kcal_t,
            "calorie_range": [round(kcal_t * 0.9), round(kcal_t * 1.1)],
            "protein_g_per_day": protein_t,
            "uses_general_reference": general,
        },
    )
    f = filter_catalog(catalog, req)
    out.excluded_counts = dict(f.counts)

    meals_sel: list[tuple[int, int, str, Fraction]] = []
    packs: dict[str, int] = {}
    timed_out = False
    gap: float | None = None
    fast = (
        _solve_menus(f, catalog, req, time_limit=min(MENU_TIME_S, req.time_limit_s * 0.6))
        if USE_MENU_MODEL and req.meals_per_day <= MENU_MAX_MEALS_PER_DAY
        else _MenuResult()
    )
    if fast.meals is not None and fast.packs is not None:
        if not validate_plan(catalog, req, fast.meals, fast.packs):
            meals_sel, packs = fast.meals, fast.packs
            out.solver_status = "day menus: " + fast.message
            timed_out, gap = fast.status == 1, fast.gap
    if not meals_sel:
        remaining = req.time_limit_s - (time.perf_counter() - started)
        model = _solve(f, catalog, req, time_limit=max(1.0, remaining))
        out.solver_status = model.message
        timed_out = model.status == 1
        gap = model.gap
        if model.res_x is None or model.status not in (0, 1):
            _diagnose(out, f, catalog, req, timed_out=timed_out)
            out.solve_ms = int((time.perf_counter() - started) * 1000)
            return out
        x = model.res_x
        nx = len(model.cand)
        for k, (d, s, ri, portion) in enumerate(model.cand):
            if x[k] > 0.5:
                meals_sel.append((d, s, model.recipes[ri].id, portion))
        packs = {p.id: int(round(x[nx + j])) for j, p in enumerate(model.products)}
        packs = {pid: c for pid, c in packs.items() if c > 0}
    meals_sel.sort()

    problems = validate_plan(catalog, req, meals_sel, packs)
    if problems:
        # Never return an unvalidated plan.
        out.status = "timed_out" if timed_out else "infeasible"
        out.reason_codes = ["validation_failed"]
        out.reason_messages = problems
        out.solve_ms = int((time.perf_counter() - started) * 1000)
        return out

    _build(out, catalog, req, meals_sel, packs)
    out.optimality_gap = None if gap is None else round(gap, 4)
    if timed_out:
        within = (
            f" It is proven to be within {gap:.0%} of the best possible score."
            if gap is not None
            else ""
        )
        out.warnings.append(
            "The optimizer reached its time limit, so this checked plan may not be the cheapest."
            + within
        )
    out.status = "feasible"
    out.solve_ms = int((time.perf_counter() - started) * 1000)
    return out


_EQUIPMENT_NAMES = {
    "stove": "a stove",
    "oven": "an oven",
    "microwave": "a microwave",
    "rice_cooker": "a rice cooker",
    "air_fryer": "an air fryer",
    "fridge": "a fridge",
    "freezer": "a freezer",
}


def _why_no_recipes(st: str, f: _Filtered, req: FoodRequest) -> tuple[list[str], list[str]]:
    """Say which food answers removed every recipe for one meal type, with counts."""
    slot_dropped = [(r, code) for r, code in f.dropped if st in r.slots]
    total = len(slot_dropped)
    if total == 0:
        return (
            [f"The catalog has no {st} recipes yet."],
            [],
        )
    msgs = [f"All {total} {st} recipes were ruled out by your food answers:"]
    fixes: list[str] = []
    recipes = [r for r, _ in slot_dropped]
    if req.appliances:
        need: dict[str, int] = {}
        for r in recipes:
            for e in r.equipment - req.appliances:
                need[e] = need.get(e, 0) + 1
        if need:
            n = sum(1 for r in recipes if not r.equipment <= req.appliances)
            listed = ", ".join(
                f"{_EQUIPMENT_NAMES.get(e, e.replace('_', ' '))} ({c})"
                for e, c in sorted(need.items(), key=lambda kv: -kv[1])
            )
            msgs.append(f"{n} need kitchen equipment you didn't tick: {listed}.")
            top = max(need.items(), key=lambda kv: kv[1])[0]
            fixes.append(
                f"If you have {_EQUIPMENT_NAMES.get(top, top)}, tick it under kitchen equipment."
            )
    if req.max_cooking_minutes is not None:
        slow = [r for r in recipes if r.prep_minutes > req.max_cooking_minutes]
        if slow:
            quickest = min(r.prep_minutes for r in recipes)
            msgs.append(
                f"{len(slow)} take longer than your {req.max_cooking_minutes}-minute cooking "
                f"limit. The quickest takes {quickest} minutes."
            )
            fixes.append(f"Raise your cooking time to at least {quickest} minutes.")
    for code, text in (
        ("diet_vegan", "are not vegan"),
        ("diet_vegetarian", "are not vegetarian"),
        ("disliked", "contain an ingredient you dislike"),
        (
            "no_allowed_product",
            "use an ingredient ruled out by your allergies or rules, or with no current price",
        ),
        ("recipe_not_approved", "are still awaiting review"),
        ("nutrition_unknown", "are missing calorie or protein data"),
    ):
        n = sum(1 for _, c in slot_dropped if c == code)
        if n:
            msgs.append(f"{n} {text}.")
            if code == "disliked":
                fixes.append("Remove a disliked ingredient.")
    return msgs, fixes


def _diagnose(
    out: FoodPlanResult, f: _Filtered, catalog: Catalog, req: FoodRequest, *, timed_out: bool
) -> None:
    if timed_out:
        out.status = "timed_out"
        out.reason_codes = ["solver_timeout"]
        out.reason_messages = ["The optimizer ran out of time before finding a valid plan."]
        out.suggested_input_changes = ["Try fewer planned days or fewer meals per day."]
        return
    out.status = "infeasible"
    strict = req.dietary_rules & {"halal", "kosher"}
    for rule in sorted(strict):
        needing = [g for g in catalog.groups.values() if rule in g.requires_certification_for]
        certified = [p for p in catalog.products if rule in p.certifications]
        if needing and not certified:
            out.reason_codes.append(f"no_verified_{rule}_protein")
            out.reason_messages.append(
                f"No products with verified {rule} certification are in the catalog yet, so "
                "meals with meat are left out."
            )
    stypes = set(slot_types(req.meals_per_day))
    for st in sorted(stypes):
        if not any(st in r.slots for r in f.recipes):
            out.reason_codes.append(f"no_recipes_for_{st}")
            msgs, fixes = _why_no_recipes(st, f, req)
            out.reason_messages.extend(msgs)
            for fix in fixes:
                if fix not in out.suggested_input_changes:
                    out.suggested_input_changes.append(fix)
    if out.reason_codes:
        out.suggested_input_changes.append(
            "Change these in My answers, then rebuild. "
            "Allergies and religious rules are never relaxed."
        )
        return
    limit = REPEAT_LIMITS.get(req.repeat_tolerance, 3)
    types = slot_types(req.meals_per_day)
    for st in sorted(stypes):
        needed = types.count(st) * req.plan_days
        available = sum(1 for r in f.recipes if st in r.slots) * limit
        if available < needed:
            out.reason_codes.append("not_enough_variety")
            out.reason_messages.append(
                f"There are too few allowed {st} recipes to fill {needed} {st} meals "
                f"while repeating each at most {limit} times."
            )
            out.suggested_input_changes.append("Raise your repeat tolerance or allow more recipes.")
            return
    if req.weekly_cap_cents is not None:
        relaxed = _solve(f, catalog, req, enforce_cap=False, time_limit=DIAGNOSIS_TIME_S)
        if relaxed.res_x is not None and relaxed.status in (0, 1):
            nx = len(relaxed.cand)
            cost = sum(
                p.price_cents * int(round(relaxed.res_x[nx + j]))
                for j, p in enumerate(relaxed.products)
            )
            out.reason_codes.append("grocery_cap_too_low")
            out.reason_messages.append(
                "Your weekly grocery cap is too low for these meals. The lowest cost we found "
                "with only the cap removed is shown (an upper estimate)."
            )
            out.minimum_known_cost_cents = cost
            out.shortfall_cents = max(0, cost - req.weekly_cap_cents)
            out.suggested_input_changes.append(
                f"Raise the weekly grocery cap to at least ${cost / 100:,.2f}."
            )
            return
    relaxed = _solve(
        f, catalog, req, enforce_cap=False, enforce_nutrition=False, time_limit=DIAGNOSIS_TIME_S
    )
    if relaxed.res_x is not None and relaxed.status in (0, 1):
        out.reason_codes.append("nutrition_targets_unreachable")
        out.reason_messages.append(
            "The allowed recipes can't meet your daily calorie range and protein target together."
        )
        out.suggested_input_changes.append(
            "Check your calorie and protein targets, or allow more recipes."
        )
        return
    out.reason_codes.append("no_feasible_combination")
    out.reason_messages.append("No combination of allowed recipes and products works.")


def _build(
    out: FoodPlanResult,
    catalog: Catalog,
    req: FoodRequest,
    meals_sel: list[tuple[int, int, str, Fraction]],
    packs: dict[str, int],
) -> None:
    recipes = {r.id: r for r in catalog.recipes}
    products = {p.id: p for p in catalog.products}
    names = SLOT_NAMES[req.meals_per_day]
    used: dict[str, int] = {}
    days: list[dict[str, float]] = [
        dict.fromkeys(TRACKED_NUTRIENTS, 0.0) for _ in range(req.plan_days)
    ]
    missing_all: set[str] = set()
    for d, s, rid, portion in sorted(meals_sel):
        r = recipes[rid]
        nut, missing = recipe_nutrients(r, portion, catalog.groups)
        missing_all |= missing
        for n_, v in nut.items():
            days[d][n_] += v
        ings = []
        for g, gr in r.ingredients:
            grams = portion_grams(gr, portion)
            used[g] = used.get(g, 0) + grams
            ings.append({"group": g, "name": catalog.groups[g].name, "grams": grams})
        out.meals.append(
            {
                "day": d + 1,
                "slot": s + 1,
                "slot_name": names[s],
                "recipe_id": r.id,
                "recipe_key": r.key,
                "recipe_name": r.name,
                "portion": str(portion),
                "prep_minutes": r.prep_minutes,
                "kcal": round(nut["energy_kcal"]),
                "protein_g": round(nut["protein_g"], 1),
                "ingredients": ings,
                "recipe_approved": r.approved,
            }
        )
    for d, totals in enumerate(days):
        out.daily_nutrition.append(
            {"day": d + 1}
            | {n_: (None if n_ in missing_all else round(v, 1)) for n_, v in totals.items()}
        )
    out.nutrients_missing_data = sorted(missing_all)

    checkout = 0
    consumed = Fraction(0)
    pantry = dict(req.pantry_grams)
    bought_by_group: dict[str, int] = {}
    for pid in sorted(packs, key=lambda i: products[i].name):
        p = products[pid]
        cost = p.price_cents * packs[pid]
        checkout += cost
        bought_by_group[p.group] = bought_by_group.get(p.group, 0) + p.pack_grams * packs[pid]
        out.shopping.append(
            {
                "product_id": p.id,
                "name": p.name,
                "brand": p.brand,
                "pack_label": p.pack_label,
                "pack_grams": p.pack_grams,
                "pack_count": packs[pid],
                "unit_price_cents": p.price_cents,
                "cost_cents": cost,
                "observed_at": p.observed_at,
                "source_kind": p.source_kind,
                "freshness": p.freshness,
                "price_observation_id": p.observation_id,
                "is_users_own": p.is_users_own,
            }
        )
    for g, grams in sorted(used.items()):
        from_pantry = min(pantry.get(g, 0), grams)
        if from_pantry:
            out.pantry_used.append(
                {"group": g, "name": catalog.groups[g].name, "grams": from_pantry}
            )
        bought = bought_by_group.get(g, 0)
        to_buy = grams - from_pantry
        if bought:
            # value of what is eaten, priced at the average cost per gram of what was bought
            group_cost = sum(
                products[pid].price_cents * c
                for pid, c in packs.items()
                if products[pid].group == g
            )
            consumed += Fraction(group_cost * to_buy, bought)
        left = bought - to_buy
        if left > 0:
            out.leftovers.append({"group": g, "name": catalog.groups[g].name, "grams": left})
    out.checkout_cents = checkout
    out.consumed_value_cents = round_half_up(consumed)
    out.monthly_food_cents = weekly_to_monthly_cents(checkout)

    if req.allergies:
        out.warnings.append(
            "Cross-contact can't be ruled out. Always check product labels for allergens."
        )
    if any(not m["recipe_approved"] for m in out.meals):
        out.warnings.append("Some recipes are drafts that a person hasn't reviewed yet (demo).")
    if any(s["freshness"] in ("stale_warning", "outdated") for s in out.shopping):
        out.warnings.append("Some prices are getting old. They're marked in the shopping list.")
    if missing_all:
        out.warnings.append(
            "Nutrition data is incomplete for: "
            + ", ".join(n_.replace("_", " ") for n_ in sorted(missing_all))
            + ". This plan is not labeled nutritionally complete."
        )
    out.warnings.append("Prices are estimates. Verify at checkout.")


# ------------------------------------------------------------------ meal replacement (phase 5)

Meal = tuple[int, int, str, Fraction]  # (day index, slot index, recipe id, portion)


def meals_from_result(result: dict[str, Any]) -> list[Meal]:
    """Canonical meal tuples from a stored plan result (days and slots are 1-based there)."""
    return sorted(
        (int(m["day"]) - 1, int(m["slot"]) - 1, str(m["recipe_id"]), Fraction(m["portion"]))
        for m in result.get("meals", [])
    )


def cheapest_packs(
    catalog: Catalog, req: FoodRequest, meals: Sequence[Meal], products: Sequence[CatalogProduct]
) -> dict[str, int] | None:
    """Fewest-cents whole packs that cover the meals after pantry. None if impossible."""
    recipes = {r.id: r for r in catalog.recipes}
    need: dict[str, int] = {}
    for _d, _s, rid, portion in meals:
        for g, gr in recipes[rid].ingredients:
            need[g] = need.get(g, 0) + portion_grams(gr, portion)
    pantry = dict(req.pantry_grams)
    need = {g: n - pantry.get(g, 0) for g, n in need.items() if n - pantry.get(g, 0) > 0}
    if not need:
        return {}
    prods = [p for p in products if p.group in need]
    if {p.group for p in prods} != set(need):
        return None
    c = np.array([p.price_cents + 1e-6 * j for j, p in enumerate(prods)], dtype=float)
    groups = sorted(need)
    a = np.zeros((len(groups), len(prods)))
    for gi, g in enumerate(groups):
        for j, p in enumerate(prods):
            if p.group == g:
                a[gi, j] = p.pack_grams
    lb = np.array([float(need[g]) for g in groups])
    upper = np.array([math.ceil(need[p.group] / p.pack_grams) + 1 for p in prods], dtype=float)
    res = milp(
        c,
        constraints=LinearConstraint(a, lb, np.full(len(groups), np.inf)),
        integrality=np.ones(len(prods)),
        bounds=Bounds(np.zeros(len(prods)), upper),
        options={"time_limit": 5.0, "disp": False},
    )
    if res.x is None or res.status != 0:
        return None
    packs = {p.id: int(round(res.x[j])) for j, p in enumerate(prods)}
    return {k: v for k, v in packs.items() if v > 0}


@dataclass
class _Swap:
    meals: list[Meal]
    packs: dict[str, int]
    checkout: int


def _try_swap(
    catalog: Catalog,
    req: FoodRequest,
    f: _Filtered,
    base: Sequence[Meal],
    day: int,
    slot: int,
    recipe: CatalogRecipe,
) -> tuple[_Swap | None, str | None]:
    """Best portion of `recipe` in (day, slot) with every other meal unchanged."""
    stypes = slot_types(req.meals_per_day)
    if stypes[slot] not in recipe.slots:
        return None, "not_for_this_meal"
    if "freezer" not in req.appliances:
        shelf: dict[str, int] = {}
        for p in f.products:
            if p.shelf_life_days is not None:
                shelf[p.group] = min(shelf.get(p.group, 10_000), p.shelf_life_days)
        if any(g in shelf and day + 1 > shelf[g] for g, _ in recipe.ingredients):
            return None, "would_spoil"
    others = [m for m in base if not (m[0] == day and m[1] == slot)]
    uses = Counter(rid for _d, _s, rid, _p in others)
    if uses[recipe.id] + 1 > REPEAT_LIMITS.get(req.repeat_tolerance, 3):
        return None, "repeat_limit"
    kcal_t, protein_t, _ = targets_for(req)
    lo, hi = float(kcal_t * CALORIE_BAND[0]), float(kcal_t * CALORIE_BAND[1])
    recipes = {r.id: r for r in catalog.recipes}
    day_kcal = day_prot = 0.0
    for d, _s, rid, por in others:
        if d == day:
            nut, _ = recipe_nutrients(recipes[rid], por, catalog.groups)
            day_kcal += nut["energy_kcal"]
            day_prot += nut["protein_g"]
    best: _Swap | None = None
    reason = "daily_targets"
    for portion in PORTIONS:
        nut, _ = recipe_nutrients(recipe, portion, catalog.groups)
        k, pr = day_kcal + nut["energy_kcal"], day_prot + nut["protein_g"]
        if not (lo - 1e-6 <= k <= hi + 1e-6) or pr < protein_t - 1e-6:
            continue
        meals = sorted([*others, (day, slot, recipe.id, portion)])
        packs = cheapest_packs(catalog, req, meals, f.products)
        if packs is None:
            reason = "no_product"
            continue
        checkout = sum(p.price_cents * packs.get(p.id, 0) for p in f.products)
        if validate_plan(catalog, req, meals, packs, enforce_cap=False):
            continue
        if req.weekly_cap_cents is not None and checkout > req.weekly_cap_cents:
            reason = "over_weekly_cap"
            continue
        if best is None or checkout < best.checkout:
            best = _Swap(meals, packs, checkout)
    return best, (None if best else reason)


SWAP_REASONS = {
    "not_for_this_meal": "This recipe isn't served at this meal.",
    "would_spoil": "An ingredient wouldn't stay fresh until this day.",
    "repeat_limit": "You'd have this recipe more often than your repeat limit allows.",
    "daily_targets": "This day would miss your calorie range or protein target.",
    "no_product": "An ingredient has no allowed, priced product.",
    "over_weekly_cap": "The groceries would cost more than your weekly limit.",
    "recipe_not_allowed": "This recipe doesn't fit your food rules.",
}


def meal_alternatives(
    catalog: Catalog,
    req: FoodRequest,
    base: Sequence[Meal],
    day: int,
    slot: int,
    current_checkout_cents: int,
) -> list[dict[str, Any]]:
    """Every allowed recipe for this meal, with its cost change or why it can't be used."""
    f = filter_catalog(catalog, req)
    stypes = slot_types(req.meals_per_day)
    current = next((m for m in base if m[0] == day and m[1] == slot), None)
    out: list[dict[str, Any]] = []
    for r in sorted(f.recipes, key=lambda r: r.name):
        if stypes[slot] not in r.slots or (current is not None and r.id == current[2]):
            continue
        swap, why = _try_swap(catalog, req, f, base, day, slot, r)
        nut = None
        if swap is not None:
            portion = next(p for d, s, rid, p in swap.meals if d == day and s == slot)
            nut, _ = recipe_nutrients(r, portion, catalog.groups)
        out.append(
            {
                "recipe_id": r.id,
                "name": r.name,
                "prep_minutes": r.prep_minutes,
                "available": swap is not None,
                "reason": None if why is None else SWAP_REASONS[why],
                "checkout_cents": None if swap is None else swap.checkout,
                "change_cents": None if swap is None else swap.checkout - current_checkout_cents,
                "kcal": None if nut is None else round(nut["energy_kcal"]),
                "protein_g": None if nut is None else round(nut["protein_g"], 1),
            }
        )
    out.sort(key=lambda a: (not a["available"], a["change_cents"] or 0, a["name"]))
    return out


def replace_meal(
    catalog: Catalog, req: FoodRequest, base: Sequence[Meal], day: int, slot: int, recipe_id: str
) -> FoodPlanResult:
    """Re-solve the plan's groceries with one meal swapped and every other meal kept."""
    started = time.perf_counter()
    kcal_t, protein_t, general = targets_for(req)
    out = FoodPlanResult(
        status="infeasible",
        plan_days=req.plan_days,
        meals_per_day=req.meals_per_day,
        mode=req.mode,
        targets={
            "calories_per_day": kcal_t,
            "calorie_range": [round(kcal_t * 0.9), round(kcal_t * 1.1)],
            "protein_g_per_day": protein_t,
            "uses_general_reference": general,
        },
    )
    f = filter_catalog(catalog, req)
    out.excluded_counts = dict(f.counts)
    recipe = next((r for r in f.recipes if r.id == recipe_id), None)
    if not (0 <= day < req.plan_days and 0 <= slot < req.meals_per_day):
        out.status = "invalid_request"
        out.reason_codes = ["invalid_slot"]
        out.reason_messages = ["That day or meal isn't in this plan."]
    elif recipe is None:
        out.reason_codes = ["recipe_not_allowed"]
        out.reason_messages = [SWAP_REASONS["recipe_not_allowed"]]
    else:
        swap, why = _try_swap(catalog, req, f, base, day, slot, recipe)
        if swap is None:
            assert why is not None
            out.reason_codes = [why]
            out.reason_messages = [SWAP_REASONS[why]]
        else:
            problems = validate_plan(catalog, req, swap.meals, swap.packs)
            if problems:
                out.reason_codes = ["validation_failed"]
                out.reason_messages = problems
            else:
                _build(out, catalog, req, swap.meals, swap.packs)
                out.status = "feasible"
                out.solver_status = "meal replaced; groceries re-solved for the cheapest packs"
                out.optimality_gap = 0.0
    out.solve_ms = int((time.perf_counter() - started) * 1000)
    return out
