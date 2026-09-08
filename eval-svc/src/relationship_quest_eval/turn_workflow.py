"""Reproducible CLI artifacts around the TURN evaluation core."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Never
from urllib.parse import urlsplit

from relationship_quest_eval.evaluation_contract import (
    canonical_sha256,
    validate_evaluation_item,
    validate_judgment,
)
from relationship_quest_eval.evaluation_report import build_evaluation_report
from relationship_quest_eval.judge_adapter import (
    JudgeSpec,
    OpenAIResponsesJudgeClient,
    evaluate_item,
    plan_evaluation_request,
)
from relationship_quest_eval.judge_calibration import calibrate
from relationship_quest_eval.score_sink import (
    plan_score_delivery,
    publish_judgment_score,
)

WORKFLOW_ARTIFACT_SCHEMA_VERSION = "rqc-turn-workflow-artifact-v1"
MODEL_CONFIG_SCHEMA_VERSION = "rqc-turn-model-execution-config-v1"
SCORE_DELIVERY_CONFIG_SCHEMA_VERSION = "rqc-turn-score-delivery-config-v1"
LANGFUSE_CONFIG_SCHEMA_VERSION = "rqc-turn-langfuse-execution-config-v1"


class TurnWorkflowError(ValueError):
    """Raised when a CLI workflow cannot preserve its frozen inputs or output."""


def _fail(message: str) -> Never:
    raise TurnWorkflowError(message)


def read_json(path: Path, label: str) -> Any:
    """Read one explicitly selected JSON document."""

    selected = Path(path)
    if not selected.is_file():
        _fail(f"{label} file not found: {selected}")
    try:
        return json.loads(selected.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        _fail(f"{label} is not valid JSON: {error.msg}")


def _mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(f"{label} must be a JSON object")
    return value


def _closed(value: Mapping[str, Any], keys: set[str], label: str) -> None:
    missing = sorted(keys - set(value))
    unknown = sorted(set(value) - keys)
    if missing:
        _fail(f"{label} is missing fields: {', '.join(missing)}")
    if unknown:
        _fail(f"{label} has unknown fields: {', '.join(unknown)}")


def _nonempty(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"{label} must be a nonempty string")
    return value


def _content(value: object) -> dict[str, object]:
    detached = copy.deepcopy(value)
    return {"sha256": f"sha256:{canonical_sha256(detached)}", "content": detached}


def _artifact(artifact_type: str, **fields: object) -> dict[str, object]:
    body = {
        "schemaVersion": WORKFLOW_ARTIFACT_SCHEMA_VERSION,
        "artifactType": artifact_type,
        **copy.deepcopy(fields),
    }
    return {**body, "artifactId": f"sha256:{canonical_sha256(body)}"}


def _encoded(value: object) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    ).encode()


def write_immutable(path: Path, value: object) -> None:
    """Create a JSON artifact, allowing only an identical replay."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = _encoded(value)
    try:
        with target.open("xb") as output:
            output.write(payload)
    except FileExistsError:
        if target.is_file() and target.read_bytes() == payload:
            return
        _fail(f"refusing to overwrite different frozen content: {target}")


