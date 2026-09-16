"""OpenAI Responses calls on the operational paths, with the JS retry rule.

Ports two callers:

- ``voice-lab/lib/classification-client.mjs`` ``requestClassification`` — line classification.
  Only the OpenAI branch is ported: the Gemini branch (``chat-request-lib.mjs``) belongs to the
  research tools that Task 7 archives.
- ``voice-lab/lib/script-generation.mjs`` ``requestScriptGeneration`` — the 16-line evaluation
  script.

Request bodies and output validation stay in ``app.domain.voice`` (``classification`` and
``script_generation``); this module only calls, retries and shapes the result.

Retry rule, kept verbatim from the JS: two attempts, no delay. A 429, a 5xx **or any error
without a status** (invalid JSON, a contract breach in the answer) is retried once; every other
4xx is raised immediately.
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any

from app.clients.errors import ClientError
from app.domain.voice._js import coalesce, js_str, truthy
from app.domain.voice.classification import build_classification_request, validate_classification
from app.domain.voice.script_generation import (
    OPENAI_RESPONSES_ENDPOINT,
    build_script_generation_request,
    validate_generated_script,
)

DEFAULT_TIMEOUT_SECONDS = 60.0
MAX_ATTEMPTS = 2

CLIENT_REQUIRED = "OpenAI Responses 클라이언트가 필요합니다."
MISSING_OPENAI_KEY = "--generate-script에는 이 프로세스의 OPENAI_API_KEY가 필요합니다."


class OpenAIClientError(ClientError):
    """OpenAI answered nothing usable (incomplete run, empty output, contract breach)."""


def _field(response: Any, name: str) -> Any:
    if isinstance(response, Mapping):
        return response.get(name)
    return getattr(response, name, None)


def _usage(response: Any) -> Any:
    """``response.usage`` as plain data (the SDK returns a pydantic model)."""

    usage = _field(response, "usage")
    dump = getattr(usage, "model_dump", None)
    return dump() if callable(dump) else usage


def _assert_client(client: Any) -> None:
    responses = getattr(client, "responses", None)
    if not callable(getattr(responses, "create", None)):
        raise OpenAIClientError(CLIENT_REQUIRED)


def _retry_after(error: BaseException, attempt: int) -> bool:
    """``429 || >= 500 || no status`` on the first attempt only."""

    if attempt >= MAX_ATTEMPTS:
        return False
    status = getattr(error, "status", None)
    if not isinstance(status, int) or not status:
        # No HTTP status: an invalid answer. The JS retried those too.
        return True
    return status == 429 or status >= 500


async def _create(client: Any, request: Mapping[str, Any], timeout: float) -> Any:
    return await client.responses.create(**request, timeout=timeout)


def _output_text(response: Any, *, incomplete: str, empty: str) -> str:
    status = _field(response, "status")
    if truthy(status) and status != "completed":
        raise OpenAIClientError(f"{incomplete}: {js_str(status)}")
    text = _field(response, "output_text")
    if not truthy(text):
        raise OpenAIClientError(empty)
    return str(text)


async def request_script_generation(
    *,
    client: Any,
    model: Any,
    brief: Any = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Generate the evaluation script. One paid call (two if the first answer is unusable)."""

    _assert_client(client)
    request = build_script_generation_request(model, brief)
    last_error: BaseException | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = await _create(client, request, timeout)
            text = _output_text(
                response,
                incomplete="OpenAI 대본 생성이 완료되지 않았습니다",
                empty="OpenAI 대본 생성 응답에 output_text가 없습니다.",
            )
            response_id, response_model, usage = (
                _field(response, "id"),
                _field(response, "model"),
                _usage(response),
            )
            return {
                "endpoint": OPENAI_RESPONSES_ENDPOINT,
                # The JS used `||` here: an empty id or model falls back.
                "response_id": response_id if truthy(response_id) else None,
                "model": response_model if truthy(response_model) else model,
                "usage": usage if truthy(usage) else None,
                **validate_generated_script(json.loads(text)),
            }
        except Exception as error:
            last_error = error
            if not _retry_after(error, attempt):
                raise
    raise last_error  # unreachable: the loop either returns or raises


async def request_classification(
    *,
    client: Any,
    model: Any,
    lines: Sequence[Any],
    profiles: Sequence[Mapping[str, Any]],
    allowed_cues: Any = None,
    service_tier: Any = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Classify every line to a voice profile and cues. One paid OpenAI call (two on retry).

    The Gemini branch of the JS client is not ported: it belongs to the archived research tools.
    """

    _assert_client(client)
    request = build_classification_request(lines, profiles, model, service_tier, allowed_cues)
    last_error: BaseException | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = await _create(client, request, timeout)
            text = _output_text(
                response,
                incomplete="OpenAI 분류가 완료되지 않았습니다",
                empty="OpenAI 분류 응답의 output_text가 없습니다.",
            )
            return {
                "endpoint": OPENAI_RESPONSES_ENDPOINT,
                # The JS used `??` here (unlike script generation's `||`).
                "response_id": coalesce(_field(response, "id"), None),
                "model": coalesce(_field(response, "model"), model),
                "usage": coalesce(_usage(response), None),
                "lines": validate_classification(
                    json.loads(text), lines, profiles, allowed_cues
                ),
            }
        except Exception as error:
            last_error = error
            if not _retry_after(error, attempt):
                raise
    raise last_error  # unreachable: the loop either returns or raises
