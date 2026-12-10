# ruff: noqa: F811  (the shared `food` fixture is imported, then used as a parameter)
"""Phase 5: durable jobs, three plan alternatives, history and meal replacement."""

from __future__ import annotations

import socket
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_sessionmaker
from app.models import BudgetPlan, MealPlanItem, PlanJob, ShoppingItem, University, User
from app.services.housing.demo import load_demo_housing
from app.services.money import weekly_to_monthly_cents
from app.workers import (
    handlers,  # noqa: F401  (registers job kinds)
    jobs,
)
from app.workers.jobs import JobContext, JobFailedError, Outcome, drain, register
from tests.test_api import profile_body
from tests.test_food_api import food  # noqa: F401  (fixture)

# ------------------------------------------------------------------ job queue


@register("test_ok")
def _ok(db: Session, ctx: JobContext) -> Outcome:
    ctx.stage("Working", 50)
    return Outcome("succeeded", {"echo": ctx.payload.get("n")})


@register("test_flaky")
def _flaky(db: Session, ctx: JobContext) -> Outcome:
    raise JobFailedError("busy", "Try later.", retryable=True)


@register("test_broken")
def _broken(db: Session, ctx: JobContext) -> Outcome:
    raise RuntimeError("boom")


def _job(db: Session, job_id: uuid.UUID) -> PlanJob:
    db.expire_all()
    j = db.get(PlanJob, job_id)
    assert j is not None
    return j


def test_enqueue_is_idempotent_per_user(db: Session) -> None:
    u = User(auth_subject="anon:j1", role="student")
    db.add(u)
    db.flush()
    a, created_a = jobs.enqueue(
        db, kind="test_ok", user_id=u.id, payload={}, idempotency_key="k" * 8
    )
    b, created_b = jobs.enqueue(
        db, kind="test_ok", user_id=u.id, payload={}, idempotency_key="k" * 8
    )
    db.commit()
    assert created_a and not created_b and a.id == b.id
    with pytest.raises(ValueError):
        jobs.enqueue(db, kind="nope", user_id=u.id, payload={})


def test_claims_skip_locked_rows_and_run_to_success(db: Session) -> None:
    j1, _ = jobs.enqueue(db, kind="test_ok", user_id=None, payload={"n": 1})
    j2, _ = jobs.enqueue(db, kind="test_ok", user_id=None, payload={"n": 2})
    db.commit()
    sm = get_sessionmaker()
    with sm() as s1, sm() as s2:
        s1.begin()
        locked = s1.scalar(
            select(PlanJob).where(PlanJob.id == j1.id).with_for_update(skip_locked=True)
        )
        assert locked is not None
        # A second worker skips the locked row and takes the other job.
        assert jobs.claim(s2, "w2") == j2.id
        s1.rollback()
    assert jobs.run_job(j2.id, "w2") == "succeeded"
    done = _job(db, j2.id)
    assert done.result == {"echo": 2} and done.progress == 100 and done.attempts == 1
    assert drain() == 1 and _job(db, j1.id).status == "succeeded"


def test_retryable_failure_backs_off_then_fails_after_max_attempts(db: Session) -> None:
    j, _ = jobs.enqueue(db, kind="test_flaky", user_id=None, payload={}, max_attempts=2)
    db.commit()
    assert jobs.run_once() == "queued"
    job = _job(db, j.id)
    assert job.status == "queued" and job.run_after > datetime.now(UTC)
    assert jobs.run_once() is None  # not ready yet: no busy loop
    job.run_after = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert jobs.run_once() == "failed"
    job = _job(db, j.id)
    assert job.error_code == "busy" and job.attempts == 2


def test_unexpected_error_fails_without_leaking_details(db: Session) -> None:
    j, _ = jobs.enqueue(db, kind="test_broken", user_id=None, payload={})
    db.commit()
    assert jobs.run_once() == "failed"
    job = _job(db, j.id)
    assert job.error_code == "internal_error" and "boom" not in (job.error_message or "")


