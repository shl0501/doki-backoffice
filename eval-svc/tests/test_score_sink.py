from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from langfuse.api.client import LangfuseAPI
from langfuse.api.ingestion import IngestionEvent_ScoreCreate
from langfuse.api.ingestion.types.ingestion_error import IngestionError
from langfuse.api.ingestion.types.ingestion_response import IngestionResponse
from langfuse.api.ingestion.types.ingestion_success import IngestionSuccess

from relationship_quest_eval.evaluation_contract import (
    canonical_sha256,
    identify_evaluation_item,
    identify_judgment,
    sha256_text,
)
from relationship_quest_eval.score_catalog import TURN_JUDGE_CATEGORICAL_CONFIGS
from relationship_quest_eval.score_sink import (
    ScoreSinkError,
    plan_score_delivery,
    publish_judgment_score,
)

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "evaluation"
JUDGE_SPEC_ID = "sha256:" + "a" * 64


def _item(*, dimension: str, scope: str = "OBSERVATION") -> dict[str, Any]:
    document = json.loads((FIXTURE_ROOT / "turn-item-v1.json").read_text())
    document["dimension"] = dimension
    document["subjectRefs"] = {
        "system": "LANGFUSE",
        "scope": scope,
        "traceId": "trace-1",
        "observationId": "observation-1" if scope == "OBSERVATION" else None,
    }
    for source in document["snapshot"]["sourceRecords"]:
        source["contentSha256"] = sha256_text(source["text"])
    return identify_evaluation_item(document)


def _sequential_judgment(
    item: dict[str, Any],
    *,
    attempt_id: str = "attempt-1",
    acceptability: str = "ACCEPTABLE",
    grade_status: str = "UNRESOLVED",
    score: int | None = None,
) -> dict[str, Any]:
    snapshot = item["snapshot"]
    output_ref = {
        "kind": "OUTPUT_QUOTE",
        "snapshotId": snapshot["snapshotId"],
        "sourceId": "output-1",
        "recordId": None,
        "quote": "그때 나는 땅콩 케이크를 먹었지",
        "start": 3,
        "end": 20,
    }
    document = {
        "schemaVersion": "rqc-turn-judgment-v1",
        "judgmentId": "TO_BE_IDENTIFIED",
        "attemptId": attempt_id,
        "recordedAt": "2026-09-09T23:59:59-04:00",
        "itemId": item["itemId"],
        "snapshotId": snapshot["snapshotId"],
        "unit": "TURN",
        "dimension": "sequential_fit",
        "evidenceView": "PRODUCT_RESPONSE",
        "rubricVersion": "rqc-turn-evaluation-rubric-v1",
        "outputSha256": next(
            source["contentSha256"]
            for source in snapshot["sourceRecords"]
            if source["sourceId"] == "output-1"
        ),
        "judgeSpecId": JUDGE_SPEC_ID,
        "origin": "LLM",
        "status": "COMPLETED",
        "verdict": None,
        "acceptability": acceptability,
        "gradeStatus": grade_status,
        "score": score,
        "reasonCode": "GRADE_BOUNDARY_UNRESOLVED",
        "severity": "MAJOR" if acceptability == "BAD" else "NONE",
        "eventIds": [],
        "outputEvidenceRefs": [output_ref],
        "contextEvidenceRefs": [],
        "claimJudgments": [],
        "unresolvedClaimIds": [],
        "noCheckableClaimRationale": None,
        "humanProvenance": None,
        "adjudicationRecordId": None,
    }
    return identify_judgment(document)


