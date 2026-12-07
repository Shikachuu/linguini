"""Household memory endpoints for the settings page."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from linguini.auth.sessions import CurrentAuth
from linguini.db import Database, ReadSession, WriteSession, get_database, utcnow
from linguini.households.router import MemberHousehold
from linguini.memory import service
from linguini.memory.consolidate import review_household
from linguini.memory.service import MemoryActor, MemoryIn, MemoryWrite
from linguini.models import HouseholdMemory, MemoryKind, MemoryRemoval, MemoryReview, MemorySource

MANUAL_REVIEW_GAP = timedelta(minutes=1)
router = APIRouter(prefix="/api/households/{household_id}", tags=["memories"])


class MemoryOut(BaseModel):
    """One household memory."""

    id: uuid.UUID
    kind: MemoryKind
    person: str | None
    value: str
    detail: str | None
    allergen: str | None
    source: MemorySource
    thread_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    deleted_reason: MemoryRemoval | None
    superseded_by: uuid.UUID | None

    @classmethod
    def from_row(cls, row: HouseholdMemory, thread_id: uuid.UUID | None = None) -> MemoryOut:
        """Convert a row.

        Returns:
            The API shape.
        """
        return cls.model_validate({**row.model_dump(), "thread_id": thread_id})


class ReviewOut(BaseModel):
    """A contradiction between memories that a member should settle."""

    id: uuid.UUID
    question: str
    memory_ids: list[uuid.UUID]
    created_at: datetime


class ReviewResultOut(BaseModel):
    """What a review of the profile changed and asked."""

    changes: list[str]
    questions: list[str]
    skipped: bool


class ResolveIn(BaseModel):
    """Which of the review's memories to keep; the others are removed."""

    keep: list[uuid.UUID]


def _actor(auth: CurrentAuth) -> MemoryActor:
    return MemoryActor(MemorySource.MANUAL, auth.user.id)


async def _out(session: ReadSession | WriteSession, rows: list[HouseholdMemory]) -> list[MemoryOut]:
    threads = await service.chat_threads(session, [r.id for r in rows])
    return [MemoryOut.from_row(r, threads.get(r.id)) for r in rows]


@router.get("/memories")
async def list_memories(
    household: MemberHousehold, session: ReadSession, include_deleted: bool = False
) -> list[MemoryOut]:
    """The household profile; with ``include_deleted``, also entries removed in the last 30 days."""
    rows = await service.list_memories(session, household.id, include_deleted=include_deleted)
    return await _out(session, rows)


@router.post("/memories", status_code=status.HTTP_201_CREATED)
async def create_memory(
    household: MemberHousehold, body: MemoryIn, auth: CurrentAuth, session: WriteSession
) -> MemoryOut:
    """Add a fact; 409 when the same fact is already saved."""
    write = MemoryWrite(session, household.id, _actor(auth))
    row = await write.upsert(body, strict=True)
    await write.finish()
    return (await _out(session, [row]))[0]


@router.patch("/memories/{memory_id}")
async def update_memory(
    household: MemberHousehold, memory_id: uuid.UUID, body: MemoryIn, auth: CurrentAuth, session: WriteSession
) -> MemoryOut:
    """Replace a fact's kind, person, value and detail."""
    write = MemoryWrite(session, household.id, _actor(auth))
    row = await write.update(memory_id, body)
    await write.finish()
    return (await _out(session, [row]))[0]


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(
    household: MemberHousehold, memory_id: uuid.UUID, auth: CurrentAuth, session: WriteSession
) -> Response:
    """Remove a fact; it can be restored for 30 days."""
    write = MemoryWrite(session, household.id, _actor(auth))
    await write.forget(memory_id)
    await write.finish()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/memories/{memory_id}/restore")
async def restore_memory(
    household: MemberHousehold, memory_id: uuid.UUID, auth: CurrentAuth, session: WriteSession
) -> MemoryOut:
    """Bring back a removed fact."""
    write = MemoryWrite(session, household.id, _actor(auth))
    row = await write.restore(memory_id)
    await write.finish()
    return (await _out(session, [row]))[0]


@router.post("/memories/review")
async def review_memories(
    household: MemberHousehold, request: Request, db: Annotated[Database, Depends(get_database)]
) -> ReviewResultOut:
    """Review the profile now for duplicates and contradictions, as the daily review does.

    Raises:
        HTTPException: 429 when the profile was reviewed less than a minute ago.
    """
    attempted = household.memories_attempted_at
    if attempted is not None and utcnow() - attempted < MANUAL_REVIEW_GAP:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "The profile was just reviewed; try again in a minute.")
    result = await review_household(db, request.app.state.reviewer, household.id)
    return ReviewResultOut(
        changes=[c.message for c in result.changes], questions=result.questions, skipped=result.skipped
    )


@router.get("/memories/reviews")
async def list_reviews(household: MemberHousehold, session: ReadSession) -> list[ReviewOut]:
    """Open contradictions found by the daily review."""
    return [
        ReviewOut.model_validate(r, from_attributes=True) for r in await service.open_reviews(session, household.id)
    ]


@router.post("/memories/reviews/{review_id}/resolve", status_code=status.HTTP_204_NO_CONTENT)
async def resolve_review(
    household: MemberHousehold, review_id: uuid.UUID, body: ResolveIn, auth: CurrentAuth, session: WriteSession
) -> Response:
    """Keep the listed memories of a review and remove its others.

    Raises:
        HTTPException: 404 when the review is unknown or already resolved.
    """
    review = await session.get(MemoryReview, review_id)
    if review is None or review.household_id != household.id or review.resolved_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Review not found")
    write = MemoryWrite(session, household.id, _actor(auth))
    keep = {str(k) for k in body.keep}
    for memory_id in review.memory_ids:
        row = await write.get(uuid.UUID(memory_id))
        if memory_id not in keep and row.deleted_at is None:
            await write.forget(row.id)
    review.resolved_at, review.resolved_by = utcnow(), auth.user.id
    await write.finish()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
