"""Lossless, acknowledged Langfuse score delivery for TURN judgments."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from langfuse.api.ingestion import IngestionEvent_ScoreCreate, ScoreBody

from relationship_quest_eval.evaluation_contract import (
    canonical_sha256,
    validate_evaluation_item,
    validate_judgment,
)

FACT_SCORE_NAME = "judge_turn_fact_memory_v1"
SEQUENTIAL_SCORE_NAME = "judge_turn_sequential_fit_v1"

_SCORE_ID_NAMESPACE = uuid.UUID("6818fc83-530f-58b4-93fc-440a8eb235de")
_EVENT_ID_NAMESPACE = uuid.UUID("84acaf8a-e540-528c-89ad-4cf196dc3044")


class ScoreSinkError(ValueError):
    """Raised when a score cannot be planned without remote access."""


def _nonempty(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ScoreSinkError(f"{path} must be a nonempty string")
    return value


def _score_category(judgment: dict[str, Any]) -> tuple[str, str]:
    dimension = judgment["dimension"]
    status = judgment["status"]
    if dimension == "fact_memory_consistency":
        if status == "COMPLETED":
            return FACT_SCORE_NAME, judgment["verdict"]
        return FACT_SCORE_NAME, status
    if status != "COMPLETED":
        return SEQUENTIAL_SCORE_NAME, status
    acceptability = judgment["acceptability"]
    if acceptability == "BAD":
        return SEQUENTIAL_SCORE_NAME, "BAD_1"
    if acceptability == "ABSTAIN":
        return SEQUENTIAL_SCORE_NAME, "ABSTAIN"
    if judgment["gradeStatus"] == "UNRESOLVED":
        return SEQUENTIAL_SCORE_NAME, "ACCEPTABLE_GRADE_UNRESOLVED"
    if judgment["score"] == 2:
        return SEQUENTIAL_SCORE_NAME, "ACCEPTABLE_2"
    if judgment["score"] == 3:
        return SEQUENTIAL_SCORE_NAME, "GOOD_3"
    raise ScoreSinkError("validated judgment has no lossless score category")


@dataclass(frozen=True, slots=True)
class ScoreDeliveryPlan:
    score_id: str
    event_id: str
    score_name: str
    category: str
    trace_id: str
    observation_id: str | None
    timestamp: str
    config_id: str
    environment: str
    event: IngestionEvent_ScoreCreate

    def as_dict(self) -> dict[str, object]:
        return {
            "scoreId": self.score_id,
            "eventId": self.event_id,
            "scoreName": self.score_name,
            "category": self.category,
            "traceId": self.trace_id,
            "observationId": self.observation_id,
            "timestamp": self.timestamp,
            "configId": self.config_id,
            "environment": self.environment,
            "event": self.event.model_dump(by_alias=True, exclude_none=False),
        }


@dataclass(frozen=True, slots=True)
class ScoreReference:
    score_id: str
    event_id: str
    score_name: str
    trace_id: str
    observation_id: str | None
    transmission_status: str
    remote_persistence_confirmed: bool
    reason_code: str | None

    def as_dict(self) -> dict[str, object]:
        return {
            "scoreId": self.score_id,
            "eventId": self.event_id,
            "scoreName": self.score_name,
            "traceId": self.trace_id,
            "observationId": self.observation_id,
            "transmissionStatus": self.transmission_status,
            "remotePersistenceConfirmed": self.remote_persistence_confirmed,
            "reasonCode": self.reason_code,
        }


def plan_score_delivery(
    item: object,
    judgment: object,
    *,
    config_id: str,
    environment: str,
) -> ScoreDeliveryPlan:
    """Build the complete stable score-create event without remote access."""

    normalized_item = validate_evaluation_item(item)
    normalized_judgment = validate_judgment(judgment, normalized_item)
    config = _nonempty(config_id, "config_id")
    target_environment = _nonempty(environment, "environment")
    subject = normalized_item["subjectRefs"]
    if subject is None:
        raise ScoreSinkError("item.subjectRefs is required for score publication")
    trace_id = _nonempty(subject["traceId"], "item.subjectRefs.traceId")
    observation_id = subject["observationId"]
    score_name, category = _score_category(normalized_judgment)
    judge_spec_id = normalized_judgment["judgeSpecId"]
    if not (
        isinstance(judge_spec_id, str)
        and judge_spec_id.startswith("sha256:")
        and len(judge_spec_id) == 71
    ):
        raise ScoreSinkError("judgment.judgeSpecId must be a content-addressed sha256 identity")
    try:
        int(judge_spec_id.removeprefix("sha256:"), 16)
    except ValueError as error:
        raise ScoreSinkError(
            "judgment.judgeSpecId must be a content-addressed sha256 identity"
        ) from error
    comparison_tuple = [
        normalized_item["itemId"],
        normalized_item["snapshot"]["snapshotId"],
        normalized_item["unit"],
        normalized_item["dimension"],
        normalized_item["rubricVersion"],
        normalized_item["evidenceView"],
    ]
    identity_tuple = [
        *comparison_tuple,
        judge_spec_id,
        normalized_judgment["attemptId"],
        trace_id,
        observation_id,
    ]
    score_id = str(uuid.uuid5(_SCORE_ID_NAMESPACE, canonical_sha256(identity_tuple)))
    judgment_digest = normalized_judgment["judgmentId"].removeprefix("sha256:")
    metadata = {
        "comparisonKey": "sha256:" + canonical_sha256(comparison_tuple),
        "itemId": normalized_item["itemId"],
        "snapshotId": normalized_item["snapshot"]["snapshotId"],
        "unit": normalized_item["unit"],
        "dimension": normalized_item["dimension"],
        "rubricVersion": normalized_item["rubricVersion"],
        "evidenceView": normalized_item["evidenceView"],
        "judgeSpecId": judge_spec_id,
        "judgeSpecDigest": judge_spec_id.removeprefix("sha256:"),
        "attemptId": normalized_judgment["attemptId"],
        "origin": normalized_judgment["origin"],
        "judgmentDigest": judgment_digest,
        "calibrationStatus": "NOT_VALIDATED",
        "qualityDecision": "HOLD",
    }
    comment = (
        f"judgmentDigest={judgment_digest};"
        f"outputEvidenceCount={len(normalized_judgment['outputEvidenceRefs'])};"
        f"contextEvidenceCount={len(normalized_judgment['contextEvidenceRefs'])}"
    )
    body = ScoreBody(
        id=score_id,
        trace_id=trace_id,
        observation_id=observation_id,
        name=score_name,
        value=category,
        data_type="CATEGORICAL",
        config_id=config,
        comment=comment,
        metadata=metadata,
        environment=target_environment,
    )
    timestamp = normalized_judgment["recordedAt"]
    event_payload = {
        "type": "score-create",
        "timestamp": timestamp,
        "body": body.model_dump(by_alias=True, exclude_none=False),
        "metadata": None,
    }
    event_id = str(uuid.uuid5(_EVENT_ID_NAMESPACE, canonical_sha256(event_payload)))
    event = IngestionEvent_ScoreCreate(
        id=event_id,
        timestamp=timestamp,
        body=body,
    )
    return ScoreDeliveryPlan(
        score_id=score_id,
        event_id=event_id,
        score_name=score_name,
        category=category,
        trace_id=trace_id,
        observation_id=observation_id,
        timestamp=timestamp,
        config_id=config,
        environment=target_environment,
        event=event,
    )


def _reference(plan: ScoreDeliveryPlan, status: str, reason: str | None) -> ScoreReference:
    return ScoreReference(
        score_id=plan.score_id,
        event_id=plan.event_id,
        score_name=plan.score_name,
        trace_id=plan.trace_id,
        observation_id=plan.observation_id,
        transmission_status=status,
        remote_persistence_confirmed=False,
        reason_code=reason,
    )


def _response_reason(response: object, event_id: str) -> str | None:
    successes = list(getattr(response, "successes", ()))
    errors = list(getattr(response, "errors", ()))
    response_ids = [getattr(item, "id", None) for item in [*successes, *errors]]
    if any(response_id != event_id for response_id in response_ids):
        return "INGESTION_RESPONSE_UNEXPECTED_ID"
    matching_successes = [item for item in successes if getattr(item, "id", None) == event_id]
    matching_errors = [item for item in errors if getattr(item, "id", None) == event_id]
    if matching_successes and matching_errors:
        return "INGESTION_RESPONSE_CONFLICT"
    if matching_errors:
        return "INGESTION_EVENT_ERROR"
    if not matching_successes:
        return "INGESTION_ACK_MISSING"
    if len(matching_successes) != 1:
        return "INGESTION_ACK_DUPLICATE"
    status = getattr(matching_successes[0], "status", None)
    if isinstance(status, bool) or not isinstance(status, int) or not 200 <= status < 300:
        return "INGESTION_ACK_STATUS_INVALID"
    return None


def publish_judgment_score(
    item: object,
    judgment: object,
    client: Any,
    *,
    config_id: str,
    environment: str,
) -> ScoreReference:
    """Submit one exact score event and inspect its per-event acknowledgement."""

    plan = plan_score_delivery(
        item,
        judgment,
        config_id=config_id,
        environment=environment,
    )
    try:
        response = client.api.ingestion.batch(
            batch=[plan.event],
            request_options={"max_retries": 0},
        )
    except Exception:
        return _reference(plan, "FAILED_UNCONFIRMED", "INGESTION_REQUEST_FAILED")
    try:
        reason = _response_reason(response, plan.event_id)
    except (AttributeError, TypeError, ValueError):
        return _reference(plan, "FAILED_UNCONFIRMED", "INGESTION_RESPONSE_INVALID")
    if reason is not None:
        return _reference(plan, "FAILED_UNCONFIRMED", reason)
    return _reference(plan, "API_ACCEPTED", None)


__all__ = [
    "FACT_SCORE_NAME",
    "SEQUENTIAL_SCORE_NAME",
    "ScoreDeliveryPlan",
    "ScoreReference",
    "ScoreSinkError",
    "plan_score_delivery",
    "publish_judgment_score",
]