def _fact_judgment(item: dict[str, Any], *, status: str, verdict: str | None) -> dict[str, Any]:
    snapshot = item["snapshot"]
    document = {
        "schemaVersion": "rqc-turn-judgment-v1",
        "judgmentId": "TO_BE_IDENTIFIED",
        "attemptId": "attempt-1",
        "recordedAt": "2026-09-09T00:10:00Z",
        "itemId": item["itemId"],
        "snapshotId": snapshot["snapshotId"],
        "unit": "TURN",
        "dimension": "fact_memory_consistency",
        "evidenceView": "PRODUCT_RESPONSE",
        "rubricVersion": "rqc-turn-evaluation-rubric-v1",
        "outputSha256": next(
            source["contentSha256"]
            for source in snapshot["sourceRecords"]
            if source["sourceId"] == "output-1"
        ),
        "judgeSpecId": JUDGE_SPEC_ID,
        "origin": "LLM",
        "status": status,
        "verdict": verdict,
        "acceptability": None,
        "gradeStatus": None,
        "score": None,
        "reasonCode": "PROVIDER_ERROR" if status == "ERROR" else "NO_CHECKABLE_CLAIM",
        "severity": "NONE",
        "eventIds": [],
        "outputEvidenceRefs": [],
        "contextEvidenceRefs": [],
        "claimJudgments": [],
        "unresolvedClaimIds": [],
        "noCheckableClaimRationale": (
            "No checkable factual claim was found." if status == "NOT_APPLICABLE" else None
        ),
        "humanProvenance": None,
        "adjudicationRecordId": None,
    }
    return identify_judgment(document)


class FakeIngestion:
    def __init__(self, responder: Callable[[IngestionEvent_ScoreCreate], object]) -> None:
        self.responder = responder
        self.calls: list[dict[str, Any]] = []

    def batch(self, **kwargs):
        self.calls.append(kwargs)
        event = kwargs["batch"][0]
        return self.responder(event)


class FakeClient:
    def __init__(self, responder: Callable[[IngestionEvent_ScoreCreate], object]) -> None:
        self.ingestion = FakeIngestion(responder)
        self.api = SimpleNamespace(ingestion=self.ingestion)


