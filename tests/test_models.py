import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest
from pydantic import HttpUrl, SecretStr, ValidationError
from pydantic_ai import Agent
from pydantic_ai.exceptions import UnexpectedModelBehavior

from linguini.chat.agent import build_billed_models, build_decision_model, build_model, session_settings
from linguini.chat.guard import build_gate, classify
from linguini.chat.usage import UsageRecord
from linguini.config import Settings

BILLED_USAGE = {"prompt_tokens": 120, "completion_tokens": 8, "total_tokens": 128, "cost": 0.00042}


class _Completions(BaseHTTPRequestHandler):
    seen: ClassVar[list[dict[str, str]]] = []

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.seen.append({"path": self.path, **{k.lower(): v for k, v in self.headers.items()}})
        if request.get("stream"):
            self._stream()
            return
        body = json.dumps(
            {
                "id": "c1",
                "object": "chat.completion",
                "created": 0,
                "model": "deepseek-v4.1-flash",
                "provider": "DeepSeek",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
                "usage": BILLED_USAGE,
            }
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _stream(self) -> None:
        base = {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": "deepseek-v4.1-flash"}
        chunks = [
            {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "hi"}}]},
            {
                **base,
                "provider": "DeepSeek",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": BILLED_USAGE,
            },
        ]
        body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        self.wfile.write(body.encode())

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


def test_billed_models_only_for_openrouter() -> None:
    assert build_billed_models(Settings(secret_key=SecretStr("x"))) is None
    ollama = Settings(secret_key=SecretStr("x"), openai_base_url=HttpUrl("http://ollama:11434/v1"))
    assert build_billed_models(ollama) is None
    openrouter = Settings(
        secret_key=SecretStr("x"),
        openai_base_url=HttpUrl("https://openrouter.ai/api/v1"),
        model="deepseek/deepseek-v4.1-flash",
        summary_model="openai/gpt-5.4-mini",
    )
    billed = build_billed_models(openrouter)
    assert billed is not None
    assert (billed.chat.model_name, billed.summary.model_name) == (
        "deepseek/deepseek-v4.1-flash",
        "openai/gpt-5.4-mini",
    )


@pytest.mark.anyio
@pytest.mark.parametrize("stream", [False, True])
async def test_billed_model_records_the_charged_cost(llm_url: str, stream: bool) -> None:
    settings = Settings(secret_key=SecretStr("x"), openai_base_url=HttpUrl(llm_url), model="deepseek-v4.1-flash")
    agent = Agent(build_model(settings, billed=True))
    if stream:
        async with agent.run_stream("hello") as run:
            assert await run.get_output() == "hi"
        messages = run.new_messages()
    else:
        messages = (await agent.run("hello")).new_messages()
    usage = UsageRecord()
    usage.add(messages)
    assert (usage.requests, usage.billed_requests, usage.input_tokens, usage.output_tokens) == (1, 1, 120, 8)
    assert str(usage.cost) == "0.00042"


@pytest.mark.anyio
async def test_plain_model_does_not_see_the_charged_cost(llm_url: str) -> None:
    settings = Settings(secret_key=SecretStr("x"), openai_base_url=HttpUrl(llm_url), model="deepseek-v4.1-flash")
    usage = UsageRecord()
    usage.add((await Agent(build_model(settings)).run("hello")).new_messages())
    assert (usage.requests, usage.billed_requests, usage.input_tokens) == (1, 0, 120)
