import asyncio
import contextlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import CSRF_HEADERS, backdate, login_google, sql
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from linguini.app import create_app
from linguini.config import Settings
from linguini.db import Database, run_migrations
from linguini.memory.allergens import allergen_of
from linguini.memory.consolidate import (
    Flag,
    Merge,
    ReviewPlan,
    Supersede,
    apply_plan,
    build_reviewer,
    due_households,
    review_due,
    review_loop,
    review_prompt,
)
from linguini.models import HouseholdMemory, MemoryKind, MemorySource

pytestmark = pytest.mark.usefixtures("providers")

NOW = datetime(2026, 12, 1, tzinfo=UTC)
QUESTION = "Lili is allergic to peanuts but likes peanut butter; which is right?"


def row(kind: str, value: str, person: str | None = None, *, days_ago: int = 0, detail: str | None = None):
    return HouseholdMemory(
        household_id=uuid.uuid7(),
        kind=MemoryKind(kind),
        person=person,
        person_normalized=(person or "").lower(),
        value=value,
        value_normalized=value.lower(),
        allergen=found.value if kind in {"allergy", "intolerance"} and (found := allergen_of(value)) else None,
        detail=detail,
        source=MemorySource.CHAT,
        created_at=NOW - timedelta(days=days_ago),
    )


def test_apply_plan_enforces_the_rules() -> None:
    peanuts = row("allergy", "peanuts", "Lili", days_ago=5, detail="severe")
    peanut = row("allergy", "peanut", "Lili", days_ago=1, detail="traces too")
    coriander = row("like", "coriander", "Máté", days_ago=9)
    cilantro = row("dislike", "cilantro", "Máté", days_ago=1)
    vegetarian = row("diet", "vegetarian", "Anna", days_ago=9)
    steak = row("like", "steak", "Anna", days_ago=1)
    soup = row("like", "soup", None, days_ago=3)
    leves = row("like", "leves", "Anna", days_ago=2)
    fish = row("dislike", "fish", "Béla")
    entries = [peanuts, peanut, coriander, cilantro, vegetarian, steak, soup, leves, fish]

    def n(entry: HouseholdMemory) -> int:
        return entries.index(entry) + 1

    plan = ReviewPlan(
        merges=[
            Merge(keep=n(peanuts), drop=[n(peanut)], value="nuts", detail="mild"),
            Merge(keep=n(soup), drop=[n(leves)], value="soup or stew"),
            Merge(keep=n(steak), drop=[n(fish)]),
            Merge(keep=n(coriander), drop=[42]),
        ],
        supersedes=[
            Supersede(keep=n(cilantro), drop=n(coriander)),
            Supersede(keep=n(steak), drop=n(vegetarian), reason="Is Anna still vegetarian?"),
        ],
        flags=[
            Flag(ids=[n(peanuts), n(steak)], question="Merged already"),
            Flag(ids=[n(vegetarian), n(steak)], question="Steak?"),
        ],
    )
    decision = apply_plan(entries, plan)
    assert [(k.value, [d.value for d in ds], v, det) for k, ds, v, det in decision.merges] == [
        ("peanuts", ["peanut"], None, "severe; traces too"),
        ("soup", ["leves"], "soup or stew", None),
    ]
    assert [(k.value, d.value) for k, d in decision.supersedes] == [("cilantro", "coriander")]
    assert [([r.value for r in rows], q) for rows, q in decision.flags] == [
        (["steak", "vegetarian"], "Is Anna still vegetarian?"),
        (["vegetarian", "steak"], "Steak?"),
    ]
    assert len(decision.rejected) == 3


def test_safety_merges_need_the_same_fact_for_the_same_person() -> None:
    peanuts = row("allergy", "peanuts", "Lili", days_ago=5)
    shellfish = row("allergy", "shellfish", "Lili", days_ago=1)
    vegetarian = row("diet", "vegetarian", None, days_ago=5)
    vegan = row("diet", "vegan", "Lili", days_ago=1)
    plan = ReviewPlan(merges=[Merge(keep=1, drop=[2]), Merge(keep=3, drop=[4])])
    decision = apply_plan([peanuts, shellfish, vegetarian, vegan], plan)
    assert decision.merges == []
    assert [[r.value for r in rows] for rows, _ in decision.flags] == [
        ["peanuts", "shellfish"],
        ["vegetarian", "vegan"],
    ]


def test_supersedes_stay_with_one_person() -> None:
    entries = [row("dislike", "fish", "Béla", days_ago=9), row("like", "fish", "Anna", days_ago=1)]
    decision = apply_plan(entries, ReviewPlan(supersedes=[Supersede(keep=2, drop=1)]))
    assert decision.supersedes == [] and decision.flags == [] and len(decision.rejected) == 1


