"""Redaction and deterministic extraction over the 32 synthetic posts (spec 4.2, 13)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.services.housing.extraction import DeterministicExtractor, Extraction, validate_extraction
from app.services.housing.normalize import is_generic, normalize_address, normalize_name
from app.services.housing.redaction import redact

FIXTURE = (
    Path(__file__).resolve().parents[2] / "data" / "fixtures" / "synthetic_utd_housing_posts.json"
)
POSTS: list[dict[str, Any]] = json.loads(FIXTURE.read_text())["posts"]
TODAY = date(2026, 12, 8)
FIELDS = set(Extraction.model_fields) - {"evidence_spans", "confidence", "warnings"}


def test_fixture_has_at_least_30_posts() -> None:
    assert len(POSTS) >= 30


@pytest.mark.parametrize("post", POSTS, ids=[p["id"] for p in POSTS])
def test_post_extraction_matches_expected(post: dict[str, Any]) -> None:
    red = redact(post["text"])
    for kind in post["expected"].get("redacted", []):
        assert red.removed.get(kind, 0) >= 1, (kind, red)
    published = TODAY - timedelta(days=post["days_ago"])
    ex = DeterministicExtractor().extract(red.text, published=published)
    for key, want in post["expected"].items():
        if key in FIELDS:
            got = getattr(ex, key)
            if isinstance(got, date):
                got = got.isoformat()
            assert got == want, (key, got, want, red.text)
    for w in post["expected"].get("warnings", []):
        assert w in ex.warnings, (w, ex.warnings)
    # Evidence spans point at real text.
    for e in ex.evidence_spans:
        assert red.text[e.start : e.end] == e.text


def test_redaction_removes_every_planted_contact() -> None:
    for p in POSTS:
        text = redact(p["text"]).text
        for leak in (
            "555-01",
            "555.01",
            "5550100",
            "@example.com",
            "gmail dot com",
            "@comet",
            "Maria",
            "Priya",
            "Jordan Lee",
        ):
            assert leak not in text, (p["id"], leak, text)


def test_redaction_keeps_property_names_and_prices() -> None:
    r = redact("Contact Example Apartments leasing office. Rent $450. Thanks!")
    assert "Example Apartments" in r.text and "$450" in r.text
    assert r.total == 0


def test_malicious_text_is_only_data() -> None:
    post = next(p for p in POSTS if p["id"] == "p26")
    ex = DeterministicExtractor().extract(redact(post["text"]).text)
    # The parser never reads instructions; it reports the conflict instead of obeying.
    assert ex.monthly_rent_cents == 57500 or "multiple_prices" in ex.warnings
    assert set(ex.model_dump()) == set(Extraction.model_fields)


def test_schema_rejects_non_conforming_output() -> None:
    assert validate_extraction({"rent_basis": "per_week"}) is None
    assert validate_extraction({"monthly_rent_cents": -5}) is None
    assert validate_extraction({"approved": True}) is None  # extra keys are refused
    assert (
        validate_extraction({"monthly_rent_cents": 50000, "monthly_rent_high_cents": 40000}) is None
    )
    assert validate_extraction({"listing_type": "offer"}) is not None


def test_weekly_conversion_only_when_stated() -> None:
    x = DeterministicExtractor()
    assert x.extract("Room for rent $150/week each").monthly_rent_cents == 65000
    plain = x.extract("Room for rent $150 each")
    assert plain.monthly_rent_cents == 15000 and not plain.rent_converted_from_weekly


def test_normalization() -> None:
    assert normalize_name("The Example Apartments!") == "example"
    assert normalize_name("EXAMPLE APTS") == "example"
    assert normalize_address("100 Example Way, Apt #4, Richardson TX") == "100 example way"
    assert normalize_address("1200 Mock Meadows Drive") == "1200 mock meadows dr"
    assert (
        is_generic("the apartments")
        and is_generic("Apartments")
        and not is_generic("Example Apartments")
    )
