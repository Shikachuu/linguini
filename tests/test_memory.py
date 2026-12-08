import uuid
from collections.abc import Iterator

import pytest
from chat_models import Scripted
from fastapi.testclient import TestClient
from helpers import CSRF_HEADERS, backdate, login_google, sql
from pydantic_ai.models.test import TestModel

from linguini.app import create_app
from linguini.config import Settings
from linguini.memory.allergens import Allergen, allergen_of, allergens_in, canonical_allergens

pytestmark = pytest.mark.usefixtures("providers")


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings, model=Scripted().model(), summary_model=TestModel())) as client:
        yield client


@pytest.fixture
def home(client: TestClient) -> str:
    login_google(client, "alice")
    return client.post("/api/households", json={"name": "Home"}, headers=CSRF_HEADERS).json()["id"]


def url(home: str, path: str = "") -> str:
    return f"/api/households/{home}/memories{path}"


def add(client: TestClient, home: str, kind: str, value: str, person: str | None = None, **extra: object) -> dict:
    body = {"kind": kind, "value": value, "person": person, **extra}
    response = client.post(url(home), json=body, headers=CSRF_HEADERS)
    assert response.status_code == 201, response.text
    return response.json()


def profile(client: TestClient, home: str, *, deleted: bool = False) -> list[tuple]:
    rows = client.get(url(home), params={"include_deleted": deleted}).json()
    return [(m["kind"], m["person"], m["value"], m["detail"], m["deleted_reason"]) for m in rows]


def version(settings: Settings, home: str) -> int:
    return sql(settings.database_path, "SELECT memory_version FROM households WHERE id = ?", uuid.UUID(home).hex)[0][0]


def test_create_list_update_delete_restore(client: TestClient, home: str, settings: Settings) -> None:
    lili = add(client, home, "allergy", " Földimogyoró ", "Lili", detail="severe (anaphylactic)")
    assert lili["allergen"] == "peanuts" and lili["source"] == "manual" and lili["thread_id"] is None
    assert lili["detail"] == "severe anaphylactic"
    add(client, home, "diet", "vegetarian", "everyone")
    add(client, home, "dislike", "coriander", "Máté")
    assert profile(client, home) == [
        ("allergy", "Lili", "Földimogyoró", "severe anaphylactic", None),
        ("diet", None, "vegetarian", None, None),
        ("dislike", "Máté", "coriander", None, None),
    ]
    assert version(settings, home) == 3

    patched = client.patch(
        url(home, f"/{lili['id']}"),
        json={"kind": "allergy", "person": "Lili", "value": "peanuts", "detail": None},
        headers=CSRF_HEADERS,
    ).json()
    assert (patched["value"], patched["detail"], patched["allergen"]) == ("peanuts", None, "peanuts")

    assert client.delete(url(home, f"/{lili['id']}"), headers=CSRF_HEADERS).status_code == 204
    assert [row[2] for row in profile(client, home)] == ["vegetarian", "coriander"]
    assert ("allergy", "Lili", "peanuts", None, "user") in profile(client, home, deleted=True)
    restored = client.post(url(home, f"/{lili['id']}/restore"), headers=CSRF_HEADERS)
    assert restored.status_code == 200 and restored.json()["deleted_at"] is None
    assert version(settings, home) == 6
    changes = sql(settings.database_path, "SELECT action, source FROM memory_changes ORDER BY created_at")
    assert [c[0] for c in changes] == ["add", "add", "add", "update", "remove", "restore"]
    assert {c[1] for c in changes} == {"manual"}


def test_duplicates_ignore_case_and_accents(client: TestClient, home: str) -> None:
    add(client, home, "like", "Túrós csusza", "Anna")
    response = client.post(
        url(home), json={"kind": "like", "value": "turos  CSUSZA", "person": "anna"}, headers=CSRF_HEADERS
    )
    assert response.status_code == 409


