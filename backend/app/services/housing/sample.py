"""Load the REAL sample housing listings (data/sample/utd_sample_housing.json) for the demo.

The posts were transcribed by hand from screenshots of UTD student group posts that the
project owner shared, with names and phone numbers removed. Each listing's fields were read
by hand and are stored as typed values; the text is redacted again here as a safety net.
Reposts of the same ad are stored once (later copies count as duplicates, not as extra demand).
Living-room ("hall") setups are kept as leads only: the lease may not allow them.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CommuteEstimate,
    HousingListing,
    HousingPost,
    Property,
    PropertyAlias,
    PropertyMention,
    SourceRegistry,
    UniversityProperty,
)
from app.services.housing.intake import LISTING_TTL_DAYS, content_hash
from app.services.housing.normalize import normalize_address, normalize_name
from app.services.housing.redaction import redact

SAMPLE_FILE = Path(__file__).resolve().parents[4] / "data" / "sample" / "utd_sample_housing.json"
METERS_PER_MILE = 1609.344
REASON = "Sample listing added by hand from a post the project owner shared."


def _day(value: str | None) -> datetime | None:
    if not value:
        return None
    d = date.fromisoformat(value)
    return datetime(d.year, d.month, d.day, 12, tzinfo=UTC)


def _source(db: Session, uni_id: uuid.UUID, meta: dict[str, str]) -> SourceRegistry:
    src = db.scalar(
        select(SourceRegistry).where(
            SourceRegistry.kind == "sample_posts", SourceRegistry.external_id == meta["external_id"]
        )
    )
    if src is None:
        src = SourceRegistry(
            university_id=uni_id,
            kind="sample_posts",
            external_id=meta["external_id"],
            label=meta["label"],
            access_basis=meta["access_basis"][:300],
            is_fixture=False,
            enabled=True,
            retention_days=None,
        )
        db.add(src)
        db.flush()
    return src


def _property(db: Session, uni_id: uuid.UUID, p: dict[str, Any]) -> Property:
    norm = normalize_name(p["name"])
    prop = db.scalar(select(Property).where(Property.normalized_name == norm))
    if prop is None:
        prop = Property(canonical_name=p["name"], normalized_name=norm, is_fixture=False)
        db.add(prop)
        db.flush()
    if db.get(UniversityProperty, (uni_id, prop.id)) is None:
        db.add(UniversityProperty(university_id=uni_id, property_id=prop.id))
    prop.address = p["address"]
    prop.normalized_address = normalize_address(p["address"])
    prop.approved = True
    prop.address_verified = True
    for alias in [norm, *(normalize_name(a) for a in p["aliases"])]:
        found = db.scalar(
            select(PropertyAlias).where(
                PropertyAlias.market_id == uni_id, PropertyAlias.normalized_alias == alias
            )
        )
        if found is None:
            db.add(
                PropertyAlias(
                    property_id=prop.id, market_id=uni_id, normalized_alias=alias, source="sample"
                )
            )
    return prop


def load_sample_housing(
    db: Session, uni_id: uuid.UUID, *, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    data = json.loads(SAMPLE_FILE.read_text("utf-8"))
    src = _source(db, uni_id, data["source"])

    props: dict[str, Property] = {}
    for p in data["properties"]:
        prop = _property(db, uni_id, p)
        props[p["key"]] = prop
        db.flush()
        for c in p["commute"]:
            ce = db.scalar(
                select(CommuteEstimate).where(
                    CommuteEstimate.property_id == prop.id, CommuteEstimate.mode == c["mode"]
                )
            )
            if ce is None:
                ce = CommuteEstimate(university_id=uni_id, property_id=prop.id, mode=c["mode"])
                db.add(ce)
            ce.minutes = c["minutes"]
            ce.distance_meters = (
                round(c["miles"] * METERS_PER_MILE) if c["miles"] is not None else None
            )
            ce.monthly_cost_cents = c["cost_cents"]
            ce.source_id = src.id
            ce.observed_at = now
            ce.confidence = c["confidence"]
    db.flush()

    new_posts = listings = 0
    for post in data["posts"]:
        ext_id = post["id"]
        if db.scalar(
            select(HousingPost).where(
                HousingPost.source_id == src.id, HousingPost.external_post_id == ext_id
            )
        ):
            continue  # already loaded; the loader is idempotent
        published = _day(post["published"])
        assert published is not None
        text = redact(post["text"]).text
        main_prop = props[post["properties"][0]]
        hp = HousingPost(
            source_id=src.id,
            university_id=uni_id,
            external_post_id=ext_id,
            content_hash=content_hash(text, published),
            redacted_text=text,
            consent_basis=data["source"]["access_basis"][:300],
            published_at=published,
            imported_at=now,
            review_status="approved",
            review_reason=REASON,
            listing_type=post["listing_type"],
            mention_type=post["mention_type"],
            extraction={"entered_by_hand": True, "group": post["group"]},
            property_id=main_prop.id,
            expires_at=published + timedelta(days=LISTING_TTL_DAYS),
        )
        db.add(hp)
        db.flush()
        new_posts += 1
        for key in post["properties"]:
            db.add(
                PropertyMention(
                    post_id=hp.id,
                    property_id=props[key].id,
                    mention_type=post["mention_type"],
                    published_at=published,
                    dedupe_cluster=str(hp.id),
                )
            )
        for i, extra in enumerate(post.get("repost_dates", [])):
            again = _day(extra)
            assert again is not None
            db.add(
                HousingPost(
                    source_id=src.id,
                    university_id=uni_id,
                    external_post_id=f"{ext_id}-repost-{i + 1}",
                    content_hash=content_hash(text, again),
                    redacted_text=None,
                    consent_basis=hp.consent_basis,
                    published_at=again,
                    imported_at=now,
                    review_status="duplicate",
                    review_reason="Same ad posted again; counted once.",
                    duplicate_of_id=hp.id,
                    listing_type=post["listing_type"],
                    mention_type=post["mention_type"],
                    extraction={"entered_by_hand": True},
                    property_id=main_prop.id,
                )
            )
        for n, ls in enumerate(post["listings"]):
            until = _day(ls["available_until"])
            owner = hp
            if n > 0:
                # One listing per post row: a second price in the same ad (for example shared
                # and private) gets its own row with the same text and no extra mention.
                owner = HousingPost(
                    source_id=src.id,
                    university_id=uni_id,
                    external_post_id=f"{ext_id}-option-{n + 1}",
                    content_hash=content_hash(f"{text} option {n + 1}", published),
                    redacted_text=text,
                    consent_basis=hp.consent_basis,
                    published_at=published,
                    imported_at=now,
                    review_status="approved",
                    review_reason=REASON,
                    listing_type=hp.listing_type,
                    mention_type=hp.mention_type,
                    extraction={"entered_by_hand": True, "option_of": ext_id},
                    property_id=main_prop.id,
                    expires_at=hp.expires_at,
                )
                db.add(owner)
                db.flush()
            db.add(
                HousingListing(
                    post_id=owner.id,
                    university_id=uni_id,
                    property_id=main_prop.id,
                    rent_cents=ls["rent_cents"],
                    rent_high_cents=ls.get("rent_high_cents"),
                    rent_basis=ls["rent_basis"],
                    room_type=ls["room_type"],
                    bedrooms=ls["bedrooms"],
                    bathrooms=ls["bathrooms"],
                    occupancy=ls["occupancy"],
                    utilities_status=ls["utilities"],
                    available_from=_day(ls["available_from"]),
                    available_until=until,
                    # A hall or living-room space is a lead, never a ranked recommendation.
                    status="lead" if post.get("hall") else "active",
                    confidence=0.9,
                    expires_at=until or published + timedelta(days=LISTING_TTL_DAYS),
                )
            )
            listings += 1
    db.flush()
    return {
        "properties": len(props),
        "new_posts": new_posts,
        "listings": listings,
        "left_out": len(data["left_out"]),
    }
