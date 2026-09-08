from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

CHAT_ROOT_ENV = "RQC_EVAL_CONTRACT_CHAT_ROOT"
CHARACTER_UID = "481c1c0e-d1c8-46c1-bd9c-823660c1e39a"
CHAPTER_UID = "4a0d2292-c644-42ad-852f-97a892854fdd"
TOKEN = "contract-probe-token"


def _probe(command: dict[str, object]) -> dict[str, object]:
    root_raw = os.environ.get(CHAT_ROOT_ENV)
    if not root_raw:
        pytest.skip(f"set {CHAT_ROOT_ENV} to run the cross-repository contract probe")
    root = Path(root_raw).resolve()
    python = root / ".venv/bin/python"
    script = Path(__file__).parent / "fixtures/chat_runtime_probe.py"
    child_env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(root),
        "PYTHONUNBUFFERED": "1",
        "GENERATION_EXECUTION_MODE": "inline",
        "RQC_AUTH_MODE": "trusted-header",
        "RQC_INTERNAL_AUTH_TOKEN": TOKEN,
        "RQC_DATABASE_URL": "",
        "RQC_ENV": "development",
    }
    completed = subprocess.run(
        [str(python), str(script)],
        cwd=root,
        env=child_env,
        input=json.dumps(command, ensure_ascii=False),
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def _headers() -> dict[str, str]:
    return {
        "X-User-Id": "rqc-eval-contract-user",
        "X-RQC-Internal-Token": TOKEN,
    }


def test_real_fastapi_inline_boundary_serializes_durable_committed_turn() -> None:
    assert not any(name.startswith("relationship_quest_chat") for name in sys.modules)
    result = _probe(
        {
            "generatedText": "exact  committed\ntext",
            "requests": [
                {
                    "method": "POST",
                    "path": f"/v1/me/characters/{CHARACTER_UID}/chapters/{CHAPTER_UID}/session",
                    "headers": {**_headers(), "Idempotency-Key": "contract-session"},
                    "body": {},
                },
                {
                    "method": "POST",
                    "path": "/v1/runs/{runId}/messages:stream",
                    "headers": {**_headers(), "Accept": "text/event-stream"},
                    "body": {"userMessage": "hello", "clientMessageId": "contract-message"},
                },
                {
                    "method": "GET",
                    "path": "/v1/runs/{runId}/messages/contract-message/generation",
                    "headers": _headers(),
                },
                {"method": "GET", "path": "/v1/runs/{runId}", "headers": _headers()},
            ],
        }
    )

    responses = result["responses"]
    assert [item["statusCode"] for item in responses] == [200, 200, 200, 200]
    assert "event: accepted" in responses[1]["body"]
    assert "event: output_ready" in responses[1]["body"]
    generation = responses[2]["body"]
    assert generation["status"] == "ready"
    assert generation["clientMessageId"] == "contract-message"
    assert generation["generationJobId"] == result["state"]["generationJobId"]
    assert generation["terminal"]["eventType"] == "output_ready"
    matches = [
        message
        for message in responses[3]["body"]["messages"]
        if message["role"] == "character" and message["turnNo"] == generation["turnNo"]
    ]
    assert [message["text"] for message in matches] == ["exact  committed\ntext"]
    assert not any(name.startswith("relationship_quest_chat") for name in sys.modules)


def test_real_fastapi_boundary_rejects_malformed_and_unauthenticated_requests() -> None:
    result = _probe(
        {
            "requests": [
                {
                    "method": "POST",
                    "path": f"/v1/me/characters/{CHARACTER_UID}/chapters/{CHAPTER_UID}/session",
                    "headers": _headers(),
                    "body": {},
                },
                {
                    "method": "POST",
                    "path": f"/v1/me/characters/{CHARACTER_UID}/chapters/{CHAPTER_UID}/session",
                    "headers": {**_headers(), "Idempotency-Key": "contract-session"},
                    "body": {"meetingContext": "x" * 129},
                },
                {
                    "method": "POST",
                    "path": f"/v1/me/characters/{CHARACTER_UID}/chapters/{CHAPTER_UID}/session",
                    "headers": {"Idempotency-Key": "contract-session"},
                    "body": {},
                },
            ]
        }
    )

    responses = result["responses"]
    assert [item["statusCode"] for item in responses] == [400, 422, 401]
    assert responses[0]["body"]["detail"]["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert responses[2]["body"]["detail"]["error"]["code"] == "AUTHENTICATION_REQUIRED"


def test_checked_in_example_session_body_is_accepted_by_real_fastapi() -> None:
    example_path = Path(__file__).parents[1] / "examples/runtime-experiment-v1.json"
    example = json.loads(example_path.read_text(encoding="utf-8"))
    case = example["cases"][0]
    session_body = {
        key: case[key] for key in ("meetingContext", "userDisplayName", "background") if key in case
    }

    result = _probe(
        {
            "requests": [
                {
                    "method": "POST",
                    "path": (
                        f"/v1/me/characters/{case['characterUid']}/chapters/"
                        f"{case['chapterUid']}/session"
                    ),
                    "headers": {**_headers(), "Idempotency-Key": "checked-example-session"},
                    "body": session_body,
                }
            ]
        }
    )

    response = result["responses"][0]
    assert response["statusCode"] == 200, response["body"]
    assert response["body"]["runId"]
