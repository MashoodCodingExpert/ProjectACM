"""Central budget optimization (spec section 7): three plan alternatives per run.

Steps: validate the profile; pick housing per mode (locked current home, a locked listing, or
ranked listings); solve meals per mode with the cached meal solver; combine everything in the
deterministic budget engine; drop plans that are the same as an earlier mode; store immutable
snapshots. Money is integer cents throughout and no step calls the network or an LLM.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from fractions import Fraction
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ApiError
from app.models import (
    BudgetPlan,
    ExpenseInputRow,
    FoodPlan,
    MealPlanItem,
    Profile,
    ShoppingItem,
)
from app.schemas.budget import (
    BudgetInputs,
    BudgetResult,
    ExpenseInput,
    ExpenseStatus,
    UpfrontInputs,
)
from app.schemas.profile import BudgetSection, DietSection, HousingSection
from app.services import meal_solver as ms
from app.services.budget_engine import compute_budget
from app.services.food_catalog import build_catalog, primary_store
from app.services.food_requests import freeze_request, request_from_profile, thaw_request
from app.services.housing.ranking import DEFAULT_WEIGHTS, RankInputs, rank_housing
from app.services.profile_budget import derive_expenses, load_campus_defaults

ALGORITHM_VERSION = "1.1-plans"
MODES = ("savings", "balanced", "comfort")
MODE_LABEL = {"savings": "Savings", "balanced": "Balanced", "comfort": "Comfort"}
# Comfort leans toward a shorter commute and the student's own preferences. These are editable
# defaults, documented in the README; savings uses the cheapest effective cost outright.
COMFORT_WEIGHTS = {
    "affordability": 0.25,
    "commute": 0.35,
    "popularity": 0.10,
    "preference": 0.25,
    "reliability": 0.05,
}


@dataclass
class Locks:
    """What the student fixed before rerunning: a home and/or a weekly grocery limit."""

    housing_listing_id: str | None = None
    grocery_weekly_cap_cents: int | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> Locks:
        d = d or {}
        return cls(d.get("housing_listing_id"), d.get("grocery_weekly_cap_cents"))


@dataclass
class ProfileSnapshot:
    university_id: uuid.UUID
    version: int
    budget: BudgetSection
    housing: HousingSection
    diet: DietSection
    expenses: list[ExpenseInput]

    def to_dict(self) -> dict[str, Any]:
        return {
            "university_id": str(self.university_id),
            "version": self.version,
            "budget": self.budget.model_dump(mode="json"),
            "housing": self.housing.model_dump(mode="json"),
            "diet": self.diet.model_dump(mode="json"),
            "expenses": [e.model_dump(mode="json") for e in self.expenses],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ProfileSnapshot:
        return cls(
            university_id=uuid.UUID(d["university_id"]),
            version=int(d["version"]),
            budget=BudgetSection.model_validate(d["budget"]),
            housing=HousingSection.model_validate(d["housing"]),
            diet=DietSection.model_validate(d["diet"]),
            expenses=[ExpenseInput.model_validate(e) for e in d["expenses"]],
        )


def snapshot_profile(db: Session, user_id: uuid.UUID) -> ProfileSnapshot:
    profile = db.get(Profile, user_id)
    if profile is None:
        raise ApiError(404, "profile_not_found", "Fill in your answers first.")
    prefs = profile.preferences or {}
    budget = BudgetSection.model_validate(
        {
            **prefs.get("budget", {}),
            "monthly_budget_cents": profile.monthly_budget_cents,
            "scope": profile.scope,
            "savings_target_cents": profile.savings_target_cents,
        }
    )
    if budget.monthly_budget_cents is None:
        raise ApiError(
            422,
            "validation_error",
            "Enter your monthly budget first.",
            {"budget.monthly_budget_cents": "Enter how much you have to spend each month."},
        )
    rows = db.scalars(select(ExpenseInputRow).where(ExpenseInputRow.user_id == user_id)).all()
    expenses = [
        ExpenseInput(
            category=r.category,
            status=r.status,
            amount_cents=r.amount_cents,
            lower_cents=r.lower_cents,
            upper_cents=r.upper_cents,
            period=r.period,
            locked=r.locked,
            source=r.source,
        )
        for r in rows
    ]
    return ProfileSnapshot(
        university_id=profile.university_id,
        version=profile.version,
        budget=budget,
        housing=HousingSection.model_validate(prefs.get("housing", {})),
        diet=DietSection.model_validate(prefs.get("diet", {})),
        expenses=expenses,
    )


# ------------------------------------------------------------------ housing per mode


@dataclass
class HousingChoice:
    kind: str  # current | listing | max_rent | none
    label: str
    locked: bool = False
    listing_id: str | None = None
    property_id: str | None = None
    property_name: str | None = None
    rent_cents: int | None = None
    fees_cents: int = 0
    utilities_status: str = "unknown"  # yes | no | unknown (included in rent?)
    utilities_cents: int | None = None
    commute: dict[str, Any] | None = None
    effective_cost_cents: int | None = None
    score: float | None = None
    rank: int | None = None
    is_fixture: bool = False
    why: str = ""

    def key(self) -> str:
        return f"{self.kind}:{self.listing_id or ''}"


def _utilities_estimate(snap: ProfileSnapshot, db: Session) -> int | None:
    util = next((e for e in snap.expenses if e.category == "utilities"), None)
    if util is not None and util.status in (ExpenseStatus.fixed, ExpenseStatus.estimated):
        amount = util.upper_cents if util.upper_cents is not None else util.amount_cents
        if amount is not None:
            return amount
    if util is not None and util.status == ExpenseStatus.not_applicable:
        return 0
    defaults, _ = load_campus_defaults(db, snap.university_id)
    d = defaults.get("utilities")
    if d is None:
        return None
    return d.typical_cents if d.typical_cents is not None else d.high_cents


def _from_candidate(c: dict[str, Any], why: str, *, locked: bool = False) -> HousingChoice:
    return HousingChoice(
        kind="listing",
        label=c["property_name"],
        locked=locked,
        listing_id=c["listing_id"],
        property_id=c["property_id"],
        property_name=c["property_name"],
        rent_cents=c["rent_cents"],
        fees_cents=c.get("fees_cents") or 0,
        utilities_status=c["utilities_status"],
        utilities_cents=c["utilities_cents"],
        commute=c["commute"],
        effective_cost_cents=c["effective_cost_cents"],
        score=c["score"],
        rank=c["rank"],
        is_fixture=c["is_fixture"],
        why=why,
    )


def housing_for_modes(
    db: Session, snap: ProfileSnapshot, locks: Locks
) -> tuple[dict[str, HousingChoice], list[str]]:
    h = snap.housing
    notes: list[str] = []
    if h.mode == "existing" and h.current_rent_cents is not None:
        current = HousingChoice(
            kind="current",
            label="Your current home",
            locked=True,
            rent_cents=h.current_rent_cents,
            utilities_status=h.utilities_included,
            why="You're already housed, so every plan keeps your current home.",
        )
        return dict.fromkeys(MODES, current), notes
    if h.mode != "search":
        none = HousingChoice(kind="none", label="Housing not set", why="No housing answers yet.")
        notes.append("Housing isn't set in your answers, so plans use your housing expense.")
        return dict.fromkeys(MODES, none), notes

    util = _utilities_estimate(snap, db)

    def ranked(weights: dict[str, float]) -> list[dict[str, Any]]:
        out = rank_housing(
            db,
            RankInputs(
                university_id=snap.university_id,
                max_rent_cents=h.max_rent_cents,
                housing_cap_cents=h.max_rent_cents,
                room_types=[str(r) for r in h.room_types],
                max_occupants=h.max_occupants,
                max_commute_minutes=h.max_commute_minutes,
                transport_modes=[str(m) for m in h.transport_modes],
                move_in_date=h.move_in_date,
                utilities_estimate_cents=util,
                weights=weights,
            ),
        )
        cands: list[dict[str, Any]] = out["candidates"]
        return cands

    default = ranked(DEFAULT_WEIGHTS)
    if locks.housing_listing_id:
        hit = next((c for c in default if c["listing_id"] == locks.housing_listing_id), None)
        if hit is None:
            raise ApiError(
                409,
                "locked_home_unavailable",
                "The home you locked no longer fits your limits or has expired. "
                "Unlock it or change your housing answers.",
            )
        choice = _from_candidate(hit, "You locked this home.", locked=True)
        return dict.fromkeys(MODES, choice), notes
    if not default:
        fallback = HousingChoice(
            kind="max_rent" if h.max_rent_cents else "none",
            label="No confirmed listing yet",
            rent_cents=h.max_rent_cents,
            why="No current listing fits your limits, so plans use your maximum rent.",
        )
        notes.append(
            "No current listing fits your housing limits. Plans use your maximum rent until "
            "you find a place."
        )
        return dict.fromkeys(MODES, fallback), notes
    cheapest = min(default, key=lambda c: (c["effective_cost_cents"], c["rank"]))
    comfort = ranked(COMFORT_WEIGHTS)[0]
    return {
        "savings": _from_candidate(cheapest, "Lowest effective monthly cost that fits."),
        "balanced": _from_candidate(default[0], "Top ranked with the standard weights."),
        "comfort": _from_candidate(
            comfort, "Top ranked when commute and your preferences count more."
        ),
    }, notes


# ------------------------------------------------------------------ budget per plan


def plan_budget(
    db: Session,
    snap: ProfileSnapshot,
    housing: HousingChoice,
    food_weekly_cents: int | None,
) -> tuple[BudgetResult, list[dict[str, Any]], list[str]]:
    """Each actual expense is counted once; effective housing cost is only for ranking."""
    notes: list[str] = []
    by_cat = {e.category: e for e in snap.expenses}
    if housing.kind == "listing" and housing.rent_cents is not None:
        locked_home = by_cat.get("housing")
        if locked_home is None or not locked_home.locked:
            by_cat["housing"] = ExpenseInput(
                category="housing",
                status=ExpenseStatus.estimated,
                amount_cents=housing.rent_cents + housing.fees_cents,
                locked=housing.locked,
            )
            if housing.fees_cents:
                notes.append(
                    f"Housing includes ${housing.fees_cents / 100:,.2f} of recurring fees."
                )
        commute_cost = (housing.commute or {}).get("monthly_cost_cents")
        transport = by_cat.get("transport")
        if commute_cost is not None and (
            transport is None or transport.status == ExpenseStatus.unknown
        ):
            by_cat["transport"] = ExpenseInput(
                category="transport", status=ExpenseStatus.estimated, amount_cents=commute_cost
            )
            notes.append(
                "Transport uses this home's commute cost because your transport cost was unknown."
            )
    housing_section = snap.housing
    if housing.kind == "listing":
        # The chosen listing replaces the "search with max rent" placeholder.
        housing_section = snap.housing.model_copy(update={"mode": None})
    expenses = derive_expenses(housing_section, snap.diet, list(by_cat.values()), food_weekly_cents)
    utilities_in_rent: bool | None
    status = housing.utilities_status
    utilities_in_rent = None if status == "unknown" else status == "yes"
    defaults, sources = load_campus_defaults(db, snap.university_id, snap.diet.meals_per_day)
    b = snap.budget
    assert b.monthly_budget_cents is not None
    result = compute_budget(
        BudgetInputs(
            monthly_budget_cents=b.monthly_budget_cents,
            scope=b.scope,
            savings_target_cents=b.savings_target_cents,
            expenses=expenses,
            utilities_included_in_rent=utilities_in_rent,
            accept_midpoint_risk=b.accept_midpoint_risk,
            upfront=UpfrontInputs(
                upfront_cash_cents=b.upfront_cash_cents,
                deposit_cents=b.deposit_cents,
                move_in_fees_cents=b.move_in_fees_cents,
                first_month_rent_due_upfront=b.first_month_rent_due_upfront,
            ),
        ),
        defaults,
    )
    return result, list(sources), notes


# ------------------------------------------------------------------ food per mode


@dataclass
class FoodSetup:
    store_id: uuid.UUID | None
    catalog: ms.Catalog | None
    reason: str | None = None  # why there's no meal plan
    requests: dict[str, ms.FoodRequest] = field(default_factory=dict)


def food_setup(db: Session, user_id: uuid.UUID, snap: ProfileSnapshot, locks: Locks) -> FoodSetup:
    demo = get_settings().demo_mode
    store = primary_store(db, snap.university_id, allow_fixture=demo)
    if store is None:
        return FoodSetup(None, None, "Grocery prices aren't available yet, so no meal plan.")
    try:
        reqs = {
            m: request_from_profile(
                db,
                user_id,
                snap.diet,
                mode=m,
                weekly_cap_cents=locks.grocery_weekly_cap_cents,
            )
            for m in MODES
        }
    except ApiError as exc:
        return FoodSetup(store.id, None, exc.message)
    catalog = build_catalog(db, store, user_id=user_id, allow_fixture=demo)
    return FoodSetup(store.id, catalog, None, reqs)


def save_food_plan(
    db: Session,
    user_id: uuid.UUID,
    store_id: uuid.UUID,
    req: ms.FoodRequest,
    result: ms.FoodPlanResult,
    profile_version: int,
    extra: dict[str, Any] | None = None,
) -> FoodPlan:
    plan = FoodPlan(
        user_id=user_id,
        status=result.status,
        inputs={
            "profile_version": profile_version,
            "store_id": str(store_id),
            "request": freeze_request(req),
            **(extra or {}),
        },
        result=result.to_dict(),
        price_observation_ids=sorted({s["price_observation_id"] for s in result.shopping}),
        algorithm_version=ms.ALGORITHM_VERSION,
    )
    db.add(plan)
    db.flush()
    return plan


# ------------------------------------------------------------------ assemble


def _status(result: BudgetResult) -> str:
    return {"fits": "feasible", "savings_missed": "savings_missed", "over_budget": "over_budget"}[
        result.status
    ]


def store_budget_plan(
    db: Session,
    *,
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    mode: str,
    snap: ProfileSnapshot,
    locks: Locks,
    housing: HousingChoice,
    food: FoodPlan | None,
    food_note: str | None,
    extra_notes: list[str],
    replaced_from_id: uuid.UUID | None = None,
) -> BudgetPlan:
    weekly = None
    if food is not None and food.status == "feasible":
        weekly = int(food.result["checkout_cents"])
    result, sources, notes = plan_budget(db, snap, housing, weekly)
    assumptions = [*extra_notes, *notes, *result.assumptions]
    warnings = list(result.warnings)
    if housing.why:
        assumptions.insert(0, f"Housing: {housing.why}")
    if weekly is not None:
        assumptions.append(
            f"Groceries use this plan's weekly checkout (${weekly / 100:,.2f}) x 52 / 12. "
            "Conservative: leftovers often carry over."
        )
    elif food_note:
        warnings.append(f"No meal plan: {food_note} Groceries use your own estimate.")
    if food is not None:
        warnings.extend(w for w in food.result.get("warnings", []) if w not in warnings)
    if housing.kind == "listing":
        warnings.append(
            "Listings are leads, not confirmed vacancies. Check rent, availability and lease "
            "rules with the property."
        )
    is_fixture = housing.is_fixture or (
        food is not None
        and any(s.get("source_kind") == "fixture" for s in food.result.get("shopping", []))
    )
    plan = BudgetPlan(
        job_id=job_id,
        user_id=user_id,
        mode=mode,
        status=_status(result),
        food_plan_id=food.id if food else None,
        housing=asdict(housing),
        expenses={"lines": [line.model_dump(mode="json") for line in result.lines]},
        totals=result.model_dump(mode="json", exclude={"lines", "assumptions", "warnings"})
        | {"food_weekly_checkout_cents": weekly, "demo_data": is_fixture},
        assumptions={"assumptions": assumptions, "warnings": warnings, "sources": sources},
        inputs={
            "profile": snap.to_dict(),
            "locks": asdict(locks),
            "price_observation_ids": food.price_observation_ids if food else [],
            "housing_listing_id": housing.listing_id,
            "built_at": datetime.now(UTC).isoformat(),
        },
        replaced_from_id=replaced_from_id,
        algorithm_version=ALGORITHM_VERSION,
    )
    db.add(plan)
    db.flush()
    if food is not None and food.status == "feasible":
        for m in food.result["meals"]:
            db.add(
                MealPlanItem(
                    plan_id=plan.id,
                    day=m["day"],
                    slot=m["slot"],
                    recipe_id=uuid.UUID(m["recipe_id"]),
                    portions=float(Fraction(m["portion"])),
                    nutrients={"kcal": m["kcal"], "protein_g": m["protein_g"]},
                )
            )
        for s in food.result["shopping"]:
            db.add(
                ShoppingItem(
                    plan_id=plan.id,
                    product_id=uuid.UUID(s["product_id"]),
                    price_observation_id=uuid.UUID(s["price_observation_id"]),
                    pack_count=s["pack_count"],
                    cost_cents=s["cost_cents"],
                )
            )
    return plan


def same_plan(
    a: tuple[HousingChoice, FoodPlan | None], b: tuple[HousingChoice, FoodPlan | None]
) -> bool:
    """Two modes are equivalent when they pick the same home and the same meals and packs."""
    if a[0].key() != b[0].key():
        return False
    fa, fb = a[1], b[1]
    if fa is None or fb is None:
        return fa is fb
    ra, rb = fa.result, fb.result
    return (
        ra.get("status") == rb.get("status")
        and [(m["day"], m["slot"], m["recipe_id"], m["portion"]) for m in ra.get("meals", [])]
        == [(m["day"], m["slot"], m["recipe_id"], m["portion"]) for m in rb.get("meals", [])]
        and [(s["product_id"], s["pack_count"]) for s in ra.get("shopping", [])]
        == [(s["product_id"], s["pack_count"]) for s in rb.get("shopping", [])]
    )


__all__ = [
    "ALGORITHM_VERSION",
    "MODES",
    "Locks",
    "ProfileSnapshot",
    "food_setup",
    "housing_for_modes",
    "same_plan",
    "save_food_plan",
    "snapshot_profile",
    "store_budget_plan",
    "thaw_request",
]


def food_alternatives(db: Session, plan: FoodPlan, day: int, slot: int) -> list[dict[str, Any]]:
    """Valid replacements for one meal of a stored food plan, with the checkout change."""
    from app.models import Store

    if plan.status != "feasible":
        raise ApiError(409, "plan_not_feasible", "Only a finished, valid plan can be changed.")
    req = thaw_request(plan.inputs["request"])
    if not (1 <= day <= req.plan_days and 1 <= slot <= req.meals_per_day):
        raise ApiError(
            422, "validation_error", "That meal isn't in this plan.", {"day": "Out of range."}
        )
    store = db.get(Store, uuid.UUID(plan.inputs["store_id"]))
    if store is None:
        raise ApiError(404, "store_not_found", "This plan's store isn't available anymore.")
    catalog = build_catalog(db, store, user_id=plan.user_id, allow_fixture=get_settings().demo_mode)
    return ms.meal_alternatives(
        catalog,
        req,
        ms.meals_from_result(plan.result),
        day - 1,
        slot - 1,
        int(plan.result["checkout_cents"]),
    )
