from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from relationship_quest_eval.runtime_client import (
    ExternalRuntimeClient,
    RuntimeClientError,
    RuntimeTarget,
)


def _sse(event: str, data: dict[str, object], event_id: int | None = None) -> str:
    prefix = f"id: {event_id}\n" if event_id is not None else ""
    return f"{prefix}event: {event}\ndata: {json.dumps(data)}\n\n"


def _target() -> RuntimeTarget:
    return RuntimeTarget(
        base_url="https://isolated.example.test",
        internal_token="top-secret-token",
        isolation_asserted=True,
        image_digest="sha256:declared-only",
    )


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> ExternalRuntimeClient:
    return ExternalRuntimeClient(
        _target(),
        timeout_seconds=3,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def _ready_result() -> dict[str, object]:
    return {
        "runId": "run-1",
        "clientMessageId": "msg-1",
        "generationJobId": "job-1",
        "turnNo": 1,
        "attempt": 1,
        "executionMode": "inline",
        "status": "ready",
        "userMessage": "hello",
        "terminal": {
            "eventId": 9,
            "eventType": "output_ready",
            "occurredAt": "2026-09-08T01:02:03+00:00",
            "data": {"attempt": 1, "turnNo": 1, "segments": ["misleading", "segments"]},
        },
    }


def test_submit_message_uses_committed_run_text_with_exact_whitespace() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST":
            body = (
                _sse(
                    "accepted",
                    {
                        "runId": "run-1",
                        "generationJobId": "job-1",
                        "turnNo": 1,
                        "attempt": 1,
                        "executionMode": "inline",
                    },
                    1,
                )
                + _sse("draft_delta", {"text": "wrong draft"})
                + _sse(
                    "output_ready",
                    {
                        "runId": "run-1",
                        "generationJobId": "job-1",
                        "turnNo": 1,
                        "attempt": 1,
                        "segments": ["wrong ", "reconstruction"],
                    },
                    9,
                )
            )
            return httpx.Response(
                200,
                text=body,
                headers={"content-type": "text/event-stream", "x-request-id": "req-post"},
            )
        if request.url.path.endswith("/generation"):
            return httpx.Response(200, json=_ready_result(), headers={"x-request-id": "req-gen"})
        return httpx.Response(
            200,
            json={
                "runId": "run-1",
                "messages": [
                    {"turnNo": 1, "role": "user", "text": "hello"},
                    {"turnNo": 1, "role": "character", "text": "  exact\ncommitted text  "},
                    {"turnNo": 2, "role": "character", "text": "misleading last"},
                ],
            },
            headers={"x-request-id": "req-run"},
        )

    result = _client(handler).submit_message(
        run_id="run-1", user_id="eval-user", client_message_id="msg-1", user_message="hello"
    )

    assert result.canonical_text == "  exact\ncommitted text  "
    assert result.generation_job_id == "job-1"
    assert result.turn_no == 1
    assert result.attempt == 1
    assert result.execution_mode == "inline"
    assert result.durable_terminal_id == 9
    assert result.request_ids == ("req-post", "req-gen", "req-run")
    assert requests[0].headers["x-rqc-internal-token"] == "top-secret-token"
    assert requests[0].headers["x-user-id"] == "eval-user"
    assert len(requests) == 3


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda result: result.update({"runId": "other-run"}), "runId mismatch"),
        (
            lambda result: result.update({"generationJobId": "other-job"}),
            "generationJobId mismatch",
        ),
        (
            lambda result: result.update({"clientMessageId": "other-message"}),
            "clientMessageId mismatch",
        ),
        (lambda result: result.update({"turnNo": 2}), "turnNo mismatch"),
    ],
)
def test_submit_message_rejects_generation_identity_mismatch(mutate, message: str) -> None:
    generation = _ready_result()
    mutate(generation)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(
                200,
                text=_sse(
                    "accepted",
                    {"runId": "run-1", "generationJobId": "job-1", "turnNo": 1},
                    1,
                )
                + _sse(
                    "output_ready",
                    {"runId": "run-1", "generationJobId": "job-1", "turnNo": 1},
                    9,
                ),
                headers={"content-type": "text/event-stream"},
            )
        if request.url.path.endswith("/generation"):
            return httpx.Response(200, json=generation)
        raise AssertionError("run snapshot must not be read after mismatch")

    with pytest.raises(RuntimeClientError, match=message):
        _client(handler).submit_message(
            run_id="run-1",
            user_id="eval-user",
            client_message_id="msg-1",
            user_message="hello",
        )


def test_submit_message_reports_failed_terminal_without_reading_run() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.method == "POST":
            return httpx.Response(
                200,
                text=_sse(
                    "accepted",
                    {"runId": "run-1", "generationJobId": "job-1", "turnNo": 1},
                    1,
                )
                + _sse(
                    "failed",
                    {
                        "runId": "run-1",
                        "generationJobId": "job-1",
                        "turnNo": 1,
                        "errorCode": "TEXT_GENERATION_FAILED",
                    },
                    8,
                ),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(
            200,
            json={
                **_ready_result(),
                "status": "failed",
                "terminal": {
                    "eventId": 8,
                    "eventType": "failed",
                    "occurredAt": "2026-09-08T01:02:03+00:00",
                    "data": {"errorCode": "TEXT_GENERATION_FAILED", "retryable": False},
                },
            },
        )

    with pytest.raises(RuntimeClientError, match="TEXT_GENERATION_FAILED") as captured:
        _client(handler).submit_message(
            run_id="run-1",
            user_id="eval-user",
            client_message_id="msg-1",
            user_message="hello",
        )

    assert captured.value.kind == "FAILED"
    assert paths == [
        "/v1/runs/run-1/messages:stream",
        "/v1/runs/run-1/messages/msg-1/generation",
    ]


def test_submit_message_rejects_stream_without_terminal() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            text=_sse(
                "accepted",
                {"runId": "run-1", "generationJobId": "job-1", "turnNo": 1},
                1,
            ),
            headers={"content-type": "text/event-stream"},
        )

    with pytest.raises(RuntimeClientError, match="ended before a terminal") as captured:
        _client(handler).submit_message(
            run_id="run-1",
            user_id="eval-user",
            client_message_id="msg-1",
            user_message="hello",
        )

    assert captured.value.kind == "INCOMPLETE"
    assert calls == 1


def test_submit_message_does_not_retry_timeout_or_expose_token() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("socket timed out", request=request)

    with pytest.raises(RuntimeClientError) as captured:
        _client(handler).submit_message(
            run_id="run-1",
            user_id="eval-user",
            client_message_id="msg-1",
            user_message="hello",
        )

    assert captured.value.kind == "TIMEOUT"
    assert calls == 1
    assert "top-secret-token" not in str(captured.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://user:password@isolated.example.test",
        "https://isolated.example.test/path?token=secret",
        "https://isolated.example.test/path#fragment",
        "ftp://isolated.example.test",
    ],
)
def test_runtime_target_rejects_unsafe_base_url(url: str) -> None:
    with pytest.raises(ValueError):
        RuntimeTarget(url, "token", True)


def test_runtime_target_requires_explicit_isolation_assertion() -> None:
    with pytest.raises(ValueError, match="isolated"):
        RuntimeTarget("https://isolated.example.test", "token", False)
