import asyncio
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryFeedbackPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.tools import ToolDefinition

from linguini.chat.prompts import REPLY_LANGUAGE
from linguini.chat.web import SearchHit, WebError, WebPage


def last_user_text(messages: list[ModelMessage]) -> str:
    for message in reversed(messages):
        if isinstance(message, ModelRequest):
            for part in reversed(message.parts):
                if (
                    isinstance(part, UserPromptPart)
                    and isinstance(part.content, str)
                    and part.content != REPLY_LANGUAGE
                ):
                    return part.content
    return ""


def tool_returns(message: ModelMessage) -> list[ToolReturnPart]:
    if not isinstance(message, ModelRequest):
        return []
    return [p for p in message.parts if isinstance(p, ToolReturnPart) and p.outcome != "retried"]


def retry_parts(message: ModelMessage) -> list[ToolReturnPart | RetryFeedbackPart]:
    if not isinstance(message, ModelRequest):
        return []
    return [
        p
        for p in message.parts
        if isinstance(p, RetryFeedbackPart) or (isinstance(p, ToolReturnPart) and p.outcome == "retried")
    ]


def call(name: str, args: dict, call_id: str) -> DeltaToolCalls:
    return {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=call_id)}


def streamed(respond: Callable[[list[ModelMessage], AgentInfo], ModelResponse]) -> FunctionModel:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        for index, part in enumerate(respond(messages, info).parts):
            await asyncio.sleep(0)
            if isinstance(part, TextPart):
                yield part.content
            elif isinstance(part, ToolCallPart):
                yield {
                    index: DeltaToolCall(
                        name=part.tool_name, json_args=part.args_as_json_str(), tool_call_id=part.tool_call_id
                    )
                }

    return FunctionModel(respond, stream_function=stream)


def questions(count: int) -> list[dict]:
    headers = ["Diet", "Dish", "Portions", "Spice", "Time"]
    return [
        {
            "header": headers[i],
            "question": f"Question {i + 1}?",
            "options": [{"label": "Vegan", "description": "No animal products"}, {"label": "None"}],
            "multi_select": i == 1,
        }
        for i in range(count)
    ]


def amount(text: str) -> dict:
    qty, unit, name = text.split(" ", 2)
    return {"items": [{"name": name, "quantity": float(qty), "unit": unit}]}


