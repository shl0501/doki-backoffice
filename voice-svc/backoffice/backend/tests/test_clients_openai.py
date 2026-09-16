"""OpenAI Responses clients: request bodies, result shape and the two-attempt retry rule.

The OpenAI SDK is never constructed here — a stub with the same ``responses.create`` surface
stands in, so no key is needed and nothing is billed.
"""

import json
from typing import Any

import pytest

from app.clients.openai_client import (
    CLIENT_REQUIRED,
    OpenAIClientError,
    request_classification,
    request_script_generation,
)
from app.domain.voice.classification import EMOTION_ALLOWLIST
from app.domain.voice.script_generation import (
    OPENAI_RESPONSES_ENDPOINT,
    SCRIPT_EMOTION_TARGETS,
)

MODEL = "gpt-5.6-luna"
VALID_SCRIPT = {
    "title": "마지막 통화",
    "summary": "한 통화 안에서 다양한 감정이 이어지는 장면",
    "lines": [
        {"index": index, "intended_emotion": emotion, "text": f"테스트 대사 {index + 1}."}
        for index, emotion in enumerate(SCRIPT_EMOTION_TARGETS)
    ],
}

PROFILES = [{"id": "neutral", "display_name": "기본"}, {"id": "sad", "display_name": "슬픔"}]
LINES = [{"index": 0, "text": "안녕."}, {"index": 1, "text": "괜찮아?"}]
ALLOWED_CUES = ["soft", "whisper"]
VALID_CLASSIFICATION = {
    "lines": [
        {
            "index": 0,
            "profile_id": "neutral",
            "primary_emotion": "neutral",
            "intensity": "low",
            "cues": ["soft"],
            "reason": "인사",
        },
        {
            "index": 1,
            "profile_id": "sad",
            "primary_emotion": "lonely",
            "intensity": "medium",
            "cues": ["whisper"],
            "reason": "걱정",
        },
    ]
}


class StubResponse:
    def __init__(self, **fields: Any) -> None:
        self.id = fields.get("id")
        self.status = fields.get("status")
        self.model = fields.get("model")
        self.output_text = fields.get("output_text")
        self.usage = fields.get("usage")


class StubResponses:
    def __init__(self, replies: list[Any]) -> None:
        self._replies = replies
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        reply = self._replies.pop(0) if len(self._replies) > 1 else self._replies[0]
        if isinstance(reply, BaseException):
            raise reply
        return reply


class StubOpenAI:
    def __init__(self, *replies: Any) -> None:
        self.responses = StubResponses(list(replies))

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.responses.calls


def http_error(message: str, status: int) -> Exception:
    error = RuntimeError(message)
    error.status = status  # type: ignore[attr-defined]
    return error


def script_response(**fields: Any) -> StubResponse:
    fields.setdefault("output_text", json.dumps(VALID_SCRIPT, ensure_ascii=False))
    return StubResponse(**fields)


# ----- script generation ----------------------------------------------------------------------


async def test_script_generation_sends_the_domain_request_and_shapes_the_result() -> None:
    client = StubOpenAI(
        script_response(
            id="generated-1",
            status="completed",
            model=MODEL,
            usage={"input_tokens": 20, "output_tokens": 40},
        )
    )
    result = await request_script_generation(client=client, model=MODEL, brief="친밀한 통화 장면")

    assert result["endpoint"] == OPENAI_RESPONSES_ENDPOINT
    assert result["response_id"] == "generated-1"
    assert result["model"] == MODEL
    assert result["usage"] == {"input_tokens": 20, "output_tokens": 40}
    assert result["title"] == "마지막 통화"
    assert [line["intended_emotion"] for line in result["lines"]] == SCRIPT_EMOTION_TARGETS

    call = client.calls[0]
    assert call["model"] == MODEL
    assert call["store"] is False
    assert call["timeout"] == 60.0
    assert json.loads(call["input"])["brief"] == "친밀한 통화 장면"
    assert call["text"]["format"]["name"] == "fish_tts_generated_script"


async def test_script_generation_falls_back_when_id_model_and_usage_are_missing() -> None:
    client = StubOpenAI(script_response())
    result = await request_script_generation(client=client, model=MODEL)
    assert result["response_id"] is None
    assert result["model"] == MODEL
    assert result["usage"] is None
    assert len(client.calls) == 1


