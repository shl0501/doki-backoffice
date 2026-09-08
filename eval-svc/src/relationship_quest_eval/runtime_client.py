"""HTTP-only adapter for the published Relationship Quest runtime boundary."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

MAX_STREAM_BYTES = 2_000_000
MAX_STREAM_FRAMES = 10_000


class RuntimeClientError(RuntimeError):
    def __init__(self, kind: str, message: str, *, partial: dict[str, Any] | None = None):
        super().__init__(message)
        self.kind = kind
        self.partial = dict(partial or {})


@dataclass(frozen=True)
class RuntimeTarget:
    base_url: str
    internal_token: str = field(repr=False)
    isolation_asserted: bool = False
    image_digest: str | None = None

    def __post_init__(self) -> None:
        parsed = urlsplit(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("runtime base URL must be an absolute HTTP(S) URL")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("runtime base URL must not contain credentials")
        if parsed.query or parsed.fragment:
            raise ValueError("runtime base URL must not contain a query or fragment")
        if not self.internal_token:
            raise ValueError("runtime internal token is required")
        if not self.isolation_asserted:
            raise ValueError("runtime target must be explicitly asserted isolated")
        object.__setattr__(self, "base_url", self.base_url.rstrip("/"))


@dataclass(frozen=True)
class HttpPayload:
    body: dict[str, Any]
    request_id: str | None


@dataclass(frozen=True)
class CommittedTurn:
    run_id: str
    client_message_id: str
    generation_job_id: str
    turn_no: int
    attempt: int
    execution_mode: str
    durable_terminal_id: int | str
    durable_terminal_time: str
    canonical_text: str
    request_ids: tuple[str | None, ...]
    generation_result: dict[str, Any]
    run_snapshot: dict[str, Any]


@dataclass(frozen=True)
class _StreamTerminal:
    job_id: str
    turn_no: int
    event_type: str
    event_id: int | str | None
    request_id: str | None


class ExternalRuntimeClient:
    """Single-attempt client; transport/provider retries are never initiated here."""

    def __init__(
        self,
        target: RuntimeTarget,
        *,
        timeout_seconds: float,
        http_client: httpx.Client | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.target = target
        self.timeout_seconds = timeout_seconds
        self._client = http_client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = http_client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> ExternalRuntimeClient:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _headers(self, user_id: str, **extra: str) -> dict[str, str]:
        return {
            "X-User-Id": user_id,
            "X-RQC-Internal-Token": self.target.internal_token,
            **extra,
        }

    def _check_deadline(self, deadline_monotonic: float | None) -> None:
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            raise RuntimeClientError("TIMEOUT", "runtime job deadline expired")

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        user_id: str,
        deadline_monotonic: float | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpPayload:
        self._check_deadline(deadline_monotonic)
        try:
            response = self._client.request(
                method,
                self.target.base_url + path,
                headers=self._headers(user_id, **(headers or {})),
                json=json_body,
                timeout=self.timeout_seconds,
            )
        except httpx.TimeoutException as error:
            raise RuntimeClientError("TIMEOUT", "runtime HTTP request timed out") from error
        except httpx.RequestError as error:
            raise RuntimeClientError("FAILED", "runtime HTTP request failed") from error
        request_id = response.headers.get("x-request-id")
        if not response.is_success:
            code = _response_error_code(response)
            suffix = f" ({code})" if code else ""
            raise RuntimeClientError(
                "FAILED",
                f"runtime HTTP {response.status_code}{suffix}",
                partial={"requestId": request_id, "httpStatus": response.status_code},
            )
        try:
            body = response.json()
        except (json.JSONDecodeError, ValueError) as error:
            raise RuntimeClientError("INCOMPLETE", "runtime returned malformed JSON") from error
        if not isinstance(body, dict):
            raise RuntimeClientError("INCOMPLETE", "runtime JSON response must be an object")
        return HttpPayload(body=body, request_id=request_id)

    def open_session(
        self,
        *,
        character_uid: str,
        chapter_uid: str,
        user_id: str,
        idempotency_key: str,
        meeting_context: str | None,
        user_display_name: str | None,
        background: str | None,
        deadline_monotonic: float | None = None,
    ) -> HttpPayload:
        body = {
            key: value
            for key, value in {
                "meetingContext": meeting_context,
                "userDisplayName": user_display_name,
                "background": background,
            }.items()
            if value is not None
        }
        result = self._request_json(
            "POST",
            f"/v1/me/characters/{quote(character_uid, safe='')}/chapters/"
            f"{quote(chapter_uid, safe='')}/session",
            user_id=user_id,
            deadline_monotonic=deadline_monotonic,
            json_body=body,
            headers={"Idempotency-Key": idempotency_key},
        )
        if not isinstance(result.body.get("runId"), str) or not result.body["runId"]:
            raise RuntimeClientError("INCOMPLETE", "session response has no runId")
        return result

    def submit_message(
        self,
        *,
        run_id: str,
        user_id: str,
        client_message_id: str,
        user_message: str,
        deadline_monotonic: float | None = None,
    ) -> CommittedTurn:
        terminal = self._submit_stream(
            f"/v1/runs/{quote(run_id, safe='')}/messages:stream",
            user_id=user_id,
            body={"userMessage": user_message, "clientMessageId": client_message_id},
            expected_run_id=run_id,
            deadline_monotonic=deadline_monotonic,
            accepted_required=True,
        )
        return self._resolve_committed_turn(
            run_id=run_id,
            user_id=user_id,
            client_message_id=client_message_id,
            terminal=terminal,
            deadline_monotonic=deadline_monotonic,
        )

    def submit_opening(
        self,
        *,
        run_id: str,
        user_id: str,
        client_message_id: str,
        deadline_monotonic: float | None = None,
    ) -> CommittedTurn:
        terminal = self._submit_stream(
            f"/v1/runs/{quote(run_id, safe='')}/opening:stream",
            user_id=user_id,
            body={"clientMessageId": client_message_id},
            expected_run_id=run_id,
            deadline_monotonic=deadline_monotonic,
            accepted_required=False,
        )
        return self._resolve_committed_turn(
            run_id=run_id,
            user_id=user_id,
            client_message_id=client_message_id,
            terminal=terminal,
            deadline_monotonic=deadline_monotonic,
        )

    def _submit_stream(
        self,
        path: str,
        *,
        user_id: str,
        body: dict[str, Any],
        expected_run_id: str,
        deadline_monotonic: float | None,
        accepted_required: bool,
    ) -> _StreamTerminal:
        self._check_deadline(deadline_monotonic)
        request_id: str | None = None
        try:
            with self._client.stream(
                "POST",
                self.target.base_url + path,
                headers=self._headers(user_id, Accept="text/event-stream"),
                json=body,
                timeout=self.timeout_seconds,
            ) as response:
                request_id = response.headers.get("x-request-id")
                if not response.is_success:
                    code = _response_error_code(response)
                    suffix = f" ({code})" if code else ""
                    raise RuntimeClientError(
                        "FAILED",
                        f"runtime HTTP {response.status_code}{suffix}",
                        partial={"requestId": request_id, "httpStatus": response.status_code},
                    )
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    raise RuntimeClientError(
                        "INCOMPLETE", "runtime stream response is not text/event-stream"
                    )
                frames = _read_sse_frames(response, deadline_monotonic)
        except httpx.TimeoutException as error:
            raise RuntimeClientError(
                "TIMEOUT", "runtime HTTP stream timed out", partial={"requestId": request_id}
            ) from error
        except httpx.RequestError as error:
            raise RuntimeClientError(
                "FAILED", "runtime HTTP stream failed", partial={"requestId": request_id}
            ) from error

        accepted: tuple[str, int] | None = None
        terminal: _StreamTerminal | None = None
        for event_type, event_id, data in frames:
            if event_type == "accepted":
                accepted = _frame_identity(data, expected_run_id, "accepted")
            elif event_type in {"output_ready", "failed"}:
                job_id, turn_no = _frame_identity(data, expected_run_id, event_type)
                if accepted is not None and (job_id, turn_no) != accepted:
                    raise RuntimeClientError(
                        "INCOMPLETE", f"{event_type} generation identity mismatch"
                    )
                terminal = _StreamTerminal(
                    job_id=job_id,
                    turn_no=turn_no,
                    event_type=event_type,
                    event_id=event_id,
                    request_id=request_id,
                )
                break
        if accepted_required and accepted is None:
            raise RuntimeClientError("INCOMPLETE", "runtime stream has no accepted event")
        if terminal is None:
            raise RuntimeClientError(
                "INCOMPLETE",
                "runtime stream ended before a terminal event",
                partial={"requestId": request_id},
            )
        return terminal

    def _resolve_committed_turn(
        self,
        *,
        run_id: str,
        user_id: str,
        client_message_id: str,
        terminal: _StreamTerminal,
        deadline_monotonic: float | None,
    ) -> CommittedTurn:
        generation = self._request_json(
            "GET",
            f"/v1/runs/{quote(run_id, safe='')}/messages/"
            f"{quote(client_message_id, safe='')}/generation",
            user_id=user_id,
            deadline_monotonic=deadline_monotonic,
        )
        body = generation.body
        _require_equal(body, "runId", run_id)
        _require_equal(body, "clientMessageId", client_message_id)
        _require_equal(body, "generationJobId", terminal.job_id)
        _require_equal(body, "turnNo", terminal.turn_no)
        status = body.get("status")
        terminal_body = body.get("terminal")
        if not isinstance(terminal_body, dict):
            raise RuntimeClientError("INCOMPLETE", "generation result has no durable terminal")
        if terminal_body.get("eventType") != terminal.event_type:
            raise RuntimeClientError("INCOMPLETE", "generation terminal event mismatch")
        if terminal.event_id is not None and terminal_body.get("eventId") != terminal.event_id:
            raise RuntimeClientError("INCOMPLETE", "generation terminal eventId mismatch")
        if status == "failed" or terminal.event_type == "failed":
            data = terminal_body.get("data")
            code = data.get("errorCode") if isinstance(data, dict) else None
            raise RuntimeClientError(
                "FAILED",
                f"runtime generation failed{f' ({code})' if isinstance(code, str) else ''}",
                partial={
                    "requestIds": [terminal.request_id, generation.request_id],
                    "generationResult": body,
                },
            )
        if status != "ready" or terminal.event_type != "output_ready":
            raise RuntimeClientError("INCOMPLETE", "generation result is not durably ready")
        attempt = body.get("attempt")
        execution_mode = body.get("executionMode")
        occurred_at = terminal_body.get("occurredAt")
        durable_id = terminal_body.get("eventId")
        if not isinstance(attempt, int) or attempt < 1:
            raise RuntimeClientError("INCOMPLETE", "generation result has invalid attempt")
        if not isinstance(execution_mode, str) or not execution_mode:
            raise RuntimeClientError("INCOMPLETE", "generation result has no executionMode")
        if not isinstance(occurred_at, str) or not occurred_at:
            raise RuntimeClientError("INCOMPLETE", "generation result has no terminal time")
        if not isinstance(durable_id, (int, str)):
            raise RuntimeClientError("INCOMPLETE", "generation result has no terminal eventId")

        snapshot = self._request_json(
            "GET",
            f"/v1/runs/{quote(run_id, safe='')}",
            user_id=user_id,
            deadline_monotonic=deadline_monotonic,
        )
        _require_equal(snapshot.body, "runId", run_id)
        messages = snapshot.body.get("messages")
        if not isinstance(messages, list):
            raise RuntimeClientError("INCOMPLETE", "run snapshot has no messages array")
        matches = [
            item
            for item in messages
            if isinstance(item, dict)
            and item.get("role") == "character"
            and item.get("turnNo") == terminal.turn_no
            and isinstance(item.get("text"), str)
        ]
        if len(matches) != 1:
            raise RuntimeClientError(
                "INCOMPLETE",
                "run snapshot must contain exactly one matching committed character message",
            )
        return CommittedTurn(
            run_id=run_id,
            client_message_id=client_message_id,
            generation_job_id=terminal.job_id,
            turn_no=terminal.turn_no,
            attempt=attempt,
            execution_mode=execution_mode,
            durable_terminal_id=durable_id,
            durable_terminal_time=occurred_at,
            canonical_text=matches[0]["text"],
            request_ids=(terminal.request_id, generation.request_id, snapshot.request_id),
            generation_result=body,
            run_snapshot=snapshot.body,
        )


def _read_sse_frames(
    response: httpx.Response, deadline_monotonic: float | None
) -> list[tuple[str, int | str | None, dict[str, Any]]]:
    frames: list[tuple[str, int | str | None, dict[str, Any]]] = []
    event_type: str | None = None
    event_id: int | str | None = None
    data_lines: list[str] = []
    byte_count = 0

    def flush() -> None:
        nonlocal event_type, event_id, data_lines
        if event_type is not None:
            try:
                data = json.loads("\n".join(data_lines))
            except json.JSONDecodeError as error:
                raise RuntimeClientError(
                    "INCOMPLETE", "runtime stream has malformed JSON"
                ) from error
            if not isinstance(data, dict):
                raise RuntimeClientError("INCOMPLETE", "runtime stream data must be an object")
            frames.append((event_type, event_id, data))
            if len(frames) > MAX_STREAM_FRAMES:
                raise RuntimeClientError("INCOMPLETE", "runtime stream frame limit exceeded")
        event_type = None
        event_id = None
        data_lines = []

    for line in response.iter_lines():
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            raise RuntimeClientError("TIMEOUT", "runtime job deadline expired during stream")
        byte_count += len(line.encode("utf-8")) + 1
        if byte_count > MAX_STREAM_BYTES:
            raise RuntimeClientError("INCOMPLETE", "runtime stream byte limit exceeded")
        if line == "":
            flush()
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event_type = line[6:].strip()
        elif line.startswith("id:"):
            raw_id = line[3:].strip()
            event_id = int(raw_id) if raw_id.isdigit() else raw_id
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    flush()
    return frames


def _frame_identity(data: dict[str, Any], expected_run_id: str, event: str) -> tuple[str, int]:
    if data.get("runId") != expected_run_id:
        raise RuntimeClientError("INCOMPLETE", f"{event} runId mismatch")
    job_id = data.get("generationJobId")
    turn_no = data.get("turnNo")
    if not isinstance(job_id, str) or not job_id:
        raise RuntimeClientError("INCOMPLETE", f"{event} has no generationJobId")
    if not isinstance(turn_no, int) or turn_no < 0:
        raise RuntimeClientError("INCOMPLETE", f"{event} has invalid turnNo")
    return job_id, turn_no


def _require_equal(body: dict[str, Any], field_name: str, expected: object) -> None:
    if body.get(field_name) != expected:
        raise RuntimeClientError("INCOMPLETE", f"generation {field_name} mismatch")


def _response_error_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(body, dict):
        return None
    detail = body.get("detail")
    if isinstance(detail, dict):
        error = detail.get("error")
        if isinstance(error, dict) and isinstance(error.get("code"), str):
            return error["code"]
    return None


__all__ = [
    "CommittedTurn",
    "ExternalRuntimeClient",
    "HttpPayload",
    "RuntimeClientError",
    "RuntimeTarget",
]
