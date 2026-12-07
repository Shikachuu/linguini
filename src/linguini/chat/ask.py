"""Multiple-choice questions the assistant asks the user, answered in a later request."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_ai import RunContext
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AgentToolset
from pydantic_ai.ui.vercel_ai.request_types import ToolOutputAvailablePart, UIMessage
from pydantic_ai_harness.ask_user import (
    TOOL_NAME,
    AskUser,
    AskUserAnswer,
    AskUserRequest,
    AskUserResponse,
    AskUserToolset,
    ask_user_result,
)

from linguini.chat.deps import AgentDeps

MAX_QUESTIONS_PER_CALL = 4
MAX_ANSWER_CHARS = 4_000
PART_TYPE = f"tool-{TOOL_NAME}"
SKIPPED = "The user did not answer these questions and wrote a new message instead; read it and continue from there."
TOO_MANY_QUESTIONS = f"Ask at most {MAX_QUESTIONS_PER_CALL} questions per call; ask the most important ones first."
TOOL_DESCRIPTION = (
    "Ask the user multiple-choice questions and wait for the answers. Use it for a choice with clear options: "
    "allergies or diet when unknown, which dish, how many portions, a substitution, or which pantry item an edit "
    f"means. Ask at most {MAX_QUESTIONS_PER_CALL} questions with 2 to 4 options each, and end your turn after "
    "calling it. The user may also write their own answer. The result maps each question's header to the picked "
    "labels, or says the user declined."
)


class AnswerError(ValueError):
    """An answer that does not fit the question it claims to answer."""


def _kitchen_tool(ctx: RunContext[AgentDeps], tool_defs: list[ToolDefinition]) -> list[ToolDefinition]:
    out = []
    for tool_def in tool_defs:
        if tool_def.name == TOOL_NAME:
            schema = dict(tool_def.parameters_json_schema)
            properties = dict(schema.get("properties", {}))
            if "questions" in properties:
                properties["questions"] = {**properties["questions"], "maxItems": MAX_QUESTIONS_PER_CALL}
                schema["properties"] = properties
            tool_def = replace(tool_def, description=TOOL_DESCRIPTION, parameters_json_schema=schema)
        out.append(tool_def)
    return out


@dataclass(kw_only=True)
class KitchenAskUser(AskUser[AgentDeps]):
    """``AskUser`` with kitchen wording instead of the coding-agent defaults."""

    def __post_init__(self) -> None:
        """Refuse an answerer: the web app answers in a later request, so every question must defer.

        Raises:
            UserError: when an answerer is given.
        """
        super().__post_init__()
        if self.answerer is not None:
            raise UserError("KitchenAskUser defers every question; pass answerer=None.")

    def get_instructions(self) -> None:
        """The chat instructions cover when to ask."""

    def get_toolset(self) -> AgentToolset[AgentDeps]:
        """The deferring ``ask_user_question`` tool, described for the kitchen and capped at four questions.

        Returns:
            The prepared toolset.
        """
        return AskUserToolset[AgentDeps](capability_id=self.id).prepared(_kitchen_tool)


def too_many_questions(name: str, args: Mapping[str, object]) -> bool:
    """Whether an ``ask_user_question`` call asks more than the cap.

    Returns:
        True when the call should be sent back to the model.
    """
    questions = args.get("questions")
    return name == TOOL_NAME and isinstance(questions, list | tuple) and len(questions) > MAX_QUESTIONS_PER_CALL


def pending_asks(messages: Sequence[ModelMessage]) -> list[ToolCallPart]:
    """The ``ask_user_question`` calls in the last response that have no result yet.

    Returns:
        The pending calls, oldest first.
    """
    response_at = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], ModelResponse)), None)
    if response_at is None:
        return []
    response = messages[response_at]
    if not isinstance(response, ModelResponse):
        return []
    answered = {
        part.tool_call_id
        for message in messages[response_at + 1 :]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    }
    return [
        part
        for part in response.parts
        if isinstance(part, ToolCallPart) and part.tool_name == TOOL_NAME and part.tool_call_id not in answered
    ]


def skipped_returns(pending: Sequence[ToolCallPart]) -> list[ToolReturnPart]:
    """Close questions the user ignored by typing a new message.

    Returns:
        One return per pending call.
    """
    return [ToolReturnPart(TOOL_NAME, SKIPPED, tool_call_id=call.tool_call_id) for call in pending]


class ClientAnswer(BaseModel):
    """One answer as the web app sends it."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    header: Annotated[str, Field(max_length=25)]
    selected: Annotated[list[Annotated[str, Field(max_length=50)]], Field(max_length=6)] = []
    custom_answer: Annotated[str, Field(max_length=MAX_ANSWER_CHARS)] | None = None