def _sdk_client(handler: Callable[[httpx.Request], httpx.Response]) -> object:
    api = LangfuseAPI(
        base_url="https://langfuse.test",
        username="public-test-key",
        password="secret-test-key",
        httpx_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    return SimpleNamespace(api=api)


def _accepted(event: IngestionEvent_ScoreCreate) -> IngestionResponse:
    return IngestionResponse(
        successes=[IngestionSuccess(id=event.id, status=201)],
        errors=[],
    )


def test_score_catalog_preserves_every_lossless_turn_category() -> None:
    definitions = {definition.name: definition for definition in TURN_JUDGE_CATEGORICAL_CONFIGS}

    assert [category.label for category in definitions["judge_turn_fact_memory_v1"].categories] == [
        "PASS",
        "FAIL",
        "ABSTAIN",
        "NOT_APPLICABLE",
        "ERROR",
        "PENDING",
    ]
    sequential_labels = [
        category.label
        for category in definitions["judge_turn_sequential_fit_v1"].categories
    ]
    assert sequential_labels == [
        "BAD_1",
        "ACCEPTABLE_2",
        "GOOD_3",
        "ACCEPTABLE_GRADE_UNRESOLVED",
        "ABSTAIN",
        "NOT_APPLICABLE",
        "ERROR",
        "PENDING",
    ]


def test_publish_uses_typed_single_event_full_payload_and_acknowledged_status() -> None:
    item = _item(dimension="sequential_fit")
    judgment = _sequential_judgment(item)
    client = FakeClient(_accepted)

    result = publish_judgment_score(
        item,
        judgment,
        client,
        config_id="config-sequential-v1",
        environment="evaluation",
    )

    assert result.transmission_status == "API_ACCEPTED"
    assert result.remote_persistence_confirmed is False
    assert result.reason_code is None
    assert result.score_name == "judge_turn_sequential_fit_v1"
    assert result.trace_id == "trace-1"
    assert result.observation_id == "observation-1"
    assert len(client.ingestion.calls) == 1
    call = client.ingestion.calls[0]
    assert call["request_options"] == {"max_retries": 0}
    assert len(call["batch"]) == 1
    event = call["batch"][0]
    assert isinstance(event, IngestionEvent_ScoreCreate)
    assert event.type == "score-create"
    assert event.timestamp == judgment["recordedAt"]
    assert event.body.id == result.score_id
    assert event.body.name == "judge_turn_sequential_fit_v1"
    assert event.body.value == "ACCEPTABLE_GRADE_UNRESOLVED"
    assert event.body.data_type == "CATEGORICAL"
    assert event.body.config_id == "config-sequential-v1"
    assert event.body.environment == "evaluation"
    assert event.body.trace_id == "trace-1"
    assert event.body.observation_id == "observation-1"
    assert event.body.metadata == {
        "comparisonKey": "sha256:"
        + canonical_sha256(
            [
                item["itemId"],
                item["snapshot"]["snapshotId"],
                "TURN",
                "sequential_fit",
                "rqc-turn-evaluation-rubric-v1",
                "PRODUCT_RESPONSE",
            ]
        ),
        "itemId": item["itemId"],
        "snapshotId": item["snapshot"]["snapshotId"],
        "unit": "TURN",
        "dimension": "sequential_fit",
        "rubricVersion": "rqc-turn-evaluation-rubric-v1",
        "evidenceView": "PRODUCT_RESPONSE",
        "judgeSpecId": JUDGE_SPEC_ID,
        "judgeSpecDigest": "a" * 64,
        "attemptId": "attempt-1",
        "origin": "LLM",
        "judgmentDigest": judgment["judgmentId"].removeprefix("sha256:"),
        "calibrationStatus": "NOT_VALIDATED",
        "qualityDecision": "HOLD",
    }
    encoded = json.dumps(event.model_dump(by_alias=True), ensure_ascii=False)
    assert "땅콩" not in encoded
    assert "디저트" not in encoded


def test_publish_uses_pinned_sdk_http_serializer_and_ingestion_path() -> None:
    item = _item(dimension="sequential_fit")
    judgment = _sequential_judgment(item)
    plan = plan_score_delivery(
        item, judgment, config_id="config-sequential-v1", environment="evaluation"
    )
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"successes": [{"id": plan.event_id, "status": 201}], "errors": []},
        )

    result = publish_judgment_score(
        item,
        judgment,
        _sdk_client(handler),
        config_id="config-sequential-v1",
        environment="evaluation",
    )

    assert result.transmission_status == "API_ACCEPTED"
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST"
    assert request.url == "https://langfuse.test/api/public/ingestion"
    body = json.loads(request.content)
    assert list(body) == ["batch"]
    assert len(body["batch"]) == 1
    event = body["batch"][0]
    assert event["type"] == "score-create"
    assert event["id"] == plan.event_id
    assert event["timestamp"] == judgment["recordedAt"]
    assert event["body"]["id"] == plan.score_id
    assert event["body"]["traceId"] == "trace-1"
    assert event["body"]["observationId"] == "observation-1"
    assert event["body"]["name"] == "judge_turn_sequential_fit_v1"
    assert event["body"]["value"] == "ACCEPTABLE_GRADE_UNRESOLVED"
    assert event["body"]["dataType"] == "CATEGORICAL"


@pytest.mark.parametrize(
    ("status_code", "expected_reason"),
    [(207, "INGESTION_EVENT_ERROR"), (503, "INGESTION_REQUEST_FAILED")],
)
def test_pinned_sdk_207_and_retryable_http_failures_make_one_attempt(
    status_code: int, expected_reason: str
) -> None:
    item = _item(dimension="sequential_fit")
    judgment = _sequential_judgment(item)
    plan = plan_score_delivery(
        item, judgment, config_id="config-sequential-v1", environment="evaluation"
    )
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            status_code,
            json={
                "successes": [],
                "errors": [
                    {
                        "id": plan.event_id,
                        "status": 400,
                        "message": "safe test rejection",
                    }
                ],
            },
        )

    result = publish_judgment_score(
        item,
        judgment,
        _sdk_client(handler),
        config_id="config-sequential-v1",
        environment="evaluation",
    )

    assert result.transmission_status == "FAILED_UNCONFIRMED"
    assert result.reason_code == expected_reason
    assert calls == 1


