"""API v1 for Phase 5: plan jobs, three plan alternatives, history and meal replacement."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, tuple_, update
from sqlalchemy.orm import Session

from app.api.v1.food import _plan_out as food_plan_out
from app.errors import ApiError
from app.models import BudgetPlan, FoodPlan, PlanJob, Profile
from app.security.auth import CurrentUser, DbSession
from app.services import plan_builder as pb
from app.workers import handlers as _handlers  # noqa: F401  (registers job kinds)
from app.workers import jobs

router = APIRouter(prefix="/api/v1")

MAX_PAGE = 100
PLAN_KINDS = ("budget_plans", "replace_meal")


class LocksIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    housing_listing_id: uuid.UUID | None = None
    grocery_weekly_cap_cents: int | None = Field(default=None, ge=0, le=200_000)


class PlansIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile_version: int | None = None
    locks: LocksIn = Field(default_factory=LocksIn)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=100)


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _job_out(db: Session, job: PlanJob) -> dict[str, Any]:
    plan_ids = list(job.result.get("plan_ids", []))
    return {
        "id": str(job.id),
        "kind": job.kind,
        "status": job.status,
        "stage": job.stage,
        "progress": job.progress,
        "plan_ids": plan_ids,
        "food_plan_id": job.result.get("food_plan_id") or job.payload.get("food_plan_id"),
        "error": None
        if job.error_code is None or job.status not in ("failed", "cancelled")
        else {"code": job.error_code, "message": job.error_message},
        "reason_codes": job.result.get("reason_codes", []),
        "reason_messages": job.result.get("reason_messages", []),
        "minimum_known_cost_cents": job.result.get("minimum_known_cost_cents"),
        "shortfall_cents": job.result.get("shortfall_cents"),
        "attempts": job.attempts,
        "created_at": _iso(job.created_at),
        "finished_at": _iso(job.finished_at),
        "retryable": job.status in ("failed", "timed_out"),
    }


def _own_job(db: Session, user_id: uuid.UUID, job_id: uuid.UUID) -> PlanJob:
    job = db.get(PlanJob, job_id)
    if job is None or job.user_id != user_id:
        raise ApiError(404, "job_not_found", "This planning job doesn't exist.")
    return job


def _own_plan(db: Session, user_id: uuid.UUID, plan_id: uuid.UUID) -> BudgetPlan:
    plan = db.get(BudgetPlan, plan_id)
    if plan is None or plan.user_id != user_id:
        raise ApiError(404, "plan_not_found", "This plan doesn't exist.")
    return plan


def _summary(plan: BudgetPlan) -> dict[str, Any]:
    t = plan.totals
    return {
        "id": str(plan.id),
        "mode": plan.mode,
        "also_modes": plan.also_modes,
        "status": plan.status,
        "provisional": t.get("provisional", False),
        "monthly_budget_cents": t.get("monthly_budget_cents"),
        "expense_total_cents": t.get("expense_total_cents"),
        "surplus_cents": t.get("surplus_cents"),
        "after_savings_cents": t.get("after_savings_cents"),
        "savings_target_cents": t.get("savings_target_cents"),
        "over_budget_cents": t.get("over_budget_cents"),
        "savings_gap_cents": t.get("savings_gap_cents"),
        "food_weekly_checkout_cents": t.get("food_weekly_checkout_cents"),
        "housing": {
            "kind": plan.housing.get("kind"),
            "label": plan.housing.get("label"),
            "rent_cents": plan.housing.get("rent_cents"),
            "property_id": plan.housing.get("property_id"),
        },
        "demo_data": t.get("demo_data", False),
        "replaced_from_id": str(plan.replaced_from_id) if plan.replaced_from_id else None,
        "created_at": _iso(plan.created_at),
        "key_assumptions": plan.assumptions.get("assumptions", [])[:3],
    }


@router.post("/plans", status_code=202)
def create_plans(body: PlansIn, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    snap = pb.snapshot_profile(db, user.id)
    if body.profile_version is not None and body.profile_version != snap.version:
        raise ApiError(
            409,
            "profile_changed",
            "Your answers changed since this page loaded. Reload and try again.",
            retryable=True,
        )
    locks = pb.Locks(
        housing_listing_id=str(body.locks.housing_listing_id)
        if body.locks.housing_listing_id
        else None,
        grocery_weekly_cap_cents=body.locks.grocery_weekly_cap_cents,
    )
    if snap.housing.mode == "existing" and locks.housing_listing_id:
        raise ApiError(
            422,
            "validation_error",
            "You're already housed, so there's no listing to lock.",
            {"locks.housing_listing_id": "Remove the locked listing."},
        )
    job, created = jobs.enqueue(
        db,
        kind="budget_plans",
        user_id=user.id,
        payload={
            "profile": snap.to_dict(),
            "locks": {
                "housing_listing_id": locks.housing_listing_id,
                "grocery_weekly_cap_cents": locks.grocery_weekly_cap_cents,
            },
        },
        idempotency_key=body.idempotency_key,
        profile_version=snap.version,
        max_attempts=2,
    )
    db.commit()
    return {"job_id": str(job.id), "status": job.status, "created": created}


@router.get("/plan-jobs/{job_id}")
def get_job(job_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    return _job_out(db, _own_job(db, user.id, job_id))


@router.post("/plan-jobs/{job_id}/cancel")
def cancel_job(job_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    job = _own_job(db, user.id, job_id)
    jobs.request_cancel(db, job)
    db.commit()
    return _job_out(db, job)


@router.get("/plans")
def list_plans(
    user: CurrentUser,
    db: DbSession,
    cursor: str | None = None,
    limit: int = Query(default=20, ge=1, le=MAX_PAGE),
) -> dict[str, Any]:
    """Your plan runs, newest first, each with its plan alternatives."""
    q = select(PlanJob).where(PlanJob.user_id == user.id, PlanJob.kind.in_(PLAN_KINDS))
    if cursor:
        ts, _, last = cursor.partition("|")
        try:
            q = q.where(
                tuple_(PlanJob.created_at, PlanJob.id)
                < (datetime.fromisoformat(ts), uuid.UUID(last))
            )
        except ValueError as exc:
            raise ApiError(400, "bad_cursor", "This page link is invalid.") from exc
    rows = db.scalars(
        q.order_by(PlanJob.created_at.desc(), PlanJob.id.desc()).limit(limit + 1)
    ).all()
    page = rows[:limit]
    ids = [j.id for j in page]
    plans: dict[uuid.UUID, list[BudgetPlan]] = {}
    if ids:
        for p in db.scalars(
            select(BudgetPlan).where(BudgetPlan.job_id.in_(ids)).order_by(BudgetPlan.created_at)
        ):
            plans.setdefault(p.job_id, []).append(p)
    order = {m: i for i, m in enumerate(pb.MODES)}
    items = []
    for j in page:
        out = _job_out(db, j)
        out["plans"] = [
            _summary(p) for p in sorted(plans.get(j.id, []), key=lambda p: order[p.mode])
        ]
        items.append(out)
    last_row = page[-1] if len(rows) > limit else None
    return {
        "items": items,
        "next_cursor": f"{last_row.created_at.isoformat()}|{last_row.id}" if last_row else None,
    }


@router.get("/plans/{plan_id}")
def get_plan(plan_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    plan = _own_plan(db, user.id, plan_id)
    profile = db.get(Profile, user.id)
    chosen_id = ((profile.preferences or {}) if profile else {}).get("chosen_plan_id")
    food = db.get(FoodPlan, plan.food_plan_id) if plan.food_plan_id else None
    food_out = food_plan_out(db, food) if food else None
    siblings = db.scalars(
        select(BudgetPlan).where(BudgetPlan.job_id == plan.job_id, BudgetPlan.id != plan.id)
    ).all()
    t = plan.totals
    snap = plan.inputs.get("profile", {})
    result = (food_out or {}).get("result") or {}
    return {
        **_summary(plan),
        "currency": "USD",
        "plan_days": result.get("plan_days") or snap.get("diet", {}).get("plan_days"),
        "upfront": t.get("upfront"),
        "segments": t.get("segments", []),
        "provisional_reasons": t.get("provisional_reasons", []),
        "lines": plan.expenses.get("lines", []),
        "housing": plan.housing,
        "food_plan": food_out,
        "meal_plan": result.get("meals", []),
        "shopping_list": result.get("shopping", []),
        "assumptions": plan.assumptions.get("assumptions", []),
        "warnings": plan.assumptions.get("warnings", []),
        "sources": plan.assumptions.get("sources", []),
        "locks": plan.inputs.get("locks", {}),
        "profile_version": snap.get("version"),
        "source_snapshot_id": str(plan.job_id),
        "price_observation_ids": plan.inputs.get("price_observation_ids", []),
        "algorithm_version": plan.algorithm_version,
        "other_plans": [_summary(s) for s in siblings],
        "label": "Estimate. Verify costs, availability and lease rules.",
        "chosen": chosen_id == str(plan.id),
    }


@router.get("/plans/{plan_id}/alternatives")
def plan_alternatives(
    plan_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    day: int = Query(ge=1, le=7),
    slot: int = Query(ge=1, le=5),
) -> dict[str, Any]:
    plan = _own_plan(db, user.id, plan_id)
    food = db.get(FoodPlan, plan.food_plan_id) if plan.food_plan_id else None
    if food is None:
        raise ApiError(409, "no_meal_plan", "This plan has no meal plan to change.")
    return {
        "day": day,
        "slot": slot,
        "current_checkout_cents": food.result.get("checkout_cents"),
        "items": pb.food_alternatives(db, food, day, slot),
        "label": "Estimate. Verify at checkout.",
    }


class ReplaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day: int = Field(ge=1, le=7)
    slot: int = Field(ge=1, le=5)
    selected_recipe_id: uuid.UUID
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=100)


@router.post("/plans/{plan_id}/replace-meal", status_code=202)
def replace_meal(
    plan_id: uuid.UUID, body: ReplaceIn, user: CurrentUser, db: DbSession
) -> dict[str, Any]:
    plan = _own_plan(db, user.id, plan_id)
    if plan.food_plan_id is None:
        raise ApiError(409, "no_meal_plan", "This plan has no meal plan to change.")
    job, created = jobs.enqueue(
        db,
        kind="replace_meal",
        user_id=user.id,
        payload={
            "plan_id": str(plan.id),
            "day": body.day,
            "slot": body.slot,
            "recipe_id": str(body.selected_recipe_id),
        },
        idempotency_key=body.idempotency_key,
        max_attempts=2,
    )
    db.commit()
    return {"job_id": str(job.id), "status": job.status, "created": created}


@router.post("/plans/{plan_id}/choose")
def choose_plan(plan_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    """Use this plan in the budget: its home on the dashboard and its meals on the meals page."""
    plan = _own_plan(db, user.id, plan_id)
    profile = db.get(Profile, user.id)
    if profile is None:
        raise ApiError(404, "profile_not_found", "Fill in your answers first.")
    profile.preferences = {**(profile.preferences or {}), "chosen_plan_id": str(plan.id)}
    db.execute(update(FoodPlan).where(FoodPlan.user_id == user.id).values(selected=False))
    if plan.food_plan_id is not None:
        food = db.get(FoodPlan, plan.food_plan_id)
        if food is not None and food.status == "feasible":
            food.selected = True
    db.commit()
    return {"chosen_plan_id": str(plan.id)}