class ClientResponse(BaseModel):
    """What the web app sends as the output of one ``ask_user_question`` call."""

    model_config = ConfigDict(extra="forbid")

    answers: Annotated[list[ClientAnswer], Field(max_length=MAX_QUESTIONS_PER_CALL * 3)] = []
    cancelled: bool = False


def answer_parts(messages: Sequence[UIMessage]) -> list[ToolOutputAvailablePart]:
    """The answered ``ask_user_question`` parts of the newest message, when it is the assistant's.

    Returns:
        The parts, or an empty list for a normal user turn.
    """
    if not messages or messages[-1].role != "assistant":
        return []
    return [part for part in messages[-1].parts if isinstance(part, ToolOutputAvailablePart) and part.type == PART_TYPE]


def printable(text: str) -> str:
    """Drop format characters such as zero-width joiners, which the question validator refuses.

    Returns:
        The text without them.
    """
    return "".join(c for c in text.replace("\t", " ") if _shown(c))


def _shown(char: str) -> bool:
    category = unicodedata.category(char)
    return category != "Cf" and (char == "\n" or category == "Zs" or char.isprintable())


@dataclass(frozen=True)
class Answers:
    """Validated answers, ready to resume the run with."""

    results: dict[str, Any]
    free_text: list[str]


def parse_answers(
    pending: Sequence[ToolCallPart], parts: Sequence[ToolOutputAvailablePart], redact: Callable[[str], str]
) -> Answers:
    """Match the client's answers to the pending questions and check each against what was asked.

    Free-text answers go through ``redact`` before the model sees them.

    Returns:
        The tool results keyed by call id, and the redacted free text for the topic gate.

    Raises:
        AnswerError: when an answer is for a call that is not pending, a pending call has no answer, or an answer
            does not fit its question.
    """
    by_id = {call.tool_call_id: call for call in pending}
    sent = {part.tool_call_id: part for part in parts}
    if unknown := sorted(set(sent) - set(by_id)):
        raise AnswerError(f"No pending question with id {unknown[0]}")
    if missing := sorted(set(by_id) - set(sent)):
        raise AnswerError(f"Answer every pending question; {missing[0]} has no answer")
    results: dict[str, Any] = {}
    free_text: list[str] = []
    for call_id, call in by_id.items():
        try:
            client = ClientResponse.model_validate(sent[call_id].output)
        except ValidationError as exc:
            raise AnswerError("The answer is not in the expected shape") from exc
        answers = []
        for answer in client.answers:
            custom = redact(printable(answer.custom_answer)) if answer.custom_answer is not None else None
            if custom is not None:
                free_text.append(custom)
            answers.append(AskUserAnswer(header=answer.header, selected=tuple(answer.selected), custom_answer=custom))
        response = AskUserResponse(answers=tuple(answers), cancelled=client.cancelled)
        try:
            results[call_id] = ask_user_result(AskUserRequest.from_tool_call(call), response)
        except ValueError as exc:
            raise AnswerError(str(exc)[:200]) from exc
    return Answers(results, free_text)


def show_pending_as_questions(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Render unanswered questions as waiting for input rather than as approvals.

    ``dump_messages`` writes every call without a result as ``approval-requested``, which the web app would show
    as an approve or deny prompt.

    Returns:
        The messages with those parts in ``input-available`` state.
    """
    for message in messages:
        for part in message.get("parts", []):
            if part.get("type") == PART_TYPE and part.get("state") == "approval-requested":
                part["state"] = "input-available"
                part.pop("approval", None)
    return messages