def test_stale_heartbeat_is_requeued_then_failed(db: Session) -> None:
    j, _ = jobs.enqueue(db, kind="test_ok", user_id=None, payload={}, max_attempts=2)
    db.commit()
    assert jobs.claim(db, "dead-worker") == j.id
    job = _job(db, j.id)
    job.heartbeat_at = datetime.now(UTC) - timedelta(minutes=5)
    db.commit()
    assert jobs.reap_stale(db) == 1
    job = _job(db, j.id)
    assert job.status == "queued" and job.locked_by is None
    job.run_after = datetime.now(UTC)
    db.commit()
    assert jobs.claim(db, "dead-again") == j.id
    job = _job(db, j.id)
    job.heartbeat_at = datetime.now(UTC) - timedelta(minutes=5)
    db.commit()
    jobs.reap_stale(db)
    job = _job(db, j.id)
    assert job.status == "failed" and job.error_code == "worker_lost"


def test_cancel_queued_and_running_jobs(db: Session) -> None:
    queued, _ = jobs.enqueue(db, kind="test_ok", user_id=None, payload={})
    db.commit()
    jobs.request_cancel(db, queued)
    db.commit()
    assert _job(db, queued.id).status == "cancelled"
    assert jobs.run_once() is None

    running, _ = jobs.enqueue(db, kind="test_ok", user_id=None, payload={})
    db.commit()
    assert jobs.claim(db, "w") == running.id
    job = _job(db, running.id)
    jobs.request_cancel(db, job)
    db.commit()
    assert jobs.run_job(running.id, "w") == "cancelled"  # stopped at its next stage


# ------------------------------------------------------------------ three plans


def _diet(**kw: Any) -> dict[str, Any]:
    return {"adult_confirmed": True, "use_general_targets": True} | kw


def _user(client: TestClient) -> dict[str, str]:
    token = client.post("/api/v1/auth/session").json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _run(
    client: TestClient, auth: dict[str, str], body: dict[str, Any] | None = None
) -> dict[str, Any]:
    r = client.post("/api/v1/plans", json=body or {}, headers=auth)
    assert r.status_code == 202, r.text
    drain()
    return client.get(f"/api/v1/plan-jobs/{r.json()['job_id']}", headers=auth).json()


def test_three_plans_for_a_housed_student(
    client: TestClient,
    auth: dict[str, str],
    food: str,
    db: Session,  # noqa: F811
) -> None:
    r = client.put("/api/v1/profile", json=profile_body(food, diet=_diet()), headers=auth)
    assert r.status_code == 200
    job = _run(client, auth, {"idempotency_key": "run-0001"})
    assert job["status"] == "succeeded", job
    assert job["stage"] == "Done" and job["progress"] == 100
    plans = [client.get(f"/api/v1/plans/{i}", headers=auth).json() for i in job["plan_ids"]]
    modes = {m for p in plans for m in [p["mode"], *p["also_modes"]]}
    assert modes == {"savings", "balanced", "comfort"}
    for p in plans:
        assert p["housing"]["kind"] == "current" and p["housing"]["locked"] is True
        lines = {line["category"]: line for line in p["lines"]}
        assert lines["housing"]["counted_cents"] == 43_000
        weekly = p["food_weekly_checkout_cents"]
        assert weekly and lines["groceries"]["counted_cents"] == weekly_to_monthly_cents(weekly)
        total = sum(line["counted_cents"] or 0 for line in p["lines"])
        assert p["expense_total_cents"] == total
        assert p["surplus_cents"] == 100_000 - total
        assert len(p["meal_plan"]) == 15 and p["shopping_list"]
        assert p["price_observation_ids"] and p["algorithm_version"] == "1.1-plans"
        assert p["demo_data"] is True
    savings = next(p for p in plans if p["mode"] == "savings")
    assert all(
        savings["food_weekly_checkout_cents"] <= p["food_weekly_checkout_cents"] for p in plans
    )
    # Normalized rows are written for each plan, and repeats of the key return the same job.
    pid = uuid.UUID(plans[0]["id"])
    assert db.scalars(select(MealPlanItem).where(MealPlanItem.plan_id == pid)).all()
    assert db.scalars(select(ShoppingItem).where(ShoppingItem.plan_id == pid)).all()
    again = client.post("/api/v1/plans", json={"idempotency_key": "run-0001"}, headers=auth)
    assert again.json()["job_id"] == job["id"] and again.json()["created"] is False
    # History lists the run with its plans; other users see nothing.
    hist = client.get("/api/v1/plans", headers=auth).json()
    assert hist["items"][0]["id"] == job["id"] and len(hist["items"][0]["plans"]) == len(plans)
    other = _user(client)
    assert client.get(f"/api/v1/plans/{plans[0]['id']}", headers=other).status_code == 404
    assert client.get(f"/api/v1/plan-jobs/{job['id']}", headers=other).status_code == 404
    assert client.get("/api/v1/plans", headers=other).json()["items"] == []
    # The meal plans made for budget runs don't replace the student's own meal plan page.
    assert client.get("/api/v1/food-plans/latest", headers=auth).status_code == 404


