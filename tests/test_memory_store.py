import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from pydantic_ai import ModelRetry
from pydantic_ai_harness.memory import (
    MemoryConflictError,
    MemoryOperation,
    MemoryOperationConflictError,
    MemoryStore,
    MetadataMemoryStore,
)
from sqlmodel import select

from linguini.db import Database, run_migrations
from linguini.memory import service
from linguini.memory.format import FormatError, parse, render
from linguini.memory.service import MemoryActor, MemoryIn, MemoryWrite
from linguini.memory.store import HouseholdMemoryStore, memory_path
from linguini.models import Household, MemoryChange, MemoryKind, MemorySource, User

pytestmark = pytest.mark.anyio


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    path = tmp_path / "t.db"
    run_migrations(path)
    database = Database(path)
    yield database
    await database.dispose()


@pytest.fixture
async def home(db: Database) -> uuid.UUID:
    async with db.write_lock, db.write_session() as session:
        household = Household(name="H")
        session.add(household)
        await session.commit()
        return household.id


@pytest.fixture
def store(db: Database, home: uuid.UUID) -> HouseholdMemoryStore:
    return HouseholdMemoryStore(db, home)


async def seed(db: Database, home: uuid.UUID, *facts: MemoryIn) -> None:
    async with db.write_lock, db.write_session() as session:
        write = MemoryWrite(session, home, MemoryActor(MemorySource.MANUAL))
        for fact in facts:
            await write.upsert(fact)
        await write.finish()
        await session.commit()


async def lines(store: HouseholdMemoryStore) -> list[str]:
    file = await store.read(store.path, max_chars=65_536)
    assert file is not None
    return [line for line in file.content.splitlines() if line.startswith("- ")]


PEANUTS = MemoryIn(kind=MemoryKind.ALLERGY, person="Lili", value="peanuts", detail="severe")
VEGGIE = MemoryIn(kind=MemoryKind.DIET, value="vegetarian")
FRYER = MemoryIn(kind=MemoryKind.EQUIPMENT, value="air fryer")


def test_store_satisfies_the_harness_protocols(tmp_path: Path) -> None:
    store = HouseholdMemoryStore(Database(tmp_path / "unused.db"), uuid.uuid7())
    assert isinstance(store, MemoryStore) and isinstance(store, MetadataMemoryStore)


async def test_rendered_file_parses_back_to_the_same_facts(db: Database, home: uuid.UUID) -> None:
    await seed(db, home, FRYER, PEANUTS, VEGGIE, MemoryIn(kind=MemoryKind.NOTE, value="batch-cook: Sundays"))
    async with db.read_session() as session:
        rows = await service.active_memories(session, home)
    content = render(rows)
    assert content.splitlines()[4:7] == [
        "## Allergies, intolerances and diets",
        "- [allergy] Lili: peanuts (severe)",
        "- [diet] everyone: vegetarian",
    ]
    assert [f.key for f in parse(content)] == [service.key_of(r) for r in rows]


def test_parse_reports_bad_lines() -> None:
    with pytest.raises(FormatError) as caught:
        parse("# Household profile\n\n- [allergy] Lili: peanuts\nLili hates fish\n- [pet] Lili: cat\n- [like] x:  ")
    assert caught.value.problems == [
        "line 4: 'Lili hates fish' is not '- [kind] who: value (detail)'",
        "line 5: unknown kind 'pet'; use one of allergy, intolerance, diet, like, dislike, equipment, note",
        "line 6: value must not be blank",
    ]
    assert "Fix these lines" in caught.value.retry_message()


async def test_read_is_none_when_empty_or_another_household(db: Database, home: uuid.UUID) -> None:
    store = HouseholdMemoryStore(db, home)
    assert await store.read(store.path, max_chars=1000) is None
    await seed(db, home, FRYER)
    assert await store.read(memory_path(uuid.uuid7()), max_chars=1000) is None
    assert await store.list_paths(limit=10) == [store.path]
    assert await store.list_child_paths(f"{home}/main/", limit=10) == [store.path]
    assert await store.list_child_paths(f"{home}/", limit=10) == []


async def test_write_adds_updates_and_removes(db: Database, home: uuid.UUID, store: HouseholdMemoryStore) -> None:
    await seed(db, home, PEANUTS, FRYER)
    current = await store.read(store.path, max_chars=65_536)
    assert current is not None
    edited = (
        current.content.replace("(severe)", "(severe, carries an epipen)").replace(
            "- [equipment] everyone: air fryer\n", ""
        )
        + "- [dislike] Máté: coriander\n"
    )
    user = await _user(db)
    meta = {"user_id": str(user), "thread_id": str(uuid.uuid7()), "run_id": "", "tool_call_id": "call-1"}
    mutation = await store.write_with_metadata(
        store.path, edited, expected_version=current.version, metadata=meta, operation=None
    )
    assert not mutation.replayed and mutation.existed and mutation.version == str(int(current.version) + 1)
    assert await lines(store) == [
        "- [allergy] Lili: peanuts (severe, carries an epipen)",
        "- [dislike] Máté: coriander",
    ]
    async with db.read_session() as session:
        changes = await service.changes_for_tool_call(session, home, "call-1")
        logged = (await session.execute(select(MemoryChange).where(MemoryChange.tool_call_id == "call-1"))).scalars()
    assert [c.message for c in changes] == [
        "Removed: everyone - air fryer (equipment)",
        "Updated: Lili - peanuts (allergy)",
        "Saved: Máté - coriander (dislike)",
    ]
    assert {(c.actor_user_id, c.source) for c in logged} == {(user, MemorySource.CHAT)}


