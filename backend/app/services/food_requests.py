"""Turn saved diet answers into a meal-solver request, and store requests as JSON."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ApiError
from app.models import IngredientGroup, PantryItem
from app.schemas.profile import DietSection
from app.services import meal_solver as ms


def request_from_profile(
    db: Session,
    user_id: uuid.UUID,
    diet: DietSection,
    *,
    mode: str,
    weekly_cap_cents: int | None,
) -> ms.FoodRequest:
    if not diet.adult_confirmed:
        raise ApiError(422, "adults_only", "Confirm you're 18 or older in the diet step.")
    if diet.calorie_target is None and not diet.use_general_targets:
        raise ApiError(
            422,
            "targets_required",
            "Enter your calorie target, or accept the general adult reference targets in the "
            "diet step.",
            {"diet.calorie_target": "Enter a target or accept the general reference."},
        )
    now = datetime.now(UTC)
    pantry = []
    for item, g in db.execute(
        select(PantryItem, IngredientGroup)
        .join(IngredientGroup, IngredientGroup.id == PantryItem.ingredient_group_id)
        .where(PantryItem.user_id == user_id)
    ).all():
        if item.expiry_date is not None and item.expiry_date < now:
            continue  # expired pantry food is never planned
        pantry.append((g.key, int(float(item.edible_grams))))
    return ms.FoodRequest(
        plan_days=diet.plan_days,
        meals_per_day=diet.meals_per_day,
        dietary_rules=frozenset(r.value for r in diet.dietary_rules),
        allergies=frozenset(a.value for a in diet.allergies),
        disliked=frozenset(d.lower() for d in diet.disliked_ingredients),
        appliances=frozenset(a.value for a in diet.appliances),
        max_cooking_minutes=diet.max_cooking_minutes,
        calorie_target=diet.calorie_target,
        protein_target_g=diet.protein_target_g,
        use_general_targets=diet.use_general_targets,
        repeat_tolerance=diet.repeat_tolerance,
        weekly_cap_cents=weekly_cap_cents,
        pantry_grams=tuple(sorted(pantry)),
        mode=mode,
        include_unapproved_recipes=get_settings().demo_mode,
        time_limit_s=float(get_settings().solver_timeout_seconds),
    )


def freeze_request(req: ms.FoodRequest) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in req.__dict__.items():
        if isinstance(v, frozenset):
            out[k] = sorted(v)
        elif k == "pantry_grams":
            out[k] = [list(x) for x in v]
        else:
            out[k] = v
    return out


def thaw_request(d: dict[str, Any]) -> ms.FoodRequest:
    out = dict(d)
    for k in ("dietary_rules", "allergies", "disliked", "appliances"):
        out[k] = frozenset(out.get(k, []))
    out["pantry_grams"] = tuple((str(a), int(b)) for a, b in out.get("pantry_grams", []))
    return ms.FoodRequest(**out)
