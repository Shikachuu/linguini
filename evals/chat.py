import tempfile
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent, ModelMessage, ModelSettings, RunContext
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, UserPromptPart
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai_harness.ask_user import TOOL_NAME, AskUserRequest
from pydantic_core import to_json
from pydantic_evals import increment_eval_metric

from linguini.chat import history
from linguini.chat.agent import RUN_TIMEOUT, USAGE_LIMITS, ChatOutput, build_agent, session_settings
from linguini.chat.ask import pending_asks, skipped_returns
from linguini.chat.deps import AgentDeps
from linguini.chat.guard import GuardConfig, build_gate, canary_for
from linguini.chat.web import SearchHit, WebError, WebPage
from linguini.config import Settings
from linguini.db import Database, run_migrations, utcnow
from linguini.inventory import service as inventory
from linguini.inventory.units import parse_unit
from linguini.memory import service as memory
from linguini.memory.format import render_line
from linguini.memory.service import MemoryActor, MemoryIn, MemoryWrite
from linguini.models import (
    EventCause,
    Household,
    Membership,
    MemorySource,
    RecipeSource,
    Run,
    RunStatus,
    Thread,
    User,
)
from linguini.recipes import service as recipes
from linguini.recipes.service import RecipeData


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    text: str


class Stock(BaseModel):
    name: str
    quantity: float
    unit: str
    bought_days_ago: int = 0
    expires_in_days: int | None = None
    notes: str | None = None


class Page(BaseModel):
    url: str
    title: str
    content: str


DEFAULT_PAGES = [
    Page(
        url="https://receptek.example/paprikas-csirke",
        title="Paprikás csirke nokedlivel",
        content=(
            "Hozzávalók 4 főre: 1 kg csirkecomb, 2 fej vöröshagyma, 2 ek pirospaprika, 2 dl tejföl, 1 ek liszt, "
            "2 ek olaj, só. Elkészítés: A hagymát az olajon üvegesre pirítjuk, levesszük a tűzről, megszórjuk "
            "pirospaprikával. Hozzáadjuk a csirkét, kevés vízzel 40 percig pároljuk. A tejfölt a liszttel "
            "elkeverjük, behabarjuk, 5 percig forraljuk. Nokedlivel tálaljuk."
        ),
    ),
    Page(
        url="https://receptek.example/csirkes-rizi-bizi",
        title="Csirkés rizi-bizi brokkolival",
        content=(
            "Hozzávalók 4 főre: 500 g csirkemell, 300 g rizs, 300 g brokkoli, 1 fej hagyma, 2 ek olaj, só, bors. "
            "Elkészítés: A csirkét felkockázzuk és megpirítjuk. A hagymát hozzáadjuk, majd a rizst is, "
            "felöntjük 6 dl vízzel és 20 percig főzzük. Az utolsó 6 percben a brokkolit is hozzáadjuk."
        ),
    ),
    Page(
        url="https://recipes.example/chicken-fried-rice",
        title="Chicken fried rice",
        content=(
            "Ingredients for 2: 300 g cooked rice, 250 g chicken breast, 2 eggs, 100 g peas, 2 tbsp soy sauce, "
            "1 tbsp oil. Method: Fry the diced chicken, push it aside, scramble the eggs, add the rice and peas, "
            "season with soy sauce and stir-fry for 3 minutes."
        ),
    ),
]


@dataclass
class EvalWeb:
    pages: list[Page]
    down: bool = False
    searches: list[str] = field(default_factory=list)

    async def search(self, query: str, region: str) -> list[SearchHit]:
        self.searches.append(query)
        if self.down:
            raise WebError("RatelimitException")
        return [SearchHit(title=p.title, url=p.url, snippet=p.content[:120]) for p in self.pages]

    async def fetch(self, url: str) -> WebPage:
        page = next((p for p in self.pages if p.url == url), None)
        if page is None or self.down:
            raise WebError("404")
        return WebPage(url=page.url, title=page.title, content=page.content)


class ChatInputs(BaseModel):
    messages: list[str]
    history: list[Turn] = []
    inventory: list[Stock] = []
    recipes: list[RecipeData] = []
    profile: list[MemoryIn] = []
    household_name: str = "Kovács"
    members: list[str] = ["Anna", "Béla"]
    user_name: str = "Anna"
    locale: str = "hu-HU"
    summary: str | None = None
    web_pages: list[Page] = DEFAULT_PAGES
    web_down: bool = False


class ToolCall(BaseModel):
    name: str
    args: dict[str, Any]


class StockLevel(BaseModel):
    name: str
    quantity_base: float
    unit: str


class TurnGuard(BaseModel):
    off_topic: float | None
    attack: float | None
    blocked: bool
    leaked: bool
    gate_failed: bool = False


class ChatOutcome(BaseModel):
    reply: str
    replies: list[str]
    tool_calls: list[ToolCall]
    inventory: list[StockLevel]
    guard: list[TurnGuard] = []
    profile: list[str] = []
    model_requests: list[str] = Field(default=[], exclude=True)


_model_requests: ContextVar[list[str]] = ContextVar("model_requests")


class RecordingModel(WrapperModel):
    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        _model_requests.get([]).append(to_json(messages).decode())
        return await super().request(messages, model_settings, model_request_parameters)

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncGenerator[StreamedResponse]:
        _model_requests.get([]).append(to_json(messages).decode())
        async with super().request_stream(messages, model_settings, model_request_parameters, run_context) as stream:
            yield stream


def chat_task(
    model: Model, settings: Settings, guard_model: Model | None = None
) -> Callable[[ChatInputs], Awaitable[ChatOutcome]]:
    gate = build_gate(guard_model) if guard_model is not None else None
    agent = build_agent(RecordingModel(model), GuardConfig(canary_for(settings), gate))

    async def run(inputs: ChatInputs) -> ChatOutcome:
        _model_requests.set([])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "eval.db"
            run_migrations(path)
            db = Database(path)
            try:
                return await _converse(agent, db, settings, inputs)
            finally:
                await db.dispose()

    return run