def test_same_allergen_in_other_words_is_a_duplicate(client: TestClient, home: str) -> None:
    add(client, home, "allergy", "peanuts", "Lili", detail="severe")
    twin = {"kind": "allergy", "value": "amerikai mogyoró", "person": "Lili"}
    response = client.post(url(home), json=twin, headers=CSRF_HEADERS)
    assert response.status_code == 409 and "Lili - peanuts" in response.json()["detail"]
    sesame = add(client, home, "allergy", "sesame", "Lili")
    patch = client.patch(url(home, f"/{sesame['id']}"), json={**twin, "value": "peanut"}, headers=CSRF_HEADERS)
    assert patch.status_code == 409


def test_one_allergen_per_entry(client: TestClient, home: str) -> None:
    body = {"kind": "allergy", "value": "peanuts and sesame", "person": "Lili"}
    response = client.post(url(home), json=body, headers=CSRF_HEADERS)
    assert response.status_code == 422 and "one allergen per entry" in response.text
    add(client, home, "like", "peanut and sesame bar", "Lili")


def test_restore_refuses_to_contradict_a_current_entry(client: TestClient, home: str) -> None:
    dislike = add(client, home, "dislike", "coriander", "Máté")
    add(client, home, "like", "coriander", "Máté")
    response = client.post(url(home, f"/{dislike['id']}/restore"), headers=CSRF_HEADERS)
    assert response.status_code == 409 and "Máté - coriander (like)" in response.json()["detail"]
    peanuts = add(client, home, "allergy", "peanuts", "Lili")
    client.delete(url(home, f"/{peanuts['id']}"), headers=CSRF_HEADERS)
    add(client, home, "allergy", "peanut butter", "Lili")
    assert client.post(url(home, f"/{peanuts['id']}/restore"), headers=CSRF_HEADERS).status_code == 409


def test_like_replaces_dislike_of_the_same_thing(client: TestClient, home: str) -> None:
    old = add(client, home, "dislike", "coriander", "Máté")
    new = add(client, home, "like", "Coriander", "Máté")
    removed = [m for m in client.get(url(home), params={"include_deleted": True}).json() if m["id"] == old["id"]]
    assert removed[0]["deleted_reason"] == "superseded" and removed[0]["superseded_by"] == new["id"]
    assert profile(client, home) == [("like", "Máté", "Coriander", None, None)]


def test_update_onto_an_existing_fact_conflicts(client: TestClient, home: str) -> None:
    add(client, home, "like", "soup")
    other = add(client, home, "like", "stew")
    body = {"kind": "like", "value": "Soup", "person": None}
    assert client.patch(url(home, f"/{other['id']}"), json=body, headers=CSRF_HEADERS).status_code == 409


def test_update_onto_a_removed_fact_replaces_it(client: TestClient, home: str) -> None:
    soup = add(client, home, "like", "soup")
    client.delete(url(home, f"/{soup['id']}"), headers=CSRF_HEADERS)
    stew = add(client, home, "like", "stew")
    body = {"kind": "like", "value": "soup", "person": None}
    assert client.patch(url(home, f"/{stew['id']}"), json=body, headers=CSRF_HEADERS).status_code == 200
    assert profile(client, home, deleted=True) == [("like", None, "soup", None, None)]


def test_validation_cleans_and_rejects(client: TestClient, home: str) -> None:
    row = add(client, home, "note", "call me at +36 30 123 4567 [any time]", "Anna: mom")
    assert row["value"] == "call me at PHONE any time" and row["person"] == "Anna mom"
    for body in (
        {"kind": "like", "value": "   "},
        {"kind": "like", "value": "x" * 81},
        {"kind": "note", "value": "x" * 201},
        {"kind": "pet", "value": "cat"},
        {"kind": "like", "value": "ok", "person": "x" * 81},
    ):
        assert client.post(url(home), json=body, headers=CSRF_HEADERS).status_code == 422, body