async def test_script_generation_retries_an_unusable_answer_once() -> None:
    client = StubOpenAI(StubResponse(status="completed", output_text="not-json"), script_response())
    result = await request_script_generation(client=client, model=MODEL)
    assert result["title"] == "마지막 통화"
    assert len(client.calls) == 2


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (
            StubResponse(status="incomplete", output_text="{}"),
            "OpenAI 대본 생성이 완료되지 않았습니다: incomplete",
        ),
        (
            StubResponse(status="completed", output_text=""),
            "OpenAI 대본 생성 응답에 output_text가 없습니다.",
        ),
    ],
)
async def test_script_generation_gives_up_after_two_unusable_answers(
    reply: Any, message: str
) -> None:
    client = StubOpenAI(reply)
    with pytest.raises(OpenAIClientError) as raised:
        await request_script_generation(client=client, model=MODEL)
    assert raised.value.message == message
    assert len(client.calls) == 2


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_script_generation_retries_transient_http_failures(status: int) -> None:
    client = StubOpenAI(http_error("boom", status), script_response())
    assert await request_script_generation(client=client, model=MODEL)
    assert len(client.calls) == 2


@pytest.mark.parametrize("status", [400, 401, 404, 422])
async def test_script_generation_does_not_retry_a_request_error(status: int) -> None:
    client = StubOpenAI(http_error("bad request", status))
    with pytest.raises(RuntimeError, match="bad request"):
        await request_script_generation(client=client, model=MODEL)
    assert len(client.calls) == 1


async def test_script_generation_gives_up_after_two_http_failures() -> None:
    client = StubOpenAI(http_error("server", 500))
    with pytest.raises(RuntimeError, match="server"):
        await request_script_generation(client=client, model=MODEL)
    assert len(client.calls) == 2


@pytest.mark.parametrize("client", [None, object(), StubResponse()])
async def test_script_generation_requires_a_responses_client(client: Any) -> None:
    with pytest.raises(OpenAIClientError) as raised:
        await request_script_generation(client=client, model=MODEL)
    assert raised.value.message == CLIENT_REQUIRED


# ----- classification --------------------------------------------------------------------------


def classification_response(**fields: Any) -> StubResponse:
    fields.setdefault("output_text", json.dumps(VALID_CLASSIFICATION, ensure_ascii=False))
    return StubResponse(**fields)


async def classify(client: Any, **kwargs: Any) -> Any:
    return await request_classification(
        client=client,
        model=MODEL,
        lines=LINES,
        profiles=PROFILES,
        allowed_cues=ALLOWED_CUES,
        **kwargs,
    )


async def test_classification_validates_the_answer_against_the_script() -> None:
    client = StubOpenAI(
        classification_response(id="resp-1", status="completed", model=MODEL, usage={"total": 1})
    )
    result = await classify(client)

    assert result["endpoint"] == OPENAI_RESPONSES_ENDPOINT
    assert result["response_id"] == "resp-1"
    assert result["usage"] == {"total": 1}
    assert [line["selected_profile_id"] for line in result["lines"]] == ["neutral", "sad"]
    assert result["lines"][0]["annotated_text"] == "[soft] 안녕."
    assert result["lines"][0]["primary_emotion"] in EMOTION_ALLOWLIST

    call = client.calls[0]
    assert call["model"] == MODEL
    assert "service_tier" not in call
    assert call["text"]["format"]["name"] == "fish_tts_emotion_routing"
    assert call["timeout"] == 60.0


async def test_classification_passes_the_service_tier_and_timeout() -> None:
    client = StubOpenAI(classification_response())
    await classify(client, service_tier="flex", timeout=12.0)
    assert client.calls[0]["service_tier"] == "flex"
    assert client.calls[0]["timeout"] == 12.0


async def test_classification_keeps_null_id_and_usage() -> None:
    client = StubOpenAI(classification_response())
    result = await classify(client)
    assert result["response_id"] is None
    assert result["usage"] is None
    assert result["model"] == MODEL


async def test_classification_retries_an_unusable_answer_then_succeeds() -> None:
    client = StubOpenAI(
        StubResponse(status="completed", output_text='{"lines": []}'), classification_response()
    )
    assert await classify(client)
    assert len(client.calls) == 2


async def test_classification_reports_an_incomplete_run() -> None:
    client = StubOpenAI(StubResponse(status="failed", output_text="{}"))
    with pytest.raises(OpenAIClientError) as raised:
        await classify(client)
    assert raised.value.message == "OpenAI 분류가 완료되지 않았습니다: failed"
    assert len(client.calls) == 2


async def test_classification_reports_an_empty_output() -> None:
    client = StubOpenAI(StubResponse(status="completed"))
    with pytest.raises(OpenAIClientError) as raised:
        await classify(client)
    assert raised.value.message == "OpenAI 분류 응답의 output_text가 없습니다."


@pytest.mark.parametrize(("status", "expected_calls"), [(429, 2), (500, 2), (400, 1), (401, 1)])
async def test_classification_retry_rule(status: int, expected_calls: int) -> None:
    client = StubOpenAI(http_error("boom", status))
    with pytest.raises(RuntimeError):
        await classify(client)
    assert len(client.calls) == expected_calls


async def test_classification_requires_a_responses_client() -> None:
    with pytest.raises(OpenAIClientError) as raised:
        await classify(None)
    assert raised.value.message == CLIENT_REQUIRED