def test_repeated_identical_publish_reuses_full_payload_timestamp_and_ids() -> None:
    item = _item(dimension="sequential_fit")
    judgment = _sequential_judgment(item)
    client = FakeClient(_accepted)

    first = publish_judgment_score(
        item, judgment, client, config_id="config-1", environment="evaluation"
    )
    second = publish_judgment_score(
        item, judgment, client, config_id="config-1", environment="evaluation"
    )

    first_event = client.ingestion.calls[0]["batch"][0]
    second_event = client.ingestion.calls[1]["batch"][0]
    assert first.score_id == second.score_id
    assert first.event_id == second.event_id
    assert canonical_sha256(first_event.model_dump(by_alias=True)) == canonical_sha256(
        second_event.model_dump(by_alias=True)
    )
    assert first_event.timestamp == second_event.timestamp == "2026-09-09T23:59:59-04:00"


def test_new_attempt_has_distinct_score_and_event_identity() -> None:
    item = _item(dimension="sequential_fit")
    first = plan_score_delivery(
        item,
        _sequential_judgment(item, attempt_id="attempt-1"),
        config_id="config-1",
        environment="evaluation",
    )
    second = plan_score_delivery(
        item,
        _sequential_judgment(item, attempt_id="attempt-2"),
        config_id="config-1",
        environment="evaluation",
    )

    assert first.score_id != second.score_id
    assert first.event_id != second.event_id


@pytest.mark.parametrize(
    ("judgment_factory", "expected"),
    [
        (
            lambda item: _fact_judgment(item, status="NOT_APPLICABLE", verdict=None),
            "NOT_APPLICABLE",
        ),
        (lambda item: _fact_judgment(item, status="ERROR", verdict=None), "ERROR"),
    ],
)
def test_fact_noncompleted_categories_are_preserved_losslessly(
    judgment_factory, expected: str
) -> None:
    item = _item(dimension="fact_memory_consistency")
    judgment = judgment_factory(item)

    plan = plan_score_delivery(
        item, judgment, config_id="config-fact-v1", environment="evaluation"
    )

    assert plan.category == expected


@pytest.mark.parametrize(
    ("acceptability", "grade_status", "score", "expected"),
    [
        ("BAD", "RESOLVED", 1, "BAD_1"),
        ("ACCEPTABLE", "RESOLVED", 2, "ACCEPTABLE_2"),
        ("ACCEPTABLE", "RESOLVED", 3, "GOOD_3"),
        ("ACCEPTABLE", "UNRESOLVED", None, "ACCEPTABLE_GRADE_UNRESOLVED"),
        ("ABSTAIN", "UNRESOLVED", None, "ABSTAIN"),
    ],
)
def test_sequential_categories_preserve_partial_grade(
    acceptability: str, grade_status: str, score: int | None, expected: str
) -> None:
    item = _item(dimension="sequential_fit")
    judgment = _sequential_judgment(
        item,
        acceptability=acceptability,
        grade_status=grade_status,
        score=score,
    )

    plan = plan_score_delivery(
        item, judgment, config_id="config-sequential-v1", environment="evaluation"
    )

    assert plan.category == expected


def test_absent_subject_and_config_fail_before_remote_access() -> None:
    document = _item(dimension="sequential_fit")
    document["subjectRefs"] = None
    item = identify_evaluation_item(document)
    judgment = _sequential_judgment(item)
    client = FakeClient(lambda _event: (_ for _ in ()).throw(AssertionError("no remote call")))

    with pytest.raises(ScoreSinkError, match="subjectRefs"):
        publish_judgment_score(
            item, judgment, client, config_id="config-1", environment="evaluation"
        )
    with pytest.raises(ScoreSinkError, match="config_id"):
        publish_judgment_score(
            _item(dimension="sequential_fit"),
            _sequential_judgment(_item(dimension="sequential_fit")),
            client,
            config_id="",
            environment="evaluation",
        )

    assert client.ingestion.calls == []


