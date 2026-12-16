import json
from collections.abc import Iterator

import pytest
from chat_models import Scripted, sse_events
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import CSRF_HEADERS, chat, login_google, sql
from pydantic_ai.messages import ModelRequest
from pydantic_ai.models.test import TestModel

from linguini.app import create_app
from linguini.config import Settings

pytestmark = pytest.mark.usefixtures("providers")


@pytest.fixture
def scripted() -> Scripted:
    return Scripted()


@pytest.fixture
def app(settings: Settings, scripted: Scripted) -> FastAPI:
    return create_app(settings, model=scripted.model(), summary_model=TestModel(custom_output_text="SUMMARY"))


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def home(client: TestClient) -> str:
    login_google(client, "alice")
    return client.post("/api/households", json={"name": "Home"}, headers=CSRF_HEADERS).json()["id"]


@pytest.fixture
def thread(client: TestClient, home: str) -> str:
    return client.post(f"/api/households/{home}/threads", json={}, headers=CSRF_HEADERS).json()["id"]


def output(body: str, tool: str) -> dict:
    events = sse_events(body)
    call = next(e for e in events if e["type"] == "tool-input-available" and e["toolName"] == tool)
    done = next(e for e in events if e.get("toolCallId") == call["toolCallId"] and "output" in e)
    return done["output"]


def profile(client: TestClient, home: str) -> list[tuple]:
    rows = client.get(f"/api/households/{home}/memories").json()
    return [(m["kind"], m["person"], m["value"], m["detail"]) for m in rows]


def instructions(scripted: Scripted) -> str:
    last = scripted.seen[-1][-1]
    assert isinstance(last, ModelRequest)
    return str(last.instructions)


def test_write_memory_saves_lines_and_returns_change_lines(
    client: TestClient, home: str, thread: str, settings: Settings
) -> None:
    body = chat(client, home, thread, "remember - [allergy] Lili: amerikai mogyoró (severe)")
    result = output(body, "write_memory")
    assert result["status"] == "created"
    assert [(r["ok"], r["message"], r["action"]) for r in result["results"]] == [
        (True, "Saved: Lili - amerikai mogyoró (allergy)", "add")
    ]
    row = client.get(f"/api/households/{home}/memories").json()[0]
    assert row["allergen"] == "peanuts" and row["source"] == "chat" and row["thread_id"] == thread
    actor = sql(settings.database_path, "SELECT actor_user_id, tool_call_id FROM memory_changes")
    assert actor[0][0] is not None and actor[0][1] == "call-remember"


def test_profile_is_in_every_request_and_fresh_after_a_write(
    client: TestClient, home: str, thread: str, scripted: Scripted
) -> None:
    chat(client, home, thread, "hello")
    assert "Household profile: nothing saved yet." in instructions(scripted)
    chat(client, home, thread, "remember - [like] Máté: spicy food")
    assert "- [like] Máté: spicy food" in instructions(scripted)
    assert "Household profile: nothing saved yet." not in instructions(scripted)


def test_rewriting_a_line_replaces_it(client: TestClient, home: str, thread: str) -> None:
    chat(client, home, thread, "remember - [dislike] Máté: coriander")
    body = chat(client, home, thread, "rewrite - [dislike] Máté: coriander => - [like] Máté: coriander")
    messages = [r["message"] for r in output(body, "write_memory")["results"]]
    assert messages == ["Removed: Máté - coriander (dislike)", "Saved: Máté - coriander (like)"]
    assert profile(client, home) == [("like", "Máté", "coriander", None)]


def test_write_memory_cannot_drop_an_allergy_but_forget_restriction_can_after_confirmation(
    client: TestClient, home: str, thread: str, scripted: Scripted
) -> None:
    chat(client, home, thread, "remember - [allergy] Lili: peanuts")
    body = chat(client, home, thread, "rewrite - [allergy] Lili: peanuts => ")
    assert "forget_restriction" in scripted.retries[-1]
    assert profile(client, home) == [("allergy", "Lili", "peanuts", None)]
    assert "Retry seen" in body

    chat(client, home, thread, "forget? allergy|Lili|peanut")
    assert "confirm" in scripted.retries[-1]
    body = chat(client, home, thread, "forget allergy|Lili|peanut")
    result = output(body, "forget_restriction")
    assert [r["message"] for r in result["results"]] == ["Removed: Lili - peanuts (allergy)"]
    assert profile(client, home) == []
    restored = client.post(
        f"/api/households/{home}/memories/{result['results'][0]['memory_id']}/restore", headers=CSRF_HEADERS
    )
    assert restored.status_code == 200

    chat(client, home, thread, "forget allergy|Anna|fish")
    assert "No such entries" in scripted.retries[-1]


def test_unparseable_lines_are_sent_back_to_the_model(
    client: TestClient, home: str, thread: str, scripted: Scripted
) -> None:
    chat(client, home, thread, "remember Lili hates fish")
    assert "Fix these lines" in scripted.retries[-1]
    assert profile(client, home) == []


def test_only_the_useful_memory_tools_are_offered(client: TestClient, home: str, thread: str) -> None:
    body = chat(client, home, thread, "tools")
    text = "".join(e.get("delta", "") for e in sse_events(body) if e["type"] == "text-delta")
    names = set(text.split())
    assert {"write_memory", "read_memory", "forget_restriction"} <= names
    assert not names & {"search_memory", "delete_memory"}


def test_open_reviews_reach_the_context(
    client: TestClient, home: str, thread: str, scripted: Scripted, settings: Settings
) -> None:
    sql(
        settings.database_path,
        "INSERT INTO memory_reviews (id, household_id, memory_ids, question, created_at) "
        "VALUES (?, ?, ?, ?, datetime('now'))",
        "0" * 32,
        home.replace("-", ""),
        json.dumps([]),
        "Is Anna still vegetarian?",
    )
    chat(client, home, thread, "hello")
    assert "- «Is Anna still vegetarian?»" in instructions(scripted)
