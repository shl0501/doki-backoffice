"""Immutable-plan, one-shot collector for runtime evaluation inputs."""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from relationship_quest_eval.runtime_client import (
    CommittedTurn,
    ExternalRuntimeClient,
    RuntimeClientError,
    RuntimeTarget,
)
from relationship_quest_eval.runtime_manifest import RuntimeCase, load_runtime_manifest

FROZEN_MANIFEST = "frozen-manifest.json"
PLAN = "plan.json"
START = "start.json"
EVIDENCE = "evidence.jsonl"
FINAL = "final.json"

ClientFactory = Callable[[RuntimeTarget, float], ExternalRuntimeClient]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_json(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")


def _write_exclusive(path: Path, value: object) -> None:
    with path.open("xb") as stream:
        stream.write(_canonical_json(value))
        stream.flush()
        os.fsync(stream.fileno())


def _write_exclusive_bytes(path: Path, value: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())


def _write_or_verify(path: Path, value: bytes) -> None:
    try:
        _write_exclusive_bytes(path, value)
    except FileExistsError:
        if path.read_bytes() != value:
            raise ValueError(f"immutable runtime artifact differs: {path.name}") from None


def _append_evidence(path: Path, value: object) -> None:
    encoded = _canonical_json(value)
    with path.open("ab") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())


def _plan(manifest) -> dict[str, Any]:
    return {
        "artifactType": "runtime-evaluation-input-plan",
        "schemaVersion": manifest.canonical_document["schemaVersion"],
        "runStatus": "DRY_RUN",
        "executionAuthorized": False,
        "remoteAccessAttempted": False,
        "experimentId": manifest.experiment_id,
        "datasetId": manifest.dataset_id,
        "datasetVersion": manifest.dataset_version,
        "manifestSha256": manifest.sha256,
        "caseCount": len(manifest.cases),
        "generationSubmissionCap": manifest.generation_submissions,
        "generationSubmissionCapMeaning": (
            "Maximum adapter submissions, including a requested generated opening per case. "
            "It does not attest to provider-internal retries or bound provider spend."
        ),
        "supportedScope": "current published character/chapter content through runtime HTTP",
        "unsupportedScope": [
            "arbitrary history injection",
            "unpublished candidate prompt or content generation",
            "model or content revision override",
        ],
        "outputPurpose": "evaluation input collection; no quality score or release decision",
        "releaseEligible": False,
    }


def _read_reviewed_plan(output_dir: Path, manifest) -> dict[str, Any]:
    frozen_path = output_dir / FROZEN_MANIFEST
    plan_path = output_dir / PLAN
    if not frozen_path.is_file() or not plan_path.is_file():
        raise ValueError("execute requires a reviewed dry-run plan in the same output directory")
    if frozen_path.read_bytes() != manifest.canonical_bytes:
        raise ValueError("manifest drift detected after dry-run review")
    plan_bytes = plan_path.read_bytes()
    if plan_bytes != _canonical_json(_plan(manifest)):
        raise ValueError("reviewed plan drift detected after dry-run review")
    try:
        plan = json.loads(plan_bytes)
    except json.JSONDecodeError as error:
        raise ValueError("reviewed plan is malformed") from error
    assert isinstance(plan, dict)
    return plan


def _required_env(environ: Mapping[str, str], key: str) -> str:
    value = environ.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"explicit evaluation configuration {key} is required")
    return value.strip()


def _bounded_float(environ: Mapping[str, str], key: str, default: float, maximum: float) -> float:
    raw = environ.get(key)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError(f"{key} must be a number") from error
    if not 0 < value <= maximum:
        raise ValueError(f"{key} must be greater than zero and at most {maximum:g}")
    return value


def _target_from_environment(environ: Mapping[str, str]) -> tuple[RuntimeTarget, float, float]:
    isolated = _required_env(environ, "RQC_EVAL_RUNTIME_ISOLATED").lower() == "true"
    target = RuntimeTarget(
        base_url=_required_env(environ, "RQC_EVAL_RUNTIME_BASE_URL"),
        internal_token=_required_env(environ, "RQC_EVAL_RUNTIME_INTERNAL_TOKEN"),
        isolation_asserted=isolated,
        image_digest=environ.get("RQC_EVAL_RUNTIME_IMAGE_DIGEST") or None,
    )
    timeout = _bounded_float(environ, "RQC_EVAL_RUNTIME_TIMEOUT_SECONDS", 30.0, 300.0)
    deadline = _bounded_float(environ, "RQC_EVAL_RUNTIME_DEADLINE_SECONDS", 900.0, 86_400.0)
    return target, timeout, deadline


