"""Housing intake, resolution, moderation, popularity, ranking and API (spec 4.2, 5, 13)."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import (
    CommuteEstimate,
    HousingListing,
    HousingPost,
    Property,
    PropertyAlias,
    PropertyMention,
    SourceRegistry,
    University,
    UniversityProperty,
    User,
)
from app.services.housing.demo import load_demo_housing
from app.services.housing.extraction import Extraction
from app.services.housing.intake import (
    CSV_COLUMNS,
    HousingSource,
    IntakeError,
    import_housing_csv,
    merge_properties,
    moderate,
    resolve_property,
    run_maintenance,
)
from app.services.housing.normalize import normalize_address, normalize_name
from app.services.housing.ranking import (
    RankInputs,
    minimum_occupants,
    normalized_weights,
    popularity,
    rank_housing,
    roommate_split,
)
from tests.test_api import profile_body

NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)


@pytest.fixture
def uni(db: Session, utd_id: str) -> University:
    u = db.get(University, uuid.UUID(utd_id))
    assert u is not None
    return u


def add_property(
    db: Session,
    uni: University,
    name: str,
    *,
    address: str | None = None,
    verified: bool = True,
    occupants: int | None = 4,
    commutes: dict[str, tuple[int | None, int | None]] | None = None,
) -> Property:
    p = Property(
        canonical_name=name,
        normalized_name=normalize_name(name),
        address=address,
        normalized_address=normalize_address(address),
        approved=True,
        address_verified=verified,
        permitted_occupants=occupants,
    )
    db.add(p)
    db.flush()
    db.add(UniversityProperty(university_id=uni.id, property_id=p.id))
    db.add(PropertyAlias(property_id=p.id, market_id=uni.id, normalized_alias=normalize_name(name)))
    for mode, (minutes, cost) in (commutes or {}).items():
        db.add(
            CommuteEstimate(
                university_id=uni.id,
                property_id=p.id,
                mode=mode,
                minutes=minutes,
                monthly_cost_cents=cost,
                observed_at=NOW,
                confidence=0.8,
            )
        )
    db.flush()
    return p


def csv_source(db: Session, uni: University, *, enabled: bool = True) -> SourceRegistry:
    s = SourceRegistry(
        university_id=uni.id,
        kind="housing_csv",
        external_id=f"csv-{uuid.uuid4()}",
        label="Consented posts",
        access_basis="Written consent from posters",
        enabled=enabled,
        retention_days=30,
    )
    db.add(s)
    db.flush()
    return s


def csv_text(rows: list[dict[str, str]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(CSV_COLUMNS))
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


def row(
    src: SourceRegistry, uni: University, pid: str, txt: str, days_ago: int = 2
) -> dict[str, str]:
    return {
        "external_post_id": pid,
        "source_id": str(src.id),
        "university_id": str(uni.id),
        "published_at": (NOW - timedelta(days=days_ago)).isoformat(),
        "imported_at": NOW.isoformat(),
        "post_text_redacted": txt,
        "source_url_optional": "",
        "consent_or_access_basis": "Poster consented in writing",
    }


def ingest(
    db: Session,
    uni: University,
    txt: str,
    *,
    days_ago: int = 2,
    approve: bool = True,
    pid: str | None = None,
) -> HousingPost:
    src = csv_source(db, uni)
    rep = import_housing_csv(
        db,
        csv_text([row(src, uni, pid or str(uuid.uuid4()), txt, days_ago)]),
        university_id=uni.id,
        dry_run=False,
        allow_fixture=False,
        now=NOW,
    )
    assert rep["committed"], rep
    post = db.scalar(select(HousingPost).where(HousingPost.source_id == src.id))
    assert post is not None
    if approve:
        moderate(
            db, post, action="approve", reason="checked", property_id=post.property_id, now=NOW
        )
    return post


# ------------------------------------------------------------------ intake


def test_paste_in_redacts_and_never_stores_original(db: Session, uni: University) -> None:
    user = User(auth_subject="anon:t", role="student")
    db.add(user)
    db.flush()
    original = "Room available at Example Apartments, $450 per person. Text Maria at (469) 555-0199"
    with pytest.raises(IntakeError):
        HousingSource(db).submit_redacted_post(
            university_id=uni.id, user_id=user.id, text=original, permission_asserted=False
        )
    res = HousingSource(db).submit_redacted_post(
        university_id=uni.id, user_id=user.id, text=original, permission_asserted=True, now=NOW
    )
    db.commit()
    assert res.post.review_status == "pending"
    assert "555-0199" not in (res.post.redacted_text or "")
    assert "Maria" not in (res.post.redacted_text or "")
    # The original text is nowhere in the database.
    dump = db.execute(text("SELECT redacted_text, extraction::text FROM housing_posts")).all()
    assert all("555-0199" not in str(r) and "Maria" not in str(r) for r in dump)
    again = HousingSource(db).submit_redacted_post(
        university_id=uni.id, user_id=user.id, text=original, permission_asserted=True, now=NOW
    )
    assert again.duplicate and again.post.id == res.post.id


def test_csv_import_dry_run_commit_idempotent_and_source_rules(
    db: Session, uni: University
) -> None:
    src = csv_source(db, uni)
    rows = [
        row(src, uni, "a1", "Room for rent at Example Apartments $500 per person, Jan 2, 2027.")
    ]
    dry = import_housing_csv(
        db, csv_text(rows), university_id=uni.id, dry_run=True, allow_fixture=False, now=NOW
    )
    assert dry["new_posts"] == 1 and not dry["committed"]
    assert db.scalar(select(func.count()).select_from(HousingPost)) == 0
    first = import_housing_csv(
        db, csv_text(rows), university_id=uni.id, dry_run=False, allow_fixture=False, now=NOW
    )
    again = import_housing_csv(
        db, csv_text(rows), university_id=uni.id, dry_run=False, allow_fixture=False, now=NOW
    )
    assert first["new_posts"] == 1 and again["duplicates"] == 1 and again["new_posts"] == 0

    disabled = csv_source(db, uni, enabled=False)
    bad = import_housing_csv(
        db,
        csv_text(
            [
                row(disabled, uni, "x", "Room for rent $500 per person at Example Apartments"),
                {**row(src, uni, "y", "Room for rent $500"), "source_id": str(uuid.uuid4())},
                {
                    **row(src, uni, "z", "Room for rent $500 per person at Example Apartments"),
                    "consent_or_access_basis": "",
                },
                {
                    **row(src, uni, "w", "Room for rent $500 per person at Example Apartments"),
                    "university_id": str(uuid.uuid4()),
                },
            ]
        ),
        university_id=uni.id,
        dry_run=False,
        allow_fixture=False,
        now=NOW,
    )
    assert not bad["committed"]
    assert {e["field"] for e in bad["errors"]} == {
        "source_id",
        "consent_or_access_basis",
        "university_id",
    }


def test_fixture_source_rejected_outside_demo(db: Session, uni: University) -> None:
    fx = SourceRegistry(
        university_id=uni.id,
        kind="fixture",
        external_id="fx",
        label="fx",
        access_basis="synthetic",
        is_fixture=True,
        enabled=True,
    )
    db.add(fx)
    db.flush()
    rep = import_housing_csv(
        db,
        csv_text([row(fx, uni, "f", "Room for rent $500 per person")]),
        university_id=uni.id,
        dry_run=True,
        allow_fixture=False,
        now=NOW,
    )
    assert rep["error_count"] == 1


def test_authorized_feed_is_disabled(db: Session) -> None:
    with pytest.raises(IntakeError) as e:
        HousingSource(db).authorized_feed()
    assert e.value.code == "feed_disabled"


def test_cross_post_flagged_for_review(db: Session, uni: University) -> None:
    add_property(db, uni, "Example Apartments")
    ingest(db, uni, "Room available at Example Apartments, $450/person monthly, utilities extra.")
    second = ingest(
        db,
        uni,
        "Room available at Example Apartments $450/person monthly, utilities extra!!",
        approve=False,
    )
    assert second.duplicate_of_id is not None
    assert "cross-post" in (second.review_reason or "")


# ------------------------------------------------------------------ resolution


def _ex(**kw: Any) -> Extraction:
    return Extraction(**kw)


def test_resolution_thresholds(db: Session, uni: University) -> None:
    ex_prop = add_property(db, uni, "Example Apartments", address="100 Example Way")
    add_property(db, uni, "Demo Ridge Apartments")
    # exact alias
    r = resolve_property(db, uni.id, _ex(property_name="The Example Apts"), "")
    assert r.decision == "matched" and r.property_id == ex_prop.id
    # verified address
    r = resolve_property(
        db, uni.id, _ex(property_name="Something Else Place", address="100 Example Way"), ""
    )
    assert r.decision == "matched" and r.property_id == ex_prop.id
    # near-identical name without corroborating address -> review, never auto-merge
    r = resolve_property(db, uni.id, _ex(property_name="Examples Apartments"), "")
    assert r.decision == "review" and r.candidates and r.candidates[0]["score"] >= 80
    # similar name (80-94) -> review
    r = resolve_property(db, uni.id, _ex(property_name="Demo Ridges Apartments"), "")
    assert r.decision == "review"
    # unrelated -> pending candidate, not approved
    r = resolve_property(db, uni.id, _ex(property_name="Totally Different Lofts"), "")
    assert r.decision == "new_candidate"
    cand = db.get(Property, r.property_id)
    assert cand is not None and not cand.approved
    # generic names never match
    r = resolve_property(db, uni.id, _ex(property_name="The Apartments"), "")
    assert r.decision == "review" and r.property_id is None
    # alias found in text when no name was extracted
    r = resolve_property(db, uni.id, _ex(), "loved demo ridge, quiet")
    assert r.decision == "matched"


def test_merge_moves_records_and_keeps_aliases(db: Session, uni: University) -> None:
    a = add_property(db, uni, "Example Apartments")
    b = add_property(db, uni, "Second Sample Lofts")
    post = ingest(db, uni, "Loved Second Sample Lofts, would live there again.")
    assert post.property_id == b.id
    merge_properties(db, b.id, a.id)
    db.flush()
    assert (
        db.scalar(
            select(func.count())
            .select_from(PropertyMention)
            .where(PropertyMention.property_id == a.id)
        )
        == 1
    )
    aliases = set(
        db.scalars(select(PropertyAlias.normalized_alias).where(PropertyAlias.property_id == a.id))
    )
    assert {"example", "second sample lofts"} <= aliases


# ------------------------------------------------------------------ popularity


def test_popularity_counts_distinct_and_separates_ads(db: Session, uni: University) -> None:
    p = add_property(db, uni, "Fixture Commons")
    q = add_property(db, uni, "Specimen Lofts")
    ingest(db, uni, "Highly recommend Fixture Commons, great management.", days_ago=1)
    ingest(db, uni, "Avoid Fixture Commons, roaches.", days_ago=100)
    ingest(db, uni, "Fixture Commons was fine, nothing special.", days_ago=200)  # outside window
    ad = "Room for rent at Specimen Lofts $600 per person, utilities included."
    first = ingest(db, uni, ad, days_ago=3)
    repeat = ingest(db, uni, ad + " ", days_ago=3, approve=False)
    moderate(db, repeat, action="approve", reason="ok", property_id=q.id, now=NOW)
    assert repeat.duplicate_of_id == first.id  # same cluster: counted once
    pops = popularity(db, uni.id, NOW)
    fp = pops[p.id]
    assert (fp.recommendations, fp.complaints, fp.neutral) == (1, 1, 0)
    assert fp.weighted_discussion == pytest.approx(0.5 ** (1 / 90) + 0.5 ** (100 / 90), rel=1e-6)
    assert pops[q.id].advertisements == 1 and pops[q.id].label == "listing_activity"


# ------------------------------------------------------------------ ranking


def offer(
    db: Session, uni: University, name: str, rent: int, *, extra: str = "", days_ago: int = 2
) -> HousingPost:
    return ingest(
        db,
        uni,
        f"Room for rent at {name}, ${rent} per person, private bedroom, utilities included, "
        f"available Jan 2, 2027. {extra}",
        days_ago=days_ago,
    )


def test_ranking_cost_vs_commute_and_hard_limits(db: Session, uni: University) -> None:
    add_property(db, uni, "Pricey Close Apartments", commutes={"walk": (5, 0)})
    add_property(db, uni, "Far Cheap Apartments", commutes={"walk": (40, 0)})
    add_property(db, uni, "Unknown Commute Apartments")
    offer(db, uni, "Pricey Close Apartments", 690)
    offer(db, uni, "Far Cheap Apartments", 200)
    offer(db, uni, "Unknown Commute Apartments", 300)
    base = {
        "university_id": uni.id,
        "max_rent_cents": 70000,
        "max_commute_minutes": 45,
        "transport_modes": ["walk"],
        "move_in_date": date(2027, 1, 5),
    }
    out = rank_housing(db, RankInputs(**base), now=NOW)
    names = [c["property_name"] for c in out["candidates"]]
    assert "Unknown Commute Apartments" not in names  # unknown hard factor can't pass
    assert any(e["code"] == "commute_unknown" for e in out["exclusions"])
    # With default weights affordability (0.45) beats commute (0.25) here.
    assert names[0] == "Far Cheap Apartments"
    # Commute-heavy weights flip the order.
    out2 = rank_housing(
        db, RankInputs(**base, weights={"affordability": 0.1, "commute": 0.9}), now=NOW
    )
    assert out2["candidates"][0]["property_name"] == "Pricey Close Apartments"
    c = out["candidates"][0]
    assert set(c["components"]) == {
        "affordability",
        "commute",
        "popularity",
        "preference",
        "reliability",
    }
    assert "popularity" in c["missing_factors"]  # zero mentions anywhere -> factor left out
    assert c["effective_cost_cents"] == 20000
    # Reproducible.
    assert rank_housing(db, RankInputs(**base), now=NOW)["candidates"] == out["candidates"]
    # Over the rent cap is excluded.
    out3 = rank_housing(db, RankInputs(**{**base, "max_rent_cents": 50000}), now=NOW)
    assert [c["property_name"] for c in out3["candidates"]] == ["Far Cheap Apartments"]
    assert any(e["code"] == "over_max_rent" for e in out3["exclusions"])


def test_ranking_whole_unit_share_occupancy_and_ties(db: Session, uni: University) -> None:
    add_property(db, uni, "Duo Unit Apartments", occupants=2, commutes={"bike": (10, 0)})
    add_property(db, uni, "Crowded Unit Apartments", occupants=2, commutes={"bike": (10, 0)})
    add_property(db, uni, "Tie A Apartments", commutes={"bike": (10, 0)})
    add_property(db, uni, "Tie B Apartments", commutes={"bike": (10, 0)})
    ingest(
        db,
        uni,
        "Whole 2x2 at Duo Unit Apartments $1,200 total for the apartment, "
        "2 people, utilities included. Available Jan 2, 2027.",
    )
    ingest(
        db,
        uni,
        "Whole 3x2 at Crowded Unit Apartments $1,500 total for the apartment, "
        "3 people, utilities included. Available Jan 2, 2027.",
    )
    offer(db, uni, "Tie A Apartments", 500, days_ago=5)
    offer(db, uni, "Tie B Apartments", 500, days_ago=2)
    out = rank_housing(db, RankInputs(university_id=uni.id, max_rent_cents=80000), now=NOW)
    by = {c["property_name"]: c for c in out["candidates"]}
    assert by["Duo Unit Apartments"]["rent_cents"] == 60000
    assert any(e["code"] == "occupancy_over_lease_limit" for e in out["exclusions"])
    order = [c["property_name"] for c in out["candidates"]]
    # Equal cost: the fresher listing ranks first (higher reliability, then freshness tie-break).
    assert order.index("Tie B Apartments") < order.index("Tie A Apartments")


def test_existing_housing_is_a_locked_candidate(db: Session, uni: University) -> None:
    out = rank_housing(
        db,
        RankInputs(university_id=uni.id, existing_rent_cents=43000, existing_utilities_cents=6000),
        now=NOW,
    )
    assert out["existing"]["locked"] and out["existing"]["effective_cost_cents"] == 49000


def test_unknown_availability_is_a_discovery_lead(db: Session, uni: University) -> None:
    add_property(db, uni, "Vague Apartments", commutes={"walk": (10, 0)})
    ingest(db, uni, "Room for rent at Vague Apartments $500 per person.")
    out = rank_housing(db, RankInputs(university_id=uni.id, move_in_date=date(2027, 1, 5)), now=NOW)
    assert out["candidates"] == []
    assert out["discovery"][0]["property_name"] == "Vague Apartments"


def test_weights_normalize() -> None:
    w = normalized_weights({"affordability": 2, "commute": 2})
    assert w["affordability"] == pytest.approx(0.5) and w["popularity"] == 0


def test_roommate_calculator() -> None:
    out = roommate_split(shared_monthly_cents=100_001, occupants=3, individual_cents=500)
    assert sum(out["per_person_cents"]) == 100_001 + 3 * 500
    custom = roommate_split(
        shared_monthly_cents=100_000, occupants=2, shares_percent=[Fraction(60), Fraction(40)]
    )
    assert custom["per_person_cents"] == [60_000, 40_000]
    with pytest.raises(ValueError):
        roommate_split(shared_monthly_cents=1000, occupants=2, shares_percent=[Fraction(50)] * 3)
    with pytest.raises(ValueError):
        roommate_split(
            shared_monthly_cents=1000, occupants=2, shares_percent=[Fraction(70), Fraction(40)]
        )
    assert minimum_occupants(
        shared_monthly_cents=180_000, per_person_budget_cents=60_000, permitted_occupants=4
    ) == {"feasible": True, "minimum": 3}
    bad = minimum_occupants(
        shared_monthly_cents=300_000, per_person_budget_cents=60_000, permitted_occupants=4
    )
    assert not bad["feasible"] and bad["minimum"] == 5


# ------------------------------------------------------------------ retention and moderation


def test_retention_purge_and_listing_expiry(db: Session, uni: University) -> None:
    add_property(db, uni, "Example Apartments")
    post = ingest(db, uni, "Room for rent at Example Apartments $500 per person.", days_ago=40)
    listing = db.scalar(select(HousingListing).where(HousingListing.post_id == post.id))
    assert listing is not None
    out = run_maintenance(db, now=NOW + timedelta(days=31))
    assert out["purged_text"] >= 1 and out["expired_listings"] >= 1
    assert post.redacted_text is None and post.content_hash
    assert listing.status == "expired"


def test_moderation_reject_duplicate_and_remove(db: Session, uni: University) -> None:
    add_property(db, uni, "Example Apartments")
    a = ingest(db, uni, "Loved Example Apartments, great management.")
    b = ingest(db, uni, "Avoid Example Apartments, mold everywhere.", approve=False)
    moderate(db, b, action="reject", reason="Unverifiable claim", now=NOW)
    assert b.review_status == "rejected"
    c = ingest(db, uni, "Example Apartments is great, would live there again!", approve=False)
    moderate(db, c, action="mark_duplicate", reason="Same poster", duplicate_of_id=a.id, now=NOW)
    assert c.review_status == "duplicate"
    moderate(db, a, action="remove", reason="Removal request", now=NOW)
    assert a.redacted_text is None and a.review_status == "removed"
    assert db.scalar(select(func.count()).select_from(PropertyMention)) == 0


# ------------------------------------------------------------------ API


def test_api_rank_details_and_roommates(
    client: TestClient, auth: dict[str, str], db: Session, uni: University
) -> None:
    load_demo_housing(db, uni.id, today=date.today())
    db.commit()
    body = profile_body(
        str(uni.id),
        housing={
            "mode": "search",
            "max_rent_cents": 70000,
            "transport_modes": ["walk", "bike"],
            "max_commute_minutes": 30,
            "move_in_date": "2027-01-10",
        },
    )
    assert client.put("/api/v1/profile", json=body, headers=auth).status_code == 200

    ranked = client.post("/api/v1/housing/rank", headers=auth, json={}).json()
    top = ranked["candidates"][0]
    assert top["commute"]["minutes"] <= 30 and top["rent_cents"] is not None
    assert ranked["demo_data"] is True

    details = client.get(f"/api/v1/housing/properties/{top['property_id']}", headers=auth).json()
    assert details["name"] == top["property_name"] and details["commutes"]
    assert all("555" not in str(lst) for lst in details["listings"])

    bad_w = client.post("/api/v1/housing/rank", headers=auth, json={"weights": {"vibes": 1}})
    assert bad_w.status_code == 422

    rm = client.post(
        "/api/v1/housing/roommates",
        headers=auth,
        json={
            "shared_monthly_cents": 150000,
            "occupants": 3,
            "per_person_budget_cents": 60000,
            "permitted_occupants": 4,
        },
    )
    assert rm.json()["per_person_cents"] == [50000, 50000, 50000]
    assert rm.json()["minimum_occupants"]["minimum"] == 3


def test_sample_listings_from_real_posts(db: Session, uni: University) -> None:
    from app.models import HousingListing
    from app.services.housing.sample import load_sample_housing

    now = datetime(2026, 12, 9, 18, tzinfo=UTC)
    first = load_sample_housing(db, uni.id, now=now)
    again = load_sample_housing(db, uni.id, now=now)  # idempotent
    db.commit()
    assert first["properties"] == 4 and first["listings"] == 14 and again["new_posts"] == 0
    posts = db.scalars(select(HousingPost)).all()
    texts = " ".join(p.redacted_text or "" for p in posts)
    # No phone numbers survive, and reposts are stored once as duplicates.
    import re

    assert not re.search(r"\d{3}[-) ]\s?\d{3}-\d{4}", texts)
    dupes = [p for p in posts if p.review_status == "duplicate"]
    assert len(dupes) == 3 and all(p.redacted_text is None for p in dupes)
    hall = db.scalars(select(HousingListing).where(HousingListing.room_type == "other")).one()
    assert hall.status == "lead"  # living-room setups are never ranked

    ranked = rank_housing(
        db,
        RankInputs(
            university_id=uni.id,
            max_rent_cents=80000,
            transport_modes=["walk", "car"],
            max_commute_minutes=45,
            move_in_date=date(2027, 1, 10),
            utilities_estimate_cents=6000,
        ),
        now=now,
    )
    names = {c["property_name"] for c in ranked["candidates"]}
    assert {"Northside Apartments", "The Pearl on Frankford"} <= names
    reasons = {e["code"] for e in ranked["exclusions"]}
    assert "rent_basis_unknown" in reasons  # the ad that doesn't say per person or whole unit
