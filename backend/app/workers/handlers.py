"""Job handlers: meal plans, three-plan budget runs and meal replacement.

Importing this module registers every job kind with the worker.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ApiError
from app.models import BudgetPlan, FoodPlan, PlanJob, Store
from app.services import meal_solver as ms
from app.services import plan_builder as pb
from app.services.food_catalog import build_catalog
from app.services.food_requests import thaw_request
from app.workers.jobs import JobContext, JobFailedError, Outcome, register


def _food_job_failed(db: Session, job: PlanJob, status: str) -> None:
    plan_id = job.payload.get("food_plan_id")
    if plan_id:
        plan = db.get(FoodPlan, uuid.UUID(plan_id))
        if plan is not None and plan.status in ("queued", "running"):
            plan.status = "failed"
            plan.result = {
                "status": "failed",
                "reason_codes": ["cancelled" if status == "cancelled" else "internal_error"],
            }


def _catalog_for(db: Session, plan: FoodPlan) -> ms.Catalog:
    store = db.get(Store, uuid.UUID(plan.inputs["store_id"]))
    if store is None:
        raise JobFailedError("store_missing", "The store for this plan is no longer available.")
    return build_catalog(db, store, user_id=plan.user_id, allow_fixture=get_settings().demo_mode)


@register("food_plan", on_final_failure=_food_job_failed)
def run_food_plan(db: Session, ctx: JobContext) -> Outcome:
    """Solve one meal plan, or apply a meal replacement, into an existing FoodPlan row."""
    plan = db.get(FoodPlan, uuid.UUID(ctx.payload["food_plan_id"]))
    if plan is None:
        raise JobFailedError("plan_missing", "The meal plan was deleted.")
    plan.status = "running"
    db.commit()
    ctx.stage("Checking prices", 10)
    catalog = _catalog_for(db, plan)
    req = thaw_request(plan.inputs["request"])
    replace = plan.inputs.get("replace")
    if replace:
        ctx.stage("Updating your groceries", 50)
        base = db.get(FoodPlan, uuid.UUID(replace["base_plan_id"]))
        if base is None:
            raise JobFailedError("plan_missing", "The original meal plan was deleted.")
        result = ms.replace_meal(
            catalog,
            req,
            ms.meals_from_result(base.result),
            int(replace["day"]) - 1,
            int(replace["slot"]) - 1,
            str(replace["recipe_id"]),
        )
    else:
        ctx.stage("Choosing meals", 30)
        result = ms.solve_food_plan(catalog, req)
    ctx.stage("Validating totals", 90)
    plan.result = result.to_dict()
    plan.status = result.status
    plan.price_observation_ids = sorted({s["price_observation_id"] for s in result.shopping})
    if replace and result.status == "feasible" and replace.get("carry_selection"):
        db.execute(update(FoodPlan).where(FoodPlan.user_id == plan.user_id).values(selected=False))
        plan.selected = True
    status = {"feasible": "succeeded", "timed_out": "timed_out"}.get(result.status, "infeasible")
    return Outcome(status, {"food_plan_id": str(plan.id), "plan_status": result.status})


def _plan_job_failed(db: Session, job: PlanJob, status: str) -> None:
    """Nothing to clean up: budget plans are written only when a run succeeds."""


@register("budget_plans", on_final_failure=_plan_job_failed)
def run_budget_plans(db: Session, ctx: JobContext) -> Outcome:
    assert ctx.user_id is not None
    snap = pb.ProfileSnapshot.from_dict(ctx.payload["profile"])
    locks = pb.Locks.from_dict(ctx.payload.get("locks"))
    ctx.stage("Ranking homes", 10)
    try:
        homes, notes = pb.housing_for_modes(db, snap, locks)
    except ApiError as exc:
        raise JobFailedError(exc.code, exc.message) from exc
    ctx.stage("Checking prices", 20)
    setup = pb.food_setup(db, ctx.user_id, snap, locks)

    picks: list[tuple[str, pb.HousingChoice, FoodPlan | None]] = []
    for i, mode in enumerate(pb.MODES):
        ctx.stage(f"Choosing meals for the {mode} plan", 25 + i * 20)
        food = None
        if setup.catalog is not None and setup.store_id is not None:
            req = setup.requests[mode]
            result = ms.solve_food_plan(setup.catalog, req)
            food = pb.save_food_plan(
                db,
                ctx.user_id,
                setup.store_id,
                req,
                result,
                snap.version,
                {"origin": "budget_plans"},
            )
        picks.append((mode, homes[mode], food))

    # Every mode's meal plan meets the same hard rules, so the savings plan takes whichever is
    # cheapest at checkout (a time-limited solve can stop on a dearer one).
    feasible = [f for _m, _h, f in picks if f is not None and f.status == "feasible"]
    if feasible:
        thrifty = min(feasible, key=lambda f: (f.result["checkout_cents"], str(f.id)))
        picks[0] = (picks[0][0], picks[0][1], thrifty)

    ctx.stage("Validating totals", 90)
    stored: list[BudgetPlan] = []
    kept: list[tuple[str, pb.HousingChoice, FoodPlan | None]] = []
    for mode, home, food in picks:
        twin = next((k for k in kept if pb.same_plan((k[1], k[2]), (home, food))), None)
        if twin is not None:
            match = next(p for p in stored if p.mode == twin[0])
            match.also_modes = [*match.also_modes, mode]
            continue
        food_note = setup.reason
        if food is not None and food.status != "feasible":
            msgs = food.result.get("reason_messages") or ["The meal planner found no valid plan."]
            food_note = " ".join(msgs)
        plan = pb.store_budget_plan(
            db,
            job_id=ctx.job_id,
            user_id=ctx.user_id,
            mode=mode,
            snap=snap,
            locks=locks,
            housing=home,
            food=food,
            food_note=food_note,
            extra_notes=notes,
        )
        stored.append(plan)
        kept.append((mode, home, food))
    fits = any(p.status != "over_budget" for p in stored)
    summary: dict[str, Any] = {"plan_ids": [str(p.id) for p in stored]}
    if not fits:
        cheapest = min(stored, key=lambda p: p.totals["expense_total_cents"])
        summary["reason_codes"] = ["budget_too_low"]
        summary["minimum_known_cost_cents"] = cheapest.totals["expense_total_cents"]
        summary["shortfall_cents"] = cheapest.totals["over_budget_cents"]
    return Outcome("succeeded" if fits else "infeasible", summary)


@register("replace_meal", on_final_failure=_plan_job_failed)
def run_replace_meal(db: Session, ctx: JobContext) -> Outcome:
    """Swap one meal in a budget plan: new food plan, new budget plan, same home."""
    assert ctx.user_id is not None
    base = db.get(BudgetPlan, uuid.UUID(ctx.payload["plan_id"]))
    if base is None or base.user_id != ctx.user_id or base.food_plan_id is None:
        raise JobFailedError("plan_missing", "This plan has no meal plan to change.")
    base_food = db.get(FoodPlan, base.food_plan_id)
    if base_food is None:
        raise JobFailedError("plan_missing", "This plan's meal plan was deleted.")
    ctx.stage("Checking prices", 20)
    catalog = _catalog_for(db, base_food)
    req = thaw_request(base_food.inputs["request"])
    ctx.stage("Updating your groceries", 50)
    day, slot = int(ctx.payload["day"]), int(ctx.payload["slot"])
    result = ms.replace_meal(
        catalog,
        req,
        ms.meals_from_result(base_food.result),
        day - 1,
        slot - 1,
        str(ctx.payload["recipe_id"]),
    )
    if result.status != "feasible":
        return Outcome(
            "infeasible",
            {"reason_codes": result.reason_codes, "reason_messages": result.reason_messages},
        )
    snap = pb.ProfileSnapshot.from_dict(base.inputs["profile"])
    food = pb.save_food_plan(
        db,
        ctx.user_id,
        uuid.UUID(base_food.inputs["store_id"]),
        req,
        result,
        snap.version,
        {
            "origin": "budget_plans",
            "replace": {"base_plan_id": str(base_food.id), "day": day, "slot": slot},
        },
    )
    ctx.stage("Validating totals", 90)
    home = pb.HousingChoice(**base.housing)
    plan = pb.store_budget_plan(
        db,
        job_id=ctx.job_id,
        user_id=ctx.user_id,
        mode=base.mode,
        snap=snap,
        locks=pb.Locks.from_dict(base.inputs.get("locks")),
        housing=home,
        food=food,
        food_note=None,
        extra_notes=[f"Day {day} meal {slot} was replaced by you."],
        replaced_from_id=base.id,
    )
    return Outcome("succeeded", {"plan_ids": [str(plan.id)]})
