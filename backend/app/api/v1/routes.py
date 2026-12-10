"""API v1 routes for Milestone 1: session, registry, profile, budget, account, admin sources."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ApiError
from app.models import (
    CampusCostDefault,
    ExpenseInputRow,
    Profile,
    SourceRegistry,
    University,
    User,
)
from app.schemas.budget import ExpenseInput
from app.schemas.profile import (
    BudgetPreviewIn,
    BudgetResponse,
    BudgetSection,
    DietSection,
    HousingSection,
    ProfileIn,
    ProfileOut,
)
from app.security.auth import CurrentUser, DbSession, issue_token
from app.services.budget_engine import UnknownCategoryError
from app.services.expense_categories import CATEGORIES
from app.services.profile_budget import budget_with_choice

router = APIRouter(prefix="/api/v1")


# ------------------------------------------------------------------ session


class SessionOut(BaseModel):
    token: str
    user_id: uuid.UUID
    role: str


@router.post("/auth/session", response_model=SessionOut, status_code=201)
def start_session(db: DbSession) -> SessionOut:
    """Create a private student account with no email or name, and return its token."""
    user = User(auth_subject=f"anon:{uuid.uuid4()}", role="student")
    db.add(user)
    db.commit()
    return SessionOut(token=issue_token(user), user_id=user.id, role=user.role)


class MeOut(BaseModel):
    user_id: uuid.UUID
    role: str
    demo_mode: bool


@router.get("/me", response_model=MeOut)
def me(user: CurrentUser) -> MeOut:
    return MeOut(user_id=user.id, role=user.role, demo_mode=get_settings().demo_mode)


# ------------------------------------------------------------------ registry


def _university_or_404(db: Session, university_id: uuid.UUID) -> University:
    uni = db.get(University, university_id)
    if uni is None or not uni.active:
        raise ApiError(
            404,
            "unsupported_university",
            "This campus is not supported yet. UT Dallas is the only campus in this release.",
            {"university_id": "Choose UT Dallas."},
        )
    return uni


@router.get("/universities")
def list_universities(db: DbSession) -> dict[str, Any]:
    unis = db.scalars(select(University).where(University.active.is_(True))).all()
    out = []
    for u in unis:
        latest = db.scalar(
            select(func.max(CampusCostDefault.observed_at)).where(
                CampusCostDefault.university_id == u.id
            )
        )
        fixture = db.scalar(
            select(func.bool_or(SourceRegistry.is_fixture))
            .join(CampusCostDefault, CampusCostDefault.source_id == SourceRegistry.id)
            .where(CampusCostDefault.university_id == u.id)
        )
        out.append(
            {
                "id": str(u.id),
                "slug": u.slug,
                "name": u.name,
                "city": u.city,
                "state": u.state,
                "timezone": u.timezone,
                "anchor_verified": u.anchor_verified,
                "data_freshness": {
                    "cost_estimates_updated_at": latest.isoformat() if latest else None,
                    "uses_demo_data": bool(fixture),
                },
            }
        )
    return {"items": out, "demo_mode": get_settings().demo_mode}


@router.get("/universities/{university_id}/cost-defaults")
def cost_defaults(university_id: uuid.UUID, db: DbSession) -> dict[str, Any]:
    _university_or_404(db, university_id)
    rows = db.execute(
        select(CampusCostDefault, SourceRegistry)
        .join(SourceRegistry, SourceRegistry.id == CampusCostDefault.source_id)
        .where(CampusCostDefault.university_id == university_id, SourceRegistry.enabled.is_(True))
    ).all()
    return {
        "items": [
            {
                "category": d.category,
                "low_cents": d.low_cents,
                "typical_cents": d.typical_cents,
                "high_cents": d.high_cents,
                "observed_at": d.observed_at.date().isoformat(),
                "source_label": s.label,
                "is_fixture": s.is_fixture,
                "note": d.note,
            }
            for d, s in rows
        ]
    }


@router.get("/expense-categories")
def expense_categories() -> dict[str, Any]:
    return {
        "items": [
            {
                "key": c.key,
                "label": c.label,
                "group": c.group.value,
                "scope": c.scope.value,
                "default_period": c.default_period,
                "fixed_obligation": c.fixed_obligation,
            }
            for c in CATEGORIES
        ]
    }


# ------------------------------------------------------------------ profile


def _expense_rows_to_inputs(rows: list[ExpenseInputRow]) -> list[ExpenseInput]:
    return [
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


def _profile_out(db: Session, profile: Profile) -> ProfileOut:
    rows = list(
        db.scalars(
            select(ExpenseInputRow)
            .where(ExpenseInputRow.user_id == profile.user_id)
            .order_by(ExpenseInputRow.category)
        )
    )
    prefs = profile.preferences or {}
    budget = BudgetSection.model_validate(
        {
            **prefs.get("budget", {}),
            "monthly_budget_cents": profile.monthly_budget_cents,
            "scope": profile.scope,
            "savings_target_cents": profile.savings_target_cents,
        }
    )
    return ProfileOut(
        version=profile.version,
        university_id=profile.university_id,
        budget=budget,
        housing=HousingSection.model_validate(prefs.get("housing", {})),
        diet=DietSection.model_validate(prefs.get("diet", {})),
        expenses=_expense_rows_to_inputs(rows),
        completed_steps=list(profile.completed_steps or []),
    )


@router.get("/profile", response_model=ProfileOut)
def get_profile(user: CurrentUser, db: DbSession) -> ProfileOut:
    profile = db.get(Profile, user.id)
    if profile is None:
        raise ApiError(404, "profile_not_found", "You haven't started your plan yet.")
    return _profile_out(db, profile)


def _validate_categories(expenses: list[ExpenseInput]) -> None:
    known = {c.key for c in CATEGORIES}
    bad = [e.category for e in expenses if e.category not in known]
    if bad:
        raise ApiError(
            422,
            "validation_error",
            "Some answers need fixing.",
            {f"expenses.{b}": "Unknown expense category." for b in bad},
        )


@router.put("/profile", response_model=ProfileOut)
def put_profile(body: ProfileIn, user: CurrentUser, db: DbSession) -> ProfileOut:
    _university_or_404(db, body.university_id)
    _validate_categories(body.expenses)
    seen: set[str] = set()
    for e in body.expenses:
        if e.category in seen:
            raise ApiError(
                422,
                "validation_error",
                "Some answers need fixing.",
                {f"expenses.{e.category}": "This expense appears twice."},
            )
        seen.add(e.category)

    profile = db.get(Profile, user.id, with_for_update=True)
    if profile is None:
        if body.expected_version not in (None, 0):
            raise ApiError(409, "version_conflict", "Your plan changed elsewhere. Reload it.")
        profile = Profile(user_id=user.id, university_id=body.university_id, version=0)
        db.add(profile)
    elif body.expected_version != profile.version:
        raise ApiError(
            409,
            "version_conflict",
            "Your answers were changed in another tab. Reload to see the latest version.",
            retryable=False,
        )

    budget_extra = body.budget.model_dump(
        mode="json", exclude={"monthly_budget_cents", "scope", "savings_target_cents"}
    )
    profile.university_id = body.university_id
    profile.monthly_budget_cents = body.budget.monthly_budget_cents
    profile.scope = body.budget.scope.value
    profile.savings_target_cents = body.budget.savings_target_cents
    kept = {k: v for k, v in (profile.preferences or {}).items() if k == "chosen_plan_id"}
    profile.preferences = {
        **kept,
        "budget": budget_extra,
        "housing": body.housing.model_dump(mode="json"),
        "diet": body.diet.model_dump(mode="json"),
    }
    profile.completed_steps = list(dict.fromkeys(body.completed_steps))
    profile.version = (profile.version or 0) + 1

    db.execute(delete(ExpenseInputRow).where(ExpenseInputRow.user_id == user.id))
    for e in body.expenses:
        db.add(
            ExpenseInputRow(
                user_id=user.id,
                category=e.category,
                status=e.status.value,
                amount_cents=e.amount_cents,
                lower_cents=e.lower_cents,
                upper_cents=e.upper_cents,
                period=e.period.value,
                locked=e.locked,
                source=e.source.value,
            )
        )
    db.commit()
    return _profile_out(db, profile)


# ------------------------------------------------------------------ budget


def _need_budget(budget: BudgetSection) -> None:
    if budget.monthly_budget_cents is None:
        raise ApiError(
            422,
            "validation_error",
            "Enter your monthly budget first.",
            {"budget.monthly_budget_cents": "Enter how much you have to spend each month."},
        )


@router.post("/budget/preview", response_model=BudgetResponse)
def budget_preview(body: BudgetPreviewIn, user: CurrentUser, db: DbSession) -> BudgetResponse:
    """Live Budget Bar: computes from unsaved wizard answers. Stores nothing."""
    _university_or_404(db, body.university_id)
    _need_budget(body.budget)
    _validate_categories(body.expenses)
    try:
        result, sources, chosen = budget_with_choice(
            db, body.university_id, body.budget, body.housing, body.diet, body.expenses, user.id
        )
    except (UnknownCategoryError, ValueError) as exc:
        raise ApiError(422, "validation_error", str(exc)) from exc
    return BudgetResponse(result=result, sources=sources, chosen_plan=chosen)


@router.get("/budget", response_model=BudgetResponse)
def saved_budget(user: CurrentUser, db: DbSession) -> BudgetResponse:
    profile = db.get(Profile, user.id)
    if profile is None:
        raise ApiError(404, "profile_not_found", "You haven't started your plan yet.")
    p = _profile_out(db, profile)
    _need_budget(p.budget)
    result, sources, chosen = budget_with_choice(
        db, p.university_id, p.budget, p.housing, p.diet, p.expenses, user.id
    )
    return BudgetResponse(result=result, sources=sources, chosen_plan=chosen)


# ------------------------------------------------------------------ account


@router.delete("/account", status_code=204)
def delete_account(user: CurrentUser, db: DbSession) -> Response:
    """Delete the user and everything tied to them (profile and expense rows cascade)."""
    from app.api.v1.housing import remove_user_housing_data

    remove_user_housing_data(db, user.id)
    db.execute(delete(User).where(User.id == user.id))
    db.commit()
    return Response(status_code=204)