def _reserve_once(path: Path, value: object, kind: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as output:
            output.write(_encoded(value))
    except FileExistsError:
        _fail(f"{kind} is already reserved; choose a new explicit identity: {target}")


def _require_result_absent(path: Path, kind: str) -> None:
    if Path(path).exists():
        _fail(f"{kind} result path already exists; choose a new explicit identity: {path}")


def _require_reservation_absent(path: Path, kind: str) -> None:
    if Path(path).exists():
        _fail(f"{kind} is already reserved; choose a new explicit identity: {path}")


def _identity_filename(identity: str) -> str:
    return canonical_sha256({"identity": identity})[:24]


def _timestamp(value: object, label: str) -> str:
    text = _nonempty(value, label)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise TurnWorkflowError(f"{label} must be an ISO-8601 timestamp") from error
    if parsed.tzinfo is None:
        _fail(f"{label} must include a timezone")
    return text


def _load_item_and_spec(item_path: Path, spec_path: Path) -> tuple[dict[str, Any], JudgeSpec]:
    item = validate_evaluation_item(read_json(item_path, "evaluation item"))
    spec = JudgeSpec.from_dict(read_json(spec_path, "JudgeSpec"))
    spec.ensure_compatible(item)
    return item, spec


def validate_turn_input(item_path: Path, spec_path: Path) -> dict[str, object]:
    """Validate a frozen item and complete content-addressed JudgeSpec offline."""

    item, spec = _load_item_and_spec(item_path, spec_path)
    request = plan_evaluation_request(item, spec)
    return {
        "command": "turn-validate",
        "validationStatus": "VALID",
        "itemId": item["itemId"],
        "snapshotId": item["snapshot"]["snapshotId"],
        "judgeSpecId": spec.judge_spec_id,
        "requestSha256": request.request_sha256,
        "calibrationStatus": "NOT_VALIDATED",
        "qualityDecision": "HOLD",
        "productApproval": "NOT_EVALUATED",
        "remoteAccessAttempted": False,
    }


def _evaluation_plan(item: dict[str, Any], spec: JudgeSpec) -> dict[str, object]:
    request = plan_evaluation_request(item, spec)
    return _artifact(
        "TURN_EVALUATION_PLAN",
        executionAuthorized=False,
        remoteAccessAttempted=False,
        calibrationStatus="NOT_VALIDATED",
        qualityDecision="HOLD",
        productApproval="NOT_EVALUATED",
        item=_content(item),
        judgeSpec=_content(spec.as_dict()),
        requestPlan=_content(request.as_dict()),
    )


def _load_model_config(path: Path, spec: JudgeSpec) -> dict[str, str]:
    raw = _mapping(read_json(path, "model execution configuration"), "model config")
    keys = {"schemaVersion", "apiKey", "providerBaseUrl"}
    _closed(raw, keys, "model config")
    if raw["schemaVersion"] != MODEL_CONFIG_SCHEMA_VERSION:
        _fail(f"model config schemaVersion must be {MODEL_CONFIG_SCHEMA_VERSION}")
    api_key = _nonempty(raw["apiKey"], "model config apiKey")
    base_url = _nonempty(raw["providerBaseUrl"], "model config providerBaseUrl").rstrip("/")
    if base_url != spec.provider_base_url:
        _fail("model config providerBaseUrl must exactly match the frozen JudgeSpec endpoint")
    return {"apiKey": api_key, "providerBaseUrl": base_url}


def run_turn_evaluation(
    *,
    item_path: Path,
    spec_path: Path,
    output_dir: Path,
    execute: bool,
    execution_config_path: Path | None,
    attempt_id: str | None,
    recorded_at: str | None,
) -> dict[str, object]:
    """Plan or execute one explicit, reserved TURN Judge attempt."""

    item, spec = _load_item_and_spec(item_path, spec_path)
    destination = Path(output_dir)
    if destination.exists() and not destination.is_dir():
        _fail(f"output directory is not a directory: {destination}")
    plan = _evaluation_plan(item, spec)
    write_immutable(destination / "evaluation-plan.json", plan)
    if not execute:
        return plan
    if execution_config_path is None:
        _fail("--execution-config is required with --execute")
    attempt = _nonempty(attempt_id, "--attempt-id")
    timestamp = _timestamp(recorded_at, "--recorded-at")
    attempt_key = _identity_filename(attempt)
    reservation_path = destination / "attempts" / f"{attempt_key}.reservation.json"
    result_path = destination / "attempts" / f"{attempt_key}.result.json"
    _require_reservation_absent(reservation_path, "evaluation attempt")
    _require_result_absent(result_path, "evaluation attempt")
    config = _load_model_config(execution_config_path, spec)
    reservation = _artifact(
        "TURN_EVALUATION_ATTEMPT_RESERVATION",
        planArtifactId=plan["artifactId"],
        attemptId=attempt,
        recordedAt=timestamp,
        executionAuthorized=True,
        remoteAccessAttempted=False,
        status="RESERVED",
    )
    _reserve_once(
        reservation_path,
        reservation,
        "evaluation attempt",
    )
    client = OpenAIResponsesJudgeClient(
        api_key=config["apiKey"], base_url=config["providerBaseUrl"]
    )
    result = evaluate_item(
        item,
        spec,
        client,
        attempt_id=attempt,
        recorded_at=timestamp,
    ).as_dict()
    artifact = _artifact(
        "TURN_EVALUATION_RESULT",
        planArtifactId=plan["artifactId"],
        reservationArtifactId=reservation["artifactId"],
        executionAuthorized=True,
        remoteAccessAttempted=True,
        calibrationStatus="NOT_VALIDATED",
        qualityDecision="HOLD",
        productApproval="NOT_EVALUATED",
        item=_content(item),
        judgeSpec=_content(spec.as_dict()),
        **result,
    )
    write_immutable(result_path, artifact)
    return artifact


def build_report_artifact(records_path: Path, policy_path: Path, output: Path) -> dict[str, object]:
    """Run T3 reporting and retain its complete frozen inputs and output."""

    records = read_json(records_path, "report records")
    policy = read_json(policy_path, "report policy")
    result = build_evaluation_report(records, policy)
    artifact = _artifact(
        "TURN_EVALUATION_REPORT",
        inputs={"records": _content(records), "policy": _content(policy)},
        result=_content(result),
    )
    write_immutable(output, artifact)
    return artifact


def build_calibration_artifact(
    *,
    frozen_items_path: Path,
    human_records_path: Path,
    judge_records_path: Path,
    policy_path: Path,
    output: Path,
) -> dict[str, object]:
    """Run T3 calibration and retain all empirical trust-boundary inputs."""

    frozen_items = read_json(frozen_items_path, "frozen items")
    human_records = read_json(human_records_path, "HUMAN records")
    judge_records = read_json(judge_records_path, "Judge records")
    policy = read_json(policy_path, "calibration policy")
    result = calibrate(frozen_items, human_records, judge_records, policy)
    artifact = _artifact(
        "TURN_JUDGE_CALIBRATION",
        inputs={
            "frozenItems": _content(frozen_items),
            "humanRecords": _content(human_records),
            "judgeRecords": _content(judge_records),
            "policy": _content(policy),
        },
        result=_content(result),
    )
    write_immutable(output, artifact)
    return artifact


def _extract_judgment(value: object) -> object:
    if isinstance(value, dict) and "judgment" in value:
        return value["judgment"]
    return value


def _load_delivery_config(path: Path) -> dict[str, str]:
    raw = _mapping(read_json(path, "score delivery configuration"), "delivery config")
    keys = {"schemaVersion", "configId", "environment"}
    _closed(raw, keys, "delivery config")
    if raw["schemaVersion"] != SCORE_DELIVERY_CONFIG_SCHEMA_VERSION:
        _fail(
            "delivery config schemaVersion must be "
            f"{SCORE_DELIVERY_CONFIG_SCHEMA_VERSION}"
        )
    return {
        "configId": _nonempty(raw["configId"], "delivery config configId"),
        "environment": _nonempty(raw["environment"], "delivery config environment"),
    }


def _load_langfuse_config(path: Path) -> dict[str, str]:
    raw = _mapping(read_json(path, "Langfuse execution configuration"), "Langfuse config")
    keys = {"schemaVersion", "publicKey", "secretKey", "baseUrl"}
    _closed(raw, keys, "Langfuse config")
    if raw["schemaVersion"] != LANGFUSE_CONFIG_SCHEMA_VERSION:
        _fail(f"Langfuse config schemaVersion must be {LANGFUSE_CONFIG_SCHEMA_VERSION}")
    base_url = _nonempty(raw["baseUrl"], "Langfuse config baseUrl").rstrip("/")
    parsed = urlsplit(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        _fail("Langfuse config baseUrl must be an absolute HTTP(S) URL")
    if parsed.query or parsed.fragment:
        _fail("Langfuse config baseUrl cannot include a query or fragment")
    return {
        "publicKey": _nonempty(raw["publicKey"], "Langfuse config publicKey"),
        "secretKey": _nonempty(raw["secretKey"], "Langfuse config secretKey"),
        "baseUrl": base_url,
    }


def _create_langfuse_client(config: Mapping[str, str]) -> Any:
    from langfuse import Langfuse

    return Langfuse(
        public_key=config["publicKey"],
        secret_key=config["secretKey"],
        base_url=config["baseUrl"],
    )


def _score_plan(
    item: dict[str, Any],
    judgment: dict[str, Any],
    spec: JudgeSpec,
    delivery: Mapping[str, str],
) -> dict[str, object]:
    plan = plan_score_delivery(
        item,
        judgment,
        config_id=delivery["configId"],
        environment=delivery["environment"],
    )
    return _artifact(
        "TURN_SCORE_DELIVERY_PLAN",
        executionAuthorized=False,
        remoteAccessAttempted=False,
        calibrationStatus="NOT_VALIDATED",
        qualityDecision="HOLD",
        productApproval="NOT_EVALUATED",
        item=_content(item),
        judgment=_content(judgment),
        judgeSpec=_content(spec.as_dict()),
        deliveryConfig=_content(dict(delivery)),
        scorePlan=plan.as_dict(),
    )


def run_score_publication(
    *,
    item_path: Path,
    judgment_path: Path,
    spec_path: Path,
    delivery_config_path: Path,
    output_dir: Path,
    execute: bool,
    langfuse_config_path: Path | None,
    submission_id: str | None,
) -> dict[str, object]:
    """Plan or explicitly submit one acknowledged Langfuse score event."""

    item, spec = _load_item_and_spec(item_path, spec_path)
    judgment = validate_judgment(
        _extract_judgment(read_json(judgment_path, "judgment")), item
    )
    if judgment["judgeSpecId"] != spec.judge_spec_id:
        _fail("judgment judgeSpecId must match the complete frozen JudgeSpec")
    delivery = _load_delivery_config(delivery_config_path)
    destination = Path(output_dir)
    if destination.exists() and not destination.is_dir():
        _fail(f"output directory is not a directory: {destination}")
    plan = _score_plan(item, judgment, spec, delivery)
    write_immutable(destination / "score-delivery-plan.json", plan)
    if not execute:
        return plan
    if langfuse_config_path is None:
        _fail("--langfuse-config is required with --execute")
    submission = _nonempty(submission_id, "--submission-id")
    submission_key = _identity_filename(submission)
    reservation_path = (
        destination / "submissions" / f"{submission_key}.reservation.json"
    )
    result_path = destination / "submissions" / f"{submission_key}.result.json"
    _require_reservation_absent(reservation_path, "score submission")
    _require_result_absent(result_path, "score submission")
    config = _load_langfuse_config(langfuse_config_path)
    reservation = _artifact(
        "TURN_SCORE_SUBMISSION_RESERVATION",
        planArtifactId=plan["artifactId"],
        submissionId=submission,
        scoreId=plan["scorePlan"]["scoreId"],
        eventId=plan["scorePlan"]["eventId"],
        executionAuthorized=True,
        remoteAccessAttempted=False,
        status="RESERVED",
    )
    _reserve_once(
        reservation_path,
        reservation,
        "score submission",
    )
    client = _create_langfuse_client(config)
    reference = publish_judgment_score(
        item,
        judgment,
        client,
        config_id=delivery["configId"],
        environment=delivery["environment"],
    ).as_dict()
    artifact = _artifact(
        "TURN_SCORE_SUBMISSION_RESULT",
        planArtifactId=plan["artifactId"],
        reservationArtifactId=reservation["artifactId"],
        submissionId=submission,
        executionAuthorized=True,
        remoteAccessAttempted=True,
        calibrationStatus="NOT_VALIDATED",
        qualityDecision="HOLD",
        productApproval="NOT_EVALUATED",
        scoreReference=reference,
    )
    write_immutable(result_path, artifact)
    return artifact


__all__ = [
    "LANGFUSE_CONFIG_SCHEMA_VERSION",
    "MODEL_CONFIG_SCHEMA_VERSION",
    "SCORE_DELIVERY_CONFIG_SCHEMA_VERSION",
    "TurnWorkflowError",
    "build_calibration_artifact",
    "build_report_artifact",
    "run_score_publication",
    "run_turn_evaluation",
    "validate_turn_input",
    "write_immutable",
]
