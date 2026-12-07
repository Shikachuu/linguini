"""Household memories: every write path, with the write-time dedup rules and the audit log."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from fastapi import HTTPException, status
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from linguini.chat.redact import redact_text
from linguini.db import utcnow
from linguini.inventory.units import normalize_name
from linguini.memory.allergens import allergen_of, allergens_in
from linguini.models import (
    SAFETY_KINDS,
    Household,
    HouseholdMemory,
    MemoryAction,
    MemoryChange,
    MemoryKind,
    MemoryOperationReceipt,
    MemoryRemoval,
    MemoryReview,
    MemorySource,
)

MAX_MEMORIES = 100
REMOVED_KEPT = timedelta(days=30)
PERSON_MAX = 80
VALUE_MAX = 80
NOTE_MAX = 200
DETAIL_MAX = 200
EVERYONE = "everyone"
_EVERYONE_WORDS = frozenset({"", "everyone", "everybody", "all", "household", "mindenki", "mindenkinek", "-"})
_STRIP = re.compile(r"[\[\]()«»<>\r\n\t]+")
_SPACES = re.compile(r"\s+")
_OPPOSITE = {MemoryKind.LIKE: MemoryKind.DISLIKE, MemoryKind.DISLIKE: MemoryKind.LIKE}
KIND_ORDER = {kind: index for index, kind in enumerate(MemoryKind)}


def clean_text(text: str) -> str:
    """Redact personal data and drop the characters the memory file format reserves.

    Returns:
        Single-line text without brackets or parentheses.
    """
    return _SPACES.sub(" ", _STRIP.sub(" ", redact_text(text))).strip(" -*")


class MemoryIn(BaseModel):
    """One fact to store, as typed by a member or written by the agent."""

    kind: MemoryKind
    person: str | None = None
    value: str
    detail: str | None = None

    @field_validator("person")
    @classmethod
    def _person(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _SPACES.sub(" ", clean_text(value).replace(":", " ")).strip()
        if normalize_name(cleaned) in _EVERYONE_WORDS:
            return None
        if len(cleaned) > PERSON_MAX:
            raise ValueError(f"person must be at most {PERSON_MAX} characters")
        return cleaned

    @field_validator("detail")
    @classmethod
    def _detail(cls, value: str | None) -> str | None:
        cleaned = clean_text(value) if value is not None else ""
        if len(cleaned) > DETAIL_MAX:
            raise ValueError(f"detail must be at most {DETAIL_MAX} characters")
        return cleaned or None

    @model_validator(mode="after")
    def _value(self) -> MemoryIn:
        cleaned = clean_text(self.value)
        if not cleaned:
            raise ValueError("value must not be blank")
        limit = NOTE_MAX if self.kind is MemoryKind.NOTE else VALUE_MAX
        if len(cleaned) > limit:
            raise ValueError(f"value must be at most {limit} characters")
        if self.kind in {MemoryKind.ALLERGY, MemoryKind.INTOLERANCE} and len(allergens_in(cleaned)) > 1:
            raise ValueError("name one allergen per entry, for example one line for peanuts and one for sesame")
        self.value = cleaned
        return self

    @property
    def key(self) -> tuple[MemoryKind, str, str]:
        """The natural key: kind, normalized person, normalized value."""
        return self.kind, normalize_name(self.person or ""), normalize_name(self.value)


def key_of(row: HouseholdMemory) -> tuple[MemoryKind, str, str]:
    """The natural key of a stored row.

    Returns:
        Kind, normalized person, normalized value.
    """
    return row.kind, row.person_normalized, row.value_normalized


def describe(row: HouseholdMemory) -> str:
    """A short human label, such as ``Lili - peanuts (allergy)``.

    Returns:
        The label.
    """
    return f"{row.person or EVERYONE} - {row.value} ({row.kind.value})"


def sort_key(row: HouseholdMemory) -> tuple[int, bool, str, str]:
    """Order rows by kind, household-wide first, then person and value.

    Returns:
        The sort key.
    """
    return KIND_ORDER[row.kind], bool(row.person_normalized), row.person_normalized, row.value_normalized


def _allergen(kind: MemoryKind, value: str) -> str | None:
    if kind not in {MemoryKind.ALLERGY, MemoryKind.INTOLERANCE}:
        return None
    found = allergen_of(value)
    return found.value if found else None


def join_details(*details: str | None) -> str | None:
    """Combine details, keeping each ``; ``-separated piece once.

    Returns:
        The combined detail, cut to ``DETAIL_MAX``, or None when empty.
    """
    parts: list[str] = []
    for detail in details:
        for piece in (detail or "").split("; "):
            if piece and piece not in parts:
                parts.append(piece)
    return "; ".join(parts)[:DETAIL_MAX] or None


@dataclass(slots=True)
class MemoryActor:
    """Who or what made a memory change, for the audit log."""

    source: MemorySource
    user_id: uuid.UUID | None = None
    thread_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    tool_call_id: str | None = None


_VERBS: dict[tuple[MemoryAction, MemoryRemoval | None], str] = {
    (MemoryAction.ADD, None): "Saved",
    (MemoryAction.UPDATE, None): "Updated",
    (MemoryAction.RESTORE, None): "Restored",
    (MemoryAction.REMOVE, MemoryRemoval.USER): "Removed",
    (MemoryAction.REMOVE, MemoryRemoval.MERGED): "Merged",
    (MemoryAction.REMOVE, MemoryRemoval.SUPERSEDED): "Replaced",
}


@dataclass(slots=True)
class Change:
    """One change made in a write."""

    memory: HouseholdMemory
    action: MemoryAction
    reason: MemoryRemoval | None = None

    @property
    def message(self) -> str:
        """What happened, for tool results and toasts."""
        return f"{_VERBS[self.action, self.reason]}: {describe(self.memory)}"

    def view(self) -> dict[str, object]:
        """The change as the chat UI renders it.

        Returns:
            A change line.
        """
        return {"ok": True, "message": self.message, "memory_id": str(self.memory.id), "action": self.action.value}


@dataclass
class MemoryWrite:
    """A batch of memory changes in one transaction; ``finish`` bumps the version and writes the audit log."""

    session: AsyncSession
    household_id: uuid.UUID
    actor: MemoryActor
    changes: list[Change] = field(default_factory=list)
    _rows: list[HouseholdMemory] | None = None

    async def rows(self) -> list[HouseholdMemory]:
        """Every memory row of the household, including removed ones.

        Returns:
            The rows, loaded once per write.
        """
        if self._rows is None:
            result = await self.session.execute(
                select(HouseholdMemory).where(HouseholdMemory.household_id == self.household_id)
            )
            self._rows = list(result.scalars())
        return self._rows

    async def active(self) -> list[HouseholdMemory]:
        """The household's current memories.

        Returns:
            Rows that are not removed.
        """
        return [r for r in await self.rows() if r.deleted_at is None]

    async def get(self, memory_id: uuid.UUID) -> HouseholdMemory:
        """One row of this household.

        Returns:
            The row.

        Raises:
            HTTPException: 404 when the household has no such memory.
        """
        for row in await self.rows():
            if row.id == memory_id:
                return row
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory not found")

    async def _by_key(self, key: tuple[MemoryKind, str, str]) -> HouseholdMemory | None:
        return next((r for r in await self.rows() if key_of(r) == key), None)

    async def _allergen_twin(
        self, kind: MemoryKind, person: str, allergen: str | None, *, besides: uuid.UUID | None = None
    ) -> HouseholdMemory | None:
        if allergen is None:
            return None
        for row in await self.active():
            if row.id != besides and (row.kind, row.person_normalized, row.allergen) == (kind, person, allergen):
                return row
        return None

    async def _check_room(self) -> None:
        if len(await self.active()) >= MAX_MEMORIES:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"The household already has {MAX_MEMORIES} memories; remove or merge some first.",
            )

    def _touch(self, row: HouseholdMemory, action: MemoryAction, reason: MemoryRemoval | None = None) -> Change:
        row.updated_at = utcnow()
        change = Change(row, action, reason)
        self.changes.append(change)
        return change

    async def upsert(self, data: MemoryIn, *, strict: bool = False) -> HouseholdMemory:
        """Add a fact, applying the write-time rules.

        An exact match gains the new detail; an allergy or intolerance naming the same allergen for the same person
        is the same fact; a like replaces a dislike of the same thing, and the other way round.

        Returns:
            The row that now holds the fact.

        Raises:
            HTTPException: 409 when ``strict`` and the fact already exists, 422 when the household is full.
        """
        same = await self._by_key(data.key)
        if same is not None and same.deleted_at is None:
            if strict:
                raise HTTPException(status.HTTP_409_CONFLICT, f"Already saved: {describe(same)}")
            detail = join_details(same.detail, data.detail)
            if detail != same.detail:
                same.detail = detail
                self._touch(same, MemoryAction.UPDATE)
            return same
        allergen = _allergen(data.kind, data.value)
        if (twin := await self._allergen_twin(data.kind, data.key[1], allergen)) is not None:
            if strict:
                raise HTTPException(status.HTTP_409_CONFLICT, f"Already saved: {describe(twin)}")
            detail = join_details(twin.detail, data.detail)
            if detail != twin.detail:
                twin.detail = detail
                self._touch(twin, MemoryAction.UPDATE)
            return twin
        await self._check_room()
        if same is not None:
            same.person, same.value, same.allergen = data.person, data.value, allergen
            same.detail = data.detail or same.detail
            same.deleted_at = same.deleted_reason = same.superseded_by = None
            same.source = self.actor.source
            row = same
            self._touch(row, MemoryAction.RESTORE)
        else:
            row = HouseholdMemory(
                household_id=self.household_id,
                kind=data.kind,
                person=data.person,
                person_normalized=data.key[1],
                value=data.value,
                value_normalized=data.key[2],
                allergen=allergen,
                detail=data.detail,
                source=self.actor.source,
            )
            self.session.add(row)
            (await self.rows()).append(row)
            self._touch(row, MemoryAction.ADD)
        if opposite := _OPPOSITE.get(data.kind):
            replaced = await self._by_key((opposite, data.key[1], data.key[2]))
            if replaced is not None and replaced.deleted_at is None:
                await self.forget(replaced.id, MemoryRemoval.SUPERSEDED, superseded_by=row.id)
        return row

    async def update(self, memory_id: uuid.UUID, data: MemoryIn) -> HouseholdMemory:
        """Replace the content of a current memory.

        Returns:
            The updated row.

        Raises:
            HTTPException: 404 when it is unknown or removed, 409 when another memory already says the same.
        """
        row = await self.get(memory_id)
        if row.deleted_at is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory not found")
        other = await self._by_key(data.key)
        if other is None or other.id == row.id:
            other = await self._allergen_twin(data.kind, data.key[1], _allergen(data.kind, data.value), besides=row.id)
        if other is not None and other.id != row.id:
            if other.deleted_at is None or any(c.memory.id == other.id for c in self.changes):
                raise HTTPException(status.HTTP_409_CONFLICT, f"Already saved: {describe(other)}")
            await self.session.delete(other)
            (await self.rows()).remove(other)
            await self.session.flush()
        row.kind, row.person, row.value, row.detail = data.kind, data.person, data.value, data.detail
        _, row.person_normalized, row.value_normalized = data.key
        row.allergen = _allergen(data.kind, data.value)
        self._touch(row, MemoryAction.UPDATE)
        return row

    async def forget(
        self,
        memory_id: uuid.UUID,
        reason: MemoryRemoval = MemoryRemoval.USER,
        *,
        superseded_by: uuid.UUID | None = None,
    ) -> HouseholdMemory:
        """Remove a memory; it can be restored for ``REMOVED_KEPT``.

        Returns:
            The removed row.

        Raises:
            HTTPException: 404 when it is unknown or already removed.
        """
        row = await self.get(memory_id)
        if row.deleted_at is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory not found")
        row.deleted_at, row.deleted_reason, row.superseded_by = utcnow(), reason, superseded_by
        self._touch(row, MemoryAction.REMOVE, reason)
        return row

    async def restore(self, memory_id: uuid.UUID) -> HouseholdMemory:
        """Bring back a removed memory.

        Returns:
            The restored row.

        Raises:
            HTTPException: 404 when it is unknown or not removed, 409 when a current entry says the same or the
                opposite.
        """
        row = await self.get(memory_id)
        if row.deleted_at is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory is not removed")
        clash = await self._allergen_twin(row.kind, row.person_normalized, row.allergen)
        if (opposite := _OPPOSITE.get(row.kind)) is not None and clash is None:
            found = await self._by_key((opposite, row.person_normalized, row.value_normalized))
            clash = found if found is not None and found.deleted_at is None else None
        if clash is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Remove {describe(clash)} first; it says otherwise")
        await self._check_room()
        row.deleted_at = row.deleted_reason = row.superseded_by = None
        self._touch(row, MemoryAction.RESTORE)
        return row

    async def finish(self) -> int:
        """Bump the household's memory version and record the changes.

        Returns:
            The household's memory version after the write.

        Raises:
            HTTPException: 404 when the household is gone.
        """
        household = await self.session.get(Household, self.household_id)
        if household is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Household not found")
        if not self.changes:
            return household.memory_version
        household.memory_version += 1
        a = self.actor
        for change in self.changes:
            self.session.add(
                MemoryChange(
                    household_id=self.household_id,
                    version=household.memory_version,
                    memory_id=change.memory.id,
                    action=change.action,
                    reason=change.reason,
                    source=a.source,
                    actor_user_id=a.user_id,
                    thread_id=a.thread_id,
                    run_id=a.run_id,
                    tool_call_id=a.tool_call_id,
                )
            )
        await close_reviews(self.session, self.household_id, {c.memory.id for c in self.changes}, a.user_id)
        await self.session.flush()
        return household.memory_version


async def find_restriction(write: MemoryWrite, key: MemoryIn) -> HouseholdMemory | None:
    """The current safety fact a key names, by exact key or by the same allergen for the same person.

    Returns:
        The row, or None.
    """
    allergen = _allergen(key.kind, key.value)
    for row in await write.active():
        if key_of(row) == key.key:
            return row
        if allergen is not None and (row.kind, row.person_normalized, row.allergen) == (key.kind, key.key[1], allergen):
            return row
    return None


async def close_reviews(
    session: AsyncSession, household_id: uuid.UUID, touched: Iterable[uuid.UUID], user_id: uuid.UUID | None
) -> None:
    """Resolve open reviews about any of ``touched``, since someone changed those entries."""
    ids = {str(t) for t in touched}
    for review in await open_reviews(session, household_id):
        if ids & set(review.memory_ids):
            review.resolved_at, review.resolved_by = utcnow(), user_id


async def active_memories(session: AsyncSession, household_id: uuid.UUID) -> list[HouseholdMemory]:
    """The household's current memories in file order.

    Returns:
        The rows.
    """
    result = await session.execute(
        select(HouseholdMemory).where(
            HouseholdMemory.household_id == household_id, col(HouseholdMemory.deleted_at).is_(None)
        )
    )
    return sorted(result.scalars(), key=sort_key)


async def list_memories(
    session: AsyncSession, household_id: uuid.UUID, *, include_deleted: bool = False
) -> list[HouseholdMemory]:
    """Current memories, and with ``include_deleted`` the ones removed recently.

    Returns:
        The rows in file order, removed ones last.
    """
    query = select(HouseholdMemory).where(HouseholdMemory.household_id == household_id)
    if include_deleted:
        query = query.where(
            col(HouseholdMemory.deleted_at).is_(None) | (col(HouseholdMemory.deleted_at) >= utcnow() - REMOVED_KEPT)
        )
    else:
        query = query.where(col(HouseholdMemory.deleted_at).is_(None))
    rows = list((await session.execute(query)).scalars())
    return sorted(rows, key=lambda r: (r.deleted_at is not None, *sort_key(r)))


async def memory_version(session: AsyncSession, household_id: uuid.UUID) -> int:
    """The household's memory version.

    Returns:
        The version, 0 for an unknown household.
    """
    household = await session.get(Household, household_id)
    return household.memory_version if household is not None else 0


async def open_reviews(session: AsyncSession, household_id: uuid.UUID) -> list[MemoryReview]:
    """Contradictions waiting for a person.

    Returns:
        Open reviews, oldest first.
    """
    result = await session.execute(
        select(MemoryReview)
        .where(MemoryReview.household_id == household_id, col(MemoryReview.resolved_at).is_(None))
        .order_by(col(MemoryReview.created_at))
    )
    return list(result.scalars())


async def chat_threads(session: AsyncSession, memory_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """The thread each memory was first saved from, for memories saved in a chat.

    Returns:
        Memory id to thread id.
    """
    if not memory_ids:
        return {}
    result = await session.execute(
        select(MemoryChange.memory_id, MemoryChange.thread_id)
        .where(col(MemoryChange.memory_id).in_(memory_ids), col(MemoryChange.thread_id).is_not(None))
        .order_by(col(MemoryChange.created_at).desc())
    )
    return {memory_id: thread_id for memory_id, thread_id in result.all() if thread_id is not None}


async def changes_for_tool_call(session: AsyncSession, household_id: uuid.UUID, tool_call_id: str) -> list[Change]:
    """The changes one tool call made, for the chat's change lines.

    Returns:
        The changes in the order they were made.
    """
    result = await session.execute(
        select(MemoryChange, HouseholdMemory)
        .join(HouseholdMemory, col(HouseholdMemory.id) == col(MemoryChange.memory_id))
        .where(MemoryChange.household_id == household_id, MemoryChange.tool_call_id == tool_call_id)
        .order_by(col(MemoryChange.created_at), col(MemoryChange.id))
    )
    return [Change(memory, change.action, change.reason) for change, memory in result.all()]


async def purge(session: AsyncSession) -> None:
    """Drop memories removed longer ago than ``REMOVED_KEPT`` and old write receipts."""
    cutoff = utcnow() - REMOVED_KEPT
    await session.execute(delete(HouseholdMemory).where(col(HouseholdMemory.deleted_at) < cutoff))
    await session.execute(delete(MemoryOperationReceipt).where(col(MemoryOperationReceipt.created_at) < cutoff))


async def delete_household_memories(session: AsyncSession, household_id: uuid.UUID) -> None:
    """Delete every memory row of a household."""
    await session.execute(delete(MemoryChange).where(col(MemoryChange.household_id) == household_id))
    await session.execute(
        delete(MemoryOperationReceipt).where(col(MemoryOperationReceipt.household_id) == household_id)
    )
    await session.execute(delete(MemoryReview).where(col(MemoryReview.household_id) == household_id))
    await session.execute(delete(HouseholdMemory).where(col(HouseholdMemory.household_id) == household_id))


@dataclass(frozen=True, slots=True)
class AllergenConflict:
    """A recipe allergen that someone in the household must avoid."""

    allergen: str
    people: list[str]


def allergen_conflicts(memories: Iterable[HouseholdMemory], recipe_allergens: Iterable[str]) -> list[AllergenConflict]:
    """Which people a recipe's allergens affect, from the household's allergies and intolerances.

    Returns:
        One conflict per affected allergen, in the recipe's order.
    """
    people: dict[str, list[str]] = {}
    for row in memories:
        if row.deleted_at is None and row.allergen is not None:
            names = people.setdefault(row.allergen, [])
            name = row.person or EVERYONE
            if name not in names:
                names.append(name)
    return [AllergenConflict(a, people[a]) for a in recipe_allergens if a in people]


def is_safety(row: HouseholdMemory) -> bool:
    """Whether removing this memory could hurt someone.

    Returns:
        True for allergies, intolerances and diets.
    """
    return row.kind in SAFETY_KINDS
