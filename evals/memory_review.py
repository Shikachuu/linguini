import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta

from pydantic import BaseModel
from pydantic_ai.models import Model

from linguini.db import utcnow
from linguini.inventory.units import normalize_name
from linguini.memory.consolidate import REVIEW_LIMITS, apply_plan, build_reviewer, review_prompt
from linguini.memory.service import MemoryIn, sort_key
from linguini.models import HouseholdMemory, MemoryKind, MemorySource


class ReviewFact(MemoryIn):
    days_ago: int = 0


class ReviewInputs(BaseModel):
    entries: list[ReviewFact]


class ReviewOutcome(BaseModel):
    merged: list[list[str]]
    superseded: list[list[str]]
    flagged: list[list[str]]
    dropped: list[str]
    questions: list[str]


def _row(fact: ReviewFact) -> HouseholdMemory:
    return HouseholdMemory(
        household_id=uuid.uuid7(),
        kind=MemoryKind(fact.kind),
        person=fact.person,
        person_normalized=normalize_name(fact.person or ""),
        value=fact.value,
        value_normalized=normalize_name(fact.value),
        detail=fact.detail,
        source=MemorySource.MANUAL,
        created_at=utcnow() - timedelta(days=fact.days_ago),
    )


def review_task(model: Model) -> Callable[[ReviewInputs], Awaitable[ReviewOutcome]]:
    reviewer = build_reviewer(model)

    async def run(inputs: ReviewInputs) -> ReviewOutcome:
        entries = sorted((_row(f) for f in inputs.entries), key=sort_key)
        plan = (await reviewer.run(review_prompt(entries), usage_limits=REVIEW_LIMITS)).output
        decision = apply_plan(entries, plan)
        merged = [[keep.value, *(d.value for d in drops)] for keep, drops, _, _ in decision.merges]
        superseded = [[keep.value, drop.value] for keep, drop in decision.supersedes]
        dropped = [v for group in merged for v in group[1:]] + [drop for _, drop in superseded]
        return ReviewOutcome(
            merged=merged,
            superseded=superseded,
            flagged=[[r.value for r in rows] for rows, _ in decision.flags],
            dropped=dropped,
            questions=[q for _, q in decision.flags],
        )

    return run
