import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest
from pydantic import HttpUrl, SecretStr, ValidationError
from pydantic_ai import Agent
from pydantic_ai.exceptions import UnexpectedModelBehavior

from linguini.chat.agent import build_decision_model, build_model, session_settings
from linguini.chat.guard import build_gate, classify
from linguini.config import Settings


class _Completions(BaseHTTPRequestHandler):
    seen: ClassVar[list[dict[str, str]]] = []

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["content-length"]))
        self.seen.append({"path": self.path, **{k.lower(): v for k, v in self.headers.items()}})
        body = json.dumps(
            {
                "id": "c1",
                "object": "chat.completion",
                "created": 0,
                "model": "deepseek-v4.1-flash",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
            }
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def llm_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Completions)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Completions.seen.clear()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()


def test_no_session_header_by_default() -> None:
    assert session_settings(Settings(secret_key=SecretStr("x")), "t1") is None


@pytest.mark.anyio
async def test_session_header_is_sent_with_the_request(llm_url: str) -> None:
    settings = Settings(
        secret_key=SecretStr("x"),
        openai_base_url=HttpUrl(llm_url),
        openai_api_key=SecretStr("key"),
        model="deepseek-v4.1-flash",
        session_header="x-opencode-session",
    )
    result = await Agent(build_model(settings)).run("hello", model_settings=session_settings(settings, "thread-1"))
    assert result.output == "hi"
    [request] = _Completions.seen
    assert request["path"] == "/v1/chat/completions"
    assert request["x-opencode-session"] == "thread-1"
    assert request["authorization"] == "Bearer key"


APP_HEADERS = {"HTTP-Referer": "https://github.com/Shikachuu/linguini", "X-OpenRouter-Title": "Linguini"}


@pytest.mark.anyio
async def test_app_headers_are_sent_alongside_the_session_header(llm_url: str) -> None:
    settings = Settings(
        secret_key=SecretStr("x"),
        openai_base_url=HttpUrl(llm_url),
        model="deepseek-v4.1-flash",
        session_header="x-session-id",
        app_headers=APP_HEADERS,
    )
    await Agent(build_model(settings)).run("hello", model_settings=session_settings(settings, "thread-1"))
    [request] = _Completions.seen
    assert request["x-session-id"] == "thread-1"
    assert request["http-referer"] == "https://github.com/Shikachuu/linguini"
    assert request["x-openrouter-title"] == "Linguini"


@pytest.mark.anyio
async def test_no_app_headers_by_default(llm_url: str) -> None:
    settings = Settings(secret_key=SecretStr("x"), openai_base_url=HttpUrl(llm_url), model="deepseek-v4.1-flash")
    await Agent(build_model(settings)).run("hello")
    [request] = _Completions.seen
    assert "http-referer" not in request
    assert "x-openrouter-title" not in request


@pytest.mark.anyio
async def test_decision_model_sends_the_app_headers_with_its_key(llm_url: str) -> None:
    settings = Settings(
        secret_key=SecretStr("x"),
        decisions_base_url=HttpUrl(llm_url),
        decisions_api_key=SecretStr("k"),
        app_headers=APP_HEADERS,
    )
    with pytest.raises(UnexpectedModelBehavior):
        await classify(build_gate(build_decision_model(settings, "typesafe/jev-1.14")), "hello")
    [request] = _Completions.seen
    assert request["path"] == "/v1/systemone"
    assert request["http-referer"] == "https://github.com/Shikachuu/linguini"
    assert request["x-openrouter-title"] == "Linguini"
    assert request["authorization"] == "Bearer k"


@pytest.mark.parametrize(
    ("headers", "error"),
    [
        ({"X Title": "Linguini"}, "not a valid HTTP header name"),
        ({"X-Title:": "Linguini"}, "not a valid HTTP header name"),
        ({"": "Linguini"}, "not a valid HTTP header name"),
        ({"X-Title": "Lin\r\nX-Evil: 1"}, "control or non-ASCII"),
        ({"X-Title": "Lingüini"}, "control or non-ASCII"),
    ],
)
def test_invalid_app_headers_are_rejected(headers: dict[str, str], error: str) -> None:
    with pytest.raises(ValidationError, match=error):
        Settings(secret_key=SecretStr("x"), app_headers=headers)


def test_app_headers_parse_from_json_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LINGUINI_APP_HEADERS", json.dumps(APP_HEADERS))
    assert Settings(secret_key=SecretStr("x")).app_headers == APP_HEADERS
