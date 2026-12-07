"""The household agent: model wiring and instructions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from openai import AsyncOpenAI
from pydantic import SecretStr
from pydantic_ai import Agent, DeferredToolRequests, ModelSettings, RunContext, UsageLimits
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelRequest, ToolCallPart, UserPromptPart
from pydantic_ai.models import Model, ModelRequestContext, create_async_httpx2_client
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.system_one import SystemOneModel
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.system_one import SystemOneProvider
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset
from pydantic_ai_harness.memory import Memory

from linguini.chat.ask import KitchenAskUser
from linguini.chat.deps import AgentDeps
from linguini.chat.guard import GuardConfig, guard_capabilities
from linguini.chat.prompts import CHAT_CONTEXT, CHAT_SPEC, MEMORY_GUIDANCE, REPLY_LANGUAGE, SUMMARY_SPEC
from linguini.chat.tools import inventory_toolset, memory_toolset, recipe_toolset
from linguini.chat.web import web_toolset
from linguini.config import Settings
from linguini.memory import service as memory
from linguini.memory.format import render as render_profile
from linguini.memory.store import AGENT_NAME, HouseholdMemoryStore

USAGE_LIMITS = UsageLimits(request_limit=25, tool_calls_limit=40)
RUN_TIMEOUT = 180.0


def build_model(settings: Settings, model_settings: ModelSettings | None = None) -> Model:
    """Construct the chat model for the configured OpenAI-compatible server.

    Returns:
        A chat-completions model.
    """
    client = AsyncOpenAI(
        base_url=str(settings.openai_base_url) if settings.openai_base_url else None,
        api_key=settings.openai_api_key.get_secret_value(),
        http_client=create_async_httpx2_client(),
        default_headers=settings.app_headers,
    )
    provider = OpenAIProvider(openai_client=client)
    profile = OpenAIModelProfile(
        openai_supports_strict_tool_definition=settings.model_profile.get("strict_tools", True),
        supports_json_schema_output=settings.model_profile.get("json_schema_output", True),
    )
    return OpenAIChatModel(settings.model, provider=provider, profile=profile, settings=model_settings)


def decisions_key(settings: Settings) -> SecretStr | None:
    """The key for the decisions server: its own, or the chat key when both URLs point at the same host.

    Returns:
        The key, or None when using the chat key would send it to another host.
    """
    if settings.decisions_api_key is not None and settings.decisions_api_key.get_secret_value():
        return settings.decisions_api_key
    if settings.openai_base_url is not None and settings.openai_base_url.host == settings.decisions_base_url.host:
        return settings.openai_api_key
    return None


def build_decision_model(settings: Settings, name: str) -> Model:
    """Construct a decision model served over the System One API, such as the topic gate's.

    Returns:
        A decision model.

    Raises:
        ValueError: when no key for the decisions server is configured.
    """
    key = decisions_key(settings)
    if key is None:
        raise ValueError(
            f"{settings.decisions_base_url.host} differs from the chat server; set LINGUINI_DECISIONS_API_KEY"
        )
    provider = SystemOneProvider(base_url=str(settings.decisions_base_url), api_key=key.get_secret_value())
    return SystemOneModel(name, provider=provider, settings=ModelSettings(extra_headers=settings.app_headers))


def session_settings(settings: Settings, session_id: str) -> ModelSettings | None:
    """Per-conversation request headers for servers that route or cache by session.

    Returns:
        Settings adding the session header, or None when no header is configured.
    """
    if settings.session_header is None:
        return None
    return ModelSettings(extra_headers={settings.session_header: session_id})


async def chat_context(ctx: RunContext[AgentDeps]) -> str:
    """Render the per-request facts appended to the static chat instructions.

    The household profile is read again for every model request, so a write earlier in the run shows at once.

    Returns:
        The rendered context block.
    """
    async with ctx.deps.db.read_session() as session:
        ctx.deps.profile = render_profile(await memory.active_memories(session, ctx.deps.household_id))
    return CHAT_CONTEXT.render(ctx.deps.prompt_context())


@dataclass
class ReplyLanguageReminder(AbstractCapability[AgentDeps]):
    """Repeat the reply-language rule right after the newest message of every model request."""

    async def before_model_request(
        self, ctx: RunContext[AgentDeps], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        """Append the reminder to the last request sent to the model.

        Returns:
            The request context with the reminder added.
        """
        messages = list(request_context.messages)
        if messages and isinstance(messages[-1], ModelRequest):
            messages[-1] = replace(messages[-1], parts=[*messages[-1].parts, UserPromptPart(REPLY_LANGUAGE)])
        return replace(request_context, messages=messages)


HIDDEN_MEMORY_TOOLS = frozenset({"search_memory", "delete_memory"})


def memory_provenance(ctx: RunContext[AgentDeps]) -> Mapping[str, str]:
    """Who made a ``write_memory`` call, recorded with the change.

    Returns:
        The user, thread, run and tool call ids.
    """
    d = ctx.deps
    return {
        "user_id": str(d.user_id),
        "thread_id": str(d.thread_id),
        "run_id": str(d.run_id),
        "tool_call_id": ctx.tool_call_id or "",
    }


def household_memory() -> Memory[AgentDeps]:
    """The household profile as harness memory: one ``MEMORY.md`` per household, kept as rows in SQLite.

    The harness snapshot is off: with the Vercel adapter the prompt arrives as history, so the snapshot would follow
    the user's message and stream to the browser. ``chat_context`` renders the same file instead.

    Returns:
        The memory capability.
    """
    return Memory(
        store_resolver=lambda ctx: HouseholdMemoryStore(ctx.deps.db, ctx.deps.household_id),
        namespace=lambda ctx: str(ctx.deps.household_id),
        agent_name=AGENT_NAME,
        inject_memory=False,
        guidance=MEMORY_GUIDANCE,
        write_metadata=memory_provenance,
    )


@dataclass
class MemoryToolsAdapter(AbstractCapability[AgentDeps]):
    """Hide the memory tools a single, always-shown file makes redundant, and add change lines to write results."""

    async def prepare_tools(self, ctx: RunContext[AgentDeps], tool_defs: list[ToolDefinition]) -> list[ToolDefinition]:
        """Drop ``search_memory`` and ``delete_memory``.

        Returns:
            The remaining tools.
        """
        return [t for t in tool_defs if t.name not in HIDDEN_MEMORY_TOOLS]

    async def after_tool_execute(
        self, ctx: RunContext[AgentDeps], *, call: ToolCallPart, tool_def: ToolDefinition, args: object, result: object
    ) -> object:
        """Add what a ``write_memory`` call changed, so the chat can show it with undo buttons.

        Returns:
            The result, with ``results`` change lines for ``write_memory``.
        """
        if call.tool_name != "write_memory" or not isinstance(result, dict):
            return result
        async with ctx.deps.db.read_session() as session:
            changes = await memory.changes_for_tool_call(session, ctx.deps.household_id, call.tool_call_id)
        return {**result, "results": [c.view() for c in changes]}


UNSET_CANARY = "lgn-unconfigured"


type ChatOutput = str | DeferredToolRequests


def build_agent(
    model: Model, guard: GuardConfig | None = None, capabilities: Sequence[AbstractCapability[AgentDeps]] = ()
) -> Agent[AgentDeps, ChatOutput]:
    """Create the household agent bound to ``model``.

    Without ``guard`` the topic gate is off; redaction, tool screening and the output buffer always run.

    Returns:
        The agent, with the inventory, recipe and web toolsets attached. A run that asks the user a question ends
        with ``DeferredToolRequests``.
    """
    agent = Agent.from_file(
        CHAT_SPEC,
        deps_type=AgentDeps,
        output_type=[str, DeferredToolRequests],
        model=model,
        instructions=chat_context,
        toolsets=[
            inventory_toolset,
            recipe_toolset,
            memory_toolset,
            web_toolset.filtered(lambda ctx, _: ctx.deps.web is not None),
        ],
        capabilities=[
            ReplyLanguageReminder(),
            KitchenAskUser(answerer=None),
            household_memory(),
            MemoryToolsAdapter(),
            *guard_capabilities(guard or GuardConfig(UNSET_CANARY)),
            *capabilities,
        ],
    )

    @agent.toolset(per_run_step=False, id="kifli-mcp")
    def kifli_tools(ctx: RunContext[AgentDeps]) -> AbstractToolset[AgentDeps] | None:
        d = ctx.deps
        if d.kifli_server is not None:
            return MCPToolset(d.kifli_server, id="kifli", tool_error_behavior="failed").prefixed("kifli")
        if d.kifli is None:
            return None
        return MCPToolset(
            d.kifli.mcp_url, id="kifli", auth=d.kifli.access_token, tool_error_behavior="failed"
        ).prefixed("kifli")

    return agent


def build_summarizer(model: Model, capabilities: Sequence[AbstractCapability[None]] = ()) -> Agent[None, str]:
    """Create the agent that condenses old thread history.

    Returns:
        A plain text agent.
    """
    return Agent.from_file(SUMMARY_SPEC, deps_type=type(None), model=model, capabilities=list(capabilities))
