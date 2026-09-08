from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from relationship_quest_chat.ports.author import StructuredAuthorCompletion


def first_token_ms(completions: Sequence[StructuredAuthorCompletion]) -> int | None:
    if not completions:
        return None
    return completions[0].time_to_first_token_ms


def provider_latency_ms(completions: Sequence[StructuredAuthorCompletion]) -> int | None:
    values = [completion.provider_latency_ms for completion in completions]
    if not values or any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def all_attempts_streamed(completions: Sequence[StructuredAuthorCompletion]) -> bool:
    return bool(completions) and all(completion.streamed for completion in completions)


def completion_timing(completion: StructuredAuthorCompletion, attempt: int) -> dict[str, Any]:
    return {
        "attempt": attempt,
        "streamed": completion.streamed,
        "timeToFirstTokenMs": completion.time_to_first_token_ms,
        "providerLatencyMs": completion.provider_latency_ms,
    }


def timing_distribution(values: Iterable[int | None]) -> dict[str, int | None]:
    materialized = list(values)
    samples = sorted(value for value in materialized if value is not None)
    if not samples:
        return {
            "sampleCount": 0,
            "missingCount": len(materialized),
            "min": None,
            "p50": None,
            "p95": None,
            "max": None,
        }
    return {
        "sampleCount": len(samples),
        "missingCount": len(materialized) - len(samples),
        "min": samples[0],
        "p50": _percentile(samples, 0.50),
        "p95": _percentile(samples, 0.95),
        "max": samples[-1],
    }


def _percentile(values: Sequence[int], fraction: float) -> int:
    if not values:
        raise ValueError("percentile requires at least one value")
    if len(values) == 1:
        return values[0]
    index = round((len(values) - 1) * fraction)
    return sorted(values)[index]
