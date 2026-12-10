from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import University


def profile_body(utd_id: str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "university_id": utd_id,
        "budget": {"monthly_budget_cents": 100_000, "savings_target_cents": 10_000},
        "housing": {"mode": "existing", "current_rent_cents": 43_000, "utilities_included": "no"},
        "diet": {"adult_confirmed": True, "weekend_food_allowance_cents": None},
        "expenses": [
            {"category": "groceries", "status": "fixed", "amount_cents": 22_000},
            {"category": "utilities", "status": "fixed", "amount_cents": 6_000},
            {"category": "transport", "status": "fixed", "amount_cents": 1_500},
            {"category": "phone", "status": "fixed", "amount_cents": 2_000},
            # The app no longer asks about personal or leisure costs: these two are ignored ($0).
            {"category": "personal", "status": "fixed", "amount_cents": 3_000},
            {"category": "leisure", "status": "fixed", "amount_cents": 2_500},
            *[
                {"category": c, "status": "not_applicable"}
                for c in (
                    "internet",
                    "weekend_food",
                    "laundry",
                    "household",
                    "healthcare",
                    "tuition_debt",
                    "other_obligations",
                )
            ],
        ],
    }
    body.update(overrides)
    return body


def test_health(client: TestClient) -> None:
    assert client.get("/api/v1/health").json()["status"] == "ok"


def test_only_utd_listed(client: TestClient, utd_id: str) -> None:
    items = client.get("/api/v1/universities").json()["items"]
    assert [u["slug"] for u in items] == ["utd"]
    assert items[0]["data_freshness"]["uses_demo_data"] is True


def test_unsupported_university_rejected(
    client: TestClient, auth: dict[str, str], utd_id: str
) -> None:
    r = client.put("/api/v1/profile", json=profile_body(str(uuid.uuid4())), headers=auth)
    assert r.status_code == 404
    assert r.json()["code"] == "unsupported_university"


def test_second_campus_is_configuration_only(
    client: TestClient, auth: dict[str, str], db: Session, utd_id: str
) -> None:
    """Test-only second campus (never shipped): adding a row is enough, no code changes."""
    other = University(
        slug="test-campus",
        name="Test Campus",
        city="Testville",
        state="TX",
        timezone="America/Chicago",
        active=True,
    )
    db.add(other)
    db.commit()
    r = client.put("/api/v1/profile", json=profile_body(str(other.id)), headers=auth)
    assert r.status_code == 200
    b = client.get("/api/v1/budget", headers=auth).json()["result"]
    assert b["expense_total_cents"] == 74_500


def test_auth_required(client: TestClient) -> None:
    r = client.get("/api/v1/profile")
    assert r.status_code == 401
    assert set(r.json()) == {"code", "message", "field_errors", "retryable"}


