"""Typed inputs and outputs for the deterministic budget engine (spec sections 3 and 7)."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_MONTHLY_CENTS = 5_000_000  # $50,000 per month: anything above is treated as a typo
MAX_EXPENSE_CENTS = 2_000_000  # $20,000 per month or week for a single expense line


class BudgetScope(StrEnum):
    living_only = "living_only"
    all_expenses = "all_expenses"


class ExpenseStatus(StrEnum):
    fixed = "fixed"  # a known, exact amount (e.g. signed lease rent)
    estimated = "estimated"  # the user's estimate, optionally a lower/upper range
    unknown = "unknown"  # "I don't know" -> stored as null, never as zero
    not_applicable = "not_applicable"  # explicitly $0


class Period(StrEnum):
    monthly = "monthly"
    weekly = "weekly"


class ExpenseSource(StrEnum):
    user = "user"
    campus_default = "campus_default"  # the user accepted a labeled campus estimate


class ExpenseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    status: ExpenseStatus
    amount_cents: int | None = Field(default=None, ge=0, le=MAX_EXPENSE_CENTS)
    lower_cents: int | None = Field(default=None, ge=0, le=MAX_EXPENSE_CENTS)
    upper_cents: int | None = Field(default=None, ge=0, le=MAX_EXPENSE_CENTS)
    period: Period = Period.monthly
    locked: bool = False
    source: ExpenseSource = ExpenseSource.user

    @model_validator(mode="after")
    def _check_status_fields(self) -> ExpenseInput:
        has_range = self.lower_cents is not None or self.upper_cents is not None
        if has_range and (self.lower_cents is None or self.upper_cents is None):
            raise ValueError("Give both a lower and an upper estimate, or neither.")
        if (
            self.lower_cents is not None
            and self.upper_cents is not None
            and self.lower_cents > self.upper_cents
        ):
            raise ValueError("The lower estimate is higher than the upper estimate.")
        if self.status == ExpenseStatus.fixed and self.amount_cents is None:
            raise ValueError('Enter the amount, or choose "I don\'t know".')
        if self.status == ExpenseStatus.fixed and has_range:
            raise ValueError("A fixed amount cannot have an estimate range.")
        if self.status == ExpenseStatus.estimated and self.amount_cents is None and not has_range:
            raise ValueError('Enter an estimate, or choose "I don\'t know".')
        if self.status == ExpenseStatus.unknown and (self.amount_cents is not None or has_range):
            raise ValueError("An unknown expense cannot also have an amount.")
        if self.status == ExpenseStatus.not_applicable and (
            (self.amount_cents not in (None, 0)) or has_range
        ):
            raise ValueError("A not-applicable expense is $0 and cannot have an amount.")
        return self


class UpfrontInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    upfront_cash_cents: int | None = Field(default=None, ge=0, le=MAX_MONTHLY_CENTS * 12)
    deposit_cents: int | None = Field(default=None, ge=0, le=MAX_EXPENSE_CENTS)
    move_in_fees_cents: int | None = Field(default=None, ge=0, le=MAX_EXPENSE_CENTS)
    first_month_rent_due_upfront: bool = False


class BudgetInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    monthly_budget_cents: int = Field(gt=0, le=MAX_MONTHLY_CENTS)
    scope: BudgetScope = BudgetScope.living_only
    savings_target_cents: int | None = Field(default=None, ge=0, le=MAX_MONTHLY_CENTS)
    expenses: list[ExpenseInput] = Field(default_factory=list)
    utilities_included_in_rent: bool | None = None
    accept_midpoint_risk: bool = False
    upfront: UpfrontInputs = Field(default_factory=UpfrontInputs)

    @model_validator(mode="after")
    def _unique_categories(self) -> BudgetInputs:
        seen: set[str] = set()
        for e in self.expenses:
            if e.category in seen:
                raise ValueError(f"Expense category '{e.category}' appears more than once.")
            seen.add(e.category)
        return self


# ---------------------------------------------------------------- outputs

LineBasis = Literal[
    "fixed",
    "estimate",
    "estimate_range",
    "campus_default",
    "unknown_default_placeholder",
    "unknown_not_counted",
    "not_applicable",
    "excluded_by_scope",
    "included_in_rent",
]

Fill = Literal["fixed", "estimated", "unknown"]


class BudgetLine(BaseModel):
    category: str
    label: str
    group: str
    status: ExpenseStatus
    basis: LineBasis
    counted_cents: int | None  # None only when unknown and no default exists
    low_cents: int | None
    high_cents: int | None
    period_entered: Period
    conversion_note: str | None = None
    locked: bool = False
    note: str | None = None


class BarSegment(BaseModel):
    key: str  # a BarGroup value, "savings" or "remaining"
    label: str
    cents: int
    fill: Fill
    has_unknown: bool = False


class UpfrontSummary(BaseModel):
    upfront_cash_cents: int | None
    items: list[dict[str, int | str]]
    total_cents: int
    gap_cents: int | None  # positive = short of cash; None if cash is unknown


class BudgetResult(BaseModel):
    algorithm_version: str
    currency: Literal["USD"] = "USD"
    monthly_budget_cents: int
    scope: BudgetScope
    expense_total_cents: int
    expense_total_low_cents: int
    savings_target_cents: int | None
    surplus_cents: int  # budget - expenses (signed)
    after_savings_cents: int  # surplus - savings target (signed)
    over_budget_cents: int
    savings_gap_cents: int
    status: Literal["fits", "savings_missed", "over_budget"]
    provisional: bool
    provisional_reasons: list[str]
    lines: list[BudgetLine]
    segments: list[BarSegment]
    upfront: UpfrontSummary
    assumptions: list[str]
    warnings: list[str]
