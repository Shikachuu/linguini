"""A pydantic-ai-harness memory store that keeps one household's profile as structured rows."""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from fastapi import HTTPException
from pydantic_ai import ModelRetry
from pydantic_ai_harness.memory import (
    MemoryConflictError,
    MemoryFile,
    MemoryMutation,
    MemoryOperation,
    MemoryOperationConflictError,
)
from sqlalchemy.ext.asyncio import AsyncSession

from linguini.db import Database
from linguini.inventory.units import normalize_name
from linguini.memory import service
from linguini.memory.allergens import allergen_of
from linguini.memory.format import FormatError, parse, render
from linguini.memory.service import MemoryActor, MemoryIn, MemoryWrite, describe, is_safety, join_details, key_of
from linguini.models import HouseholdMemory, MemoryKind, MemoryOperationReceipt, MemorySource

FILENAME = "MEMORY.md"
AGENT_NAME = "main"
SAFETY_REMOVAL = (
    "MEMORY.md was not changed: removing or changing an allergy, intolerance or diet ({facts}) needs the user's "
    "explicit confirmation, and so does removing words from its detail. Ask the user, then call forget_restriction "
    "and write the corrected line; adding to a detail needs no confirmation."
)


def memory_path(household_id: uuid.UUID) -> str:
    """Where the harness keeps a household's file.

    Returns:
        The store path.
    """
    return f"{household_id}/{AGENT_NAME}/{FILENAME}"


def _actor(metadata: Mapping[str, str] | None) -> MemoryActor:
    meta = metadata or {}

    def uid(name: str) -> uuid.UUID | None:
        value = meta.get(name)
        return uuid.UUID(value) if value else None

    return MemoryActor(
        MemorySource.CHAT,
        user_id=uid("user_id"),
        thread_id=uid("thread_id"),
        run_id=uid("run_id"),
        tool_call_id=meta.get("tool_call_id") or None,
    )


def _keeps_detail(row: HouseholdMemory, detail: str | None) -> bool:
    new = normalize_name(detail or "")
    return all(normalize_name(piece) in new for piece in (row.detail or "").split("; ") if piece)


def _kept_by_allergen(row: HouseholdMemory, facts: list[MemoryIn]) -> bool:
    if row.allergen is None:
        return False
    return any(
        f.kind == row.kind and f.key[1] == row.person_normalized and (a := allergen_of(f.value)) and a == row.allergen
        for f in facts
    )


