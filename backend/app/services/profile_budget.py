"""Turn questionnaire answers into budget-engine inputs, so every screen uses one calculation."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import BudgetPlan, CampusCostDefault, FoodPlan, Profile, SourceRegistry
from app.schemas.budget import (
    BudgetInputs,
    BudgetResult,
    ExpenseInput,
    ExpenseStatus,
    Period,
    UpfrontInputs,
)
from app.schemas.profile import BudgetSection, DietSection, HousingSection
from app.services.budget_engine import CampusDefault, compute_budget
from app.services.expense_categories import NOT_ASKED


def derive_expenses(
    housing: HousingSection,
    diet: DietSection,
    expenses: list[ExpenseInput],
    food_plan_weekly_cents: int | None = None,
) -> list[ExpenseInput]:
    """Housing, weekend-food and chosen meal-plan answers feed their expense lines.

    A locked expense entered by the user always wins.
    """
    by_cat = {e.category: e for e in expenses}
    for key in NOT_ASKED:
        by_cat[key] = ExpenseInput(category=key, status=ExpenseStatus.not_applicable)

    groceries = by_cat.get("groceries")
    if food_plan_weekly_cents is not None and (groceries is None or not groceries.locked):
        # The plan-week checkout is the conservative weekly grocery cost (spec 6.1).
        by_cat["groceries"] = ExpenseInput(
            category="groceries",
            status=ExpenseStatus.estimated,
            amount_cents=food_plan_weekly_cents,
            period=Period.weekly,
        )

    current = by_cat.get("housing")
    if current is None or not current.locked:
        if housing.mode == "existing" and housing.current_rent_cents is not None:
            by_cat["housing"] = ExpenseInput(
                category="housing",
                status=ExpenseStatus.fixed,
                amount_cents=housing.current_rent_cents,
                locked=True,
            )
        elif housing.mode == "search" and housing.max_rent_cents is not None:
            # Until a home is chosen, plan around the most the student said they would pay.
            by_cat["housing"] = ExpenseInput(
                category="housing",
                status=ExpenseStatus.estimated,
                amount_cents=housing.max_rent_cents,
            )

    wf = by_cat.get("weekend_food")
    if (wf is None or not wf.locked) and diet.weekend_food_allowance_cents is not None:
        by_cat["weekend_food"] = ExpenseInput(
            category="weekend_food",
            status=ExpenseStatus.estimated,
            amount_cents=diet.weekend_food_allowance_cents,
            period=Period.weekly,
        )
    return list(by_cat.values())


def load_campus_defaults(
    db: Session, university_id: uuid.UUID, meals_per_day: int | None = None
) -> tuple[dict[str, CampusDefault], list[dict[str, str | bool | None]]]:
    """Campus estimates per category. The grocery estimate assumes 3 meals a day and is scaled
    to the student's meals per day until a real meal plan replaces it."""
    rows = db.execute(
        select(CampusCostDefault, SourceRegistry)
        .join(SourceRegistry, SourceRegistry.id == CampusCostDefault.source_id)
        .where(CampusCostDefault.university_id == university_id, SourceRegistry.enabled.is_(True))
    ).all()
    defaults: dict[str, CampusDefault] = {}
    sources: dict[str, dict[str, str | bool | None]] = {}
    for d, src in rows:
        label = "synthetic demo estimate" if src.is_fixture else "UTD typical estimate"
        low, typical, high = d.low_cents, d.typical_cents, d.high_cents
        if d.category == "groceries" and meals_per_day and meals_per_day != 3:
            low, typical, high = (round(v * meals_per_day / 3) for v in (low, typical, high))
            label = f"{label} for {meals_per_day} meals a day"
        defaults[d.category] = CampusDefault(low, high, label, typical)
        sources[str(src.id)] = {
            "id": str(src.id),
            "label": src.label,
            "kind": src.kind,
            "is_fixture": src.is_fixture,
            "observed_at": d.observed_at.date().isoformat(),
            "url": src.url,
        }
    return defaults, list(sources.values())


