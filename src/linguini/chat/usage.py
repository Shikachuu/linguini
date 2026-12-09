"""Token and cost accounting for chat runs."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ValidationError
from pydantic_ai.messages import ModelMessage, ModelResponse


class UsageRecord(BaseModel):
    """What one chat message cost across the chat model, the summarizer and the topic gate.

    A request is billed when the server reported what it charged (OpenRouter), estimated when genai-prices knows the
    model's list price, and unpriced otherwise.
    """

    requests: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal = Decimal(0)
    billed_requests: int = 0
    estimated_requests: int = 0
    unpriced_requests: int = 0

    def add(self, messages: Sequence[ModelMessage]) -> None:
        """Count the model responses in ``messages``, skipping responses the app wrote itself, such as refusals."""
        for message in messages:
            if isinstance(message, ModelResponse) and message.model_name is not None:
                self._add_response(message)

    def _add_response(self, response: ModelResponse) -> None:
        usage = response.usage
        self.requests += 1
        self.input_tokens += usage.input_tokens
        self.cache_read_tokens += usage.cache_read_tokens
        self.cache_write_tokens += usage.cache_write_tokens
        self.output_tokens += usage.output_tokens
        billed = _billed_cost(response)
        if billed is not None:
            self.cost += billed
            self.billed_requests += 1
        elif usage.cost is not None:
            self.cost += usage.cost
            self.estimated_requests += 1
        else:
            self.unpriced_requests += 1


def _billed_cost(response: ModelResponse) -> Decimal | None:
    value = (response.provider_details or {}).get("cost")
    if not isinstance(value, int | float | str) or isinstance(value, bool):
        return None
    try:
        cost = Decimal(str(value))
    except InvalidOperation:
        return None
    return cost if cost.is_finite() and cost >= 0 else None


class ThreadCost(BaseModel):
    """What a thread has cost so far, with how many of its model requests were billed, estimated or unpriced."""

    usd: float
    billed_requests: int
    estimated_requests: int
    unpriced_requests: int
    input_tokens: int
    cache_read_tokens: int
    output_tokens: int


def thread_cost(usages: Iterable[dict[str, Any] | None]) -> ThreadCost:
    """Sum the stored usage of a thread's runs; runs stored before usage was recorded count as nothing.

    Returns:
        The totals.
    """
    total = UsageRecord()
    for data in usages:
        if not data:
            continue
        try:
            run = UsageRecord.model_validate(data)
        except ValidationError:
            continue
        for field in UsageRecord.model_fields:
            setattr(total, field, getattr(total, field) + getattr(run, field))
    return ThreadCost(
        usd=float(total.cost),
        billed_requests=total.billed_requests,
        estimated_requests=total.estimated_requests,
        unpriced_requests=total.unpriced_requests,
        input_tokens=total.input_tokens,
        cache_read_tokens=total.cache_read_tokens,
        output_tokens=total.output_tokens,
    )