def test_forged_token_rejected(client: TestClient) -> None:
    import jwt

    forged = jwt.encode({"sub": str(uuid.uuid4()), "iss": "student-budget", "exp": 9e9}, "x" * 40)
    r = client.get("/api/v1/profile", headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 401


def test_profile_roundtrip_and_budget(
    client: TestClient, auth: dict[str, str], utd_id: str
) -> None:
    r = client.put("/api/v1/profile", json=profile_body(utd_id), headers=auth)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 1
    got = client.get("/api/v1/profile", headers=auth).json()
    assert got["budget"]["monthly_budget_cents"] == 100_000
    statuses = {e["category"]: e["status"] for e in got["expenses"]}
    assert statuses["internet"] == "not_applicable"

    result = client.get("/api/v1/budget", headers=auth).json()["result"]
    # Spec fixture ($800) minus the $55 of personal and leisure the app no longer asks about.
    assert result["expense_total_cents"] == 74_500
    assert result["surplus_cents"] == 25_500
    assert result["after_savings_cents"] == 15_500
    lines = {line["category"]: line for line in result["lines"]}
    assert lines["personal"]["counted_cents"] == 0
    assert lines["leisure"]["status"] == "not_applicable"
    assert result["provisional"] is False


def test_optimistic_concurrency(client: TestClient, auth: dict[str, str], utd_id: str) -> None:
    client.put("/api/v1/profile", json=profile_body(utd_id), headers=auth)
    ok = client.put("/api/v1/profile", json=profile_body(utd_id, expected_version=1), headers=auth)
    assert ok.status_code == 200 and ok.json()["version"] == 2
    stale = client.put(
        "/api/v1/profile", json=profile_body(utd_id, expected_version=1), headers=auth
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "version_conflict"


def test_cross_user_isolation(client: TestClient, auth: dict[str, str], utd_id: str) -> None:
    client.put("/api/v1/profile", json=profile_body(utd_id), headers=auth)
    other = {"Authorization": f"Bearer {client.post('/api/v1/auth/session').json()['token']}"}
    assert client.get("/api/v1/profile", headers=other).status_code == 404
    assert client.get("/api/v1/budget", headers=other).status_code == 404


def test_field_errors_are_actionable(client: TestClient, auth: dict[str, str], utd_id: str) -> None:
    body = profile_body(utd_id)
    body["budget"] = {"monthly_budget_cents": 50_000, "savings_target_cents": 60_000}
    r = client.put("/api/v1/profile", json=body, headers=auth)
    assert r.status_code == 422
    assert "savings target" in next(iter(r.json()["field_errors"].values())).lower()


def test_preview_uses_typical_default_for_unknown(
    client: TestClient, auth: dict[str, str], utd_id: str
) -> None:
    body = profile_body(utd_id)
    body.pop("expected_version", None)
    body.pop("completed_steps", None)
    body["expenses"] = [{"category": "phone", "status": "unknown"}]
    r = client.post("/api/v1/budget/preview", json=body, headers=auth)
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    phone = next(x for x in res["lines"] if x["category"] == "phone")
    assert phone["counted_cents"] == 3_000  # synthetic typical estimate (owner's choice)
    assert phone["low_cents"] == 1_500 and phone["high_cents"] == 5_000
    assert res["provisional"] is True
    assert r.json()["sources"][0]["is_fixture"] is True


def test_search_mode_uses_max_rent(client: TestClient, auth: dict[str, str], utd_id: str) -> None:
    body = profile_body(utd_id, housing={"mode": "search", "max_rent_cents": 60_000})
    body.pop("expected_version", None)
    res = client.post("/api/v1/budget/preview", json=body, headers=auth).json()["result"]
    assert res["surplus_cents"] == 8_500
    assert res["savings_gap_cents"] == 1_500


def test_utilities_included_in_rent(client: TestClient, auth: dict[str, str], utd_id: str) -> None:
    body = profile_body(
        utd_id,
        housing={"mode": "existing", "current_rent_cents": 43_000, "utilities_included": "yes"},
    )
    res = client.post("/api/v1/budget/preview", json=body, headers=auth).json()["result"]
    assert res["expense_total_cents"] == 68_500


def test_unknown_category_rejected(client: TestClient, auth: dict[str, str], utd_id: str) -> None:
    body = profile_body(utd_id)
    body["expenses"] = [{"category": "yacht", "status": "not_applicable"}]
    r = client.put("/api/v1/profile", json=body, headers=auth)
    assert r.status_code == 422


def test_delete_account(client: TestClient, auth: dict[str, str], utd_id: str) -> None:
    client.put("/api/v1/profile", json=profile_body(utd_id), headers=auth)
    assert client.delete("/api/v1/account", headers=auth).status_code == 204
    assert client.get("/api/v1/profile", headers=auth).status_code == 401


@pytest.mark.parametrize("cal", [800, 9000])
def test_unsafe_calorie_targets_rejected(
    client: TestClient, auth: dict[str, str], utd_id: str, cal: int
) -> None:
    body = profile_body(utd_id, diet={"adult_confirmed": True, "calorie_target": cal})
    assert client.put("/api/v1/profile", json=body, headers=auth).status_code == 422


def test_production_rejects_demo_mode() -> None:
    from app.config import Settings

    with pytest.raises(ValueError):
        Settings(environment="production", demo_mode=True, auth_secret="z" * 40)


def test_grocery_estimate_follows_meals_per_day(
    client: TestClient, auth: dict[str, str], utd_id: str
) -> None:
    def groceries(meals: int) -> int:
        body = profile_body(utd_id)
        body.pop("expected_version", None)
        body.pop("completed_steps", None)
        body["diet"] = {**body.get("diet", {}), "meals_per_day": meals}
        body["expenses"] = [{"category": "groceries", "status": "unknown"}]
        r = client.post("/api/v1/budget/preview", json=body, headers=auth)
        assert r.status_code == 200, r.text
        line = next(x for x in r.json()["result"]["lines"] if x["category"] == "groceries")
        return int(line["counted_cents"])

    assert groceries(3) == 25_000  # synthetic typical estimate for 3 meals a day
    assert groceries(2) == round(25_000 * 2 / 3)
    assert groceries(5) == round(25_000 * 5 / 3)
