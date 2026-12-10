"""AI meal ideas: an AI (Gemini or Claude) suggests recipes; the app checks and prices them.

The AI only proposes recipe ideas built from ingredients that are already in the price
catalog. It never sets prices, totals, nutrition or certification (spec section 1). The
app checks every idea against the student's food rules, works out cost from catalog
prices and nutrition from reference data, and saves accepted ideas as unreviewed draft
recipes that the meal planner can use like any other draft.

What is sent to the AI: ingredient names, kitchen equipment, a cooking time limit and
meal types. No budget, allergies, diet labels, profile or account data is sent; the
ingredient list is already filtered by the student's allergies and diet.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import IngredientGroup, Recipe, RecipeIngredient
from app.services import meal_solver as ms

AI_KEY_PREFIX = "ai-"
STANDARD_KITCHEN = ("stove", "oven", "microwave")
MAX_INGREDIENTS = 7
MIN_GRAMS, MAX_GRAMS = 5, 600


class AiIngredient(BaseModel):
    key: str
    grams: int


class AiRecipe(BaseModel):
    name: str
    meal_type: Literal["breakfast", "main"]
    prep_minutes: int
    equipment: list[str]
    ingredients: list[AiIngredient]
    steps: list[str]


class AiRecipeList(BaseModel):
    recipes: list[AiRecipe]


@dataclass
class MealIdeaPrompt:
    """Everything Claude sees. Kept separate so tests can check nothing private leaks."""

    ingredients: list[tuple[str, str]]  # (key, name)
    equipment: list[str]
    max_minutes: int | None
    meal_types: list[str]
    count: int
    avoid_names: list[str]

    def text(self) -> str:
        lines = [
            f"Suggest {self.count} simple, budget-friendly recipes for a college student.",
            "Use ONLY ingredients from this list, referring to each by its key:",
            *[f"- {k}: {n}" for k, n in self.ingredients],
            "",
            "Rules:",
            f"- meal_type must be one of: {', '.join(self.meal_types)}. Spread ideas across them.",
            "- equipment may only use: "
            + (", ".join(self.equipment) if self.equipment else "none (no-cook recipes only)")
            + ".",
            (
                f"- prep_minutes must be at most {self.max_minutes}."
                if self.max_minutes is not None
                else "- Keep prep_minutes realistic, ideally under 30."
            ),
            f"- 2 to {MAX_INGREDIENTS} ingredients per recipe.",
            f"- grams is the raw edible weight for ONE serving, {MIN_GRAMS} to {MAX_GRAMS}.",
            "- A main meal should be filling, roughly 500 to 800 calories with some protein.",
            "- 2 to 5 short steps with safe cooking temperatures where relevant.",
            "- Do not include prices or nutrition; the app works those out.",
        ]
        if self.avoid_names:
            lines.append("- Do not repeat these existing recipes: " + "; ".join(self.avoid_names))
        return "\n".join(lines)


AskFn = Callable[[str], AiRecipeList]


class AiNotConfigured(Exception):
    pass


class AiFailed(Exception):
    pass


SYSTEM_PROMPT = (
    "You write short, practical recipes. Ingredient keys must come exactly from "
    "the list the user gives."
)


def provider() -> str | None:
    """The AI provider to use: Gemini if GEMINI_API_KEY is set, else Claude, else none."""
    settings = get_settings()
    if settings.gemini_api_key:
        return "gemini"
    if settings.anthropic_api_key:
        return "claude"
    return None


def ask_ai(prompt: str) -> AiRecipeList:
    which = provider()
    if which == "gemini":
        return ask_gemini(prompt)
    if which == "claude":
        return ask_claude(prompt)
    raise AiNotConfigured


def ask_gemini(prompt: str) -> AiRecipeList:
    """Call the Gemini API with structured JSON output."""
    from google import genai
    from google.genai import errors, types

    settings = get_settings()
    client = genai.Client(api_key=settings.gemini_api_key)
    try:
        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=AiRecipeList,
                max_output_tokens=32768,
            ),
        )
    except errors.ClientError as e:
        if e.code in (401, 403) or "API key" in str(e):
            raise AiFailed("The Gemini API key was not accepted. Check GEMINI_API_KEY.") from e
        if e.code == 429:
            raise AiFailed("The AI service is busy or out of free quota. Try again later.") from e
        raise AiFailed(f"The AI service returned an error ({e.code}).") from e
    except errors.APIError as e:
        raise AiFailed(f"The AI service returned an error ({e.code}).") from e
    except OSError as e:
        raise AiFailed("Couldn't reach the AI service. Check the internet connection.") from e
    parsed = response.parsed
    if isinstance(parsed, AiRecipeList):
        return parsed
    try:
        return AiRecipeList.model_validate_json(response.text or "")
    except ValueError as e:
        raise AiFailed("The AI didn't return usable meal ideas. Try again.") from e


def ask_claude(prompt: str) -> AiRecipeList:
    """Call the Anthropic API with structured output. Only used when a key is set."""
    import anthropic

    settings = get_settings()
    if not settings.anthropic_api_key:
        raise AiNotConfigured
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=120.0)
    try:
        response = client.beta.messages.parse(
            model=settings.ai_meals_model,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            thinking={"type": "adaptive"},
            output_config={"effort": "medium"},
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
            output_format=AiRecipeList,
        )
    except anthropic.AuthenticationError as e:
        raise AiFailed("The Anthropic API key was not accepted. Check ANTHROPIC_API_KEY.") from e
    except anthropic.RateLimitError as e:
        raise AiFailed("The AI service is busy right now. Try again in a minute.") from e
    except anthropic.APIStatusError as e:
        raise AiFailed(f"The AI service returned an error ({e.status_code}).") from e
    except anthropic.APIConnectionError as e:
        raise AiFailed("Couldn't reach the AI service. Check the internet connection.") from e
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise AiFailed("The AI didn't return usable meal ideas. Try again.")
    return response.parsed_output


@dataclass
class MealIdeaResult:
    added: list[dict[str, object]] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)


def _allowed_groups(catalog: ms.Catalog, req: ms.FoodRequest) -> dict[str, ms.CatalogGroup]:
    """Ingredients that pass the student's allergy, certification, diet and dislike rules
    and have a current price."""
    strict = req.dietary_rules & {"halal", "kosher"}
    priced: set[str] = set()
    for p in catalog.products:
        g = catalog.groups[p.group]
        if req.allergies and (p.allergens is None or p.allergens & req.allergies):
            continue
        needs = g.requires_certification_for & strict
        if needs and not needs <= p.certifications:
            continue
        priced.add(p.group)
    out: dict[str, ms.CatalogGroup] = {}
    for key in sorted(priced):
        g = catalog.groups[key]
        if "vegan" in req.dietary_rules and "vegan" not in g.diet_tags:
            continue
        if "vegetarian" in req.dietary_rules and not ({"vegetarian", "vegan"} & g.diet_tags):
            continue
        if any(d.lower() in g.name.lower() or d.lower() == g.key for d in req.disliked):
            continue
        if not {"energy_kcal", "protein_g"} <= set(g.nutrients_per_100g):
            continue
        out[key] = g
    return out


def _cheapest_cost_cents(catalog: ms.Catalog, ingredients: list[tuple[str, int]]) -> int:
    """Consumed cost of one serving at the cheapest catalog price per gram (an estimate)."""
    total = Fraction(0)
    for g, grams in ingredients:
        per_gram = min(
            Fraction(p.price_cents, p.pack_grams) for p in catalog.products if p.group == g
        )
        total += per_gram * grams
    return int(total.__round__())


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:40] or "meal"


def suggest_meals(
    db: Session,
    catalog: ms.Catalog,
    req: ms.FoodRequest,
    *,
    count: int = 6,
    ask: AskFn | None = None,
) -> MealIdeaResult:
    groups = _allowed_groups(catalog, req)
    if len(groups) < 2:
        raise AiFailed("Your food rules leave too few priced ingredients to suggest meals.")
    equipment = sorted(req.appliances) if req.appliances else list(STANDARD_KITCHEN)
    meal_types = sorted(set(ms.slot_types(req.meals_per_day)))
    prompt = MealIdeaPrompt(
        ingredients=[(k, g.name) for k, g in groups.items()],
        equipment=equipment,
        max_minutes=req.max_cooking_minutes,
        meal_types=meal_types,
        count=count,
        avoid_names=sorted({r.name for r in catalog.recipes})[:60],
    )
    ideas = (ask or ask_ai)(prompt.text())

    result = MealIdeaResult()
    existing_names = {r.name.lower() for r in catalog.recipes}
    gid = {g.key: g.id for g in db.scalars(select(IngredientGroup))}
    for idea in ideas.recipes[: count * 2]:
        problem = _check(idea, groups, set(equipment), req.max_cooking_minutes, meal_types)
        if problem is None and idea.name.strip().lower() in existing_names:
            problem = "same name as an existing recipe"
        if problem:
            result.rejected.append(f"{idea.name.strip()[:80] or 'Unnamed idea'}: {problem}")
            continue
        ings = [(i.key, i.grams) for i in idea.ingredients]
        cat_recipe = ms.CatalogRecipe(
            id="check",
            key="check",
            name=idea.name,
            slots=frozenset({idea.meal_type}),
            prep_minutes=idea.prep_minutes,
            equipment=frozenset(idea.equipment),
            ingredients=tuple(sorted(ings)),
            cuisine_tags=frozenset(),
            approved=False,
        )
        nut, _ = ms.recipe_nutrients(cat_recipe, Fraction(1), catalog.groups)
        name = idea.name.strip()[:120]
        digest = hashlib.sha256((name + repr(sorted(ings))).encode()).hexdigest()[:8]
        rec = Recipe(
            key=f"{AI_KEY_PREFIX}{_slug(name)}-{digest}",
            version=1,
            name=name,
            allowed_slots=[idea.meal_type],
            cuisine_tags=[],
            prep_minutes=idea.prep_minutes,
            equipment=sorted(set(idea.equipment)),
            instructions=[s.strip()[:300] for s in idea.steps if s.strip()][:6],
            storage_note="AI-suggested idea, not reviewed by a person. Check before cooking.",
            approved=False,
            is_fixture=False,
        )
        db.add(rec)
        db.flush()
        for k, grams in ings:
            db.add(
                RecipeIngredient(
                    recipe_id=rec.id,
                    ingredient_group_id=gid[k],
                    edible_grams=grams,
                    preparation_state="raw",
                )
            )
        existing_names.add(name.lower())
        result.added.append(
            {
                "key": rec.key,
                "name": name,
                "meal_type": idea.meal_type,
                "prep_minutes": idea.prep_minutes,
                "equipment": rec.equipment,
                "ingredients": [{"name": groups[k].name, "grams": grams} for k, grams in ings],
                "kcal": round(nut["energy_kcal"]),
                "protein_g": round(nut["protein_g"], 1),
                "cost_per_serving_cents": _cheapest_cost_cents(catalog, ings),
            }
        )
        if len(result.added) >= count:
            break
    db.flush()
    return result


def _check(
    idea: AiRecipe,
    groups: dict[str, ms.CatalogGroup],
    equipment: set[str],
    max_minutes: int | None,
    meal_types: list[str],
) -> str | None:
    if not idea.name.strip():
        return "no name"
    if idea.meal_type not in meal_types:
        return "meal type you don't plan"
    if not 2 <= len(idea.ingredients) <= MAX_INGREDIENTS:
        return f"needs 2 to {MAX_INGREDIENTS} ingredients"
    keys = [i.key for i in idea.ingredients]
    if len(set(keys)) != len(keys):
        return "repeats an ingredient"
    unknown = [k for k in keys if k not in groups]
    if unknown:
        return "uses an ingredient that isn't allowed or priced"
    if any(not MIN_GRAMS <= i.grams <= MAX_GRAMS for i in idea.ingredients):
        return "an ingredient amount is out of range"
    if not set(idea.equipment) <= equipment:
        return "needs equipment you don't have"
    if idea.prep_minutes < 1 or (max_minutes is not None and idea.prep_minutes > max_minutes):
        return "takes longer than your cooking limit"
    if not any(s.strip() for s in idea.steps):
        return "no steps"
    return None