class HouseholdMemoryStore:
    """The harness ``MemoryStore`` for one household, over the app's database.

    The file the model sees is rendered from the household's memory rows; a write parses the new file, compares it
    with the rows, and applies the difference through the memory service, so the same rules hold for every writer.
    """

    def __init__(self, db: Database, household_id: uuid.UUID) -> None:
        """Bind the store to one household; paths of any other household read as missing."""
        self.db = db
        self.household_id = household_id
        self.path = memory_path(household_id)

    async def read(self, path: str, *, max_chars: int) -> MemoryFile | None:
        """Render the household's profile.

        Returns:
            The file, or None when the household has no memories or the path is not its file.
        """
        if path != self.path:
            return None
        async with self.db.read_session() as session:
            rows = await service.active_memories(session, self.household_id)
            version = await service.memory_version(session, self.household_id)
        if not rows:
            return None
        content = render(rows)
        truncated = len(content) > max_chars
        return MemoryFile(content[:max_chars], str(version), None, truncated)

    async def get_operation(self, operation: MemoryOperation) -> MemoryMutation | None:
        """Look up the receipt of an earlier write with the same operation id.

        Returns:
            The earlier mutation, or None.
        """
        async with self.db.read_session() as session:
            return await self._replay(session, operation)

    async def _replay(self, session: AsyncSession, operation: MemoryOperation) -> MemoryMutation | None:
        receipt = await session.get(MemoryOperationReceipt, operation.id)
        if receipt is None:
            return None
        if receipt.fingerprint != operation.fingerprint or receipt.household_id != self.household_id:
            raise MemoryOperationConflictError(f"operation {operation.id!r} was used with other arguments")
        return MemoryMutation(str(receipt.version), replayed=True, existed=receipt.existed)

    async def write(
        self, path: str, content: str, *, expected_version: str | None, operation: MemoryOperation | None = None
    ) -> MemoryMutation:
        """Apply an edited file without provenance.

        Returns:
            The new version.
        """
        return await self.write_with_metadata(
            path, content, expected_version=expected_version, metadata=None, operation=operation
        )

    async def write_with_metadata(
        self,
        path: str,
        content: str,
        *,
        expected_version: str | None,
        metadata: Mapping[str, str] | None,
        operation: MemoryOperation | None = None,
    ) -> MemoryMutation:
        """Apply an edited file: add new facts, update changed details, and remove facts that are gone.

        Returns:
            The new version.

        Raises:
            ModelRetry: when the path is another file, a line does not parse, or the edit removes a safety fact.
            MemoryConflictError: when the profile changed since ``expected_version``.
        """
        if path != self.path:
            raise ModelRetry(f"Only {FILENAME} exists; keep every fact in it.")
        try:
            facts = parse(content)
        except FormatError as exc:
            raise ModelRetry(exc.retry_message()) from exc
        async with self.db.write_lock, self.db.write_session() as session:
            if operation is not None and (replayed := await self._replay(session, operation)) is not None:
                return replayed
            write = MemoryWrite(session, self.household_id, _actor(metadata))
            current = await write.active()
            version = await service.memory_version(session, self.household_id)
            if expected_version != (str(version) if current else None):
                raise MemoryConflictError(f"{FILENAME} changed since version {expected_version}")
            try:
                await self._apply(write, current, facts)
            except HTTPException as exc:
                raise ModelRetry(f"{FILENAME} was not changed: {exc.detail}") from exc
            new_version = await write.finish()
            if operation is not None:
                session.add(
                    MemoryOperationReceipt(
                        operation_id=operation.id,
                        household_id=self.household_id,
                        fingerprint=operation.fingerprint,
                        version=new_version,
                        existed=bool(current),
                    )
                )
            await session.commit()
        return MemoryMutation(str(new_version), replayed=False, existed=bool(current))

    @staticmethod
    async def _apply(write: MemoryWrite, current: list[HouseholdMemory], facts: list[MemoryIn]) -> None:
        wanted: dict[tuple[MemoryKind, str, str], MemoryIn] = {}
        for fact in facts:
            if (seen := wanted.get(fact.key)) is not None:
                fact = fact.model_copy(update={"detail": join_details(seen.detail, fact.detail)})
            wanted[fact.key] = fact
        existing = {key_of(r): r for r in current}
        removed = [r for k, r in existing.items() if k not in wanted and not _kept_by_allergen(r, facts)]
        weakened = [
            r for k, r in existing.items() if k in wanted and is_safety(r) and not _keeps_detail(r, wanted[k].detail)
        ]
        if blocked := [r for r in removed if is_safety(r)] + weakened:
            raise ModelRetry(SAFETY_REMOVAL.format(facts=", ".join(describe(r) for r in blocked)))
        for row in removed:
            await write.forget(row.id)
        for key, fact in wanted.items():
            row = existing.get(key)
            if row is None:
                await write.upsert(fact)
            elif fact.detail != row.detail:
                await write.update(row.id, fact)

    async def delete(
        self, path: str, *, expected_version: str | None, operation: MemoryOperation | None = None
    ) -> MemoryMutation:
        """Refuse: the profile file cannot be deleted, and no other file exists.

        Raises:
            ModelRetry: always.
        """
        raise ModelRetry(f"{FILENAME} cannot be deleted; remove single lines with write_memory instead.")

    async def list_paths(self, prefix: str = "", *, limit: int) -> list[str]:
        """List the household's file when it has memories and matches ``prefix``.

        Returns:
            Zero or one path.
        """
        if limit <= 0 or not self.path.startswith(prefix):
            return []
        async with self.db.read_session() as session:
            rows = await service.active_memories(session, self.household_id)
        return [self.path] if rows else []

    async def list_child_paths(self, prefix: str, *, limit: int) -> list[str]:
        """List the household's file when it sits directly under ``prefix``.

        Returns:
            Zero or one path.
        """
        paths = await self.list_paths(prefix, limit=limit)
        return [p for p in paths if "/" not in p.removeprefix(prefix)]
