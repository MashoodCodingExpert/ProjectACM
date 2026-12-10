"""Onboarding questionnaire contract (spec section 3). Typed fields only; no free-text money."""

from __future__ import annotations

import uuid
from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.budget import (
    MAX_EXPENSE_CENTS,
    MAX_MONTHLY_CENTS,
    BudgetResult,
    BudgetScope,
    ExpenseInput,
)

# Reviewed general-adult planning limits. Outside these, the app asks the user to seek
# professional guidance rather than generating a plan.
MIN_CALORIES = 1_400
MAX_CALORIES = 4_000
MAX_PROTEIN_G = 250

STEP_KEYS = ("budget", "housing", "diet", "living_costs")


class TransportMode(StrEnum):
    walk = "walk"
    bike = "bike"
    transit = "transit"
    car = "car"
    rideshare = "rideshare"


class RoomType(StrEnum):
    private_bedroom = "private_bedroom"
    shared_bedroom = "shared_bedroom"


class DietaryRule(StrEnum):
    halal = "halal"
    kosher = "kosher"
    vegetarian = "vegetarian"
    vegan = "vegan"


class Allergen(StrEnum):
    peanut = "peanut"
    tree_nut = "tree_nut"
    milk = "milk"
    egg = "egg"
    wheat = "wheat"
    soy = "soy"
    fish = "fish"
    shellfish = "shellfish"
    sesame = "sesame"


class Appliance(StrEnum):
    stove = "stove"
    oven = "oven"
    microwave = "microwave"
    rice_cooker = "rice_cooker"
    air_fryer = "air_fryer"
    fridge = "fridge"
    freezer = "freezer"


class BudgetSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    monthly_budget_cents: int | None = Field(default=None, gt=0, le=MAX_MONTHLY_CENTS)
    scope: BudgetScope = BudgetScope.living_only
    savings_target_cents: int | None = Field(default=None, ge=0, le=MAX_MONTHLY_CENTS)
    upfront_cash_cents: int | None = Field(default=None, ge=0, le=MAX_MONTHLY_CENTS * 12)
    deposit_cents: int | None = Field(default=None, ge=0, le=MAX_EXPENSE_CENTS)
    move_in_fees_cents: int | None = Field(default=None, ge=0, le=MAX_EXPENSE_CENTS)
    first_month_rent_due_upfront: bool = False
    accept_midpoint_risk: bool = False

    @model_validator(mode="after")
    def _savings_below_budget(self) -> BudgetSection:
        if (
            self.monthly_budget_cents is not None
            and self.savings_target_cents is not None
            and self.savings_target_cents >= self.monthly_budget_cents
        ):
            raise ValueError(
                "Your savings target is as large as your whole budget. Lower the savings target."
            )
        return self


class HousingSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["existing", "search"] | None = None
    current_rent_cents: int | None = Field(default=None, ge=0, le=MAX_EXPENSE_CENTS)
    utilities_included: Literal["yes", "no", "unknown"] = "unknown"
    max_rent_cents: int | None = Field(default=None, gt=0, le=MAX_EXPENSE_CENTS)
    room_types: list[RoomType] = Field(default_factory=list)
    max_occupants: int | None = Field(default=None, ge=1, le=8)
    max_commute_minutes: int | None = Field(default=None, ge=5, le=120)
    transport_modes: list[TransportMode] = Field(default_factory=list)
    move_in_date: date | None = None

    @model_validator(mode="after")
    def _mode_fields(self) -> HousingSection:
        if self.mode == "existing" and self.current_rent_cents is None:
            raise ValueError("Enter your current rent, or choose to search for housing.")
        return self


class DietSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adult_confirmed: bool = False
    plan_days: int = Field(default=5, ge=1, le=7)
    meals_per_day: int = Field(default=3, ge=2, le=5)
    snacks: bool = False
    dietary_rules: list[DietaryRule] = Field(default_factory=list)
    allergies: list[Allergen] = Field(default_factory=list)
    disliked_ingredients: list[str] = Field(default_factory=list, max_length=30)
    cuisine_tags: list[str] = Field(default_factory=list, max_length=20)
    use_general_targets: bool = False
    calorie_target: int | None = Field(default=None, ge=MIN_CALORIES, le=MAX_CALORIES)
    protein_target_g: int | None = Field(default=None, ge=0, le=MAX_PROTEIN_G)
    max_cooking_minutes: int | None = Field(default=None, ge=5, le=180)
    appliances: list[Appliance] = Field(default_factory=list)
    repeat_tolerance: Literal["low", "medium", "high"] = "medium"
    weekend_food_allowance_cents: int | None = Field(default=None, ge=0, le=MAX_EXPENSE_CENTS)

    @field_validator("disliked_ingredients", "cuisine_tags")
    @classmethod
    def _short_tags(cls, v: list[str]) -> list[str]:
        cleaned = [t.strip() for t in v if t.strip()]
        if any(len(t) > 50 for t in cleaned):
            raise ValueError("Keep each entry under 50 characters.")
        return cleaned

    @model_validator(mode="after")
    def _compat(self) -> DietSection:
        if (
            DietaryRule.vegan in self.dietary_rules
            and Allergen.soy in self.allergies
            and (Allergen.peanut in self.allergies and Allergen.tree_nut in self.allergies)
        ):
            raise ValueError(
                "A vegan plan without soy, peanuts or tree nuts leaves very few protein options. "
                "Remove one restriction or contact a dietitian."
            )
        return self


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int | None = Field(
        default=None, description="Version you last read; omit only when creating the profile."
    )
    university_id: uuid.UUID
    budget: BudgetSection = Field(default_factory=BudgetSection)
    housing: HousingSection = Field(default_factory=HousingSection)
    diet: DietSection = Field(default_factory=DietSection)
    expenses: list[ExpenseInput] = Field(default_factory=list)
    completed_steps: list[Literal["budget", "housing", "diet", "living_costs"]] = Field(
        default_factory=list
    )


class ProfileOut(BaseModel):
    version: int
    university_id: uuid.UUID
    budget: BudgetSection
    housing: HousingSection
    diet: DietSection
    expenses: list[ExpenseInput]
    completed_steps: list[str]


class BudgetPreviewIn(BaseModel):
    """Unsaved wizard state, used for the live Budget Bar. Same shape as ProfileIn."""

    model_config = ConfigDict(extra="forbid")

    university_id: uuid.UUID
    budget: BudgetSection
    housing: HousingSection = Field(default_factory=HousingSection)
    diet: DietSection = Field(default_factory=DietSection)
    expenses: list[ExpenseInput] = Field(default_factory=list)


class BudgetResponse(BaseModel):
    result: BudgetResult
    sources: list[dict[str, str | bool | None]]
    # The plan the student chose on the plans page, when it shapes these numbers.
    chosen_plan: dict[str, str] | None = None
