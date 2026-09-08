from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

BASE_DIALOGUE_OBSERVATION = "generate-character-dialogue"
REPAIR_DIALOGUE_OBSERVATION = "generate-character-dialogue.repair"
JUDGED_OBSERVATION_NAMES = (BASE_DIALOGUE_OBSERVATION, REPAIR_DIALOGUE_OBSERVATION)

_PAGE_LIMIT = 100
_TRACE_BATCH = 50


class JudgeScoreError(RuntimeError):
    """Raised when judge scores cannot be resolved against their observations."""


@dataclass(frozen=True, slots=True)
class ObservationScore:
    observation_id: str
    observation_name: str
    trace_id: str
    turn_no: int | None
    dimension: str
    value: float
    reasoning: str
    observation_input: str
    observation_output: str = ""


def read_observation_scores(
    client: Any,
    *,
    trace_ids: Sequence[str],
    dimensions: frozenset[str],
) -> tuple[ObservationScore, ...]:
    """Read judge scores for a run, two hops.

    A run's scores cannot be fetched by session id. In Langfuse the session filter is a
    subject selector — it returns only scores attached to the session object itself, and
    never the observation-level scores that live on the traces inside it. So the trace ids
    come first (from the run artifact), and the scores are read per trace.

    The score payload carries neither the observation name nor the prompt, so the judged
    observations are fetched too: the name is what the base-vs-`.repair` reconciliation
    keys on, and the prompt is what a citation is checked against.
    """
    unique_trace_ids = tuple(dict.fromkeys(trace_ids))
    if not unique_trace_ids:
        return ()

    judged = _judged_observations(client, unique_trace_ids)
    turns = {tid: _turn_no(client, tid) for tid in unique_trace_ids}

    collected: list[ObservationScore] = []
    for batch in _batched(unique_trace_ids, _TRACE_BATCH):
        # A batch is 50 traces and this query is not filtered by name, so it also returns
        # the runner's own golden_* trace scores; 50 traces x 2 dimensions already reaches
        # the page limit before those are counted. Reading a single page would drop the
        # excess with no error, and a dropped score is indistinguishable from a turn the
        # judge never scored — the run would report INCOMPLETE and lose its 1-point turns.
        cursor = None
        while True:
            response = client.api.scores_v3.get_many_v3(
                trace_id=",".join(batch),
                # `details` carries `comment`, which is where the judge's reasoning lives.
                # Without it the field comes back null rather than missing, so every
                # verdict parses as UNPARSEABLE and the whole SPEC_CITED/INFERRED split —
                # the feature's central discrimination — silently reads as fabricated.
                fields="core,details,subject",
                limit=_PAGE_LIMIT,
                cursor=cursor,
            )
            for score in list(getattr(response, "data", ()) or ()):
                subject = getattr(score, "subject", None)
                if subject is None or getattr(subject, "kind", None) != "observation":
                    continue
                if score.name not in dimensions:
                    continue
                observation_id = str(subject.id)
                observation = judged.get(observation_id)
                if observation is None:
                    # A score on some other observation — e.g. a rule that also matched the
                    # final dialogue, which is out of scope by design. Not an error.
                    continue
                # The trace id rides along from the lookup rather than being read off
                # `subject.trace_id`, which the SDK types as Optional. A null there would
                # silently become "", stranding every score with turn_no None so the report
                # drops all of them and blames the judge for zero coverage.
                name, prompt_text, output_text, trace_id = observation
                if not prompt_text:
                    raise JudgeScoreError(
                        "judged observation has no readable prompt, so citations cannot be "
                        f"verified: {observation_id}"
                    )
                if not output_text:
                    raise JudgeScoreError(
                        "judged observation has no readable output, so citations cannot be "
                        f"verified: {observation_id}"
                    )
                collected.append(
                    ObservationScore(
                        observation_id=observation_id,
                        observation_name=name,
                        trace_id=trace_id,
                        turn_no=turns.get(trace_id),
                        dimension=str(score.name),
                        value=float(score.value),
                        reasoning=str(getattr(score, "comment", None) or ""),
                        observation_input=prompt_text,
                        observation_output=output_text,
                    )
                )
            cursor = getattr(getattr(response, "meta", None), "cursor", None)
            if not cursor:
                break
    return tuple(collected)


def _judged_observations(
    client: Any, trace_ids: Sequence[str]
) -> dict[str, tuple[str, str, str, str]]:
    """observationId -> (name, prompt, output, traceId) for judged observations only.

    `fields="core,io"` is required or `input` comes back null, but it also blanks `name`,
    so the name is established by the server-side filter instead — one call per name. The
    trace id is carried out of the loop for the same reason the name is: the score payload
    cannot be trusted to supply either, and the caller needs both to place the turn.
    """
    found: dict[str, tuple[str, str, str, str]] = {}
    for trace_id in trace_ids:
        for name in JUDGED_OBSERVATION_NAMES:
            cursor = None
            while True:
                response = client.api.observations.get_many(
                    trace_id=trace_id,
                    name=name,
                    fields="core,io",
                    limit=_PAGE_LIMIT,
                    cursor=cursor,
                )
                for observation in list(getattr(response, "data", ()) or ()):
                    found[str(observation.id)] = (
                        name,
                        _prompt_text(observation.input),
                        _output_text(observation.output),
                        trace_id,
                    )
                cursor = getattr(getattr(response, "meta", None), "cursor", None)
                if not cursor:
                    break
    return found


def _prompt_text(payload: Any) -> str:
    """Flatten the messages array the writer was given.

    The endpoint always returns IO as a raw JSON string, so a citation has to be matched
    against the concatenated message content rather than the encoded payload.
    """
    if not payload:
        return ""
    try:
        messages = json.loads(payload) if isinstance(payload, str) else payload
    except json.JSONDecodeError:
        return str(payload)
    if isinstance(messages, list):
        return "\n".join(str(message.get("content", "")) for message in messages)
    return str(messages)


def _output_text(payload: Any) -> str:
    if payload is None:
        return ""
    try:
        value = json.loads(payload) if isinstance(payload, str) else payload
    except json.JSONDecodeError:
        return str(payload)
    if isinstance(value, dict):
        dialogue = value.get("dialogue")
        return str(dialogue) if dialogue is not None else json.dumps(value, ensure_ascii=False)
    return str(value)


def _turn_no(client: Any, trace_id: str) -> int | None:
    metadata = getattr(client.api.trace.get(trace_id), "metadata", None) or {}
    value = metadata.get("turn_no") if isinstance(metadata, dict) else None
    return int(value) if value is not None else None


def _batched(values: Sequence[str], size: int):
    for start in range(0, len(values), size):
        yield values[start : start + size]


__all__ = [
    "BASE_DIALOGUE_OBSERVATION",
    "JUDGED_OBSERVATION_NAMES",
    "REPAIR_DIALOGUE_OBSERVATION",
    "JudgeScoreError",
    "ObservationScore",
    "read_observation_scores",
]