def test_stale_profile_version_is_rejected(
    client: TestClient,
    auth: dict[str, str],
    food: str,  # noqa: F811
) -> None:
    v = client.put("/api/v1/profile", json=profile_body(food, diet=_diet()), headers=auth).json()
    r = client.post("/api/v1/plans", json={"profile_version": v["version"] + 1}, headers=auth)
    assert r.status_code == 409 and r.json()["code"] == "profile_changed"


def test_budget_too_low_reports_gap(
    client: TestClient,
    auth: dict[str, str],
    food: str,  # noqa: F811
) -> None:
    body = profile_body(food, diet=_diet())
    body["budget"] = {"monthly_budget_cents": 40_000, "savings_target_cents": None}
    client.put("/api/v1/profile", json=body, headers=auth)
    job = _run(client, auth)
    assert job["status"] == "infeasible" and job["reason_codes"] == ["budget_too_low"]
    assert job["minimum_known_cost_cents"] > 40_000
    assert job["shortfall_cents"] == job["minimum_known_cost_cents"] - 40_000
    plan = client.get(f"/api/v1/plans/{job['plan_ids'][0]}", headers=auth).json()
    assert plan["status"] == "over_budget"


def test_missing_targets_still_plan_with_grocery_estimate(
    client: TestClient,
    auth: dict[str, str],
    food: str,  # noqa: F811
) -> None:
    client.put(
        "/api/v1/profile",
        json=profile_body(food, diet={"adult_confirmed": True}),
        headers=auth,
    )
    job = _run(client, auth)
    assert job["status"] == "succeeded"
    plans = [client.get(f"/api/v1/plans/{i}", headers=auth).json() for i in job["plan_ids"]]
    assert len(plans) == 1 and plans[0]["also_modes"] == ["balanced", "comfort"]
    assert plans[0]["food_plan"] is None
    assert any("No meal plan" in w for w in plans[0]["warnings"])
    groceries = next(line for line in plans[0]["lines"] if line["category"] == "groceries")
    assert groceries["counted_cents"] == 22_000


def test_search_mode_picks_homes_per_mode(
    client: TestClient,
    auth: dict[str, str],
    food: str,
    db: Session,  # noqa: F811
) -> None:
    uni = db.get(University, uuid.UUID(food))
    assert uni is not None
    load_demo_housing(db, uni.id, today=date.today())
    db.commit()
    body = profile_body(food, diet=_diet())
    body["budget"] = {"monthly_budget_cents": 150_000, "savings_target_cents": 10_000}
    body["housing"] = {
        "mode": "search",
        "max_rent_cents": 80_000,
        "max_commute_minutes": 30,
        "transport_modes": ["walk", "bike", "car"],
    }
    client.put("/api/v1/profile", json=body, headers=auth)
    ranked = client.post("/api/v1/housing/rank", json={}, headers=auth).json()["candidates"]
    assert ranked
    job = _run(client, auth)
    plans = [client.get(f"/api/v1/plans/{i}", headers=auth).json() for i in job["plan_ids"]]
    by_mode = {m: p for p in plans for m in [p["mode"], *p["also_modes"]]}
    cheapest = min(ranked, key=lambda c: (c["effective_cost_cents"], c["rank"]))
    assert by_mode["savings"]["housing"]["listing_id"] == cheapest["listing_id"]
    assert by_mode["balanced"]["housing"]["listing_id"] == ranked[0]["listing_id"]
    for p in plans:
        h = p["housing"]
        lines = {line["category"]: line for line in p["lines"]}
        assert lines["housing"]["counted_cents"] == h["rent_cents"] + h["fees_cents"]
        if h["utilities_status"] == "yes":
            assert lines["utilities"]["counted_cents"] == 0  # never counted twice
        assert any("leads, not confirmed vacancies" in w for w in p["warnings"])

    # Locking a home keeps it in every plan; a lock that no longer fits fails clearly.
    lock = ranked[-1]["listing_id"]
    job = _run(client, auth, {"locks": {"housing_listing_id": lock}})
    for pid in job["plan_ids"]:
        plan = client.get(f"/api/v1/plans/{pid}", headers=auth).json()
        assert plan["housing"]["listing_id"] == lock and plan["locks"]["housing_listing_id"] == lock
    job = _run(client, auth, {"locks": {"housing_listing_id": str(uuid.uuid4())}})
    assert job["status"] == "failed" and job["error"]["code"] == "locked_home_unavailable"


