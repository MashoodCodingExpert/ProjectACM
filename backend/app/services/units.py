"""Package-size normalization to edible grams (spec 4.3). Exact, tested conversions only."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

GRAMS_PER: dict[str, Decimal] = {
    "g": Decimal("1"),
    "kg": Decimal("1000"),
    "oz": Decimal("28.349523125"),  # avoirdupois ounce, exact
    "lb": Decimal("453.59237"),  # exact
}
ML_PER: dict[str, Decimal] = {
    "ml": Decimal("1"),
    "l": Decimal("1000"),
    "fl_oz": Decimal("29.5735295625"),  # US fluid ounce, exact
    "gal": Decimal("3785.411784"),  # US gallon, exact
}
COUNT_UNITS = {"ct", "each"}
UNIT_ALIASES = {
    "gram": "g",
    "grams": "g",
    "kilogram": "kg",
    "kgs": "kg",
    "ounce": "oz",
    "ounces": "oz",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
    "milliliter": "ml",
    "liter": "l",
    "litre": "l",
    "floz": "fl_oz",
    "fl oz": "fl_oz",
    "gallon": "gal",
    "count": "ct",
    "pc": "ct",
}


class AmbiguousPackSize(ValueError):
    """The pack size can't be turned into grams without guessing."""


def normalize_unit(unit: str) -> str:
    u = unit.strip().lower().replace(".", "")
    return UNIT_ALIASES.get(u, u)


def to_decimal(value: str | int | float | Decimal) -> Decimal:
    try:
        d = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise AmbiguousPackSize(f"'{value}' is not a number") from exc
    if not d.is_finite() or d <= 0:
        raise AmbiguousPackSize("Package quantity must be a positive number")
    return d


def pack_grams(
    quantity: str | int | float | Decimal,
    unit: str,
    *,
    density_g_per_ml: Decimal | None = None,
    edible_grams: Decimal | None = None,
) -> Decimal:
    """Total grams in one pack.

    Mass units convert exactly. Liquids need a product-specific density (never grams = mL).
    Count units ("ct", "each") need an explicit edible_grams figure from the label.
    """
    q = to_decimal(quantity)
    u = normalize_unit(unit)
    if u in GRAMS_PER:
        return q * GRAMS_PER[u]
    if u in ML_PER:
        if density_g_per_ml is None or density_g_per_ml <= 0:
            raise AmbiguousPackSize(
                f"Liquid pack in {unit} needs a product-specific density; none given"
            )
        return q * ML_PER[u] * density_g_per_ml
    if u in COUNT_UNITS:
        if edible_grams is None or edible_grams <= 0:
            raise AmbiguousPackSize(f"Pack counted in '{unit}' needs edible grams from the label")
        return edible_grams
    raise AmbiguousPackSize(f"Unknown or ambiguous unit '{unit}'")


def dollars_to_cents(value: str) -> int:
    """'3.49' -> 349. Rejects more than two decimals rather than rounding silently."""
    text = value.strip().lstrip("$")
    try:
        d = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"'{value}' is not a price") from exc
    if d < 0 or d.as_tuple().exponent < -2:  # type: ignore[operator]
        raise ValueError(f"'{value}' is not a valid price")
    return int(d * 100)
