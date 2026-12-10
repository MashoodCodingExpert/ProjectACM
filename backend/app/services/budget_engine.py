"""Deterministic monthly budget engine (spec section 7).

Pure function of its inputs: no database, network or LLM access. All money is integer cents.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from app.schemas.budget import (
    BarSegment,
    BudgetInputs,
    BudgetLine,
    BudgetResult,
    BudgetScope,
    ExpenseInput,
    ExpenseSource,
    ExpenseStatus,
    Fill,
    Period,
    UpfrontSummary,
)
from app.services.expense_categories import (
    BAR_GROUP_ORDER,
    CATEGORIES,
    CATEGORY_BY_KEY,
    BarGroup,
    CategoryScope,
)
from app.services.money import format_usd, midpoint_cents, weekly_to_monthly_cents

ALGORITHM_VERSION = "1.1"

GROUP_LABELS: dict[str, str] = {
    BarGroup.housing: "Housing",
    BarGroup.food: "Food",
    BarGroup.transport: "Transport",
    BarGroup.utilities: "Utilities",
    BarGroup.phone: "Phone",
    BarGroup.other: "Other",
    "savings": "Savings",
    "remaining": "Remaining",
}


@dataclass(frozen=True)
class CampusDefault:
    """An editable, labeled campus estimate for one category, monthly cents."""

    low_cents: int
    high_cents: int
    source_label: str
    typical_cents: int | None = None  # counted for "I don't know"; None falls back to the high end


class UnknownCategoryError(ValueError):
    def __init__(self, category: str) -> None:
        super().__init__(f"Unknown expense category '{category}'.")
        self.category = category


def _to_monthly(cents: int | None, period: Period) -> int | None:
    if cents is None:
        return None
    return weekly_to_monthly_cents(cents) if period == Period.weekly else cents


def _conversion_note(entered: int | None, period: Period) -> str | None:
    if entered is None or period != Period.weekly:
        return None
    return (
        f"{format_usd(entered)}/week is about {format_usd(weekly_to_monthly_cents(entered))}"
        "/month (52 weeks / 12 months)."
    )


def _line_for(
    exp: ExpenseInput,
    *,
    scope: BudgetScope,
    utilities_included: bool | None,
    accept_midpoint: bool,
    defaults: Mapping[str, CampusDefault],
) -> BudgetLine:
    cat = CATEGORY_BY_KEY.get(exp.category)
    if cat is None:
        raise UnknownCategoryError(exp.category)

    base = {
        "category": cat.key,
        "label": cat.label,
        "group": cat.group.value,
        "status": exp.status,
        "period_entered": exp.period,
        "locked": exp.locked,
    }

    if cat.scope == CategoryScope.all_expenses and scope == BudgetScope.living_only:
        return BudgetLine(
            **base,
            basis="excluded_by_scope",
            counted_cents=0,
            low_cents=0,
            high_cents=0,
            note="Not counted: your budget covers living costs only.",
        )

    if cat.key == "utilities" and utilities_included is True:
        return BudgetLine(
            **base,
            basis="included_in_rent",
            counted_cents=0,
            low_cents=0,
            high_cents=0,
            note="Included in your rent, so not counted twice.",
        )

    if exp.status == ExpenseStatus.not_applicable:
        return BudgetLine(
            **base, basis="not_applicable", counted_cents=0, low_cents=0, high_cents=0
        )

    if exp.status == ExpenseStatus.fixed:
        amount = _to_monthly(exp.amount_cents, exp.period)
        return BudgetLine(
            **base,
            basis="fixed",
            counted_cents=amount,
            low_cents=amount,
            high_cents=amount,
            conversion_note=_conversion_note(exp.amount_cents, exp.period),
        )

    if exp.status == ExpenseStatus.estimated:
        basis: str = "campus_default" if exp.source == ExpenseSource.campus_default else "estimate"
        if exp.lower_cents is not None and exp.upper_cents is not None:
            low = _to_monthly(exp.lower_cents, exp.period)
            high = _to_monthly(exp.upper_cents, exp.period)
            assert low is not None and high is not None
            counted = midpoint_cents(low, high) if accept_midpoint else high
            if basis == "estimate":
                basis = "estimate_range"
            return BudgetLine(
                **base,
                basis=basis,
                counted_cents=counted,
                low_cents=low,
                high_cents=high,
                conversion_note=_conversion_note(exp.upper_cents, exp.period),
            )
        amount = _to_monthly(exp.amount_cents, exp.period)
        return BudgetLine(
            **base,
            basis=basis,
            counted_cents=amount,
            low_cents=amount,
            high_cents=amount,
            conversion_note=_conversion_note(exp.amount_cents, exp.period),
        )

    # unknown: never silently zero. Use a labeled conservative placeholder when one exists.
    default = defaults.get(cat.key)
    if default is not None:
        if accept_midpoint:
            counted = midpoint_cents(default.low_cents, default.high_cents)
        elif default.typical_cents is not None:
            counted = default.typical_cents
        else:
            counted = default.high_cents
        what = "typical " if default.typical_cents is not None and not accept_midpoint else ""
        return BudgetLine(
            **base,
            basis="unknown_default_placeholder",
            counted_cents=counted,
            low_cents=default.low_cents,
            high_cents=default.high_cents,
            note=f'You chose "I don\'t know". Counting the {what}{default.source_label}, '
            f"{format_usd(counted)} (range {format_usd(default.low_cents)}-"
            f"{format_usd(default.high_cents)}), until you enter an amount.",
        )
    return BudgetLine(
        **base,
        basis="unknown_not_counted",
        counted_cents=None,
        low_cents=None,
        high_cents=None,
        note="Unknown and not counted. Your real costs may be higher than shown.",
    )


def _fill_for(lines: list[BudgetLine]) -> tuple[Fill, bool]:
    has_unknown = any(line.status == ExpenseStatus.unknown for line in lines)
    counted = [line for line in lines if (line.counted_cents or 0) > 0]
    if not counted:
        return ("unknown" if has_unknown else "fixed"), has_unknown
    if all(line.basis == "fixed" for line in counted):
        return "fixed", has_unknown
    return "estimated", has_unknown


def compute_budget(
    inputs: BudgetInputs, defaults: Mapping[str, CampusDefault] | None = None
) -> BudgetResult:
    defaults = defaults or {}
    provided = {e.category: e for e in inputs.expenses}
    for key in provided:
        if key not in CATEGORY_BY_KEY:
            raise UnknownCategoryError(key)

    lines: list[BudgetLine] = []
    for cat in CATEGORIES:
        exp = provided.get(cat.key) or ExpenseInput(
            category=cat.key,
            status=ExpenseStatus.unknown,
            period=Period(cat.default_period),
        )
        lines.append(
            _line_for(
                exp,
                scope=inputs.scope,
                utilities_included=inputs.utilities_included_in_rent,
                accept_midpoint=inputs.accept_midpoint_risk,
                defaults=defaults,
            )
        )

    total = sum(line.counted_cents or 0 for line in lines)
    total_low = sum(line.low_cents or 0 for line in lines)
    budget = inputs.monthly_budget_cents
    savings = inputs.savings_target_cents or 0
    surplus = budget - total
    after_savings = surplus - savings

    if surplus < 0:
        status = "over_budget"
    elif after_savings < 0:
        status = "savings_missed"
    else:
        status = "fits"

    provisional_reasons: list[str] = []
    unknown_counted = [line.label for line in lines if line.basis == "unknown_default_placeholder"]
    unknown_missing = [line.label for line in lines if line.basis == "unknown_not_counted"]
    if unknown_counted:
        provisional_reasons.append(
            "Using campus estimates for costs you marked unknown: " + ", ".join(unknown_counted)
        )
    if unknown_missing:
        provisional_reasons.append(
            "Some costs are unknown and not counted: " + ", ".join(unknown_missing)
        )

    warnings: list[str] = []
    weekend = next(line for line in lines if line.category == "weekend_food")
    if weekend.status == ExpenseStatus.unknown and weekend.counted_cents is None:
        warnings.append("Weekend food is not included in your food cost.")
    if status == "over_budget":
        warnings.append(f"Over budget by {format_usd(-surplus)}.")
    elif status == "savings_missed":
        warnings.append(f"Savings target missed by {format_usd(-after_savings)}.")

    assumptions = [
        "All amounts are monthly in US dollars; weekly amounts use 52 weeks / 12 months.",
        "Your savings target is set aside, not counted as spending.",
        "Estimates are planning figures, not guarantees. Verify costs before you commit.",
    ]
    if inputs.accept_midpoint_risk:
        assumptions.append("Estimate ranges use their midpoint (you accepted the extra risk).")
    else:
        assumptions.append("Estimate ranges use their upper value, to stay on the safe side.")
    if not inputs.accept_midpoint_risk and any(
        line.basis == "unknown_default_placeholder" for line in lines
    ):
        assumptions.append(
            'Costs you marked "I don\'t know" count the typical campus estimate, not the high end. '
            "Enter your own amount to make them exact."
        )
    if inputs.scope == BudgetScope.living_only:
        assumptions.append("Tuition and debt payments are not included (living costs only).")

    segments: list[BarSegment] = []
    for group in BAR_GROUP_ORDER:
        group_lines = [line for line in lines if line.group == group.value]
        cents = sum(line.counted_cents or 0 for line in group_lines)
        fill, has_unknown = _fill_for(group_lines)
        segments.append(
            BarSegment(
                key=group.value,
                label=GROUP_LABELS[group],
                cents=cents,
                fill=fill,
                has_unknown=has_unknown,
            )
        )
    savings_shown = min(savings, max(surplus, 0))
    segments.append(
        BarSegment(key="savings", label=GROUP_LABELS["savings"], cents=savings_shown, fill="fixed")
    )
    segments.append(
        BarSegment(
            key="remaining",
            label=GROUP_LABELS["remaining"],
            cents=max(after_savings, 0),
            fill="fixed",
        )
    )

    up = inputs.upfront
    items: list[dict[str, int | str]] = []
    if up.deposit_cents:
        items.append({"label": "Security deposit", "cents": up.deposit_cents})
    if up.move_in_fees_cents:
        items.append({"label": "Move-in and application fees", "cents": up.move_in_fees_cents})
    housing_line = next(line for line in lines if line.category == "housing")
    if up.first_month_rent_due_upfront and housing_line.counted_cents:
        # Counted once here as cash needed at move-in. It is the same rent as the monthly
        # line, so it is not added to the recurring total a second time.
        items.append({"label": "First month's rent", "cents": housing_line.counted_cents})
    upfront_total = sum(int(i["cents"]) for i in items)
    upfront = UpfrontSummary(
        upfront_cash_cents=up.upfront_cash_cents,
        items=items,
        total_cents=upfront_total,
        gap_cents=(
            None if up.upfront_cash_cents is None else upfront_total - up.upfront_cash_cents
        ),
    )

    return BudgetResult(
        algorithm_version=ALGORITHM_VERSION,
        monthly_budget_cents=budget,
        scope=inputs.scope,
        expense_total_cents=total,
        expense_total_low_cents=total_low,
        savings_target_cents=inputs.savings_target_cents,
        surplus_cents=surplus,
        after_savings_cents=after_savings,
        over_budget_cents=max(-surplus, 0),
        savings_gap_cents=max(-after_savings, 0) if savings else 0,
        status=status,
        provisional=bool(provisional_reasons),
        provisional_reasons=provisional_reasons,
        lines=lines,
        segments=segments,
        upfront=upfront,
        assumptions=assumptions,
        warnings=warnings,
    )
