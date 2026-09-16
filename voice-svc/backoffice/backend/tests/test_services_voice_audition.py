"""Candidate audition: the order of the checks, the merged Fish body and the headers.

No key means 503 before anything is looked up — the screen says exactly that. The request body is
never invented here: it comes from the product API's recipe merged with the target's prosody.
"""

from typing import Any

import pytest

from app.api.errors import ApiError
from app.clients.fish import MISSING_KEY_AUDITION
from app.services.voice_audition import VoiceAudition
from tests.route_fakes import BASELINE_ID, MODEL_ID, VOICE_ID, CallLog, FakeSpeech, Stub

KEY = "fish-key-FAKE"
RECIPE = {
    "recipe_version": "2026-08-21.1",
    "endpoint": "https://api.fish.audio/v1/tts",
    "model": "s2.1-pro-free",
    "request": {"format": "mp3", "normalize": True, "prosody": {"volume": 0}},
    "evaluation_defaults": {"temperature": 0.3, "top_p": 0.4},
}
EMOTION_TARGET = {
    "voice_id": VOICE_ID,
    "kind": "emotion_model",
    "emotion_model_id": MODEL_ID,
    "provider_reference_id": "ref-m",
    "prosody": {"speed": 0.95},
}
BASELINE_TARGET = {
    "voice_id": VOICE_ID,
    "kind": "baseline",
    "baseline_id": BASELINE_ID,
    "provider_reference_id": "ref-b",
    "prosody": {},
}


def recorder(log: CallLog) -> Any:
    """``synthesize`` recorded with its keyword arguments, returning a stream."""

    from tests.route_fakes import Call

    speech = FakeSpeech(b"ID3")

    async def synthesize(**kwargs: Any) -> Any:
        log.calls.append(Call("synthesize", (), kwargs))
        return speech

    return synthesize


def service(
    log: CallLog,
    *,
    api_key: str | None = KEY,
    target: Any = EMOTION_TARGET,
    recipe: Any = RECIPE,
) -> VoiceAudition:
    return VoiceAudition(
        Stub(log, "ledger", audition_target=target),
        Stub(log, "voice_svc", recipe=recipe),
        api_key=api_key,
        synthesize=recorder(log),
    )


# ── construction ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("ledger", "voice_svc"), [(None, object()), (object(), None)])
def test_both_collaborators_are_required(ledger: Any, voice_svc: Any) -> None:
    with pytest.raises(ValueError, match="requires ledger and voice_svc"):
        VoiceAudition(ledger, voice_svc)


@pytest.mark.parametrize(("api_key", "enabled"), [(KEY, True), (None, False), ("", False)])
def test_enabled_reflects_the_key(api_key: str | None, enabled: bool) -> None:
    assert service(CallLog(), api_key=api_key).enabled is enabled


# ── happy paths ──────────────────────────────────────────────────────────────


async def test_a_candidate_take_merges_the_prosody_and_attributes_the_model() -> None:
    log = CallLog()
    result = await service(log).speak(VOICE_ID, {"text": "안녕", "emotion_model_id": MODEL_ID})

    assert log.names == ["ledger.audition_target", "voice_svc.recipe", "synthesize"]
    assert log.args("ledger.audition_target")[1] == {
        "baseline_id": None,
        "emotion_model_id": MODEL_ID,
    }
    sent = log.calls[-1].kwargs
    assert sent["api_key"] == KEY
    assert sent["endpoint"] == RECIPE["endpoint"]
    assert sent["model"] == RECIPE["model"]
    assert sent["request"] == {
        "format": "mp3",
        "normalize": True,
        # Recipe prosody merged with the emotion's, the call winning key by key.
        "prosody": {"volume": 0, "speed": 0.95},
        "text": "안녕",
        "reference_id": "ref-m",
        "temperature": 0.3,
        "top_p": 0.4,
    }
    assert result.content_type == "audio/mpeg"
    assert result.headers == {
        "x-voice-id": VOICE_ID,
        "x-tts-reference-id": "ref-m",
        "x-recipe-version": "2026-08-21.1",
        "x-emotion-model-id": MODEL_ID,
    }


async def test_a_baseline_take_uses_the_baseline_header_and_the_body_sampling() -> None:
    log = CallLog()
    body = {"text": "안녕", "baseline_id": BASELINE_ID, "temperature": 0.8, "top_p": 0.5}
    result = await service(log, target=BASELINE_TARGET).speak(VOICE_ID, body)

    sent = log.calls[-1].kwargs["request"]
    assert (sent["temperature"], sent["top_p"]) == (0.8, 0.5)
    assert sent["prosody"] == {"volume": 0}
    assert result.headers["x-baseline-id"] == BASELINE_ID
    assert "x-emotion-model-id" not in result.headers


async def test_a_recipe_without_a_version_sends_an_empty_header() -> None:
    log = CallLog()
    recipe = {key: value for key, value in RECIPE.items() if key != "recipe_version"}
    result = await service(log, recipe=recipe).speak(VOICE_ID, {"text": "x"})
    assert result.headers["x-recipe-version"] == ""


# ── refusals ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("body", [{"text": "x", "baseline_id": "b"}, {"emotion_model_id": "m"}])
async def test_without_a_key_nothing_is_looked_up(body: dict[str, Any]) -> None:
    log = CallLog()
    with pytest.raises(ApiError) as raised:
        await service(log, api_key=None).speak(VOICE_ID, body)

    assert (raised.value.status, raised.value.message) == (503, MISSING_KEY_AUDITION)
    assert log.calls == []


@pytest.mark.parametrize("body", [{"text": " "}, {"text": ""}, {}, None, {"text": 5}])
async def test_a_missing_text_is_400_before_the_lookup(body: Any) -> None:
    log = CallLog()
    with pytest.raises(ApiError) as raised:
        await service(log).speak(VOICE_ID, body)

    assert (raised.value.status, raised.value.message) == (400, "text is required")
    assert log.calls == []


async def test_a_target_outside_this_voice_is_404() -> None:
    log = CallLog()
    with pytest.raises(ApiError) as raised:
        await service(log, target=None).speak(VOICE_ID, {"text": "x", "baseline_id": "b"})

    assert raised.value.status == 404
    assert raised.value.message == "audition target not found in this voice"
    assert log.names == ["ledger.audition_target"]


async def test_a_recipe_that_cannot_be_fetched_is_502() -> None:
    log = CallLog()
    from app.clients.voice_svc import VoiceSvcError

    failing = service(log, recipe=VoiceSvcError("connect ECONNREFUSED", status=502))
    with pytest.raises(ApiError) as raised:
        await failing.speak(VOICE_ID, {"text": "x"})

    assert raised.value.status == 502
    assert raised.value.message == "TTS 레시피를 받지 못했습니다: connect ECONNREFUSED"
    assert not log.called("synthesize")


async def test_an_incomplete_recipe_is_400_and_no_request_is_invented() -> None:
    log = CallLog()
    with pytest.raises(ApiError) as raised:
        await service(log, recipe={"model": "m"}).speak(VOICE_ID, {"text": "x"})

    assert raised.value.status == 400
    assert "레시피가 불완전합니다" in raised.value.message
    assert not log.called("synthesize")