async def test_write_refuses_to_remove_or_rename_a_safety_fact(
    db: Database, home: uuid.UUID, store: HouseholdMemoryStore
) -> None:
    await seed(db, home, PEANUTS, FRYER)
    current = await store.read(store.path, max_chars=65_536)
    assert current is not None
    for edited in (
        current.content.replace("- [allergy] Lili: peanuts (severe)\n", ""),
        current.content.replace("Lili: peanuts", "Lili: tree nuts"),
        current.content.replace("[allergy] Lili", "[dislike] Lili"),
    ):
        with pytest.raises(ModelRetry, match="forget_restriction"):
            await store.write(store.path, edited, expected_version=current.version)
    same_allergen = current.content.replace("Lili: peanuts (severe)", "Lili: peanut (severe; traces too)")
    await store.write(store.path, same_allergen, expected_version=current.version)
    assert (await lines(store))[0] == "- [allergy] Lili: peanuts (severe; traces too)"


async def test_write_rejects_bad_lines_other_files_and_a_full_profile(
    db: Database, home: uuid.UUID, store: HouseholdMemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ModelRetry, match="Fix these lines"):
        await store.write(store.path, "Lili hates fish\n", expected_version=None)
    with pytest.raises(ModelRetry, match=r"Only MEMORY\.md"):
        await store.write(f"{home}/main/notes.md", "- [like] everyone: soup\n", expected_version=None)
    with pytest.raises(ModelRetry, match="cannot be deleted"):
        await store.delete(store.path, expected_version=None)
    monkeypatch.setattr("linguini.memory.service.MAX_MEMORIES", 1)
    with pytest.raises(ModelRetry, match="already has 1 memories"):
        await store.write(store.path, "- [like] everyone: soup\n- [like] everyone: stew\n", expected_version=None)
    assert await store.read(store.path, max_chars=1000) is None


async def test_write_checks_the_version(db: Database, home: uuid.UUID, store: HouseholdMemoryStore) -> None:
    with pytest.raises(MemoryConflictError):
        await store.write(store.path, "- [like] everyone: soup\n", expected_version="7")
    await store.write(store.path, "- [like] everyone: soup\n", expected_version=None)
    current = await store.read(store.path, max_chars=1000)
    assert current is not None
    await seed(db, home, FRYER)
    with pytest.raises(MemoryConflictError):
        await store.write(store.path, current.content + "- [like] everyone: stew\n", expected_version=current.version)
    with pytest.raises(MemoryConflictError):
        await store.write(store.path, "- [like] everyone: stew\n", expected_version=None)


async def test_a_replayed_operation_applies_once(db: Database, home: uuid.UUID, store: HouseholdMemoryStore) -> None:
    operation = MemoryOperation("op-1", "fingerprint-a")
    first = await store.write(store.path, "- [like] everyone: soup\n", expected_version=None, operation=operation)
    again = await store.write(store.path, "- [like] everyone: soup\n", expected_version=None, operation=operation)
    assert again.replayed and again.version == first.version
    assert await store.get_operation(operation) == again
    with pytest.raises(MemoryOperationConflictError):
        await store.get_operation(MemoryOperation("op-1", "fingerprint-b"))
    assert await store.get_operation(MemoryOperation("op-2", "x")) is None
    assert await HouseholdMemoryStore(db, uuid.uuid7()).get_operation(MemoryOperation("op-3", "x")) is None


async def _user(db: Database) -> uuid.UUID:
    async with db.write_lock, db.write_session() as session:
        user = User(display_name="Anna")
        session.add(user)
        await session.commit()
        return user.id


async def test_safety_details_only_grow_without_confirmation(
    db: Database, home: uuid.UUID, store: HouseholdMemoryStore
) -> None:
    await seed(db, home, PEANUTS)
    current = await store.read(store.path, max_chars=65_536)
    assert current is not None
    with pytest.raises(ModelRetry, match="removing words from its detail"):
        await store.write(store.path, current.content.replace(" (severe)", ""), expected_version=current.version)
    appended = current.content + "- [allergy] Lili: peanuts\n- [allergy] Lili: amerikai mogyoró (traces too)\n"
    await store.write(store.path, appended, expected_version=current.version)
    assert await lines(store) == ["- [allergy] Lili: peanuts (severe; traces too)"]


async def test_saving_a_removed_fact_again_restores_it(db: Database, home: uuid.UUID) -> None:
    await seed(db, home, FRYER.model_copy(update={"detail": "basket"}))
    async with db.write_lock, db.write_session() as session:
        write = MemoryWrite(session, home, MemoryActor(MemorySource.MANUAL))
        row = (await write.active())[0]
        await write.forget(row.id)
        await write.finish()
        again = MemoryWrite(session, home, MemoryActor(MemorySource.MANUAL))
        restored = await again.upsert(FRYER)
        await again.finish()
        await session.commit()
    assert restored.id == row.id and restored.detail == "basket" and restored.deleted_reason is None
    assert [c.action.value for c in again.changes] == ["restore"]


async def test_a_receipt_from_another_household_conflicts(db: Database, home: uuid.UUID) -> None:
    operation = MemoryOperation("op-shared", "f")
    await HouseholdMemoryStore(db, home).write(
        memory_path(home), "- [like] everyone: soup\n", expected_version=None, operation=operation
    )
    async with db.write_lock, db.write_session() as session:
        other = Household(name="Other")
        session.add(other)
        await session.commit()
    with pytest.raises(MemoryOperationConflictError):
        await HouseholdMemoryStore(db, other.id).get_operation(operation)