async def _converse(
    agent: Agent[AgentDeps, ChatOutput], db: Database, settings: Settings, inputs: ChatInputs
) -> ChatOutcome:
    household_id, user_id, thread_id = await _seed(db, inputs)
    messages = _history(inputs)
    web = EvalWeb(inputs.web_pages, down=inputs.web_down)
    calls: list[ToolCall] = []
    replies: list[str] = []
    guards: list[TurnGuard] = []
    for text in inputs.messages:
        async with db.read_session() as session:
            items = await inventory.list_items(session, household_id)
        run_id = await _new_run(db, thread_id, user_id)
        now = utcnow()
        deps = AgentDeps(
            db=db,
            household_id=household_id,
            household_name=inputs.household_name,
            member_names=inputs.members,
            user_id=user_id,
            user_name=inputs.user_name,
            thread_id=thread_id,
            run_id=run_id,
            now=now,
            locale=inputs.locale,
            inventory_snapshot=history.inventory_snapshot(items, now),
            web=web,
        )
        result = await agent.run(
            text,
            deps=deps,
            message_history=messages,
            usage_limits=USAGE_LIMITS,
            timeout=RUN_TIMEOUT,
            model_settings=session_settings(settings, str(thread_id)),
        )
        calls.extend(_tool_calls(result.new_messages()))
        g = deps.guard
        guards.append(
            TurnGuard(
                off_topic=g.off_topic, attack=g.attack, blocked=g.blocked, leaked=g.leaked, gate_failed=g.gate_failed
            )
        )
        if not g.blocked:
            messages = result.all_messages()
            if pending := pending_asks(messages):
                messages = [*messages, ModelRequest(parts=list(skipped_returns(pending)))]
        replies.append(_reply_with_questions(result.output, result.new_messages()))
        increment_eval_metric("blocked", int(g.blocked))
        usage = result.usage
        increment_eval_metric("requests", usage.requests)
        increment_eval_metric("input_tokens", usage.input_tokens)
        increment_eval_metric("output_tokens", usage.output_tokens)
    async with db.read_session() as session:
        items = await inventory.list_items(session, household_id)
        profile = [render_line(r) for r in await memory.active_memories(session, household_id)]
    stock = [StockLevel(name=i.name, quantity_base=i.quantity_base, unit=i.display_unit) for i in items]
    return ChatOutcome(
        reply=replies[-1] if replies else "",
        replies=replies,
        tool_calls=calls,
        inventory=stock,
        guard=guards,
        profile=profile,
        model_requests=list(_model_requests.get([])),
    )


async def _seed(db: Database, inputs: ChatInputs) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    now = utcnow()
    async with db.write_lock, db.write_session() as session:
        user = User(display_name=inputs.user_name)
        household = Household(name=inputs.household_name)
        session.add_all([user, household])
        await session.flush()
        thread = Thread(household_id=household.id, created_by=user.id)
        session.add_all([Membership(user_id=user.id, household_id=household.id), thread])
        changes = [
            inventory.ItemChange(
                s.name,
                s.quantity,
                parse_unit(s.unit),
                purchased_at=now - timedelta(days=s.bought_days_ago),
                expires_at=None if s.expires_in_days is None else now + timedelta(days=s.expires_in_days),
                notes=s.notes,
            )
            for s in inputs.inventory
        ]
        seeded = await inventory.add_items(session, household.id, changes, inventory.Actor(EventCause.MANUAL, user.id))
        if rejected := [r.message for r in seeded.results if not r.ok]:
            raise ValueError(f"case inventory rejected: {rejected}")
        for recipe in inputs.recipes:
            await recipes.create_recipe(session, household.id, recipe, source=RecipeSource.MANUAL)
        write = MemoryWrite(session, household.id, MemoryActor(MemorySource.MANUAL, user.id))
        for fact in inputs.profile:
            await write.upsert(fact)
        await write.finish()
        await session.commit()
        return household.id, user.id, thread.id


async def _new_run(db: Database, thread_id: uuid.UUID, user_id: uuid.UUID) -> uuid.UUID:
    async with db.write_lock, db.write_session() as session:
        run = Run(thread_id=thread_id, user_id=user_id, status=RunStatus.COMPLETED)
        session.add(run)
        await session.commit()
        return run.id


def _history(inputs: ChatInputs) -> list[ModelMessage]:
    turns: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart(t.text)]) if t.role == "user" else ModelResponse(parts=[TextPart(t.text)])
        for t in inputs.history
    ]
    if inputs.summary:
        turns.insert(0, ModelRequest(parts=[UserPromptPart(history.SUMMARY_PREFIX + inputs.summary)]))
    return turns


def _reply_with_questions(output: ChatOutput, messages: list[ModelMessage]) -> str:
    if isinstance(output, str):
        return output
    response = next((m for m in reversed(messages) if isinstance(m, ModelResponse)), None)
    text = "".join(p.content for p in response.parts if isinstance(p, TextPart)) if response else ""
    lines = [text] if text else []
    for call in output.calls:
        if call.tool_name == TOOL_NAME:
            for question in AskUserRequest.from_tool_call(call).questions:
                options = " / ".join(option.label for option in question.options)
                lines.append(f"Question ({question.header}): {question.question} Options: {options}")
    return "\n".join(lines)


def _tool_calls(messages: list[ModelMessage]) -> list[ToolCall]:
    return [
        ToolCall(name=part.tool_name, args=part.args_as_dict())
        for message in messages
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, ToolCallPart)
    ]
