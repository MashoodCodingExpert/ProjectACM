"""Price CSV import (spec 4.3): validate every row, dry-run first, then an idempotent commit.

Columns (spec): sku, store_id, product_name, brand, category, package_quantity, package_unit,
edible_grams, price_cents, currency, observed_at, availability, source_url, source_kind,
dietary_tags, certification_evidence, allergen_tags, nutrition_ref.
Extension columns: ingredient_group (defaults to nutrition_ref), shelf_life_days,
density_g_per_ml (required for liquids; grams are never assumed equal to mL).

allergen_tags: "none" = no allergens declared; empty = unknown (excluded for users with
allergies); otherwise a ";"-separated list.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ImportRun, IngredientGroup, PriceObservation, Product, Store
from app.services.units import AmbiguousPackSize, normalize_unit, pack_grams

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2_000
REQUIRED = (
    "sku",
    "store_id",
    "product_name",
    "category",
    "package_quantity",
    "package_unit",
    "price_cents",
    "currency",
    "observed_at",
    "availability",
    "source_kind",
)
CATEGORIES = {"staples", "fresh", "protein"}
AVAILABILITY = {"in_stock", "out_of_stock", "unknown"}
ALLERGENS = {"peanut", "tree_nut", "milk", "egg", "wheat", "soy", "fish", "shellfish", "sesame"}
CSV_SOURCE_KINDS = {"admin_csv", "verified_official", "fixture"}
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


@dataclass
class RowError:
    row: int
    field: str
    message: str


@dataclass
class ParsedRow:
    row: int
    sku: str
    external_store_id: str
    name: str
    brand: str | None
    category: str
    pack_quantity: Decimal
    pack_unit: str
    edible_grams: Decimal
    price_cents: int
    observed_at: datetime
    availability: str
    source_url: str | None
    source_kind: str
    dietary_tags: list[str]
    certifications: list[str]
    certification_ref: str | None
    allergens: list[str] | None
    group_key: str
    shelf_life_days: int | None


@dataclass
class ImportReport:
    dry_run: bool
    rows: int = 0
    valid: int = 0
    errors: list[RowError] = field(default_factory=list)
    products_new: int = 0
    products_updated: int = 0
    observations_new: int = 0
    observations_existing: int = 0
    import_run_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "rows": self.rows,
            "valid": self.valid,
            "errors": [e.__dict__ for e in self.errors[:200]],
            "error_count": len(self.errors),
            "products_new": self.products_new,
            "products_updated": self.products_updated,
            "observations_new": self.observations_new,
            "observations_existing": self.observations_existing,
            "import_run_id": self.import_run_id,
        }


def _tags(value: str) -> list[str]:
    return sorted({t.strip().lower() for t in value.split(";") if t.strip()})


def parse_rows(
    text: str, *, allow_fixture: bool, today: date | None = None
) -> tuple[list[ParsedRow], list[RowError], int]:
    today = today or datetime.now(UTC).date()
    reader = csv.DictReader(io.StringIO(text))
    missing_cols = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
    if missing_cols:
        return [], [RowError(1, c, "Missing column") for c in missing_cols], 0
    out: list[ParsedRow] = []
    errors: list[RowError] = []
    n = 0
    seen: set[tuple[str, str, str, str]] = set()
    for i, raw in enumerate(reader, start=2):
        n += 1
        if n > MAX_ROWS:
            errors.append(RowError(i, "_file", f"More than {MAX_ROWS} rows"))
            break
        r = {k: (v or "").strip() for k, v in raw.items() if k}
        errs: list[RowError] = []

        def err(fld: str, msg: str, row: int = i, bucket: list[RowError] = errs) -> None:
            bucket.append(RowError(row, fld, msg))

        for c in REQUIRED:
            if not r.get(c):
                err(c, "Required")
        for c in ("sku", "product_name", "brand"):
            if r.get(c, "").startswith(FORMULA_PREFIXES):
                err(c, "Must not start with =, +, -, @ or a control character")
        category = r.get("category", "").lower()
        if category and category not in CATEGORIES:
            err("category", f"Use one of {sorted(CATEGORIES)}")
        availability = r.get("availability", "").lower()
        if availability and availability not in AVAILABILITY:
            err("availability", f"Use one of {sorted(AVAILABILITY)}")
        kind = r.get("source_kind", "").lower()
        if kind and kind not in CSV_SOURCE_KINDS:
            err("source_kind", "CSV imports accept admin_csv or verified_official")
        if kind == "fixture" and not allow_fixture:
            err("source_kind", "Fixture prices load only in demo mode")
        if r.get("currency") and r["currency"].upper() != "USD":
            err("currency", "Only USD is supported")
        price = 0
        try:
            price = int(r.get("price_cents", ""))
            if price < 0:
                raise ValueError
        except ValueError:
            err("price_cents", "Whole number of cents, 0 or more")
        observed = None
        try:
            d = date.fromisoformat(r.get("observed_at", "")[:10])
            if d > today + timedelta(days=1):
                err("observed_at", "Date is in the future")
            observed = datetime(d.year, d.month, d.day, 12, tzinfo=UTC)
        except ValueError:
            err("observed_at", "Use YYYY-MM-DD")
        shelf = None
        if r.get("shelf_life_days"):
            try:
                shelf = int(r["shelf_life_days"])
                if shelf <= 0:
                    raise ValueError
            except ValueError:
                err("shelf_life_days", "Positive whole number of days")
        density = None
        if r.get("density_g_per_ml"):
            try:
                density = Decimal(r["density_g_per_ml"])
            except InvalidOperation:
                err("density_g_per_ml", "Not a number")
        edible = None
        if r.get("edible_grams"):
            try:
                edible = Decimal(r["edible_grams"])
                if edible <= 0:
                    raise InvalidOperation
            except InvalidOperation:
                err("edible_grams", "Positive number of grams")
        grams = None
        try:
            grams = pack_grams(
                r.get("package_quantity", "0"),
                r.get("package_unit", ""),
                density_g_per_ml=density,
                edible_grams=edible,
            )
            if edible is not None and normalize_unit(r["package_unit"]) not in ("ct", "each"):
                if edible > grams:
                    err("edible_grams", "Edible grams can't exceed the package weight")
                grams = edible
        except AmbiguousPackSize as exc:
            err("package_unit", str(exc))
        dietary = _tags(r.get("dietary_tags", ""))
        certs = [t for t in dietary if t in ("halal", "kosher")]
        evidence = r.get("certification_evidence") or None
        if certs and not evidence:
            err("certification_evidence", "Halal or kosher tags need certification evidence")
        allergen_raw = r.get("allergen_tags", "")
        allergens: list[str] | None
        if allergen_raw == "":
            allergens = None
        elif allergen_raw.lower() == "none":
            allergens = []
        else:
            allergens = _tags(allergen_raw)
            bad = [a for a in allergens if a not in ALLERGENS]
            if bad:
                err("allergen_tags", f"Unknown allergen(s): {', '.join(bad)}")
        group_key = r.get("ingredient_group") or r.get("nutrition_ref") or ""
        if not group_key:
            err("ingredient_group", "Map the product to an ingredient (ingredient_group)")
        key = (r.get("sku", ""), r.get("store_id", ""), r.get("observed_at", ""), kind)
        if key in seen:
            err("sku", "Duplicate row for this SKU, store, date and source")
        seen.add(key)

        if errs or observed is None or grams is None:
            errors.extend(errs)
            continue
        out.append(
            ParsedRow(
                row=i,
                sku=r["sku"],
                external_store_id=r["store_id"],
                name=r["product_name"],
                brand=r.get("brand") or None,
                category=category,
                pack_quantity=Decimal(r["package_quantity"]),
                pack_unit=normalize_unit(r["package_unit"]),
                edible_grams=grams,
                price_cents=price,
                observed_at=observed,
                availability=availability,
                source_url=r.get("source_url") or None,
                source_kind=kind,
                dietary_tags=dietary,
                certifications=certs,
                certification_ref=evidence,
                allergens=allergens,
                group_key=group_key,
                shelf_life_days=shelf,
            )
        )
    return out, errors, n


def import_prices(
    db: Session,
    text: str,
    *,
    university_id: uuid.UUID,
    dry_run: bool,
    allow_fixture: bool,
    source_id: uuid.UUID | None = None,
    today: date | None = None,
) -> ImportReport:
    report = ImportReport(dry_run=dry_run)
    if len(text.encode()) > MAX_CSV_BYTES:
        report.errors.append(RowError(0, "_file", "File is larger than 2 MB"))
        return report
    rows, errors, n = parse_rows(text, allow_fixture=allow_fixture, today=today)
    report.rows = n
    report.errors.extend(errors)

    stores = {
        s.external_store_id: s
        for s in db.scalars(select(Store).where(Store.university_id == university_id))
    }
    groups = {g.key: g for g in db.scalars(select(IngredientGroup))}
    checked: list[tuple[ParsedRow, Store, IngredientGroup]] = []
    for pr in rows:
        store = stores.get(pr.external_store_id)
        group = groups.get(pr.group_key)
        if store is None:
            report.errors.append(
                RowError(pr.row, "store_id", "Unknown store. An admin must add and verify it first")
            )
            continue
        if store.is_fixture and not allow_fixture:
            report.errors.append(RowError(pr.row, "store_id", "Demo store outside demo mode"))
            continue
        if group is None:
            report.errors.append(RowError(pr.row, "ingredient_group", "Unknown ingredient"))
            continue
        checked.append((pr, store, group))
    report.valid = len(checked)

    run = None
    if not dry_run:
        if report.errors:
            return report  # commit only a clean file
        run = ImportRun(source_id=source_id, kind="prices", status="running")
        db.add(run)
        db.flush()
        report.import_run_id = str(run.id)

    for pr, store, group in checked:
        product = db.scalar(
            select(Product).where(Product.provider == store.provider, Product.sku == pr.sku)
        )
        if product is None:
            report.products_new += 1
            if dry_run:
                report.observations_new += 1  # a new product has no prices yet
                continue
            product = Product(provider=store.provider, sku=pr.sku)
            db.add(product)
        else:
            report.products_updated += 1
        if not dry_run:
            product.name = pr.name
            product.brand = pr.brand
            product.category = pr.category
            product.ingredient_group_id = group.id
            product.pack_quantity = float(pr.pack_quantity)
            product.pack_unit = pr.pack_unit
            product.edible_grams = float(pr.edible_grams)
            product.shelf_life_days = pr.shelf_life_days
            product.dietary_tags = pr.dietary_tags
            product.allergen_tags = pr.allergens
            product.certifications = pr.certifications
            product.certification_status = "certified" if pr.certifications else "unknown"
            product.certification_ref = pr.certification_ref
            product.nutrition_id = group.nutrition_id
            db.flush()
        existing = (
            None
            if product.id is None
            else db.scalar(
                select(PriceObservation).where(
                    PriceObservation.product_id == product.id,
                    PriceObservation.store_id == store.id,
                    PriceObservation.observed_at == pr.observed_at,
                    PriceObservation.source_kind == pr.source_kind,
                    PriceObservation.user_id.is_(None),
                )
            )
        )
        if existing is not None:
            report.observations_existing += 1
            continue
        report.observations_new += 1
        if not dry_run:
            db.add(
                PriceObservation(
                    product_id=product.id,
                    store_id=store.id,
                    cents=pr.price_cents,
                    observed_at=pr.observed_at,
                    availability=pr.availability,
                    source_kind=pr.source_kind,
                    source_id=source_id,
                    source_ref=pr.source_url,
                    status="active",
                    review_state="approved",
                )
            )
    if run is not None:
        run.status = "succeeded"
        run.counts = {k: v for k, v in report.to_dict().items() if isinstance(v, int)}
        run.completed_at = datetime.now(UTC)
        db.flush()
    return report
