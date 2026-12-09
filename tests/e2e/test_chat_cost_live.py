import json
import os
import re
import sqlite3
from collections.abc import Iterator

import pytest
import respx
from flows import open_new_chat, send, show_costs
from playwright.sync_api import Page, expect
from pydantic import SecretStr
from pydantic_ai.models import Model

from linguini.chat.agent import OPENROUTER_HOST
from linguini.config import Settings

LIVE_SETTINGS = (
    "model",
    "summary_model",
    "openai_base_url",
    "openai_api_key",
    "model_profile",
    "session_header",
    "app_headers",
    "guard_model",
    "decisions_base_url",
    "decisions_api_key",
)
LIVE_TIMEOUT = 120_000


@pytest.fixture
def live_settings() -> Settings:
    live = Settings(secret_key=SecretStr("unused"), apple_private_key=None)
    if os.environ.get("LINGUINI_LIVE_E2E") != "1" or live.openai_base_url is None:
        pytest.skip("set LINGUINI_LIVE_E2E=1 and the LINGUINI_ model settings to make billed OpenRouter calls")
    if live.openai_base_url.host != OPENROUTER_HOST:
        pytest.skip(f"{live.openai_base_url} is not OpenRouter, so nothing reports a charged cost")
    return live


@pytest.fixture
def settings(settings: Settings, live_settings: Settings) -> Settings:
    return settings.model_copy(update={name: getattr(live_settings, name) for name in LIVE_SETTINGS})


@pytest.fixture
def app_models() -> dict[str, Model]:
    return {}


@pytest.fixture
def providers(providers: respx.MockRouter, live_settings: Settings) -> Iterator[respx.MockRouter]:
    providers.route(host=OPENROUTER_HOST).pass_through()
    yield providers


def stored_usage(settings: Settings) -> list[dict]:
    with sqlite3.connect(settings.database_path) as db:
        rows = db.execute("SELECT status, usage FROM runs ORDER BY created_at").fetchall()
    return [{"status": status, **json.loads(usage)} for status, usage in rows]


def test_live_openrouter_chat_shows_the_charged_cost(
    page: Page, home: str, server_url: str, settings: Settings
) -> None:
    show_costs(page, server_url, home)
    open_new_chat(page, server_url, home)
    send(page, "Tegyél a kamrába 1 kg rizst.")

    changes = page.get_by_role("list", name="Added to the pantry")
    expect(changes.get_by_text(re.compile(r"rizs", re.IGNORECASE))).to_be_visible(timeout=LIVE_TIMEOUT)
    label = page.get_by_text(re.compile(r"^\$\d+\.\d+\+?$"))
    expect(label).to_be_visible(timeout=LIVE_TIMEOUT)
    expect(label).to_have_attribute("title", re.compile(r"^Charged by OpenRouter\."))

    [usage] = stored_usage(settings)
    print(f"stored usage: {usage}\nheader: {label.inner_text()!r}")
    assert usage["requests"] >= 2
    assert usage["billed_requests"] >= 2
    assert usage["estimated_requests"] == 0
    assert usage["input_tokens"] > 0
    assert usage["output_tokens"] > 0
    cost = float(usage["cost"])
    assert cost > 0
    shown = float(label.inner_text().removeprefix("$").removesuffix("+"))
    assert shown == pytest.approx(cost, rel=0.05, abs=0.005)
