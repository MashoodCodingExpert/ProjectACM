from __future__ import annotations

import os
from collections.abc import Iterator

os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://budget:budget@localhost:5432/student_budget_test"
)
os.environ["ENVIRONMENT"] = "test"
os.environ["DEMO_MODE"] = "true"
os.environ["AUTH_SECRET"] = "test-secret-test-secret-test-secret-123"

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.cli import load_demo_cost_defaults, seed_university
from app.config import get_settings
from app.db import get_engine, get_sessionmaker

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="session", autouse=True)
def _migrated() -> Iterator[None]:
    cfg = Config(os.path.join(BACKEND, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(BACKEND, "migrations"))
    cfg.attributes["configure_logger"] = False
    cfg.attributes["database_url"] = get_settings().database_url
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    yield
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "TRUNCATE shopping_items, meal_plan_items, budget_plans, ai_price_runs, plan_jobs, "
                "property_mentions, housing_listings, housing_posts, commute_estimates, "
                "property_aliases, university_properties, properties, food_plans, pantry_items, "
                "recipe_ingredients, recipes, "
                "price_observations, products, ingredient_groups, nutrition_refs, stores, "
                "expense_inputs, profiles, "
                "users, campus_cost_defaults, import_runs, source_registry, universities "
                "RESTART IDENTITY CASCADE"
            )
        )


@pytest.fixture
def db() -> Iterator[Session]:
    with get_sessionmaker()() as s:
        yield s


@pytest.fixture
def utd_id(db: Session) -> str:
    uni = seed_university(db)
    load_demo_cost_defaults(db, uni)
    db.commit()
    return str(uni.id)


@pytest.fixture
def client() -> TestClient:
    from app.main import app

    return TestClient(app)


@pytest.fixture
def auth(client: TestClient) -> dict[str, str]:
    token = client.post("/api/v1/auth/session").json()["token"]
    return {"Authorization": f"Bearer {token}"}