def test_an_older_entry_never_supersedes_a_newer_one() -> None:
    entries = [row("dislike", "coriander", "Máté", days_ago=9), row("like", "koriander", "Máté", days_ago=1)]
    decision = apply_plan(entries, ReviewPlan(supersedes=[Supersede(keep=1, drop=2)]))
    assert decision.supersedes == []
    assert [q for _, q in decision.flags] == [
        "Is Máté - koriander (like) still true, given Máté - coriander (dislike)?"
    ]


def test_review_prompt_numbers_entries() -> None:
    prompt = review_prompt([row("allergy", "peanuts", "Lili", detail="severe"), row("like", "soup")])
    assert (
        "1. [allergy] Lili: peanuts (severe) - saved 2026-12-01\n2. [like] everyone: soup - saved 2026-12-01" in prompt
    )


@pytest.fixture
def plan_holder() -> dict:
    return {"plan": ReviewPlan(), "seen": [], "before": None}


@pytest.fixture
def client(settings: Settings, plan_holder: dict) -> Iterator[TestClient]:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        plan_holder["seen"].extend(p.content for m in messages for p in m.parts if isinstance(p, UserPromptPart))
        if plan_holder["before"] is not None:
            plan_holder["before"]()
        plan = plan_holder["plan"]
        if isinstance(plan, Exception):
            raise plan
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, plan.model_dump())])

    model = FunctionModel(respond, model_name="reviewer")
    with TestClient(create_app(settings, model=model, summary_model=model)) as client:
        yield client


@pytest.fixture
def home(client: TestClient) -> str:
    login_google(client, "alice")
    return client.post("/api/households", json={"name": "Home"}, headers=CSRF_HEADERS).json()["id"]


def add(client: TestClient, home: str, kind: str, value: str, person: str | None = None, **extra: object) -> str:
    body = {"kind": kind, "value": value, "person": person, **extra}
    response = client.post(f"/api/households/{home}/memories", json=body, headers=CSRF_HEADERS)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def review(client: TestClient, home: str) -> dict:
    response = client.post(f"/api/households/{home}/memories/review", headers=CSRF_HEADERS)
    assert response.status_code == 200, response.text
    return response.json()


def stamps(settings: Settings, home: str) -> tuple:
    return sql(
        settings.database_path,
        "SELECT memories_checked_at, memories_attempted_at FROM households WHERE id = ?",
        uuid.UUID(home).hex,
    )[0]


def test_review_merges_flags_and_never_drops_an_allergy(
    client: TestClient, home: str, plan_holder: dict, settings: Settings
) -> None:
    add(client, home, "like", "coriander", "Máté")
    add(client, home, "like", "koriander", "Máté", detail="fresh")
    add(client, home, "allergy", "peanuts", "Lili")
    add(client, home, "like", "peanut butter", "Lili")
    plan_holder["plan"] = ReviewPlan(
        merges=[Merge(keep=3, drop=[4])],
        supersedes=[Supersede(keep=2, drop=1, reason=QUESTION)],
        flags=[Flag(ids=[2, 1], question="A duplicate of the same question")],
    )
    result = review(client, home)
    assert "1. [allergy] Lili: peanuts" in plan_holder["seen"][-1]
    assert result == {
        "changes": ["Merged: Máté - koriander (like)", "Updated: Máté - coriander (like)"],
        "questions": [QUESTION],
        "skipped": False,
    }
    memories = client.get(f"/api/households/{home}/memories", params={"include_deleted": True}).json()
    assert [(m["value"], m["detail"], m["deleted_reason"], m["source"]) for m in memories] == [
        ("peanuts", None, None, "manual"),
        ("peanut butter", None, None, "manual"),
        ("coriander", "fresh", None, "manual"),
        ("koriander", "fresh", "merged", "manual"),
    ]
    reviews = client.get(f"/api/households/{home}/memories/reviews").json()
    assert len(reviews) == 1 and len(reviews[0]["memory_ids"]) == 2
    backdate(settings.database_path, "households", "memories_attempted_at", "-2 minutes")
    assert review(client, home)["questions"] == []
    checked, attempted = stamps(settings, home)
    assert checked is not None and checked == attempted
    sources = sql(settings.database_path, "SELECT DISTINCT source FROM memory_changes WHERE source = 'job'")
    assert sources == [("job",)]


def test_a_profile_changed_during_the_review_is_left_alone(
    client: TestClient, home: str, plan_holder: dict, settings: Settings
) -> None:
    add(client, home, "like", "soup")
    add(client, home, "like", "leves")
    plan_holder["plan"] = ReviewPlan(merges=[Merge(keep=1, drop=[2])])
    plan_holder["before"] = lambda: sql(
        settings.database_path, "UPDATE households SET memory_version = memory_version + 1"
    )
    assert review(client, home) == {"changes": [], "questions": [], "skipped": True}
    assert len(client.get(f"/api/households/{home}/memories").json()) == 2
    checked, attempted = stamps(settings, home)
    assert checked is None and attempted is not None


