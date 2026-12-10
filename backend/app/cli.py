"""Seed and maintenance CLI.

uv run python -m app.cli seed            # UTD registry record only (safe in production)
uv run python -m app.cli seed --demo     # plus demo data: synthetic prices and costs, sample homes
uv run python -m app.cli housing-maintenance  # nightly: purge old post text, expire listings
uv run python -m app.cli worker          # run the plan job worker (production)
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_sessionmaker
from app.models import CampusCostDefault, ImportRun, SourceRegistry, University
from app.services.expense_categories import CATEGORY_BY_KEY
from app.services.food_catalog import load_demo_food_catalog
from app.services.housing.intake import ensure_feed_source, ensure_paste_source, run_maintenance
from app.services.housing.sample import load_sample_housing


def run_worker() -> None:
    import signal
    import threading

    from app.workers import handlers  # noqa: F401  (registers job kinds)
    from app.workers.jobs import run_forever, wake

    stop = threading.Event()

    def _stop(*_: object) -> None:
        stop.set()
        wake()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    print("Worker running. Stop with Ctrl+C.", flush=True)
    run_forever(stop)


REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "data" / "fixtures"

# Public campus address. lat/lng are approximate and anchor_verified stays false until an admin
# confirms the campus anchor point (spec section 4.1).
UTD = {
    "slug": "utd",
    "name": "The University of Texas at Dallas",
    "city": "Richardson",
    "state": "TX",
    "timezone": "America/Chicago",
    "campus_address": "800 W Campbell Rd, Richardson, TX 75080",
    "lat": 32.9858,
    "lng": -96.7501,
}


def seed_university(db: Session) -> University:
    uni = db.scalar(select(University).where(University.slug == UTD["slug"]))
    if uni is None:
        uni = University(**UTD, anchor_verified=False, active=True)
        db.add(uni)
        db.flush()
    return uni


def load_demo_cost_defaults(db: Session, uni: University, path: Path | None = None) -> int:
    path = path or FIXTURE_DIR / "synthetic_utd_campus_cost_defaults.csv"
    src = db.scalar(
        select(SourceRegistry).where(
            SourceRegistry.kind == "fixture", SourceRegistry.external_id == "utd-cost-defaults"
        )
    )
    if src is None:
        src = SourceRegistry(
            university_id=uni.id,
            kind="fixture",
            external_id="utd-cost-defaults",
            label="Synthetic demo estimates (not real UTD data)",
            access_basis="Synthetic data written for local development and demos.",
            is_fixture=True,
            enabled=True,
        )
        db.add(src)
        db.flush()

    run = ImportRun(source_id=src.id, kind="campus_cost_defaults", status="running")
    db.add(run)
    count = 0
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            cat = row["category"].strip()
            if cat not in CATEGORY_BY_KEY:
                raise ValueError(f"Unknown category in fixture: {cat}")
            low, typ, high = (int(row[k]) for k in ("low_cents", "typical_cents", "high_cents"))
            if not 0 <= low <= typ <= high:
                raise ValueError(f"Bad range for {cat}")
            observed = datetime.fromisoformat(row["observed_at"]).replace(tzinfo=UTC)
            existing = db.scalar(
                select(CampusCostDefault).where(
                    CampusCostDefault.university_id == uni.id, CampusCostDefault.category == cat
                )
            )
            target = existing or CampusCostDefault(university_id=uni.id, category=cat)
            target.low_cents, target.typical_cents, target.high_cents = low, typ, high
            target.source_id = src.id
            target.observed_at = observed
            target.status = "fixture"
            target.note = row.get("note")
            if existing is None:
                db.add(target)
            count += 1
    run.status = "succeeded"
    run.counts = {"upserted": count}
    run.completed_at = datetime.now(UTC)
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    seed = sub.add_parser("seed")
    seed.add_argument("--demo", action="store_true", help="also load synthetic fixtures")
    sub.add_parser("housing-maintenance", help="purge old post text and expire listings")
    sub.add_parser("worker", help="run the durable plan job worker until stopped")
    args = parser.parse_args(argv)

    settings = get_settings()
    with get_sessionmaker()() as db:
        if args.cmd == "seed":
            uni = seed_university(db)
            ensure_paste_source(db, uni.id)
            ensure_feed_source(db, uni.id)
            if args.demo or settings.demo_mode:
                if settings.environment == "production":
                    print("Refusing to load fixtures in production.", file=sys.stderr)
                    return 2
                n = load_demo_cost_defaults(db, uni)
                print(f"Loaded {n} synthetic campus cost defaults.")
                rep = load_demo_food_catalog(db, uni.id)
                if rep.errors:
                    print(f"Food fixture errors: {rep.to_dict()['errors']}", file=sys.stderr)
                    return 1
                print(
                    f"Loaded synthetic food catalog: {rep.valid} prices "
                    f"({rep.observations_new} new)."
                )
                h = load_sample_housing(db, uni.id)
                print(
                    f"Loaded sample housing from real student posts: {h['properties']} "
                    f"properties, {h['new_posts']} new posts, {h['listings']} listings."
                )
            db.commit()
            print(f"Seeded university {uni.slug} ({uni.id}).")
        elif args.cmd == "worker":
            run_worker()
            return 0
        elif args.cmd == "housing-maintenance":
            print(run_maintenance(db))
            db.commit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