def _response_case(case: str, event: IngestionEvent_ScoreCreate) -> IngestionResponse:
    success = IngestionSuccess(id=event.id, status=201)
    error = IngestionError(id=event.id, status=400, message="remote secret", error={"x": 1})
    cases = {
        "event_error": IngestionResponse(successes=[], errors=[error]),
        "missing": IngestionResponse(successes=[], errors=[]),
        "duplicate": IngestionResponse(successes=[success, success], errors=[]),
        "both": IngestionResponse(successes=[success], errors=[error]),
        "unexpected": IngestionResponse(
            successes=[success, IngestionSuccess(id="unexpected", status=200)], errors=[]
        ),
        "non_2xx": IngestionResponse(
            successes=[IngestionSuccess(id=event.id, status=399)], errors=[]
        ),
    }
    return cases[case]


@pytest.mark.parametrize(
    ("case", "expected_reason"),
    [
        ("event_error", "INGESTION_EVENT_ERROR"),
        ("missing", "INGESTION_ACK_MISSING"),
        ("duplicate", "INGESTION_ACK_DUPLICATE"),
        ("both", "INGESTION_RESPONSE_CONFLICT"),
        ("unexpected", "INGESTION_RESPONSE_UNEXPECTED_ID"),
        ("non_2xx", "INGESTION_ACK_STATUS_INVALID"),
    ],
)
def test_partial_or_ambiguous_ingestion_responses_remain_retryable(
    case: str, expected_reason: str
) -> None:
    item = _item(dimension="sequential_fit")
    judgment = _sequential_judgment(item)
    client = FakeClient(lambda event: _response_case(case, event))

    result = publish_judgment_score(
        item, judgment, client, config_id="config-1", environment="evaluation"
    )

    assert result.transmission_status == "FAILED_UNCONFIRMED"
    assert result.remote_persistence_confirmed is False
    assert result.reason_code == expected_reason
    assert result.score_id
    assert result.event_id
    assert "secret" not in json.dumps(result.as_dict())


def test_transport_exception_is_unconfirmed_and_retains_retry_identity() -> None:
    item = _item(dimension="sequential_fit")
    judgment = _sequential_judgment(item)

    def raise_transport(_event):
        raise RuntimeError("network secret")

    client = FakeClient(raise_transport)
    plan = plan_score_delivery(
        item, judgment, config_id="config-1", environment="evaluation"
    )
    result = publish_judgment_score(
        item, judgment, client, config_id="config-1", environment="evaluation"
    )

    assert result.transmission_status == "FAILED_UNCONFIRMED"
    assert result.reason_code == "INGESTION_REQUEST_FAILED"
    assert result.score_id == plan.score_id
    assert result.event_id == plan.event_id
    assert "secret" not in json.dumps(result.as_dict())


def test_malformed_ingestion_response_is_unconfirmed() -> None:
    item = _item(dimension="sequential_fit")
    judgment = _sequential_judgment(item)
    client = FakeClient(lambda _event: SimpleNamespace(successes=None, errors=[]))

    result = publish_judgment_score(
        item, judgment, client, config_id="config-1", environment="evaluation"
    )

    assert result.transmission_status == "FAILED_UNCONFIRMED"
    assert result.reason_code == "INGESTION_RESPONSE_INVALID"


def test_trace_scope_uses_explicit_trace_without_observation() -> None:
    item = _item(dimension="sequential_fit", scope="TRACE")
    judgment = _sequential_judgment(item)

    plan = plan_score_delivery(
        item, judgment, config_id="config-1", environment="evaluation"
    )

    assert plan.event.body.trace_id == "trace-1"
    assert plan.event.body.observation_id is None