def test_a_failing_review_is_retried_the_next_day(
    client: TestClient, home: str, plan_holder: dict, settings: Settings
) -> None:
    add(client, home, "like", "soup")
    add(client, home, "like", "stew")
    plan_holder["plan"] = RuntimeError("model down")
    assert review(client, home)["skipped"] is True
    checked, attempted = stamps(settings, home)
    assert checked is None and attempted is not None


def test_small_profiles_skip_the_model(client: TestClient, home: str, plan_holder: dict, settings: Settings) -> None:
    add(client, home, "like", "soup")
    plan_holder["plan"] = RuntimeError("must not be called")
    assert review(client, home) == {"changes": [], "questions": [], "skipped": False}
    assert stamps(settings, home)[0] is not None


@pytest.mark.anyio
async def test_due_households_follow_both_timestamps(client: TestClient, home: str, settings: Settings) -> None:
    db = Database(settings.database_path)
    hid = uuid.UUID(home)
    add(client, home, "like", "soup")
    now = datetime.now(tz=UTC) + timedelta(seconds=5)

    async def due() -> bool:
        async with db.read_session() as session:
            return hid in await due_households(session, now)

    assert await due()
    sql(
        settings.database_path,
        "UPDATE households SET memories_attempted_at = datetime('now'), "
        "memories_checked_at = datetime('now', '-1 hour')",
    )
    assert not await due()
    backdate(settings.database_path, "households", "memories_attempted_at", "-25 hours")
    assert await due()
    sql(settings.database_path, "UPDATE households SET memories_checked_at = datetime('now', '+1 minute')")
    assert not await due()
    await db.dispose()


def test_a_merge_keeps_details_and_never_destroys_a_dropped_entry(
    client: TestClient, home: str, plan_holder: dict
) -> None:
    add(client, home, "like", "tomato", detail="x" * 150)
    add(client, home, "like", "tomatoes", detail="y" * 150)
    plan_holder["plan"] = ReviewPlan(merges=[Merge(keep=1, drop=[2], value="Tomatoes")])
    assert review(client, home)["changes"] == [
        "Merged: everyone - tomatoes (like)",
        "Updated: everyone - tomato (like)",
    ]
    memories = client.get(f"/api/households/{home}/memories", params={"include_deleted": True}).json()
    assert [(m["value"], len(m["detail"]), m["deleted_reason"]) for m in memories] == [
        ("tomato", 200, None),
        ("tomatoes", 150, "merged"),
    ]
    restore = client.post(f"/api/households/{home}/memories/{memories[1]['id']}/restore", headers=CSRF_HEADERS)
    assert restore.status_code == 200


def test_manual_reviews_are_rate_limited(client: TestClient, home: str) -> None:
    add(client, home, "like", "soup")
    review(client, home)
    response = client.post(f"/api/households/{home}/memories/review", headers=CSRF_HEADERS)
    assert response.status_code == 429


@pytest.mark.anyio
async def test_review_due_reviews_only_due_households(client: TestClient, home: str, settings: Settings) -> None:
    add(client, home, "like", "soup")
    add(client, home, "like", "leves")
    other = client.post("/api/households", json={"name": "Other"}, headers=CSRF_HEADERS).json()["id"]
    add(client, other, "like", "stew")
    sql(settings.database_path, "UPDATE households SET memories_attempted_at = datetime('now') WHERE name = 'Other'")
    seen: list[str] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append("called")
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, ReviewPlan().model_dump())])

    db = Database(settings.database_path)
    assert await review_due(db, build_reviewer(FunctionModel(respond))) == 1
    assert seen == ["called"]
    assert stamps(settings, home)[0] is not None
    await db.dispose()


@pytest.mark.anyio
async def test_the_review_loop_survives_a_failing_pass(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    passes: list[int] = []
    finished = asyncio.Event()

    async def failing(db: object, reviewer: object) -> int:
        await asyncio.sleep(0)
        passes.append(1)
        if len(passes) == 1:
            raise RuntimeError("database locked")
        finished.set()
        return 0

    monkeypatch.setattr("linguini.memory.consolidate.CHECK_EVERY", timedelta(0))
    monkeypatch.setattr("linguini.memory.consolidate.review_due", failing)
    run_migrations(tmp_path / "loop.db")
    db = Database(tmp_path / "loop.db")
    task = asyncio.create_task(review_loop(db, build_reviewer(FunctionModel(lambda m, i: ModelResponse(parts=[])))))
    await asyncio.wait_for(finished.wait(), timeout=5)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    await db.dispose()
    assert len(passes) == 2