def test_cap(client: TestClient, home: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("linguini.memory.service.MAX_MEMORIES", 2)
    add(client, home, "like", "a")
    add(client, home, "like", "b")
    response = client.post(url(home), json={"kind": "like", "value": "c"}, headers=CSRF_HEADERS)
    assert response.status_code == 422 and "2 memories" in response.json()["detail"]


def test_other_households_are_invisible(client: TestClient, home: str) -> None:
    mine = add(client, home, "like", "soup")
    theirs = client.post("/api/households", json={"name": "Other"}, headers=CSRF_HEADERS).json()["id"]
    invite = client.post(f"/api/households/{theirs}/invites", headers=CSRF_HEADERS).json()
    bob = TestClient(client.app)
    login_google(bob, "bob", invite=invite["code"])
    assert bob.get(url(home)).status_code == 404
    assert bob.delete(url(theirs, f"/{mine['id']}"), headers=CSRF_HEADERS).status_code == 404
    assert bob.post(url(theirs, f"/{mine['id']}/restore"), headers=CSRF_HEADERS).status_code == 404
    assert [row[2] for row in profile(client, home)] == ["soup"]


def test_reviews_resolve_and_close_on_edit(client: TestClient, home: str, settings: Settings) -> None:
    diet = add(client, home, "diet", "vegetarian", "Anna")
    steak = add(client, home, "like", "steak", "Anna")
    other = add(client, home, "like", "soup")
    db = settings.database_path
    for review_id, ids in ((uuid.uuid7(), [diet["id"], steak["id"]]), (uuid.uuid7(), [other["id"]])):
        sql(
            db,
            "INSERT INTO memory_reviews (id, household_id, memory_ids, question, created_at) "
            "VALUES (?, ?, ?, 'Which is right?', datetime('now'))",
            review_id.hex,
            uuid.UUID(home).hex,
            f'["{ids[0]}"' + "".join(f', "{i}"' for i in ids[1:]) + "]",
        )
    reviews = client.get(url(home, "/reviews")).json()
    assert len(reviews) == 2
    first = next(r for r in reviews if diet["id"] in r["memory_ids"])
    resolve = client.post(
        url(home, f"/reviews/{first['id']}/resolve"), json={"keep": [diet["id"]]}, headers=CSRF_HEADERS
    )
    assert resolve.status_code == 204
    assert [row[2] for row in profile(client, home)] == ["vegetarian", "soup"]
    client.delete(url(home, f"/{other['id']}"), headers=CSRF_HEADERS)
    assert client.get(url(home, "/reviews")).json() == []
    again = client.post(url(home, f"/reviews/{first['id']}/resolve"), json={"keep": []}, headers=CSRF_HEADERS)
    assert again.status_code == 404


def test_household_deletion_and_purge(client: TestClient, home: str, settings: Settings) -> None:
    soup = add(client, home, "like", "soup")
    client.delete(url(home, f"/{soup['id']}"), headers=CSRF_HEADERS)
    backdate(settings.database_path, "household_memories", "deleted_at", "-31 days")
    add(client, home, "like", "stew")
    with TestClient(create_app(settings, model=Scripted().model(), summary_model=TestModel())) as restarted:
        login_google(restarted, "alice")
        assert profile(restarted, home, deleted=True) == [("like", None, "stew", None, None)]
        assert restarted.delete(f"/api/households/{home}", headers=CSRF_HEADERS).status_code == 204
    for table in ("household_memories", "memory_changes"):
        assert sql(settings.database_path, f"SELECT count(*) FROM {table}") == [(0,)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("peanut butter", Allergen.PEANUTS),
        ("Amerikai mogyoró", Allergen.PEANUTS),
        ("mogyoró", Allergen.NUTS),
        ("laktóz", Allergen.DAIRY),
        ("wheat flour", Allergen.GLUTEN),
        ("garnélarák", Allergen.SHELLFISH),
        ("strawberries", None),
    ],
)
def test_allergen_names(text: str, expected: Allergen | None) -> None:
    assert allergen_of(text) == expected


def test_allergens_in_names_every_allergen_once() -> None:
    assert allergens_in("peanut and sesame bar, more peanuts") == [Allergen.PEANUTS, Allergen.SESAME]
    assert allergens_in("strawberries") == []


def test_canonical_allergens() -> None:
    assert canonical_allergens(["Milk", "dairy", " Tojás ", "", "Kiwi"]) == ["dairy", "egg", "kiwi"]
