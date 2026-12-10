"""Budget engine tests, including the section 7 synthetic fixture."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.budget import BudgetInputs, ExpenseInput, UpfrontInputs
from app.services.budget_engine import CampusDefault, UnknownCategoryError, compute_budget
from app.services.money import format_usd, midpoint_cents, weekly_to_monthly_cents

ALL_NA = [
    "internet",
    "weekend_food",
    "laundry",
    "household",
    "healthcare",
    "tuition_debt",
    "other_obligations",
]


def fixed(cat: str, dollars: int) -> ExpenseInput:
    return ExpenseInput(category=cat, status="fixed", amount_cents=dollars * 100)


def na(cat: str) -> ExpenseInput:
    return ExpenseInput(category=cat, status="not_applicable")


def spec_fixture(rent: int = 430) -> BudgetInputs:
    return BudgetInputs(
        monthly_budget_cents=100_000,
        savings_target_cents=10_000,
        expenses=[
            fixed("housing", rent),
            fixed("groceries", 220),
            fixed("utilities", 60),
            fixed("transport", 15),
            fixed("phone", 20),
            fixed("personal", 30),
            fixed("leisure", 25),
            *[na(c) for c in ALL_NA],
        ],
    )


def test_section7_fixture() -> None:
    r = compute_budget(spec_fixture())
    assert r.expense_total_cents == 80_000
    assert r.surplus_cents == 20_000
    assert r.after_savings_cents == 10_000
    assert r.status == "fits"
    assert r.provisional is False
    assert r.savings_gap_cents == 0


def test_section7_fixture_rent_600() -> None:
    base = compute_budget(spec_fixture())
    r = compute_budget(spec_fixture(rent=600))
    assert r.expense_total_cents - base.expense_total_cents == 17_000
    assert r.surplus_cents == 3_000
    assert r.status == "savings_missed"
    assert r.savings_gap_cents == 7_000
    assert "Savings target missed by $70.00." in r.warnings


def test_savings_target_not_counted_as_spending() -> None:
    r = compute_budget(spec_fixture())
    assert r.expense_total_cents == 80_000  # savings is not inside the expense total
    seg = {s.key: s.cents for s in r.segments}
    assert seg["savings"] == 10_000
    assert seg["remaining"] == 10_000
    assert sum(seg.values()) == r.monthly_budget_cents


def test_utilities_not_double_counted_when_included_in_rent() -> None:
    inputs = spec_fixture()
    inputs.utilities_included_in_rent = True
    r = compute_budget(inputs)
    util = next(line for line in r.lines if line.category == "utilities")
    assert util.counted_cents == 0
    assert util.basis == "included_in_rent"
    assert r.expense_total_cents == 74_000


def test_missing_category_is_unknown_not_zero() -> None:
    r = compute_budget(BudgetInputs(monthly_budget_cents=100_000))
    phone = next(line for line in r.lines if line.category == "phone")
    assert phone.status == "unknown"
    assert phone.counted_cents is None
    assert r.provisional is True


def test_zero_distinct_from_unknown() -> None:
    zero = compute_budget(BudgetInputs(monthly_budget_cents=100_000, expenses=[na("phone")]))
    unknown = compute_budget(
        BudgetInputs(
            monthly_budget_cents=100_000,
            expenses=[ExpenseInput(category="phone", status="unknown")],
        )
    )
    z = next(line for line in zero.lines if line.category == "phone")
    u = next(line for line in unknown.lines if line.category == "phone")
    assert z.counted_cents == 0 and z.basis == "not_applicable"
    assert u.counted_cents is None and u.basis == "unknown_not_counted"


def test_unknown_uses_conservative_campus_default_and_is_provisional() -> None:
    defaults = {"phone": CampusDefault(2_000, 4_500, "UTD typical estimate (synthetic)")}
    r = compute_budget(
        BudgetInputs(
            monthly_budget_cents=100_000,
            expenses=[ExpenseInput(category="phone", status="unknown")],
        ),
        defaults,
    )
    phone = next(line for line in r.lines if line.category == "phone")
    assert phone.counted_cents == 4_500
    assert phone.basis == "unknown_default_placeholder"
    assert r.provisional
    assert any("Phone" in reason for reason in r.provisional_reasons)


def test_range_uses_upper_unless_midpoint_risk_accepted() -> None:
    exp = ExpenseInput(
        category="utilities", status="estimated", lower_cents=4_000, upper_cents=7_001
    )
    conservative = compute_budget(BudgetInputs(monthly_budget_cents=100_000, expenses=[exp]))
    midpoint = compute_budget(
        BudgetInputs(monthly_budget_cents=100_000, expenses=[exp], accept_midpoint_risk=True)
    )
    u1 = next(line for line in conservative.lines if line.category == "utilities")
    u2 = next(line for line in midpoint.lines if line.category == "utilities")
    assert u1.counted_cents == 7_001
    assert u2.counted_cents == 5_501  # (4000+7001)/2 = 5500.5 -> half up


def test_null_weekend_food_warns() -> None:
    r = compute_budget(BudgetInputs(monthly_budget_cents=100_000, expenses=[]))
    assert "Weekend food is not included in your food cost." in r.warnings


def test_weekly_conversion_is_labeled() -> None:
    r = compute_budget(
        BudgetInputs(
            monthly_budget_cents=100_000,
            expenses=[
                ExpenseInput(
                    category="weekend_food", status="estimated", amount_cents=5_000, period="weekly"
                )
            ],
        )
    )
    wf = next(line for line in r.lines if line.category == "weekend_food")
    assert wf.counted_cents == 21_667
    assert wf.conversion_note and "52 weeks / 12 months" in wf.conversion_note


def test_over_budget_reports_gap_and_bar_overflow() -> None:
    r = compute_budget(
        BudgetInputs(
            monthly_budget_cents=50_000,
            savings_target_cents=5_000,
            expenses=[fixed("housing", 600), *[na(c) for c in ALL_NA]],
        )
    )
    assert r.status == "over_budget"
    assert r.over_budget_cents == 10_000
    assert "Over budget by $100.00." in r.warnings
    seg = {s.key: s.cents for s in r.segments}
    assert seg["savings"] == 0 and seg["remaining"] == 0


def test_living_only_excludes_tuition_all_expenses_includes_it() -> None:
    tuition = fixed("tuition_debt", 300)
    living = compute_budget(BudgetInputs(monthly_budget_cents=100_000, expenses=[tuition]))
    allx = compute_budget(
        BudgetInputs(monthly_budget_cents=100_000, scope="all_expenses", expenses=[tuition])
    )
    assert next(x for x in living.lines if x.category == "tuition_debt").counted_cents == 0
    assert next(x for x in allx.lines if x.category == "tuition_debt").counted_cents == 30_000


def test_upfront_first_month_not_double_counted() -> None:
    inputs = spec_fixture()
    inputs.upfront = UpfrontInputs(
        upfront_cash_cents=100_000, deposit_cents=30_000, first_month_rent_due_upfront=True
    )
    r = compute_budget(inputs)
    assert r.upfront.total_cents == 30_000 + 43_000
    assert r.upfront.gap_cents == -27_000
    assert r.expense_total_cents == 80_000  # recurring total unchanged


def test_locked_flag_is_preserved() -> None:
    r = compute_budget(
        BudgetInputs(
            monthly_budget_cents=100_000,
            expenses=[
                ExpenseInput(category="housing", status="fixed", amount_cents=1, locked=True)
            ],
        )
    )
    assert next(x for x in r.lines if x.category == "housing").locked


@pytest.mark.parametrize(
    "kwargs",
    [
        {"category": "phone", "status": "fixed"},
        {"category": "phone", "status": "unknown", "amount_cents": 100},
        {"category": "phone", "status": "not_applicable", "amount_cents": 100},
        {"category": "phone", "status": "estimated", "lower_cents": 5, "upper_cents": 1},
        {"category": "phone", "status": "estimated", "lower_cents": 5},
        {"category": "phone", "status": "fixed", "amount_cents": -1},
    ],
)
def test_invalid_expense_inputs_rejected(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ExpenseInput(**kwargs)  # type: ignore[arg-type]


def test_absurd_budget_rejected() -> None:
    with pytest.raises(ValidationError):
        BudgetInputs(monthly_budget_cents=0)
    with pytest.raises(ValidationError):
        BudgetInputs(monthly_budget_cents=10**12)


def test_unknown_category_rejected() -> None:
    with pytest.raises(UnknownCategoryError):
        compute_budget(
            BudgetInputs(
                monthly_budget_cents=1,
                expenses=[ExpenseInput(category="yacht", status="not_applicable")],
            )
        )


def test_duplicate_category_rejected() -> None:
    with pytest.raises(ValidationError):
        BudgetInputs(monthly_budget_cents=1, expenses=[na("phone"), na("phone")])


def test_money_helpers() -> None:
    assert weekly_to_monthly_cents(1_200) == 5_200
    assert weekly_to_monthly_cents(1) == 4  # 4.333 -> 4
    assert midpoint_cents(1, 2) == 2
    assert format_usd(123_456) == "$1,234.56"
    assert format_usd(-500) == "-$5.00"


def test_deterministic() -> None:
    assert compute_budget(spec_fixture()) == compute_budget(spec_fixture())