def _stable_id(prefix: str, manifest_sha: str, case_id: str, ordinal: object) -> str:
    digest = hashlib.sha256(f"{manifest_sha}\0{case_id}\0{ordinal}".encode()).hexdigest()[:32]
    return f"{prefix}-{digest}"


def _case_user_id(manifest_sha: str, case_id: str) -> str:
    return _stable_id("rqc-eval-user", manifest_sha, case_id, "user")


def _turn_record(case_id: str, ordinal: int | str, turn: CommittedTurn) -> dict[str, Any]:
    return {
        "recordType": "turn",
        "status": "COMPLETE",
        "caseId": case_id,
        "messageOrdinal": ordinal,
        "runId": turn.run_id,
        "clientMessageId": turn.client_message_id,
        "generationJobId": turn.generation_job_id,
        "turnNo": turn.turn_no,
        "attempt": turn.attempt,
        "executionMode": turn.execution_mode,
        "durableTerminalId": turn.durable_terminal_id,
        "durableTerminalTime": turn.durable_terminal_time,
        "canonicalText": turn.canonical_text,
        "requestIds": list(turn.request_ids),
        "generationResult": turn.generation_result,
        "runSnapshot": turn.run_snapshot,
    }


def _has_prior_turns(messages: object) -> bool:
    if not isinstance(messages, list):
        raise RuntimeClientError("INCOMPLETE", "session response has no messages array")
    return any(
        isinstance(message, dict)
        and (message.get("role") == "user" or _positive_turn_number(message.get("turnNo")))
        for message in messages
    )


def _positive_turn_number(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _authored_opening(messages: object) -> str | None:
    assert isinstance(messages, list)
    matches = [
        message.get("text")
        for message in messages
        if isinstance(message, dict)
        and message.get("role") == "character"
        and message.get("turnNo") == 0
        and isinstance(message.get("text"), str)
    ]
    if len(matches) > 1:
        raise RuntimeClientError("INCOMPLETE", "session has multiple authored openings")
    return matches[0] if matches else None


def _redact(value: object, token: str) -> object:
    if isinstance(value, str):
        return value.replace(token, "[REDACTED]") if token else value
    if isinstance(value, dict):
        return {str(key): _redact(item, token) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, token) for item in value]
    if isinstance(value, tuple):
        return [_redact(item, token) for item in value]
    return value


def _execute_case(
    *,
    client: ExternalRuntimeClient,
    case: RuntimeCase,
    manifest,
    evidence_path: Path,
    deadline_monotonic: float,
    token: str,
) -> dict[str, Any]:
    user_id = _case_user_id(manifest.sha256, case.case_id)
    session_key = _stable_id("rqc-eval-session", manifest.sha256, case.case_id, "session")
    run_id: str | None = None
    completed_turns = 0
    error_recorded = False
    try:
        session = client.open_session(
            character_uid=case.character_uid,
            chapter_uid=case.chapter_uid,
            user_id=user_id,
            idempotency_key=session_key,
            meeting_context=case.meeting_context,
            user_display_name=case.user_display_name,
            background=case.background,
            deadline_monotonic=deadline_monotonic,
        )
        run_id = session.body["runId"]
        messages = session.body.get("messages")
        _append_evidence(
            evidence_path,
            _redact(
                {
                    "recordType": "session",
                    "status": "OPENED",
                    "caseId": case.case_id,
                    "runId": run_id,
                    "requestId": session.request_id,
                    "sessionResponse": session.body,
                },
                token,
            ),
        )
        if _has_prior_turns(messages):
            raise RuntimeClientError(
                "FAILED", "runtime resumed an already-used case run; refusing submission"
            )
        opening = _authored_opening(messages)
        if manifest.generate_opening:
            if opening is not None:
                _append_evidence(
                    evidence_path,
                    {
                        "recordType": "opening",
                        "status": "REUSED_AUTHORED",
                        "caseId": case.case_id,
                        "runId": run_id,
                        "turnNo": 0,
                        "canonicalText": opening,
                    },
                )
            else:
                opening_id = _stable_id(
                    "rqc-eval-opening", manifest.sha256, case.case_id, "opening"
                )
                generated = client.submit_opening(
                    run_id=run_id,
                    user_id=user_id,
                    client_message_id=opening_id,
                    deadline_monotonic=deadline_monotonic,
                )
                _append_evidence(
                    evidence_path,
                    _redact(_turn_record(case.case_id, "opening", generated), token),
                )

        for ordinal, user_message in enumerate(case.user_messages, start=1):
            client_message_id = _stable_id(
                "rqc-eval-message", manifest.sha256, case.case_id, ordinal
            )
            try:
                turn = client.submit_message(
                    run_id=run_id,
                    user_id=user_id,
                    client_message_id=client_message_id,
                    user_message=user_message,
                    deadline_monotonic=deadline_monotonic,
                )
            except RuntimeClientError as error:
                _append_evidence(
                    evidence_path,
                    _redact(
                        {
                            "recordType": "turn-error",
                            "status": "INCOMPLETE" if error.kind != "FAILED" else "FAILED",
                            "caseId": case.case_id,
                            "runId": run_id,
                            "clientMessageId": client_message_id,
                            "messageOrdinal": ordinal,
                            "errorKind": error.kind,
                            "error": str(error),
                            "partial": error.partial,
                        },
                        token,
                    ),
                )
                error_recorded = True
                raise
            _append_evidence(
                evidence_path,
                _redact(_turn_record(case.case_id, ordinal, turn), token),
            )
            completed_turns += 1
        return {
            "caseId": case.case_id,
            "status": "COMPLETE",
            "runId": run_id,
            "completedTurns": completed_turns,
        }
    except RuntimeClientError as error:
        if not error_recorded:
            _append_evidence(
                evidence_path,
                _redact(
                    {
                        "recordType": "case-error",
                        "status": "FAILED" if error.kind == "FAILED" else "INCOMPLETE",
                        "caseId": case.case_id,
                        "runId": run_id,
                        "errorKind": error.kind,
                        "error": str(error),
                        "partial": error.partial,
                    },
                    token,
                ),
            )
        return {
            "caseId": case.case_id,
            "status": "FAILED" if error.kind == "FAILED" else "INCOMPLETE",
            "runId": run_id,
            "completedTurns": completed_turns,
            "errorKind": error.kind,
            "error": str(_redact(str(error), token)),
        }