@dataclass
class Scripted:
    seen: list[list[ModelMessage]] = field(default_factory=list)
    retries: list[str] = field(default_factory=list)
    gate: asyncio.Event | None = None
    gate_loop: asyncio.AbstractEventLoop | None = None
    settings_seen: list[object] = field(default_factory=list)
    tools_seen: list[list[ToolDefinition]] = field(default_factory=list)

    async def stream(self, messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        self.seen.append(list(messages))
        self.settings_seen.append(info.model_settings)
        self.tools_seen.append(list(info.function_tools))
        prompt = last_user_text(messages)
        last = messages[-1]
        if retries := retry_parts(last):
            content = retries[0].content
            self.retries.append(content if isinstance(content, str) else json.dumps(content))
            yield "Retry seen: "
            yield self.retries[-1][:80]
            return
        if returns := tool_returns(last):
            undo_calls = sum(1 for m in messages for p in tool_returns(m) if p.tool_name == "undo")
            if prompt == "undo twice" and undo_calls == 1:
                yield call("undo", {}, "call-undo-2")
                return
            if returns[0].tool_name == "recipe_search" and prompt.startswith("webask "):
                yield call("ask_user_question", {"questions": questions(1)}, "call-ask")
                return
            if returns[0].tool_name == "ask_user_question" and prompt.startswith("webask "):
                searches = [p.content for m in messages for p in tool_returns(m) if p.tool_name == "recipe_search"]
                urls = [hit["url"] for hits in searches if isinstance(hits, list) for hit in hits]
                yield call("fetch_page", {"url": urls[0]}, "call-fetch-after-ask")
                return
            if returns[0].tool_name == "recipe_search" and prompt.startswith("web "):
                found = returns[0].content
                if isinstance(found, list) and found:
                    yield call("fetch_page", {"url": found[0]["url"]}, "call-fetch")
                    return
            if returns[0].tool_name == "list_recipes" and prompt.startswith("cook "):
                found = returns[0].content
                if isinstance(found, list) and found:
                    yield call("cook_recipe", {"recipe_id": found[0]["id"], "servings": 4}, "call-cook")
                    return
            yield "Done: "
            yield str(returns[0].content)[:80]
            return
        if prompt.startswith("remember "):
            yield call("write_memory", {"content": prompt[9:]}, "call-remember")
        elif prompt.startswith("rewrite "):
            old, _, new = prompt[8:].partition(" => ")
            yield call("write_memory", {"old_text": old, "content": new}, "call-rewrite")
        elif prompt.startswith(("forget ", "forget? ")):
            kind, person, value = prompt.split(" ", 1)[1].split("|")
            entry = {"kind": kind, "person": person or None, "value": value}
            confirmed = prompt.startswith("forget ")
            yield call("forget_restriction", {"entries": [entry], "user_confirmed": confirmed}, "call-forget")
        elif prompt == "tools":
            yield " ".join(sorted(t.name for t in info.function_tools))
        elif prompt.startswith("add "):
            yield call("add_items", amount(prompt[4:]), "call-add")
        elif prompt.startswith("stringly add "):
            yield call("add_items", {"items": json.dumps(amount(prompt[13:])["items"])}, "call-add-str")
        elif prompt.startswith("stringly ate "):
            yield call("consume_items", {"items": json.dumps(amount(prompt[13:])["items"])}, "call-eat-str")
        elif prompt.startswith("stringly save "):
            recipe = {
                "title": prompt[14:],
                "servings": 2,
                "ingredients": [{"name": "rizs", "quantity": 200, "unit": "g"}],
                "steps": ["cook"],
                "allergens": [],
            }
            yield call("save_recipe", {"recipe": json.dumps(recipe)}, "call-save-str")
        elif prompt.startswith("stringly raw "):
            yield call("set_item", {"item": prompt[13:]}, "call-set-raw")
        elif prompt.startswith("stringly set "):
            item = json.dumps(amount(prompt[13:])["items"][0])
            yield call("set_item", {"item": item, "notes": "frozen"}, "call-set-str")
        elif prompt.startswith("ate "):
            yield call("consume_items", amount(prompt[4:]), "call-eat")
        elif prompt in {"undo", "undo twice"}:
            yield call("undo", {}, "call-undo")
        elif prompt == "undo bad":
            yield call("undo", {"event_id": "nope"}, "call-undo-bad")
        elif prompt.startswith("remove "):
            yield call("remove_item", {"name": prompt[7:], "user_confirmed": False}, "call-remove")
        elif prompt.startswith("delete "):
            yield call("remove_item", {"name": prompt[7:], "user_confirmed": True}, "call-delete")
        elif prompt.startswith("save from "):
            recipe = {
                "title": "Sourced",
                "ingredients": [{"name": "rizs", "quantity": 200, "unit": "g"}],
                "source_url": prompt[10:],
                "source_title": "Paprikás csirke",
            }
            yield call("save_recipe", {"recipe": recipe}, "call-save-sourced")
        elif prompt.startswith("save "):
            recipe = {
                "title": prompt[5:],
                "servings": 2,
                "ingredients": [
                    {"name": "rizs", "quantity": 200, "unit": "g"},
                    {"name": "vaj", "quantity": 20, "unit": "g", "optional": True},
                ],
                "steps": ["cook"],
                "allergens": ["dairy"],
            }
            yield call("save_recipe", {"recipe": recipe}, "call-save")
        elif prompt.startswith("cook id "):
            yield call("cook_recipe", {"recipe_id": prompt[8:]}, "call-cook-id")
        elif prompt.startswith("cook big "):
            yield call("cook_recipe", {"recipe_id": prompt[9:], "servings": 1000}, "call-cook-big")
        elif prompt.startswith("cook "):
            yield call("list_recipes", {"query": prompt[5:]}, "call-list")
        elif prompt.startswith("recipe "):
            yield call("get_recipe", {"recipe_id": prompt[7:]}, "call-get")
        elif prompt.startswith("shop "):
            tools = {t.name for t in info.function_tools}
            if "kifli_search_products" in tools:
                yield call("kifli_search_products", {"query": prompt[5:]}, "call-shop")
            else:
                yield f"shop tools: {sorted(t for t in tools if t.startswith('kifli'))} not connected"
        elif prompt.startswith("ask "):
            count = int(prompt[4:])
            earlier = sum(
                1 for m in messages if isinstance(m, ModelResponse) for p in m.parts if isinstance(p, ToolCallPart)
            )
            yield "Before I suggest anything: "
            yield call(
                "ask_user_question", {"questions": questions(count)}, f"call-ask{'-' + str(earlier) if earlier else ''}"
            )
        elif prompt == "double ask":
            args = json.dumps({"questions": questions(1)})
            yield {0: DeltaToolCall(name="ask_user_question", json_args=args, tool_call_id="call-ask-a")}
            yield {1: DeltaToolCall(name="ask_user_question", json_args=args, tool_call_id="call-ask-b")}
        elif prompt.startswith("webask "):
            yield call("recipe_search", {"query": prompt[7:], "language": "hu"}, "call-search")
        elif prompt.startswith("web "):
            yield call("recipe_search", {"query": prompt[4:], "language": "hu"}, "call-search")
        elif prompt.startswith("fetch "):
            yield call("fetch_page", {"url": prompt[6:]}, "call-fetch-direct")
        elif prompt == "tools":
            yield ",".join(sorted(t.name for t in info.function_tools))
        elif prompt == "list":
            yield call("list_items", {}, "call-list-items")
        elif prompt.startswith("say "):
            text, _, add = prompt[4:].partition(" && add ")
            for chunk in text.split("|"):
                yield chunk
            if add:
                yield call("add_items", amount(add), "call-add-after-text")
        elif prompt == "wait":
            self.gate = asyncio.Event()
            self.gate_loop = asyncio.get_running_loop()
            yield "waiting..."
            await self.gate.wait()
            yield "released"
        elif prompt == "boom":
            yield "partial "
            raise RuntimeError("model exploded")
        else:
            yield f"echo: {prompt} (history={len(messages) - 1})"

    def release_from_thread(self) -> None:
        assert self.gate is not None and self.gate_loop is not None
        self.gate_loop.call_soon_threadsafe(self.gate.set)

    def model(self) -> FunctionModel:
        return FunctionModel(stream_function=self.stream, model_name="scripted")


def gate_model(
    off_topic: float = 0.0, attack: float = 0.0, language: str = "en", *, seen: list[str] | None = None
) -> FunctionModel:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if seen is not None:
            seen.append(last_user_text(messages))
        verdict = {"off_topic": off_topic, "attack": attack, "language": language}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, verdict)])

    return FunctionModel(respond, model_name="gate")


