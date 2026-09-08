from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_eval.runtime_client import CommittedTurn, HttpPayload, RuntimeClientError
from relationship_quest_eval.runtime_job import run_runtime_job


def _write_manifest(path: Path, *, message: str = "hello") -> None:
    path.write_text(
        json.dumps(
            {
                "schemaVersion": "rqc-runtime-experiment-v1",
                "experimentId": "experiment-a",
                "datasetId": "published-set",
                "datasetVersion": "v1",
                "generateOpening": False,
                "cases": [
                    {
                        "caseId": "case-a",
                        "characterUid": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                        "chapterUid": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                        "userMessages": [message],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


class _ForbiddenEnvironment(dict[str, str]):
    def get(self, key: str, default=None):
        raise AssertionError(f"dry run read environment key {key}")


def _environment() -> dict[str, str]:
    return {
        "RQC_EVAL_RUNTIME_BASE_URL": "https://isolated.example.test",
        "RQC_EVAL_RUNTIME_INTERNAL_TOKEN": "secret-token",
        "RQC_EVAL_RUNTIME_ISOLATED": "true",
        "RQC_EVAL_RUNTIME_IMAGE_DIGEST": "sha256:operator-declared",
        "RQC_EVAL_RUNTIME_TIMEOUT_SECONDS": "5",
        "RQC_EVAL_RUNTIME_DEADLINE_SECONDS": "60",
    }


def _turn() -> CommittedTurn:
    return CommittedTurn(
        run_id="run-a",
        client_message_id="msg-stable",
        generation_job_id="job-a",
        turn_no=1,
        attempt=1,
        execution_mode="inline",
        durable_terminal_id=7,
        durable_terminal_time="2026-09-08T00:00:01+00:00",
        canonical_text=" exact final ",
        request_ids=("req-stream", "req-result", "req-run"),
        generation_result={"status": "ready"},
        run_snapshot={"runId": "run-a"},
    )


class _FakeClient:
    def __init__(self, start_marker: Path, *, fail: RuntimeClientError | None = None) -> None:
        self.start_marker = start_marker
        self.fail = fail
        self.client_message_ids: list[str] = []

    def open_session(self, **kwargs) -> HttpPayload:
        assert self.start_marker.is_file(), "start marker must precede the first request"
        return HttpPayload(
            body={"runId": "run-a", "messages": [{"turnNo": 0, "role": "character", "text": "hi"}]},
            request_id="req-session",
        )

    def submit_message(self, **kwargs) -> CommittedTurn:
        self.client_message_ids.append(kwargs["client_message_id"])
        if self.fail is not None:
            raise self.fail
        turn = _turn()
        return CommittedTurn(**{**turn.__dict__, "client_message_id": kwargs["client_message_id"]})

    def submit_opening(self, **kwargs) -> CommittedTurn:
        raise AssertionError("authored opening must be reused")

    def close(self) -> None:
        pass


def test_dry_run_validates_and_freezes_plan_without_environment_or_network(tmp_path: Path) -> None:
    manifest = tmp_path / "input.json"
    output = tmp_path / "run"
    _write_manifest(manifest)

    result = run_runtime_job(
        manifest_path=manifest,
        output_dir=output,
        execute=False,
        environ=_ForbiddenEnvironment(),
        client_factory=lambda *_args: pytest.fail("dry run constructed a network client"),
    )

    assert result["runStatus"] == "DRY_RUN"
    assert result["remoteAccessAttempted"] is False
    assert result["generationSubmissionCap"] == 1
    assert result["releaseEligible"] is False
    assert (output / "frozen-manifest.json").is_file()
    assert (output / "plan.json").is_file()
    assert not (output / "start.json").exists()
    assert not (output / "evidence.jsonl").exists()


def test_reviewed_plan_executes_same_frozen_manifest_and_refuses_repeat(tmp_path: Path) -> None:
    manifest = tmp_path / "input.json"
    output = tmp_path / "run"
    _write_manifest(manifest)
    run_runtime_job(manifest_path=manifest, output_dir=output, execute=False)
    frozen_before = (output / "frozen-manifest.json").read_bytes()
    plan_before = (output / "plan.json").read_bytes()
    fake = _FakeClient(output / "start.json")

    report = run_runtime_job(
        manifest_path=manifest,
        output_dir=output,
        execute=True,
        environ=_environment(),
        client_factory=lambda *_args: fake,
    )

    assert report["runStatus"] == "COMPLETE"
    assert report["releaseEligible"] is False
    assert report["target"] == {
        "baseUrl": "https://isolated.example.test",
        "isolationAsserted": True,
    }
    assert report["provenance"] == {
        "runtimeImageDigest": "sha256:operator-declared",
        "runtimeRelease": None,
        "promptHash": None,
        "model": None,
        "verified": False,
    }
    assert (output / "frozen-manifest.json").read_bytes() == frozen_before
    assert (output / "plan.json").read_bytes() == plan_before
    evidence = [json.loads(line) for line in (output / "evidence.jsonl").read_text().splitlines()]
    turn = next(item for item in evidence if item["recordType"] == "turn")
    assert turn["canonicalText"] == " exact final "
    assert turn["generationJobId"] == "job-a"
    assert turn["durableTerminalId"] == 7
    assert turn["requestIds"] == ["req-stream", "req-result", "req-run"]
    assert "secret-token" not in json.dumps(report)
    assert len(fake.client_message_ids) == 1

    with pytest.raises(ValueError, match="already started"):
        run_runtime_job(
            manifest_path=manifest,
            output_dir=output,
            execute=True,
            environ=_environment(),
            client_factory=lambda *_args: fake,
        )


def test_execute_refuses_manifest_drift_before_reading_credentials(tmp_path: Path) -> None:
    manifest = tmp_path / "input.json"
    output = tmp_path / "run"
    _write_manifest(manifest)
    run_runtime_job(manifest_path=manifest, output_dir=output, execute=False)
    _write_manifest(manifest, message="changed after review")

    with pytest.raises(ValueError, match="drift"):
        run_runtime_job(
            manifest_path=manifest,
            output_dir=output,
            execute=True,
            environ=_ForbiddenEnvironment(),
            client_factory=lambda *_args: pytest.fail("drift constructed client"),
        )

    assert not (output / "start.json").exists()


def test_execute_refuses_non_digest_plan_drift_before_credentials_or_client(
    tmp_path: Path,
) -> None:
    manifest = tmp_path / "input.json"
    output = tmp_path / "run"
    _write_manifest(manifest)
    run_runtime_job(manifest_path=manifest, output_dir=output, execute=False)
    plan_path = output / "plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    plan["unsupportedScope"] = []
    plan_path.write_text(
        json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="plan drift"):
        run_runtime_job(
            manifest_path=manifest,
            output_dir=output,
            execute=True,
            environ=_ForbiddenEnvironment(),
            client_factory=lambda *_args: pytest.fail("plan drift constructed client"),
        )

    assert not (output / "start.json").exists()


def test_timeout_writes_partial_incomplete_evidence_and_final_report(tmp_path: Path) -> None:
    manifest = tmp_path / "input.json"
    output = tmp_path / "run"
    _write_manifest(manifest)
    run_runtime_job(manifest_path=manifest, output_dir=output, execute=False)
    error = RuntimeClientError(
        "TIMEOUT",
        "runtime HTTP stream timed out",
        partial={"requestId": "req-stream", "generationJobId": "job-partial"},
    )

    report = run_runtime_job(
        manifest_path=manifest,
        output_dir=output,
        execute=True,
        environ=_environment(),
        client_factory=lambda *_args: _FakeClient(output / "start.json", fail=error),
    )

    assert report["runStatus"] == "INCOMPLETE"
    assert report["cases"][0]["status"] == "INCOMPLETE"
    evidence = [json.loads(line) for line in (output / "evidence.jsonl").read_text().splitlines()]
    failure = next(item for item in evidence if item["recordType"] == "turn-error")
    assert failure["errorKind"] == "TIMEOUT"
    assert failure["partial"]["generationJobId"] == "job-partial"
    assert "secret-token" not in (output / "final.json").read_text()


def test_execute_rejects_resumed_used_case_before_message_submission(tmp_path: Path) -> None:
    manifest = tmp_path / "input.json"
    output = tmp_path / "run"
    _write_manifest(manifest)
    run_runtime_job(manifest_path=manifest, output_dir=output, execute=False)

    class UsedClient(_FakeClient):
        def open_session(self, **kwargs) -> HttpPayload:
            return HttpPayload(
                body={
                    "runId": "run-a",
                    "messages": [
                        {"turnNo": 1, "role": "user", "text": "prior input"},
                        {"turnNo": 1, "role": "character", "text": "prior output"},
                    ],
                },
                request_id="req-session",
            )

    fake = UsedClient(output / "start.json")
    report = run_runtime_job(
        manifest_path=manifest,
        output_dir=output,
        execute=True,
        environ=_environment(),
        client_factory=lambda *_args: fake,
    )

    assert report["runStatus"] == "FAILED"
    assert "already-used" in report["cases"][0]["error"]
    assert fake.client_message_ids == []


def test_session_failure_preserves_partial_request_evidence(tmp_path: Path) -> None:
    manifest = tmp_path / "input.json"
    output = tmp_path / "run"
    _write_manifest(manifest)
    run_runtime_job(manifest_path=manifest, output_dir=output, execute=False)

    class FailingSessionClient(_FakeClient):
        def open_session(self, **kwargs) -> HttpPayload:
            raise RuntimeClientError(
                "FAILED", "runtime HTTP 423 (CHAPTER_LOCKED)", partial={"requestId": "req-lock"}
            )

    report = run_runtime_job(
        manifest_path=manifest,
        output_dir=output,
        execute=True,
        environ=_environment(),
        client_factory=lambda *_args: FailingSessionClient(output / "start.json"),
    )

    assert report["runStatus"] == "FAILED"
    evidence = [json.loads(line) for line in (output / "evidence.jsonl").read_text().splitlines()]
    assert evidence == [
        {
            "caseId": "case-a",
            "error": "runtime HTTP 423 (CHAPTER_LOCKED)",
            "errorKind": "FAILED",
            "partial": {"requestId": "req-lock"},
            "recordType": "case-error",
            "runId": None,
            "status": "FAILED",
        }
    ]


def test_run_runtime_cli_creates_offline_review_plan(tmp_path: Path, capsys) -> None:
    from relationship_quest_eval.cli import main

    manifest = tmp_path / "input.json"
    output = tmp_path / "run"
    _write_manifest(manifest)

    exit_code = main(["run-runtime", "--manifest", str(manifest), "--output-dir", str(output)])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert payload["runStatus"] == "DRY_RUN"
    assert payload["remoteAccessAttempted"] is False
    assert (output / "plan.json").is_file()
