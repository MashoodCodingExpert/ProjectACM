"""Load SYNTHETIC housing fixtures for demo mode: invented properties, commutes and posts.

Posts go through the real CSV import (redaction, extraction, dedupe, resolution). Posts that
resolve cleanly are auto-approved with a reason that says so; the rest stay in the review
queue so the admin screen has something to show.
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CommuteEstimate,
    HousingPost,
    Property,
    PropertyAlias,
    SourceRegistry,
    UniversityProperty,
)
from app.services.housing.intake import (
    CSV_COLUMNS,
    ensure_feed_source,
    ensure_paste_source,
    import_housing_csv,
    moderate,
)
from app.services.housing.normalize import normalize_address, normalize_name

FIXTURE_DIR = Path(__file__).resolve().parents[4] / "data" / "fixtures"
METERS_PER_MILE = 1609.344
DEMO_REASON = "Synthetic demo post, approved automatically for the demo."


def _fixture_source(db: Session, uni_id: uuid.UUID, external_id: str, label: str) -> SourceRegistry:
    src = db.scalar(
        select(SourceRegistry).where(
            SourceRegistry.kind == "fixture", SourceRegistry.external_id == external_id
        )
    )
    if src is None:
        src = SourceRegistry(
            university_id=uni_id,
            kind="fixture",
            external_id=external_id,
            label=label,
            access_basis="Synthetic data written for local development and demos.",
            is_fixture=True,
            enabled=True,
            retention_days=30,
        )
        db.add(src)
        db.flush()
    return src


def load_demo_housing(
    db: Session, uni_id: uuid.UUID, *, today: date | None = None
) -> dict[str, Any]:
    today = today or datetime.now(UTC).date()
    now = datetime(today.year, today.month, today.day, 12, tzinfo=UTC)
    ensure_paste_source(db, uni_id)
    ensure_feed_source(db, uni_id)
    prop_src = _fixture_source(
        db, uni_id, "demo-properties", "Synthetic demo properties and commutes"
    )
    post_src = _fixture_source(db, uni_id, "demo-housing-posts", "Synthetic demo housing posts")

    pdata = json.loads((FIXTURE_DIR / "synthetic_utd_properties.json").read_text("utf-8"))
    for p in pdata["properties"]:
        norm = normalize_name(p["name"])
        prop = db.scalar(
            select(Property).where(Property.normalized_name == norm, Property.is_fixture.is_(True))
        )
        if prop is None:
            prop = Property(canonical_name=p["name"], normalized_name=norm, is_fixture=True)
            db.add(prop)
            db.flush()
            db.add(UniversityProperty(university_id=uni_id, property_id=prop.id))
        prop.address = p["address"]
        prop.normalized_address = normalize_address(p["address"].replace(" (synthetic)", ""))
        prop.approved = True
        prop.address_verified = True  # verified only in the sense that we invented it
        prop.permitted_occupants = p["permitted_occupants"]
        for alias in [norm, *(normalize_name(a) for a in p["aliases"])]:
            exists = db.scalar(
                select(PropertyAlias).where(
                    PropertyAlias.market_id == uni_id, PropertyAlias.normalized_alias == alias
                )
            )
            if exists is None:
                db.add(
                    PropertyAlias(
                        property_id=prop.id,
                        market_id=uni_id,
                        normalized_alias=alias,
                        source="fixture",
                    )
                )
        miles = p["distance_miles"]
        for mode, minutes in p["commute"].items():
            ce = db.scalar(
                select(CommuteEstimate).where(
                    CommuteEstimate.property_id == prop.id, CommuteEstimate.mode == mode
                )
            )
            if ce is None:
                ce = CommuteEstimate(university_id=uni_id, property_id=prop.id, mode=mode)
                db.add(ce)
            ce.minutes = minutes
            ce.distance_meters = round(miles * METERS_PER_MILE)
            # Car: parking plus an invented fuel figure. Walk and bike: $0. Transit: unknown.
            ce.monthly_cost_cents = (
                p["car_parking_cents"] + round(miles * 2 * 22 * 15)
                if mode == "car"
                else 0
                if mode in ("walk", "bike")
                else None
            )
            ce.source_id = prop_src.id
            ce.observed_at = now
            ce.confidence = 0.5
    db.flush()

    posts = json.loads((FIXTURE_DIR / "synthetic_utd_housing_posts.json").read_text("utf-8"))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(CSV_COLUMNS))
    w.writeheader()
    for post in posts["posts"]:
        published = now - timedelta(days=post["days_ago"])
        w.writerow(
            {
                "external_post_id": post["id"],
                "source_id": str(post_src.id),
                "university_id": str(uni_id),
                "published_at": published.isoformat(),
                "imported_at": now.isoformat(),
                "post_text_redacted": post["text"],
                "source_url_optional": "",
                "consent_or_access_basis": "Synthetic post written for testing",
            }
        )
    report = import_housing_csv(
        db, buf.getvalue(), university_id=uni_id, dry_run=False, allow_fixture=True, now=now
    )
    approved = 0
    for hp in db.scalars(
        select(HousingPost).where(
            HousingPost.source_id == post_src.id, HousingPost.review_status == "pending"
        )
    ):
        if hp.property_id is None or hp.duplicate_of_id is not None:
            continue
        prop = db.get(Property, hp.property_id)
        if prop is None or not prop.approved:
            continue
        moderate(db, hp, action="approve", reason=DEMO_REASON, property_id=hp.property_id, now=now)
        approved += 1
    return {"properties": len(pdata["properties"]), "import": report, "auto_approved": approved}
