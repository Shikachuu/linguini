from decimal import Decimal

import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.usage import RequestUsage

from linguini.chat.usage import UsageRecord, thread_cost


def response(cost: Decimal | None = None, billed: object = None, model: str | None = "m") -> ModelResponse:
    usage = RequestUsage(input_tokens=100, cache_read_tokens=60, output_tokens=10)
    usage.cost = cost
    details = {"cost": billed} if billed is not None else None
    return ModelResponse(parts=[TextPart("hi")], usage=usage, model_name=model, provider_details=details)


def test_billed_cost_wins_over_the_estimate() -> None:
    record = UsageRecord()
    record.add([ModelRequest(parts=[UserPromptPart("q")]), response(cost=Decimal("0.5"), billed=0.0012)])
    assert record.cost == Decimal("0.0012")
    assert (record.requests, record.billed_requests, record.estimated_requests) == (1, 1, 0)
    assert (record.input_tokens, record.cache_read_tokens, record.output_tokens) == (100, 60, 10)


def test_estimates_and_unpriced_requests_are_counted_apart() -> None:
    record = UsageRecord()
    record.add([response(cost=Decimal("0.002")), response(), response()])
    assert record.cost == Decimal("0.002")
    assert (record.requests, record.estimated_requests, record.unpriced_requests) == (3, 1, 2)


def test_responses_written_by_the_app_are_skipped() -> None:
    record = UsageRecord()
    record.add([response(model=None)])
    assert record == UsageRecord()


def test_bad_billed_values_count_as_unpriced() -> None:
    record = UsageRecord()
    record.add([response(billed=b) for b in (True, [1], "abc", "NaN", -1)])
    assert (record.cost, record.unpriced_requests, record.billed_requests) == (Decimal(0), 5, 0)


def test_thread_cost_sums_runs_and_skips_missing_or_broken_usage() -> None:
    first, second = UsageRecord(), UsageRecord()
    first.add([response(billed=0.001)])
    second.add([response(billed=0.002), response()])
    cost = thread_cost([first.model_dump(mode="json"), None, {"requests": "many"}, second.model_dump(mode="json")])
    assert cost.usd == pytest.approx(0.003)
    assert (cost.billed_requests, cost.estimated_requests, cost.unpriced_requests) == (2, 0, 1)
    assert (cost.input_tokens, cost.cache_read_tokens, cost.output_tokens) == (300, 180, 30)


def test_thread_cost_counts_billed_and_estimated_requests_apart() -> None:
    record = UsageRecord()
    record.add([response(billed=0.001), response(cost=Decimal("0.001"))])
    cost = thread_cost([record.model_dump(mode="json")])
    assert (cost.usd, cost.billed_requests, cost.estimated_requests) == (pytest.approx(0.002), 1, 1)
    assert thread_cost([]).model_dump() == {
        "usd": 0,
        "billed_requests": 0,
        "estimated_requests": 0,
        "unpriced_requests": 0,
        "input_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
    }
