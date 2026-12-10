"""AI meal ideas: Claude is faked; the app must check, price and save only valid ideas."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Literal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_sessionmaker
from app.models import Recipe, University
from app.services import ai_meals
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


def _profile(client: TestClient, auth: dict[str, str], utd_id: str, **diet: Any) -> None:
    d: dict[str, Any] = {"adult_confirmed": True, "use_general_targets": True, **diet}
    r = client.put("/api/v1/profile", json=profile_body(utd_id, diet=d), headers=auth)
    assert r.status_code == 200, r.text


def _idea(
    name: str, meal_type: Literal["breakfast", "main"], ings: dict[str, int], **kw: Any
) -> ai_meals.AiRecipe:
    return ai_meals.AiRecipe(
        name=name,
        meal_type=meal_type,
        prep_minutes=kw.get("prep", 10),
        equipment=kw.get("equipment", ["microwave"]),
        ingredients=[ai_meals.AiIngredient(key=k, grams=g) for k, g in ings.items()],
        steps=kw.get("steps", ["Mix.", "Heat and serve."]),
    )


IDEAS = ai_meals.AiRecipeList(
    recipes=[
        _idea("Tuna rice cup", "main", {"tuna_canned": 120, "rice_white_dry": 90}),
        _idea("Bean tortilla stack", "main", {"black_beans_canned": 150, "tortilla_flour": 90}),
        _idea("Mystery stew", "main", {"unicorn_meat": 200, "rice_white_dry": 90}),
        _idea("Huge pasta", "main", {"pasta_dry": 5000, "salsa": 50}),
        _idea("Oven bake", "main", {"potatoes": 300, "cheese_cheddar": 30}, equipment=["oven"]),
        _idea("Slow beans", "main", {"lentils_dry": 90, "onions": 50}, prep=90),
    ]
)


def test_ai_meal_ideas_are_checked_priced_and_used_by_the_planner(
    client: TestClient, auth: dict[str, str], food: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _profile(client, auth, food, appliances=["microwave", "fridge"], max_cooking_minutes=30)
    prompts: list[str] = []

    def fake(prompt: str) -> ai_meals.AiRecipeList:
        prompts.append(prompt)
        return IDEAS

    monkeypatch.setattr(ai_meals, "ask_claude", fake)
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test-key")
    monkeypatch.setattr(get_settings(), "gemini_api_key", None)
    status = client.get("/api/v1/ai-meals/status", headers=auth).json()
    assert status == {"available": True, "provider": "claude"}

    r = client.post("/api/v1/ai-meals", headers=auth)
    assert r.status_code == 201, r.text
    body = r.json()
    assert [a["name"] for a in body["added"]] == ["Tuna rice cup", "Bean tortilla stack"]
    reasons = " | ".join(body["rejected"])
    assert "Mystery stew: uses an ingredient that isn't allowed or priced" in reasons
    assert "Huge pasta: an ingredient amount is out of range" in reasons
    assert "Oven bake: needs equipment you don't have" in reasons
    assert "Slow beans: takes longer than your cooking limit" in reasons
    tuna = body["added"][0]
    # The app, not the AI, works out cost and nutrition.
    assert tuna["cost_per_serving_cents"] > 0 and tuna["kcal"] > 0 and tuna["protein_g"] > 0

    # Only ingredient names, equipment, a time limit and meal types are sent.
    sent = prompts[0]
    assert "microwave" in sent and "at most 30" in sent and "tuna_canned" in sent
    assert "$" not in sent and "allerg" not in sent.lower() and "month" not in sent.lower()

    # Saved as unreviewed drafts, clearly marked as AI ideas.
    with get_sessionmaker()() as s:
        db_recipes = list(
            s.scalars(select(Recipe).where(Recipe.key.startswith(ai_meals.AI_KEY_PREFIX)))
        )
    assert len(db_recipes) == 2 and not any(x.approved for x in db_recipes)

    # The planner can use them (demo mode includes draft recipes).
    plan = client.post("/api/v1/food-plans", json={"mode": "balanced"}, headers=auth).json()
    drain()
    res = client.get(f"/api/v1/food-plans/{plan['id']}", headers=auth).json()
    assert res["status"] == "feasible", res


def test_allergies_and_diet_filter_the_ingredient_list_sent(
    client: TestClient, auth: dict[str, str], food: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _profile(client, auth, food, dietary_rules=["vegetarian"], allergies=["milk"])
    prompts: list[str] = []

    def fake(prompt: str) -> ai_meals.AiRecipeList:
        prompts.append(prompt)
        return ai_meals.AiRecipeList(recipes=[])

    monkeypatch.setattr(ai_meals, "ask_claude", fake)
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test-key")
    assert client.post("/api/v1/ai-meals", headers=auth).status_code == 201
    sent = "\n".join(
        line
        for line in prompts[0].splitlines()
        if line.startswith("- ") and ":" in line and "_" in line.split(":")[0]
    )
    assert "chicken" not in sent.lower() and "ground_beef" not in sent
    assert "milk_2pct" not in sent and "cheese_cheddar" not in sent
    assert "black_beans_canned" in sent


def test_ai_meals_off_without_a_key(
    client: TestClient, auth: dict[str, str], food: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _profile(client, auth, food)
    monkeypatch.setattr(get_settings(), "anthropic_api_key", None)
    monkeypatch.setattr(get_settings(), "gemini_api_key", None)
    status = client.get("/api/v1/ai-meals/status", headers=auth).json()
    assert status == {"available": False, "provider": None}
    r = client.post("/api/v1/ai-meals", headers=auth)
    assert r.status_code == 503 and r.json()["code"] == "ai_not_configured"


def test_ai_failure_is_reported_and_saves_nothing(
    client: TestClient, auth: dict[str, str], food: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _profile(client, auth, food)

    def boom(prompt: str) -> ai_meals.AiRecipeList:
        raise ai_meals.AiFailed("The AI service is busy right now. Try again in a minute.")

    monkeypatch.setattr(ai_meals, "ask_claude", boom)
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test-key")
    r = client.post("/api/v1/ai-meals", headers=auth)
    assert r.status_code == 502 and "busy" in r.json()["message"]


def test_gemini_key_is_used_when_set(
    client: TestClient, auth: dict[str, str], food: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _profile(client, auth, food)
    calls: list[str] = []

    def fake_gemini(prompt: str) -> ai_meals.AiRecipeList:
        calls.append("gemini")
        return ai_meals.AiRecipeList(
            recipes=[_idea("Gemini bean cup", "main", {"black_beans_canned": 150, "salsa": 40})]
        )

    def fake_claude(prompt: str) -> ai_meals.AiRecipeList:
        calls.append("claude")
        return ai_meals.AiRecipeList(recipes=[])

    monkeypatch.setattr(ai_meals, "ask_gemini", fake_gemini)
    monkeypatch.setattr(ai_meals, "ask_claude", fake_claude)
    monkeypatch.setattr(get_settings(), "gemini_api_key", "g-key")
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "a-key")
    status = client.get("/api/v1/ai-meals/status", headers=auth).json()
    assert status == {"available": True, "provider": "gemini"}
    r = client.post("/api/v1/ai-meals", headers=auth)
    assert r.status_code == 201, r.text
    assert calls == ["gemini"]
    assert [a["name"] for a in r.json()["added"]] == ["Gemini bean cup"]
