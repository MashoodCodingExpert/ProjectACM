"""Housing intake pipeline (spec 4.2).

validate source -> redact -> deduplicate -> extract -> validate schema -> resolve property ->
moderator review -> publish -> (popularity is computed from approved mentions on read).

`HousingSource` has three methods. `authorized_feed` is disabled unless documented
authorization exists. Nothing here scrapes, logs raw text or keeps the original paste.
"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from rapidfuzz import fuzz, process
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    HousingListing,
    HousingPost,
    ImportRun,
    Property,
    PropertyAlias,
    PropertyMention,
    SourceRegistry,
    UniversityProperty,
)
from app.services.housing.extraction import (
    DeterministicExtractor,
    Extraction,
    Extractor,
    validate_extraction,
)
from app.services.housing.normalize import is_generic, normalize_address, normalize_name
from app.services.housing.redaction import redact

log = logging.getLogger("app.housing")

PASTE_SOURCE_KIND = "housing_paste"
CSV_SOURCE_KINDS = {"housing_csv"}
LISTING_TTL_DAYS = 30
DEFAULT_RETENTION_DAYS = 30
CROSS_POST_SIMILARITY = 92
CROSS_POST_WINDOW_DAYS = 60
AUTO_MATCH = 95
REVIEW_MATCH = 80
MIN_TEXT, MAX_TEXT = 20, 5000
MAX_CSV_BYTES, MAX_CSV_ROWS = 2 * 1024 * 1024, 2000
CSV_COLUMNS = (
    "external_post_id",
    "source_id",
    "university_id",
    "published_at",
    "imported_at",
    "post_text_redacted",
    "source_url_optional",
    "consent_or_access_basis",
)


class IntakeError(ValueError):
    def __init__(self, code: str, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.field = code, message, field


# ------------------------------------------------------------------ sources


def ensure_paste_source(db: Session, university_id: uuid.UUID) -> SourceRegistry:
    src = db.scalar(
        select(SourceRegistry).where(
            SourceRegistry.kind == PASTE_SOURCE_KIND,
            SourceRegistry.university_id == university_id,
        )
    )
    if src is None:
        src = SourceRegistry(
            university_id=university_id,
            kind=PASTE_SOURCE_KIND,
            external_id=f"student-paste-{university_id}",
            label="Student paste-in",
            access_basis=(
                "A student pastes text they can view and confirms they may share it. Contact "
                "details are removed before storage and the original text is discarded."
            ),
            is_fixture=False,
            enabled=True,
            retention_days=DEFAULT_RETENTION_DAYS,
        )
        db.add(src)
        db.flush()
    return src


def ensure_feed_source(db: Session, university_id: uuid.UUID) -> SourceRegistry:
    """The future authorized feed: registered but disabled (ENABLE_AUTHORIZED_HOUSING_FEED)."""
    src = db.scalar(
        select(SourceRegistry).where(
            SourceRegistry.kind == "housing_feed", SourceRegistry.university_id == university_id
        )
    )
    if src is None:
        src = SourceRegistry(
            university_id=university_id,
            kind="housing_feed",
            external_id=f"authorized-feed-{university_id}",
            label="Authorized housing feed (not connected)",
            access_basis="None yet. Requires documented authorization before it can be enabled.",
            enabled=False,
            retention_days=DEFAULT_RETENTION_DAYS,
        )
        db.add(src)
        db.flush()
    return src


# ------------------------------------------------------------------ dedupe and resolution


def content_hash(redacted_text: str, published: datetime | None) -> str:
    norm = " ".join(re.sub(r"[^a-z0-9$ ]+", " ", redacted_text.lower()).split())
    bucket = "undated"
    if published is not None:
        y, w, _ = published.isocalendar()
        bucket = f"{y}-W{w:02d}"
    return hashlib.sha256(f"{bucket}|{norm}".encode()).hexdigest()


@dataclass
class Resolution:
    decision: Literal["matched", "review", "new_candidate", "none"]
    property_id: uuid.UUID | None = None
    candidates: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""


def _market_aliases(db: Session, university_id: uuid.UUID) -> dict[str, uuid.UUID]:
    rows = db.execute(
        select(PropertyAlias.normalized_alias, PropertyAlias.property_id).where(
            PropertyAlias.market_id == university_id
        )
    ).all()
    return {a: pid for a, pid in rows}


def resolve_property(
    db: Session, university_id: uuid.UUID, ex: Extraction, redacted_text: str
) -> Resolution:
    aliases = _market_aliases(db, university_id)
    addr = normalize_address(ex.address)
    addr_match: uuid.UUID | None = None
    if addr:
        addr_match = db.scalar(
            select(Property.id)
            .join(UniversityProperty, UniversityProperty.property_id == Property.id)
            .where(
                UniversityProperty.university_id == university_id,
                Property.normalized_address == addr,
                Property.address_verified.is_(True),
                Property.merged_into_id.is_(None),
            )
        )
    name = ex.property_name
    if name is None:
        # Look for a known, non-generic alias in the text.
        text_norm = " " + normalize_name(redacted_text) + " "
        hits = [
            (a, pid)
            for a, pid in aliases.items()
            if not is_generic(a) and len(a) >= 4 and f" {a} " in text_norm
        ]
        if len({pid for _a, pid in hits}) == 1:
            return Resolution("matched", hits[0][1], reason="alias in text")
        if addr_match:
            return Resolution("matched", addr_match, reason="verified address")
        return Resolution("none", reason="no property named")
    if is_generic(name):
        return Resolution("review", None, reason="generic name; never matched automatically")
    norm = normalize_name(name)
    if norm in aliases:
        return Resolution("matched", aliases[norm], reason="exact alias")
    if addr_match:
        return Resolution("matched", addr_match, reason="verified address")
    scored = process.extract(norm, list(aliases), scorer=fuzz.WRatio, limit=3)
    good = [(a, float(sc)) for a, sc, _i in scored if sc >= REVIEW_MATCH]
    cands: list[dict[str, Any]] = [
        {"property_id": str(aliases[a]), "alias": a, "score": round(sc, 1)} for a, sc in good
    ]
    if good and good[0][1] >= AUTO_MATCH:
        top = aliases[good[0][0]]
        corroborated = (
            addr is not None
            and db.scalar(select(Property.normalized_address).where(Property.id == top)) == addr
        )
        if corroborated:
            return Resolution("matched", top, cands, "fuzzy match with matching address")
        return Resolution("review", None, cands, "close name match needs review")
    if cands:
        return Resolution("review", None, cands, "possible match needs review")
    # Below the review threshold: a pending candidate property for a moderator to confirm.
    prop = Property(
        canonical_name=name,
        normalized_name=norm,
        address=ex.address,
        normalized_address=addr,
        approved=False,
    )
    db.add(prop)
    db.flush()
    db.add(UniversityProperty(university_id=university_id, property_id=prop.id))
    db.add(
        PropertyAlias(
            property_id=prop.id, market_id=university_id, normalized_alias=norm, source="intake"
        )
    )
    db.flush()
    return Resolution("new_candidate", prop.id, [], "new property candidate")


# ------------------------------------------------------------------ intake


@dataclass
class IntakeResult:
    post: HousingPost
    extraction: Extraction
    redaction_counts: dict[str, int]
    duplicate: bool = False
    resolution: Resolution | None = None


def _day(d: date | None) -> datetime | None:
    return None if d is None else datetime(d.year, d.month, d.day, 23, 59, tzinfo=UTC)


def _ingest(
    db: Session,
    *,
    source: SourceRegistry,
    university_id: uuid.UUID,
    text: str,
    published_at: datetime | None,
    external_post_id: str | None,
    source_url: str | None,
    consent_basis: str,
    submitted_by: uuid.UUID | None,
    extractor: Extractor,
    now: datetime,
) -> IntakeResult:
    red = redact(text)
    del text  # the original is never stored or logged
    if len(red.text) < MIN_TEXT:
        raise IntakeError("too_short", "The post is too short to read a listing from.", "text")
    h = content_hash(red.text, published_at)

    existing = None
    if external_post_id:
        existing = db.scalar(
            select(HousingPost).where(
                HousingPost.source_id == source.id,
                HousingPost.external_post_id == external_post_id,
            )
        )
    if existing is None:
        existing = db.scalar(
            select(HousingPost).where(
                HousingPost.source_id == source.id,
                HousingPost.content_hash == h,
                HousingPost.review_status != "removed",
            )
        )
    if existing is not None:
        ex = validate_extraction(existing.extraction) or Extraction()
        return IntakeResult(existing, ex, red.removed, duplicate=True)

    published_date = published_at.date() if published_at else None
    ex = validate_extraction(
        extractor.extract(red.text, published=published_date).model_dump()
    ) or Extraction(warnings=["extraction_failed"])
    resolution = resolve_property(db, university_id, ex, red.text)

    # Cross-post check: similar text with the same rent in the last 60 days (any source).
    since = now - timedelta(days=CROSS_POST_WINDOW_DAYS)
    recent = db.execute(
        select(HousingPost.id, HousingPost.redacted_text, HousingPost.extraction).where(
            HousingPost.university_id == university_id,
            HousingPost.imported_at >= since,
            HousingPost.redacted_text.is_not(None),
            HousingPost.review_status.in_(("pending", "approved")),
        )
    ).all()
    cross_of: uuid.UUID | None = None
    for pid, rtext, rex in recent:
        if rex.get("monthly_rent_cents") != ex.monthly_rent_cents:
            continue
        if fuzz.token_set_ratio(rtext, red.text) >= CROSS_POST_SIMILARITY:
            cross_of = pid
            break

    retention = source.retention_days or DEFAULT_RETENTION_DAYS
    post = HousingPost(
        source_id=source.id,
        university_id=university_id,
        external_post_id=external_post_id,
        content_hash=h,
        redacted_text=red.text,
        source_url=source_url,
        consent_basis=consent_basis,
        published_at=published_at,
        imported_at=now,
        submitted_by=submitted_by,
        review_status="pending",
        review_reason="Possible cross-post of another post" if cross_of else resolution.reason,
        duplicate_of_id=cross_of,
        listing_type=ex.listing_type,
        mention_type=ex.mention_type,
        extraction=ex.model_dump(mode="json") | {"extractor": extractor.version},
        match_candidates=resolution.candidates,
        property_id=resolution.property_id,
        redacted_text_purge_at=now + timedelta(days=retention),
    )
    db.add(post)
    db.flush()
    if ex.listing_type == "offer" or ex.monthly_rent_cents is not None:
        start = published_at or now
        db.add(
            HousingListing(
                post_id=post.id,
                university_id=university_id,
                property_id=resolution.property_id,
                rent_cents=ex.monthly_rent_cents,
                rent_high_cents=ex.monthly_rent_high_cents,
                rent_basis=ex.rent_basis,
                rent_converted_from_weekly=ex.rent_converted_from_weekly,
                room_type=ex.room_type,
                bedrooms=ex.bedrooms,
                bathrooms=ex.bathrooms,
                occupancy=ex.occupants,
                utilities_status=ex.utilities_included,
                utilities_estimate_cents=ex.utilities_estimate_cents,
                available_from=_day(ex.available_from),
                available_until=_day(ex.available_until),
                status="pending",
                confidence=ex.confidence,
                # An explicit end date wins; otherwise listings expire after 30 days.
                expires_at=_day(ex.available_until) or start + timedelta(days=LISTING_TTL_DAYS),
            )
        )
    db.flush()
    log.info(
        "housing post ingested",
        extra={"post_id": str(post.id), "source": source.kind, "redactions": red.total},
    )
    return IntakeResult(post, ex, red.removed, resolution=resolution)


class HousingSource:
    """The three intake methods (spec 4.2)."""

    def __init__(self, db: Session, extractor: Extractor | None = None) -> None:
        self.db = db
        self.extractor = extractor or DeterministicExtractor()

    def submit_redacted_post(
        self,
        *,
        university_id: uuid.UUID,
        user_id: uuid.UUID,
        text: str,
        permission_asserted: bool,
        now: datetime | None = None,
    ) -> IntakeResult:
        if not permission_asserted:
            raise IntakeError(
                "permission_required",
                "Confirm you're allowed to share this text before submitting it.",
                "permission_asserted",
            )
        if not MIN_TEXT <= len(text.strip()) <= MAX_TEXT:
            raise IntakeError(
                "invalid_length", f"Paste between {MIN_TEXT} and {MAX_TEXT} characters.", "text"
            )
        src = ensure_paste_source(self.db, university_id)
        if not src.enabled:
            raise IntakeError("source_disabled", "Listing submissions are paused right now.")
        now = now or datetime.now(UTC)
        return _ingest(
            self.db,
            source=src,
            university_id=university_id,
            text=text,
            published_at=now,
            external_post_id=None,
            source_url=None,
            consent_basis="Student confirmed permission to share",
            submitted_by=user_id,
            extractor=self.extractor,
            now=now,
        )

    def import_csv(
        self,
        text: str,
        *,
        university_id: uuid.UUID,
        dry_run: bool,
        allow_fixture: bool,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        return import_housing_csv(
            self.db,
            text,
            university_id=university_id,
            dry_run=dry_run,
            allow_fixture=allow_fixture,
            extractor=self.extractor,
            now=now,
        )

    def authorized_feed(self) -> None:
        if not get_settings().enable_authorized_housing_feed:
            raise IntakeError(
                "feed_disabled",
                "The authorized housing feed is disabled. It needs documented authorization.",
            )
        raise IntakeError("feed_not_implemented", "No authorized feed is configured.")


def import_housing_csv(
    db: Session,
    text: str,
    *,
    university_id: uuid.UUID,
    dry_run: bool,
    allow_fixture: bool,
    extractor: Extractor | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Admin CSV import: dry run first, then commit only a clean file. Idempotent."""
    extractor = extractor or DeterministicExtractor()
    now = now or datetime.now(UTC)
    errors: list[dict[str, Any]] = []
    if len(text.encode()) > MAX_CSV_BYTES:
        return {
            "dry_run": dry_run,
            "rows": 0,
            "errors": [{"row": 0, "field": "_file", "message": "File is larger than 2 MB"}],
            "committed": False,
        }
    reader = csv.DictReader(io.StringIO(text))
    missing = [c for c in CSV_COLUMNS if c not in (reader.fieldnames or [])]
    if missing:
        return {
            "dry_run": dry_run,
            "rows": 0,
            "committed": False,
            "errors": [{"row": 1, "field": c, "message": "Missing column"} for c in missing],
        }
    rows: list[tuple[int, dict[str, str], SourceRegistry, datetime | None]] = []
    sources: dict[str, SourceRegistry | None] = {}
    n = 0
    for i, raw in enumerate(reader, start=2):
        n += 1
        if n > MAX_CSV_ROWS:
            errors.append({"row": i, "field": "_file", "message": f"More than {MAX_CSV_ROWS} rows"})
            break
        r = {k: (v or "").strip() for k, v in raw.items() if k}

        def err(fieldname: str, message: str, row: int = i) -> None:
            errors.append({"row": row, "field": fieldname, "message": message})

        sid = r["source_id"]
        if sid not in sources:
            try:
                sources[sid] = db.get(SourceRegistry, uuid.UUID(sid))
            except ValueError:
                sources[sid] = None
        src = sources[sid]
        if src is None:
            err("source_id", "Unknown source. Register it in the source registry first.")
            continue
        allowed_kind = src.kind in CSV_SOURCE_KINDS or (src.is_fixture and allow_fixture)
        if not allowed_kind or not src.enabled:
            err("source_id", "This source isn't an approved, enabled housing source.")
            continue
        if r["university_id"] != str(university_id) or (
            src.university_id is not None and src.university_id != university_id
        ):
            err("university_id", "Rows must belong to the selected campus.")
            continue
        if not r["consent_or_access_basis"]:
            err("consent_or_access_basis", "Say how this post was lawfully obtained or consented.")
            continue
        if not MIN_TEXT <= len(r["post_text_redacted"]) <= MAX_TEXT:
            err("post_text_redacted", f"Text must be {MIN_TEXT} to {MAX_TEXT} characters.")
            continue
        url = r["source_url_optional"]
        if url and not url.startswith("https://"):
            err("source_url_optional", "Only https links are stored.")
            continue
        published = None
        if r["published_at"]:
            try:
                published = datetime.fromisoformat(r["published_at"].replace("Z", "+00:00"))
                if published.tzinfo is None:
                    published = published.replace(tzinfo=UTC)
                if published > now + timedelta(days=1):
                    err("published_at", "Date is in the future.")
                    continue
            except ValueError:
                err("published_at", "Use an ISO date, like 2026-12-01.")
                continue
        rows.append((i, r, src, published))

    report: dict[str, Any] = {
        "dry_run": dry_run,
        "rows": n,
        "valid": len(rows),
        "errors": errors[:200],
        "error_count": len(errors),
        "new_posts": 0,
        "duplicates": 0,
        "committed": False,
    }
    if errors and not dry_run:
        return report
    run = None
    if not dry_run:
        run = ImportRun(source_id=None, kind="housing", status="running")
        db.add(run)
        db.flush()
    savepoint = db.begin_nested()
    for _i, r, src, published in rows:
        res = _ingest(
            db,
            source=src,
            university_id=university_id,
            text=r["post_text_redacted"],
            published_at=published,
            external_post_id=r["external_post_id"] or None,
            source_url=r["source_url_optional"] or None,
            consent_basis=r["consent_or_access_basis"],
            submitted_by=None,
            extractor=extractor,
            now=now,
        )
        report["duplicates" if res.duplicate else "new_posts"] += 1
    if dry_run:
        savepoint.rollback()
    else:
        savepoint.commit()
        assert run is not None
        run.status = "succeeded"
        run.counts = {k: v for k, v in report.items() if isinstance(v, int)}
        run.completed_at = datetime.now(UTC)
        report["committed"] = True
        report["import_run_id"] = str(run.id)
    return report


