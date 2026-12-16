"""The daily review of household profiles: a model proposes merges and flags, and code decides what to apply."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError
from pydantic_ai import Agent, UsageLimits
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.models import Model
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from linguini.chat.prompts import MEMORY_REVIEW_SPEC, REVIEW_INPUT, ReviewEntry, ReviewInput
from linguini.db import Database, utcnow
from linguini.memory import service
from linguini.memory.service import (
    Change,
    MemoryActor,
    MemoryIn,
    MemoryWrite,
    describe,
    is_safety,
    join_details,
    key_of,
)
from linguini.models import Household, HouseholdMemory, MemoryChange, MemoryRemoval, MemoryReview, MemorySource

log = logging.getLogger(__name__)

CHECK_EVERY = timedelta(hours=1)
REVIEW_EVERY = timedelta(hours=24)
REVIEW_TIMEOUT = 60.0
REVIEW_LIMITS = UsageLimits(request_limit=3)
QUESTION_MAX = 300


class Merge(BaseModel):
    """Entries that state one fact; ``drop`` folds into ``keep``."""

    keep: int
    drop: list[int] = Field(min_length=1)
    value: str | None = Field(default=None, description="A clearer value for the kept entry, if needed")
    detail: str | None = Field(default=None, description="A combined detail for the kept entry, if needed")


class Supersede(BaseModel):
    """A newer entry that replaces a contradicting older one."""

    keep: int
    drop: int
    reason: str = ""


class Flag(BaseModel):
    """A contradiction only a person can settle."""

    ids: list[int] = Field(min_length=2)
    question: str


class ReviewPlan(BaseModel):
    """What the review proposes for one household profile."""

    merges: list[Merge] = []
    supersedes: list[Supersede] = []
    flags: list[Flag] = []


def build_reviewer(model: Model, capabilities: Sequence[AbstractCapability[None]] = ()) -> Agent[None, ReviewPlan]:
    """Create the agent that reviews a household profile.

    Returns:
        An agent answering with a ``ReviewPlan``.
    """
    return Agent.from_file(
        MEMORY_REVIEW_SPEC, deps_type=type(None), model=model, output_type=ReviewPlan, capabilities=list(capabilities)
    )


def review_prompt(entries: Sequence[HouseholdMemory]) -> str:
    """The numbered entries the reviewer reads.

    Returns:
        The rendered prompt.
    """
    rows = [
        ReviewEntry(
            number=number,
            kind=row.kind.value,
            person=row.person or service.EVERYONE,
            value=row.value,
            detail=row.detail or "",
            saved=row.created_at.date().isoformat(),
        )
        for number, row in enumerate(entries, start=1)
    ]
    return REVIEW_INPUT.render(ReviewInput(entries=rows))


@dataclass
class Decision:
    """The part of a plan that the rules allow, numbers resolved to rows."""

    merges: list[tuple[HouseholdMemory, list[HouseholdMemory], str | None, str | None]] = field(default_factory=list)
    supersedes: list[tuple[HouseholdMemory, HouseholdMemory]] = field(default_factory=list)
    flags: list[tuple[list[HouseholdMemory], str]] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)


def _covers(keep: HouseholdMemory, other: HouseholdMemory) -> bool:
    return keep.kind == other.kind and keep.person_normalized in {other.person_normalized, ""}


def _same_safety_fact(keep: HouseholdMemory, other: HouseholdMemory) -> bool:
    if keep.person_normalized != other.person_normalized:
        return False
    if keep.allergen is not None or other.allergen is not None:
        return keep.allergen == other.allergen
    return keep.value_normalized == other.value_normalized


def apply_plan(entries: Sequence[HouseholdMemory], plan: ReviewPlan) -> Decision:
    """Check a proposed plan against the rules; the model only proposes.

    A merge needs one kind and the same person, or a kept entry for everyone. A merge of safety facts also needs the
    same person and the same allergen, or the same value; it keeps its own value and gains every detail, and
    otherwise becomes a flag. A supersede needs a newer kept entry for the same person or everyone and never drops a
    safety fact; otherwise it becomes a flag. Each entry takes part in at most one change.

    Returns:
        The allowed operations and the reasons for the rejected ones.
    """
    by_number = dict(enumerate(entries, start=1))
    used: set[int] = set()
    decision = Decision()

    def resolve(numbers: Sequence[int], what: str) -> list[HouseholdMemory] | None:
        if len(set(numbers)) != len(numbers) or any(n not in by_number for n in numbers):
            decision.rejected.append(f"{what}: unknown or repeated entry numbers {list(numbers)}")
            return None
        if used & set(numbers):
            decision.rejected.append(f"{what}: entries {sorted(used & set(numbers))} are already changed")
            return None
        return [by_number[n] for n in numbers]

    for merge in plan.merges:
        rows = resolve([merge.keep, *merge.drop], "merge")
        if rows is None:
            continue
        keep, drops = rows[0], rows[1:]
        if not all(_covers(keep, d) for d in drops):
            decision.rejected.append(f"merge: entry {merge.keep} cannot absorb entries {merge.drop}")
            continue
        if is_safety(keep) and not all(_same_safety_fact(keep, d) for d in drops):
            listed = "; ".join(describe(r) for r in rows)
            decision.flags.append((rows, f"Are these one restriction or different ones: {listed}?"))
            continue
        used.update([merge.keep, *merge.drop])
        details = join_details(keep.detail, *(d.detail for d in drops))
        if is_safety(keep):
            decision.merges.append((keep, drops, None, details))
        else:
            detail = join_details(merge.detail) if merge.detail is not None else details
            decision.merges.append((keep, drops, merge.value, detail))
    for supersede in plan.supersedes:
        rows = resolve([supersede.keep, supersede.drop], "supersede")
        if rows is None:
            continue
        keep, drop = rows
        if keep.person_normalized not in {drop.person_normalized, ""}:
            decision.rejected.append(f"supersede: entry {supersede.keep} is about someone else than {supersede.drop}")
            continue
        if is_safety(drop) or keep.created_at <= drop.created_at:
            question = supersede.reason or f"Is {describe(drop)} still true, given {describe(keep)}?"
            decision.flags.append(([keep, drop], question))
            continue
        used.update([supersede.keep, supersede.drop])
        decision.supersedes.append((keep, drop))
    for flag in plan.flags:
        rows = resolve(flag.ids, "flag")
        if rows is not None:
            decision.flags.append((rows, flag.question))
    return decision


@dataclass
class ReviewResult:
    """What one review did."""

    changes: list[Change] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    skipped: bool = False


def _merged_fact(
    keep: HouseholdMemory, drops: list[HouseholdMemory], value: str | None, detail: str | None
) -> MemoryIn:
    try:
        data = MemoryIn(kind=keep.kind, person=keep.person, value=value or keep.value, detail=detail)
    except ValidationError:
        data = MemoryIn(kind=keep.kind, person=keep.person, value=keep.value, detail=detail)
    if data.key != key_of(keep) and any(data.key == key_of(d) for d in drops):
        data = data.model_copy(update={"value": keep.value})
    return data


async def _apply(write: MemoryWrite, decision: Decision) -> None:
    for keep, drops, value, detail in decision.merges:
        data = _merged_fact(keep, drops, value, detail)
        for drop in drops:
            await write.forget(drop.id, MemoryRemoval.MERGED, superseded_by=keep.id)
        if data.value != keep.value or data.detail != keep.detail:
            try:
                await write.update(keep.id, data)
            except HTTPException as exc:
                log.warning("review kept entry %s as it was: %s", keep.id, exc.detail)
    for keep, drop in decision.supersedes:
        await write.forget(drop.id, MemoryRemoval.SUPERSEDED, superseded_by=keep.id)


async def _add_reviews(
    session: AsyncSession, household_id: uuid.UUID, flags: list[tuple[list[HouseholdMemory], str]]
) -> list[str]:
    open_sets = [set(r.memory_ids) for r in await service.open_reviews(session, household_id)]
    added: list[str] = []
    for rows, question in flags:
        ids = {str(r.id) for r in rows if r.deleted_at is None}
        text = service.clean_text(question)[:QUESTION_MAX]
        if len(ids) < 2 or not text or any(ids <= existing for existing in open_sets):
            continue
        session.add(MemoryReview(household_id=household_id, memory_ids=sorted(ids), question=text))
        open_sets.append(ids)
        added.append(text)
    return added


async def review_household(db: Database, reviewer: Agent[None, ReviewPlan], household_id: uuid.UUID) -> ReviewResult:
    """Review one household's profile and apply what the rules allow.

    The model call runs without the write lock. If the profile changed meanwhile, the plan is dropped and the
    household is tried again the next day.

    Returns:
        The changes made and the questions raised.
    """
    async with db.read_session() as session:
        entries = await service.active_memories(session, household_id)
        version = await service.memory_version(session, household_id)
    plan = ReviewPlan()
    if len(entries) >= 2:
        try:
            async with asyncio.timeout(REVIEW_TIMEOUT):
                plan = (await reviewer.run(review_prompt(entries), usage_limits=REVIEW_LIMITS)).output
        except Exception:
            log.exception("reviewing the profile of household %s failed", household_id)
            async with db.write_lock, db.write_session() as session:
                await _stamp(session, household_id, checked=False)
                await session.commit()
            return ReviewResult(skipped=True)
    async with db.write_lock, db.write_session() as session:
        if await service.memory_version(session, household_id) != version:
            await _stamp(session, household_id, checked=False)
            await session.commit()
            return ReviewResult(skipped=True)
        write = MemoryWrite(session, household_id, MemoryActor(MemorySource.JOB))
        rows = {r.id: r for r in await write.active()}
        decision = apply_plan([rows[e.id] for e in entries], plan)
        for reason in decision.rejected:
            log.warning("review of household %s rejected a proposal: %s", household_id, reason)
        await _apply(write, decision)
        await write.finish()
        questions = await _add_reviews(session, household_id, decision.flags)
        await _stamp(session, household_id, checked=True)
        await session.commit()
    return ReviewResult(changes=write.changes, questions=questions)


async def _stamp(session: AsyncSession, household_id: uuid.UUID, *, checked: bool) -> None:
    household = await session.get(Household, household_id)
    if household is None:
        return
    now = utcnow()
    household.memories_attempted_at = now
    if checked:
        household.memories_checked_at = now


async def due_households(session: AsyncSession, now: datetime) -> list[uuid.UUID]:
    """Households whose profile changed since their last review and that were not tried in the last day.

    Returns:
        Household ids.
    """
    last_change = (
        select(MemoryChange.household_id, func.max(MemoryChange.created_at).label("changed_at"))
        .group_by(col(MemoryChange.household_id))
        .subquery()
    )
    result = await session.execute(
        select(
            Household.id, Household.memories_checked_at, Household.memories_attempted_at, last_change.c.changed_at
        ).join(last_change, last_change.c.household_id == col(Household.id))
    )
    due: list[uuid.UUID] = []
    for household_id, checked_at, attempted_at, changed_at in result.all():
        changed = changed_at if changed_at.tzinfo else changed_at.replace(tzinfo=now.tzinfo)
        if checked_at is not None and changed <= checked_at:
            continue
        if attempted_at is not None and now - attempted_at < REVIEW_EVERY:
            continue
        due.append(household_id)
    return due


async def review_due(db: Database, reviewer: Agent[None, ReviewPlan]) -> int:
    """Review every household that is due.

    Returns:
        How many households were reviewed.
    """
    async with db.read_session() as session:
        households = await due_households(session, utcnow())
    for household_id in households:
        await review_household(db, reviewer, household_id)
    return len(households)


async def review_loop(db: Database, reviewer: Agent[None, ReviewPlan]) -> None:
    """Check for due households every ``CHECK_EVERY`` until cancelled."""
    while True:
        await asyncio.sleep(CHECK_EVERY.total_seconds())
        try:
            await db.run_write(service.purge)
            await review_due(db, reviewer)
        except Exception:
            log.exception("the memory review pass failed")
