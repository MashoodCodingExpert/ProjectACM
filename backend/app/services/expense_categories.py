"""Expense category registry shared by the budget engine, the API and the UI."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class BarGroup(StrEnum):
    housing = "housing"
    food = "food"
    transport = "transport"
    utilities = "utilities"
    phone = "phone"
    other = "other"


class CategoryScope(StrEnum):
    living = "living"  # counted in both living-only and all-expenses budgets
    all_expenses = "all_expenses"  # counted only when the user picks all-expenses scope


@dataclass(frozen=True)
class ExpenseCategory:
    key: str
    label: str
    group: BarGroup
    scope: CategoryScope
    default_period: str  # "monthly" or "weekly"
    fixed_obligation: bool = False


CATEGORIES: tuple[ExpenseCategory, ...] = (
    ExpenseCategory("housing", "Rent", BarGroup.housing, CategoryScope.living, "monthly"),
    ExpenseCategory("utilities", "Utilities", BarGroup.utilities, CategoryScope.living, "monthly"),
    ExpenseCategory("internet", "Internet", BarGroup.utilities, CategoryScope.living, "monthly"),
    ExpenseCategory("phone", "Phone", BarGroup.phone, CategoryScope.living, "monthly"),
    ExpenseCategory("groceries", "Groceries", BarGroup.food, CategoryScope.living, "monthly"),
    ExpenseCategory("weekend_food", "Weekend food", BarGroup.food, CategoryScope.living, "weekly"),
    ExpenseCategory("transport", "Transport", BarGroup.transport, CategoryScope.living, "monthly"),
    ExpenseCategory("laundry", "Laundry", BarGroup.other, CategoryScope.living, "monthly"),
    ExpenseCategory(
        "household", "Household items", BarGroup.other, CategoryScope.living, "monthly"
    ),
    ExpenseCategory("personal", "Personal", BarGroup.other, CategoryScope.living, "monthly"),
    ExpenseCategory(
        "healthcare",
        "Healthcare and insurance",
        BarGroup.other,
        CategoryScope.living,
        "monthly",
        fixed_obligation=True,
    ),
    ExpenseCategory("leisure", "Leisure", BarGroup.other, CategoryScope.living, "monthly"),
    ExpenseCategory(
        "tuition_debt",
        "Tuition and debt payments",
        BarGroup.other,
        CategoryScope.all_expenses,
        "monthly",
        fixed_obligation=True,
    ),
    ExpenseCategory(
        "other_obligations",
        "Other obligations",
        BarGroup.other,
        CategoryScope.living,
        "monthly",
        fixed_obligation=True,
    ),
)

# Categories the app no longer asks about (owner decision, 2026-12-10): they count as $0 and are
# hidden. The engine keeps them so a later release can ask again without a schema change.
NOT_ASKED: frozenset[str] = frozenset(
    {"laundry", "household", "personal", "leisure", "healthcare", "other_obligations"}
)

CATEGORY_BY_KEY: dict[str, ExpenseCategory] = {c.key: c for c in CATEGORIES}
BAR_GROUP_ORDER: tuple[BarGroup, ...] = tuple(BarGroup)