# ------------------------------------------------------------------ moderation


ModerationAction = Literal["approve", "reject", "mark_duplicate", "remove"]


def moderate(
    db: Session,
    post: HousingPost,
    *,
    action: ModerationAction,
    reason: str,
    property_id: uuid.UUID | None = None,
    duplicate_of_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> HousingPost:
    now = now or datetime.now(UTC)
    listing = db.scalar(select(HousingListing).where(HousingListing.post_id == post.id))
    if property_id is not None:
        prop = db.get(Property, property_id)
        linked = db.get(UniversityProperty, (post.university_id, property_id))
        if prop is None or linked is None:
            raise IntakeError("unknown_property", "That property isn't in this campus market.")
        while prop.merged_into_id is not None:
            nxt = db.get(Property, prop.merged_into_id)
            assert nxt is not None
            prop = nxt
        post.property_id = prop.id
        if listing is not None:
            listing.property_id = prop.id
        name = (post.extraction or {}).get("property_name")
        if name and not is_generic(name):
            alias = normalize_name(name)
            exists = db.scalar(
                select(PropertyAlias).where(
                    PropertyAlias.market_id == post.university_id,
                    PropertyAlias.normalized_alias == alias,
                )
            )
            if exists is None:  # keep alias history
                db.add(
                    PropertyAlias(
                        property_id=prop.id,
                        market_id=post.university_id,
                        normalized_alias=alias,
                        source="moderator",
                    )
                )
    post.review_reason = reason[:500]
    if action == "approve":
        post.review_status = "approved"
        if listing is not None:
            usable = post.listing_type == "offer"
            listing.status = "active" if usable else "lead"
        if post.property_id is not None:
            cluster = str(post.duplicate_of_id or post.id)
            db.execute(delete(PropertyMention).where(PropertyMention.post_id == post.id))
            db.add(
                PropertyMention(
                    post_id=post.id,
                    property_id=post.property_id,
                    mention_type=post.mention_type or "neutral",
                    published_at=post.published_at or post.imported_at,
                    dedupe_cluster=cluster,
                )
            )
    elif action == "reject":
        post.review_status = "rejected"
        if listing is not None:
            listing.status = "rejected"
        db.execute(delete(PropertyMention).where(PropertyMention.post_id == post.id))
    elif action == "mark_duplicate":
        if duplicate_of_id is None or duplicate_of_id == post.id:
            raise IntakeError("duplicate_of_required", "Choose the original post.")
        post.review_status = "duplicate"
        post.duplicate_of_id = duplicate_of_id
        if listing is not None:
            listing.status = "rejected"
        db.execute(delete(PropertyMention).where(PropertyMention.post_id == post.id))
    elif action == "remove":
        remove_post(db, post)
    db.flush()
    return post


def remove_post(db: Session, post: HousingPost) -> None:
    """Removal request: drop the text and derived records, keep only the hash."""
    post.review_status = "removed"
    post.redacted_text = None
    post.source_url = None
    post.extraction = {}
    db.execute(delete(PropertyMention).where(PropertyMention.post_id == post.id))
    db.execute(delete(HousingListing).where(HousingListing.post_id == post.id))
    db.flush()


def merge_properties(db: Session, source_id: uuid.UUID, target_id: uuid.UUID) -> None:
    """Merge a duplicate property into another, moving aliases, listings, mentions, commutes."""
    from app.models import CommuteEstimate

    if source_id == target_id:
        raise IntakeError("same_property", "Choose two different properties.")
    src, dst = db.get(Property, source_id), db.get(Property, target_id)
    if src is None or dst is None:
        raise IntakeError("unknown_property", "Property not found.")
    for a in db.scalars(select(PropertyAlias).where(PropertyAlias.property_id == src.id)):
        a.property_id = dst.id
    for lst in db.scalars(select(HousingListing).where(HousingListing.property_id == src.id)):
        lst.property_id = dst.id
    for ce in db.scalars(select(CommuteEstimate).where(CommuteEstimate.property_id == src.id)):
        ce.property_id = dst.id
    for post in db.scalars(select(HousingPost).where(HousingPost.property_id == src.id)):
        post.property_id = dst.id
    for m in db.scalars(select(PropertyMention).where(PropertyMention.property_id == src.id)):
        clash = db.scalar(
            select(PropertyMention).where(
                PropertyMention.post_id == m.post_id, PropertyMention.property_id == dst.id
            )
        )
        if clash:
            db.delete(m)
        else:
            m.property_id = dst.id
    src.merged_into_id = dst.id
    src.approved = False
    db.flush()


def run_maintenance(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Purge redacted text past retention and expire old listings. Safe to run nightly."""
    now = now or datetime.now(UTC)
    purged = 0
    for post in db.scalars(
        select(HousingPost).where(
            HousingPost.redacted_text.is_not(None), HousingPost.redacted_text_purge_at < now
        )
    ):
        post.redacted_text = None
        purged += 1
    expired = 0
    for lst in db.scalars(
        select(HousingListing).where(
            HousingListing.status.in_(("active", "lead", "pending")),
            HousingListing.expires_at < now,
        )
    ):
        lst.status = "expired"
        expired += 1
    db.flush()
    return {"purged_text": purged, "expired_listings": expired}