def test_grocery_lock_caps_the_weekly_checkout(
    client: TestClient,
    auth: dict[str, str],
    food: str,  # noqa: F811
) -> None:
    client.put("/api/v1/profile", json=profile_body(food, diet=_diet()), headers=auth)
    job = _run(client, auth, {"locks": {"grocery_weekly_cap_cents": 500}})
    plan = client.get(f"/api/v1/plans/{job['plan_ids'][0]}", headers=auth).json()
    assert plan["food_weekly_checkout_cents"] is None
    assert any("grocery cap is too low" in w for w in plan["warnings"])


def test_plan_job_makes_no_network_calls(
    client: TestClient,
    auth: dict[str, str],
    food: str,
    monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    client.put("/api/v1/profile", json=profile_body(food, diet=_diet()), headers=auth)
    r = client.post("/api/v1/plans", json={}, headers=auth)

    def boom(*_: object, **__: object) -> None:
        raise AssertionError("network access during plan generation")

    real = socket.socket.connect

    def guarded(self: socket.socket, address: Any) -> Any:
        if self.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in (
            "127.0.0.1",
            "::1",
            "localhost",
        ):
            boom()
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    drain()
    job = client.get(f"/api/v1/plan-jobs/{r.json()['job_id']}", headers=auth).json()
    assert job["status"] == "succeeded"


# ------------------------------------------------------------------ meal replacement


def test_replace_a_meal_in_a_plan(
    client: TestClient,
    auth: dict[str, str],
    food: str,
    db: Session,  # noqa: F811
) -> None:
    client.put("/api/v1/profile", json=profile_body(food, diet=_diet()), headers=auth)
    job = _run(client, auth)
    plan = client.get(f"/api/v1/plans/{job['plan_ids'][0]}", headers=auth).json()
    alts = client.get(
        f"/api/v1/plans/{plan['id']}/alternatives", params={"day": 2, "slot": 3}, headers=auth
    ).json()
    current = next(m for m in plan["meal_plan"] if m["day"] == 2 and m["slot"] == 3)
    assert alts["current_checkout_cents"] == plan["food_weekly_checkout_cents"]
    usable = [a for a in alts["items"] if a["available"]]
    assert usable and all(a["recipe_id"] != current["recipe_id"] for a in alts["items"])
    assert all(
        a["change_cents"] == a["checkout_cents"] - alts["current_checkout_cents"] for a in usable
    )
    assert all(a["reason"] for a in alts["items"] if not a["available"])
    pick = usable[0]
    r = client.post(
        f"/api/v1/plans/{plan['id']}/replace-meal",
        json={"day": 2, "slot": 3, "selected_recipe_id": pick["recipe_id"]},
        headers=auth,
    )
    assert r.status_code == 202
    drain()
    rjob = client.get(f"/api/v1/plan-jobs/{r.json()['job_id']}", headers=auth).json()
    assert rjob["status"] == "succeeded", rjob
    new = client.get(f"/api/v1/plans/{rjob['plan_ids'][0]}", headers=auth).json()
    assert new["replaced_from_id"] == plan["id"] and new["mode"] == plan["mode"]
    assert new["food_weekly_checkout_cents"] == pick["checkout_cents"]
    swapped = {(m["day"], m["slot"]): m["recipe_id"] for m in new["meal_plan"]}
    before = {(m["day"], m["slot"]): m["recipe_id"] for m in plan["meal_plan"]}
    assert swapped[(2, 3)] == pick["recipe_id"]
    assert {k: v for k, v in swapped.items() if k != (2, 3)} == {
        k: v for k, v in before.items() if k != (2, 3)
    }
    # The original plan is an immutable snapshot.
    assert (
        client.get(f"/api/v1/plans/{plan['id']}", headers=auth).json()["meal_plan"]
        == plan["meal_plan"]
    )
    # A recipe that isn't allowed yields an infeasible job, not a fabricated plan.
    r = client.post(
        f"/api/v1/plans/{plan['id']}/replace-meal",
        json={"day": 1, "slot": 1, "selected_recipe_id": str(uuid.uuid4())},
        headers=auth,
    )
    drain()
    bad = client.get(f"/api/v1/plan-jobs/{r.json()['job_id']}", headers=auth).json()
    assert bad["status"] == "infeasible" and bad["reason_codes"] == ["recipe_not_allowed"]
    other = _user(client)
    assert (
        client.post(
            f"/api/v1/plans/{plan['id']}/replace-meal",
            json={"day": 1, "slot": 1, "selected_recipe_id": pick["recipe_id"]},
            headers=other,
        ).status_code
        == 404
    )
    assert db.scalar(select(BudgetPlan).where(BudgetPlan.id == uuid.UUID(new["id"]))) is not None


def test_replace_a_meal_on_the_food_page_keeps_selection(
    client: TestClient,
    auth: dict[str, str],
    food: str,  # noqa: F811
) -> None:
    client.put("/api/v1/profile", json=profile_body(food, diet=_diet()), headers=auth)
    r = client.post("/api/v1/food-plans", json={}, headers=auth)
    drain()
    plan_id = r.json()["id"]
    assert client.post(f"/api/v1/food-plans/{plan_id}/select", headers=auth).status_code == 200
    alts = client.get(
        f"/api/v1/food-plans/{plan_id}/alternatives", params={"day": 1, "slot": 1}, headers=auth
    ).json()
    pick = next(a for a in alts["items"] if a["available"])
    r = client.post(
        f"/api/v1/food-plans/{plan_id}/replace-meal",
        json={"day": 1, "slot": 1, "selected_recipe_id": pick["recipe_id"]},
        headers=auth,
    )
    assert r.status_code == 202 and r.json()["job_id"]
    drain()
    new = client.get(f"/api/v1/food-plans/{r.json()['id']}", headers=auth).json()
    assert new["status"] == "feasible" and new["selected"] is True
    assert new["result"]["checkout_cents"] == pick["checkout_cents"]
    assert new["replaced"]["day"] == 1
    assert client.get("/api/v1/food-plans/latest", headers=auth).json()["id"] == new["id"]
    budget = client.get("/api/v1/budget", headers=auth).json()["result"]
    groceries = next(line for line in budget["lines"] if line["category"] == "groceries")
    assert groceries["counted_cents"] == weekly_to_monthly_cents(pick["checkout_cents"])


def test_choosing_a_plan_drives_the_dashboard_and_meals(
    client: TestClient,
    auth: dict[str, str],
    food: str,
    db: Session,  # noqa: F811
) -> None:
    uni = db.get(University, uuid.UUID(food))
    assert uni is not None
    load_demo_housing(db, uni.id, today=date.today())
    db.commit()
    body = profile_body(food, diet=_diet())
    body["budget"] = {"monthly_budget_cents": 150_000, "savings_target_cents": 10_000}
    body["housing"] = {
        "mode": "search",
        "max_rent_cents": 80_000,
        "max_commute_minutes": 30,
        "transport_modes": ["walk", "bike", "car"],
    }
    client.put("/api/v1/profile", json=body, headers=auth)
    before = client.get("/api/v1/budget", headers=auth).json()
    assert before["chosen_plan"] is None
    job = _run(client, auth)
    plan = client.get(f"/api/v1/plans/{job['plan_ids'][0]}", headers=auth).json()
    assert plan["chosen"] is False

    r = client.post(f"/api/v1/plans/{plan['id']}/choose", headers=auth)
    assert r.status_code == 200, r.text
    assert client.get(f"/api/v1/plans/{plan['id']}", headers=auth).json()["chosen"] is True

    after = client.get("/api/v1/budget", headers=auth).json()
    assert after["chosen_plan"]["id"] == plan["id"]
    assert after["result"]["expense_total_cents"] == plan["expense_total_cents"]
    latest = client.get("/api/v1/food-plans/latest", headers=auth).json()
    assert latest["id"] == plan["food_plan"]["id"]

    # Saving answers again keeps the choice; another user cannot choose it.
    prof = client.get("/api/v1/profile", headers=auth).json()
    client.put("/api/v1/profile", json=body | {"expected_version": prof["version"]}, headers=auth)
    assert client.get("/api/v1/budget", headers=auth).json()["chosen_plan"]["id"] == plan["id"]
    other = _user(client)
    assert client.post(f"/api/v1/plans/{plan['id']}/choose", headers=other).status_code == 404