def budget_for(
    db: Session,
    university_id: uuid.UUID,
    budget: BudgetSection,
    housing: HousingSection,
    diet: DietSection,
    expenses: list[ExpenseInput],
    user_id: uuid.UUID | None = None,
) -> tuple[BudgetResult, list[dict[str, str | bool | None]]]:
    assert budget.monthly_budget_cents is not None
    defaults, sources = load_campus_defaults(db, university_id, diet.meals_per_day)
    plan_weekly = selected_food_plan_checkout(db, user_id) if user_id else None
    inputs = BudgetInputs(
        monthly_budget_cents=budget.monthly_budget_cents,
        scope=budget.scope,
        savings_target_cents=budget.savings_target_cents,
        expenses=derive_expenses(housing, diet, expenses, plan_weekly),
        utilities_included_in_rent=(
            None if housing.utilities_included == "unknown" else housing.utilities_included == "yes"
        ),
        accept_midpoint_risk=budget.accept_midpoint_risk,
        upfront=UpfrontInputs(
            upfront_cash_cents=budget.upfront_cash_cents,
            deposit_cents=budget.deposit_cents,
            move_in_fees_cents=budget.move_in_fees_cents,
            first_month_rent_due_upfront=budget.first_month_rent_due_upfront,
        ),
    )
    result = compute_budget(inputs, defaults)
    grocery_locked = any(e.category == "groceries" and e.locked for e in expenses)
    if plan_weekly is not None and not grocery_locked:
        result.assumptions.append(
            f"Groceries use your chosen meal plan's weekly checkout (${plan_weekly / 100:,.2f}), "
            "converted with 52 weeks / 12 months. This is conservative: leftovers often carry "
            "over to the next week."
        )
    return result, sources


def selected_food_plan_checkout(db: Session, user_id: uuid.UUID) -> int | None:
    plan = db.scalar(
        select(FoodPlan).where(
            FoodPlan.user_id == user_id,
            FoodPlan.selected.is_(True),
            FoodPlan.status == "feasible",
        )
    )
    if plan is None:
        return None
    checkout = (plan.result or {}).get("checkout_cents")
    return int(checkout) if checkout is not None else None


def chosen_budget_plan(db: Session, user_id: uuid.UUID) -> BudgetPlan | None:
    """The plan the student picked with "Use this plan in my budget", if it still exists."""
    profile = db.get(Profile, user_id)
    raw = ((profile.preferences or {}) if profile else {}).get("chosen_plan_id")
    if not raw:
        return None
    plan = db.get(BudgetPlan, uuid.UUID(raw))
    return plan if plan is not None and plan.user_id == user_id else None


def budget_with_choice(
    db: Session,
    university_id: uuid.UUID,
    budget: BudgetSection,
    housing: HousingSection,
    diet: DietSection,
    expenses: list[ExpenseInput],
    user_id: uuid.UUID,
) -> tuple[BudgetResult, list[dict[str, str | bool | None]], dict[str, str] | None]:
    """The dashboard budget. A chosen plan's home replaces the "maximum rent" placeholder.

    Groceries already follow the chosen plan's meal plan (it is the selected meal plan), so the
    dashboard and the plan use the same numbers. Everything still goes through one engine.
    """
    from app.services import plan_builder as pb  # local import: plan_builder imports this module

    chosen = chosen_budget_plan(db, user_id)
    info = (
        None
        if chosen is None
        else {"id": str(chosen.id), "mode": chosen.mode, "home": str(chosen.housing.get("label"))}
    )
    if chosen is None or housing.mode != "search" or chosen.housing.get("kind") != "listing":
        result, sources = budget_for(db, university_id, budget, housing, diet, expenses, user_id)
        return result, sources, info
    snap = pb.ProfileSnapshot(university_id, 0, budget, housing, diet, expenses)
    home = pb.HousingChoice(**chosen.housing)
    weekly = selected_food_plan_checkout(db, user_id)
    result, sources, notes = pb.plan_budget(db, snap, home, weekly)
    result.assumptions = [
        f"Housing uses {home.label} from the plan you chose.",
        *notes,
        *result.assumptions,
    ]
    if weekly is not None:
        result.assumptions.append(
            f"Groceries use your chosen meal plan's weekly checkout (${weekly / 100:,.2f}), "
            "converted with 52 weeks / 12 months."
        )
    return result, sources, info
