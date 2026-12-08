"""Recipe endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from linguini.auth.sessions import CurrentAuth
from linguini.db import ReadSession, WriteSession
from linguini.households.router import MemberHousehold
from linguini.inventory import service as inventory
from linguini.memory import service as memory
from linguini.models import EventCause, HouseholdMemory, Recipe, RecipeSource
from linguini.recipes import service
from linguini.recipes.service import MAX_SERVINGS, Ingredient, RecipeData

router = APIRouter(prefix="/api/households/{household_id}", tags=["recipes"])


class AllergenConflict(BaseModel):
    """A recipe allergen that people in the household must avoid."""

    allergen: str
    people: list[str]


class RecipeOut(BaseModel):
    """A stored recipe."""

    id: uuid.UUID
    title: str
    servings: int
    ingredients: list[Ingredient]
    steps: list[str]
    allergens: list[str]
    source: RecipeSource
    source_url: str | None
    source_title: str | None
    conflicts: list[AllergenConflict]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, recipe: Recipe, profile: list[HouseholdMemory]) -> RecipeOut:
        """Convert a row, flagging allergens that the household profile's allergies and intolerances name.

        Returns:
            The API shape.
        """
        conflicts = [
            AllergenConflict(allergen=c.allergen, people=c.people)
            for c in memory.allergen_conflicts(profile, recipe.allergens)
        ]
        return cls.model_validate({**recipe.model_dump(), "conflicts": conflicts})


class CookIn(BaseModel):
    """How many portions were made; omit for the recipe's own servings."""

    servings: int | None = Field(default=None, ge=1, le=MAX_SERVINGS)


class CookLine(BaseModel):
    """What cooking did to one ingredient."""

    name: str
    ok: bool
    message: str
    event_id: uuid.UUID | None


class CookResult(BaseModel):
    """What cooking consumed."""

    recipe: RecipeOut
    results: list[CookLine]


@router.get("/recipes")
async def list_recipes(
    household: MemberHousehold, session: ReadSession, q: Annotated[str | None, Query(max_length=80)] = None
) -> list[RecipeOut]:
    """List or search recipes by title or ingredient."""
    profile = await memory.active_memories(session, household.id)
    return [RecipeOut.from_row(r, profile) for r in await service.list_recipes(session, household.id, q)]


@router.post("/recipes", status_code=status.HTTP_201_CREATED)
async def create_recipe(household: MemberHousehold, body: RecipeData, session: WriteSession) -> RecipeOut:
    """Save a recipe."""
    row = await service.create_recipe(session, household.id, body, source=RecipeSource.MANUAL)
    return RecipeOut.from_row(row, await memory.active_memories(session, household.id))


@router.get("/recipes/{recipe_id}")
async def get_recipe(household: MemberHousehold, recipe_id: uuid.UUID, session: ReadSession) -> RecipeOut:
    """Return one recipe."""
    row = await service.get_recipe(session, household.id, recipe_id)
    return RecipeOut.from_row(row, await memory.active_memories(session, household.id))


@router.put("/recipes/{recipe_id}")
async def replace_recipe(
    household: MemberHousehold, recipe_id: uuid.UUID, body: RecipeData, session: WriteSession
) -> RecipeOut:
    """Replace a recipe's content."""
    row = await service.replace_recipe(session, household.id, recipe_id, body)
    return RecipeOut.from_row(row, await memory.active_memories(session, household.id))


@router.delete("/recipes/{recipe_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_recipe(household: MemberHousehold, recipe_id: uuid.UUID, session: WriteSession) -> Response:
    """Delete a recipe."""
    await service.delete_recipe(session, household.id, recipe_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/recipes/{recipe_id}/cook")
async def cook_recipe(
    household: MemberHousehold,
    recipe_id: uuid.UUID,
    auth: CurrentAuth,
    session: WriteSession,
    body: CookIn | None = None,
) -> CookResult:
    """Consume the recipe's ingredients from the inventory; an empty body means the recipe's servings."""
    actor = inventory.Actor(EventCause.COOK, auth.user.id)
    servings = body.servings if body is not None else None
    recipe, batch = await service.cook_recipe(session, household.id, recipe_id, actor, servings)
    results = [
        CookLine(name=r.name, ok=r.ok, message=r.message, event_id=r.event.id if r.event else None)
        for r in batch.results
    ]
    profile = await memory.active_memories(session, household.id)
    return CookResult(recipe=RecipeOut.from_row(recipe, profile), results=results)
