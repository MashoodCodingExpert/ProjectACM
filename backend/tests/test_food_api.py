"""Food API: stores, products, user prices, pantry, food plans, budget link."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import University
from app.services import meal_solver as ms
from app.services.food_catalog import load_demo_food_catalog
from app.workers.jobs import drain
from tests.test_api import profile_body


@pytest.fixture
def food(db: Session, utd_id: str, monkeypatch: pytest.MonkeyPatch) -> str:
    uni = db.get(University, uuid.UUID(utd_id))
    assert uni is not None
    load_demo_food_catalog(db, uni.id, today=date.today())
    db.commit()
    monkeypatch.setattr(get_settings(), "solver_timeout_seconds", 5)
    ms.clear_cache()
    return utd_id


def _diet(**kw: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"adult_confirmed": True, "use_general_targets": True}
    d.update(kw)
    return d


def _profile(client: TestClient, auth: dict[str, str], utd_id: str, **diet: Any) -> None:
    r = client.put("/api/v1/profile", json=profile_body(utd_id, diet=_diet(**diet)), headers=auth)
    assert r.status_code == 200, r.text


def test_stores_show_demo_store_only_in_demo_mode(
    client: TestClient, food: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = client.get(f"/api/v1/universities/{food}/stores").json()
    assert body["status"] == "available" and body["items"][0]["is_fixture"] is True
    monkeypatch.setattr(get_settings(), "demo_mode", False)
    body = client.get(f"/api/v1/universities/{food}/stores").json()
    assert body["items"] == [] and body["status"] == "unavailable"
    assert "verify a store" in body["message"]


def test_products_paginate_with_price_age_and_source(
    client: TestClient, auth: dict[str, str], food: str
) -> None:
    store_id = client.get(f"/api/v1/universities/{food}/stores").json()["primary_store_id"]
    seen: list[str] = []
    cursor = None
    for _ in range(10):
        params: dict[str, Any] = {"store_id": store_id, "limit": 10}
        if cursor:
            params["cursor"] = cursor
        body = client.get("/api/v1/products", params=params, headers=auth).json()
        seen += [p["id"] for p in body["items"]]
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen)) >= 30
    first = client.get(
        "/api/v1/products", params={"store_id": store_id, "limit": 1}, headers=auth
    ).json()["items"][0]
    assert first["price"]["source_kind"] == "fixture"
    assert first["price"]["label"] == "Estimate. Verify at checkout."
    assert (
        client.get(
            "/api/v1/products", params={"store_id": store_id, "limit": 101}, headers=auth
        ).status_code
        == 422
    )


def test_user_price_overrides_only_for_that_user(
    client: TestClient, auth: dict[str, str], food: str
) -> None:
    store_id = client.get(f"/api/v1/universities/{food}/stores").json()["primary_store_id"]
    params = {"store_id": store_id, "limit": 1}
    item = client.get("/api/v1/products", params=params, headers=auth).json()["items"][0]
    r = client.post(
        f"/api/v1/products/{item['id']}/price",
        json={"store_id": store_id, "price_cents": 1},
        headers=auth,
    )
    assert r.status_code == 201
    mine = client.get("/api/v1/products", params=params, headers=auth).json()["items"][0]
    assert mine["price"]["cents"] == 1 and mine["price"]["is_users_own"] is True
    other = {"Authorization": f"Bearer {client.post('/api/v1/auth/session').json()['token']}"}
    theirs = client.get("/api/v1/products", params=params, headers=other).json()["items"][0]
    assert theirs["price"]["cents"] == item["price"]["cents"]


def test_pantry_validates_and_replaces(client: TestClient, auth: dict[str, str], food: str) -> None:
    keys = [i["key"] for i in client.get("/api/v1/ingredients").json()["items"]]
    assert "rice_white_dry" in keys
    bad = client.put(
        "/api/v1/pantry",
        json={"items": [{"ingredient": "unicorn", "edible_grams": 5}]},
        headers=auth,
    )
    assert bad.status_code == 422 and "items.0.ingredient" in bad.json()["field_errors"]
    ok = client.put(
        "/api/v1/pantry",
        json={"items": [{"ingredient": "rice_white_dry", "edible_grams": 2000}]},
        headers=auth,
    )
    assert ok.json()["items"][0]["edible_grams"] == 2000
    assert client.put("/api/v1/pantry", json={"items": []}, headers=auth).json()["items"] == []


def test_food_plan_requires_targets_or_general_acknowledgement(
    client: TestClient, auth: dict[str, str], food: str
) -> None:
    _profile(client, auth, food, use_general_targets=False)
    r = client.post("/api/v1/food-plans", json={}, headers=auth)
    drain()
    assert r.status_code == 422 and r.json()["code"] == "targets_required"


def test_food_plan_job_select_and_budget_link(
    client: TestClient, auth: dict[str, str], food: str
) -> None:
    _profile(client, auth, food)
    r = client.post("/api/v1/food-plans", json={"mode": "balanced"}, headers=auth)
    drain()
    assert r.status_code == 202 and r.json()["status"] == "queued"
    plan = client.get(f"/api/v1/food-plans/{r.json()['id']}", headers=auth).json()
    assert plan["status"] == "feasible", plan
    res = plan["result"]
    assert len(res["meals"]) == 15
    assert res["checkout_cents"] == sum(s["cost_cents"] for s in res["shopping"])
    assert all(s["observed_at"] and s["source_kind"] == "fixture" for s in res["shopping"])
    assert set(plan["recipes"]) == {m["recipe_id"] for m in res["meals"]}

    # Another user can't see it.
    other = {"Authorization": f"Bearer {client.post('/api/v1/auth/session').json()['token']}"}
    assert client.get(f"/api/v1/food-plans/{plan['id']}", headers=other).status_code == 404
    assert client.post(f"/api/v1/food-plans/{plan['id']}/select", headers=other).status_code == 404

    before = client.get("/api/v1/budget", headers=auth).json()["result"]
    assert client.post(f"/api/v1/food-plans/{plan['id']}/select", headers=auth).status_code == 200
    after = client.get("/api/v1/budget", headers=auth).json()["result"]
    grocery = next(line for line in after["lines"] if line["category"] == "groceries")
    expected_monthly = (res["checkout_cents"] * 52 * 2 + 12) // 24  # round half up of x*52/12
    assert grocery["counted_cents"] == expected_monthly
    assert grocery["period_entered"] == "weekly"
    assert any("chosen meal plan" in a for a in after["assumptions"])
    assert after["expense_total_cents"] - before["expense_total_cents"] == expected_monthly - 22_000
    assert client.get("/api/v1/food-plans/latest", headers=auth).json()["id"] == plan["id"]


def test_infeasible_food_plan_cannot_be_selected(
    client: TestClient, auth: dict[str, str], food: str
) -> None:
    _profile(client, auth, food)
    r = client.post("/api/v1/food-plans", json={"weekly_cap_cents": 500}, headers=auth)
    drain()
    plan = client.get(f"/api/v1/food-plans/{r.json()['id']}", headers=auth).json()
    assert plan["status"] == "infeasible"
    assert plan["result"]["reason_codes"] == ["grocery_cap_too_low"]
    assert plan["result"]["shortfall_cents"] > 0
    assert plan["result"]["meals"] == []
    sel = client.post(f"/api/v1/food-plans/{plan['id']}/select", headers=auth)
    assert sel.status_code == 409


def test_food_plan_unavailable_without_verified_prices(
    client: TestClient, auth: dict[str, str], food: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _profile(client, auth, food)
    monkeypatch.setattr(get_settings(), "demo_mode", False)
    r = client.post("/api/v1/food-plans", json={}, headers=auth)
    drain()
    assert r.status_code == 503 and r.json()["code"] == "prices_unavailable"