def run_runtime_job(
    *,
    manifest_path: Path,
    output_dir: Path,
    execute: bool,
    environ: Mapping[str, str] | None = None,
    client_factory: ClientFactory | None = None,
) -> dict[str, Any]:
    manifest = load_runtime_manifest(Path(manifest_path))
    output_dir = Path(output_dir)
    plan = _plan(manifest)
    if not execute:
        output_dir.mkdir(parents=True, exist_ok=True)
        _write_or_verify(output_dir / FROZEN_MANIFEST, manifest.canonical_bytes)
        _write_or_verify(output_dir / PLAN, _canonical_json(plan))
        return plan

    _read_reviewed_plan(output_dir, manifest)
    if any((output_dir / name).exists() for name in (START, EVIDENCE, FINAL)):
        raise ValueError("runtime job already started; repeated execute is refused")

    runtime_environ = os.environ if environ is None else environ
    target, timeout_seconds, deadline_seconds = _target_from_environment(runtime_environ)
    started_at = _utc_now()
    start = {
        "artifactType": "runtime-evaluation-input-start",
        "runStatus": "STARTED",
        "startedAt": started_at,
        "manifestSha256": manifest.sha256,
        "target": {
            "baseUrl": target.base_url,
            "isolationAsserted": True,
            "runtimeImageDigest": target.image_digest,
        },
        "timeoutSeconds": timeout_seconds,
        "deadlineSeconds": deadline_seconds,
        "releaseEligible": False,
    }
    _write_exclusive(output_dir / START, start)
    deadline_monotonic = time.monotonic() + deadline_seconds
    factory = client_factory or (
        lambda runtime_target, timeout: ExternalRuntimeClient(
            runtime_target, timeout_seconds=timeout
        )
    )
    client = factory(target, timeout_seconds)
    try:
        case_results = [
            _execute_case(
                client=client,
                case=case,
                manifest=manifest,
                evidence_path=output_dir / EVIDENCE,
                deadline_monotonic=deadline_monotonic,
                token=target.internal_token,
            )
            for case in manifest.cases
        ]
    finally:
        client.close()

    statuses = {result["status"] for result in case_results}
    if statuses == {"COMPLETE"}:
        run_status = "COMPLETE"
    elif "FAILED" in statuses:
        run_status = "FAILED"
    else:
        run_status = "INCOMPLETE"
    report = {
        "artifactType": "runtime-evaluation-input-report",
        "runStatus": run_status,
        "startedAt": started_at,
        "completedAt": _utc_now(),
        "manifestSha256": manifest.sha256,
        "experimentId": manifest.experiment_id,
        "datasetId": manifest.dataset_id,
        "datasetVersion": manifest.dataset_version,
        "target": {
            "baseUrl": target.base_url,
            "isolationAsserted": True,
        },
        "cases": case_results,
        "provenance": {
            "runtimeImageDigest": target.image_digest,
            "runtimeRelease": None,
            "promptHash": None,
            "model": None,
            "verified": False,
        },
        "qualityStatus": None,
        "releaseEligible": False,
    }
    report = _redact(report, target.internal_token)
    assert isinstance(report, dict)
    _write_exclusive(output_dir / FINAL, report)
    return report


__all__ = ["run_runtime_job"]