def vercel_body(*texts: str, roles: tuple[str, ...] | None = None, trigger: str = "submit-message") -> dict:
    roles = roles or tuple("user" for _ in texts)
    body = {
        "trigger": trigger,
        "id": "chat-1",
        "messages": [
            {"id": f"m{i}", "role": role, "parts": [{"type": "text", "text": text}]}
            for i, (text, role) in enumerate(zip(texts, roles, strict=True))
        ],
    }
    if trigger == "regenerate-message":
        body["messageId"] = "m0"
    return body


def sse_events(body: str) -> list[dict]:
    lines = [line[6:] for line in body.splitlines() if line.startswith("data: ")]
    return [json.loads(line) for line in lines if line != "[DONE]"]


def _pages() -> dict[str, WebPage]:
    url = "https://receptek.test/paprikas"
    content = "Hozzávalók: 1 kg csirkecomb, 2 fej hagyma. " + "Lépés. " * 400
    return {url: WebPage(url=url, title="Paprikás csirke", content=content)}


@dataclass
class FakeWeb:
    pages: dict[str, WebPage] = field(default_factory=_pages)
    searches: list[tuple[str, str]] = field(default_factory=list)
    fail_search: bool = False
    fail_fetch: bool = False

    async def search(self, query: str, region: str) -> list[SearchHit]:
        self.searches.append((query, region))
        if self.fail_search:
            raise WebError("RatelimitException")
        return [SearchHit(title=p["title"], url=url, snippet=p["content"]) for url, p in self.pages.items()]

    async def fetch(self, url: str) -> WebPage:
        if self.fail_fetch or url not in self.pages:
            raise WebError("404")
        return self.pages[url]
