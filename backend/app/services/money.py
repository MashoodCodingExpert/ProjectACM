"""Integer-cent money helpers. Money never touches floats in this codebase."""

from __future__ import annotations

from fractions import Fraction

WEEKS_PER_MONTH = Fraction(52, 12)


def round_half_up(value: Fraction) -> int:
    """Round a non-negative or negative Fraction to the nearest integer, halves away from zero."""
    if value >= 0:
        return int((value + Fraction(1, 2)).__floor__())
    return -int((-value + Fraction(1, 2)).__floor__())


def weekly_to_monthly_cents(weekly_cents: int) -> int:
    """Convert a weekly amount to a monthly amount using 52 weeks / 12 months."""
    return round_half_up(Fraction(weekly_cents) * WEEKS_PER_MONTH)


def midpoint_cents(lower: int, upper: int) -> int:
    return round_half_up(Fraction(lower + upper, 2))


def format_usd(cents: int) -> str:
    """Display-only formatting, e.g. 123456 -> "$1,234.56", -500 -> "-$5.00"."""
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100:,}.{cents % 100:02d}"
