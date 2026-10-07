"""Fish Audio client: audition streaming, measured TTS, the A/B caller and the model catalogue.

Every call goes through a fake transport — no network, no paid call.
"""

import importlib.util
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.clients.fish import (
    MODEL_ENDPOINT,
    PROBE_NOT_WIRED,
    AbTtsCaller,
    FishError,
    create_ab_tts_caller,
    create_clone_model,
    delete_voice_model,
    guess_mime,
    is_retryable,
    request_audio,
    request_speech,
    request_voice_design,
    search_trained_voices,
    tts_inline_reference,
)
from app.domain.voice.errors import VoiceDomainError
from app.domain.voice.runtime_utils import sha256
from tests.http_fakes import FakeHttp, json_response, text_response

ENDPOINT = "https://api.fish.audio/v1/tts"
DESIGN_ENDPOINT = "https://api.fish.audio/v1/voice-design"
RECIPE = {
    "recipe_version": "2026-08-21.1",
    "endpoint": ENDPOINT,
    "model": "s2.1-pro-free",
    "request": {"format": "mp3", "normalize": True, "prosody": {"volume": 0}},
    "evaluation_defaults": {"temperature": 0.3, "top_p": 0.4},
}
VOICE_SET = {
    "set": "1-ai",
    "baseline_profile_id": "neutral",
    "profiles": [
        {"id": "neutral", "reference_id": "ref-neutral", "model_version_id": "mv-neutral"},
        {"id": "sad", "reference_id": "ref-sad", "prosody": {"speed": 0.95}},
    ],
}


def stream_response(*chunks: bytes, status: int = 200, **kwargs: Any) -> httpx.Response:
    async def body() -> AsyncIterator[bytes]:
        for chunk in chunks:
            yield chunk

    return httpx.Response(status, content=body(), **kwargs)


# ----- request_speech (candidate audition) ---------------------------------------------------


async def test_request_speech_posts_bearer_and_model_and_streams_back() -> None:
    http = FakeHttp(
        stream_response(b"\x09", headers={"content-type": "audio/mpeg"}),
    )
    speech = await request_speech(
        api_key="fish-key-FAKE",
        endpoint=ENDPOINT,
        model="s2.1-pro-free",
        request={"text": "x"},
        client=http.client,
    )
    assert speech.content_type == "audio/mpeg"
    assert b"".join([chunk async for chunk in speech.aiter_bytes()]) == b"\x09"
    await speech.aclose()

    call = http.calls[0]
    assert call.method == "POST"
    assert str(call.url) == ENDPOINT
    assert call.headers["authorization"] == "Bearer fish-key-FAKE"
    assert call.headers["content-type"] == "application/json"
    assert call.headers["model"] == "s2.1-pro-free"
    assert json.loads(call.content) == {"text": "x"}


async def test_request_speech_defaults_the_content_type() -> None:
    http = FakeHttp(stream_response(b"abc"))
    speech = await request_speech(
        api_key="k", endpoint=ENDPOINT, model="m", request={}, client=http.client
    )
    assert speech.content_type == "audio/mpeg"
    await speech.aclose()


async def test_request_speech_without_a_key_is_503_before_any_call() -> None:
    http = FakeHttp(stream_response(b"x"))
    for missing in (None, ""):
        with pytest.raises(FishError) as raised:
            await request_speech(
                api_key=missing, endpoint=ENDPOINT, model="m", request={}, client=http.client
            )
        assert raised.value.status == 503
        assert raised.value.message == "FISH_AUDIO_API_KEY 가 없어 후보를 들을 수 없습니다."
    assert http.calls == []


async def test_request_speech_maps_a_fish_error_to_502() -> None:
    http = FakeHttp(text_response("quota", 429, reason="Too Many"))
    with pytest.raises(FishError) as raised:
        await request_speech(
            api_key="k", endpoint=ENDPOINT, model="m", request={}, client=http.client
        )
    assert raised.value.status == 502
    assert raised.value.upstream_status == 429
    assert raised.value.message == "Fish Audio API 오류 (429 Too Many)\nquota"


async def test_request_speech_rejects_a_body_less_200() -> None:
    http = FakeHttp(httpx.Response(200, headers={"content-length": "0"}))
    with pytest.raises(FishError) as raised:
        await request_speech(
            api_key="k", endpoint=ENDPOINT, model="m", request={}, client=http.client
        )
    assert raised.value.status == 502
    assert raised.value.message == "Fish Audio 응답 본문이 없습니다."


async def test_request_speech_lets_a_transport_failure_through_unchanged() -> None:
    http = FakeHttp(httpx.ConnectError("fetch failed"))
    with pytest.raises(httpx.ConnectError):
        await request_speech(
            api_key="k", endpoint=ENDPOINT, model="m", request={}, client=http.client
        )


# ----- request_audio (measured TTS) ----------------------------------------------------------


async def test_request_audio_writes_the_file_and_measures_latency(tmp_path: Path) -> None:
    http = FakeHttp(stream_response(b"ab", b"", b"cd", headers={"content-type": "audio/mpeg"}))
    ticks = iter([0.0, 0.01, 0.02, 0.05])
    output = tmp_path / "line.mp3"
    record = await request_audio(
        endpoint=ENDPOINT,
        api_key="k",
        model="s2.1-pro-free",
        request={"text": "x"},
        output_path=str(output),
        client=http.client,
        clock=lambda: next(ticks),
        now=lambda: "2026-08-21T00:00:00.000Z",
    )
    assert output.read_bytes() == b"abcd"
    assert record == {
        "status": "passed",
        "started_at": "2026-08-21T00:00:00.000Z",
        "output": str(output),
        "request": {"text": "x"},
        "bytes": 4,
        "sha256": sha256(b"abcd"),
        "content_type": "audio/mpeg",
        "headers_ms": 10.0,
        "first_audio_ms": 20.0,
        "total_ms": 50.0,
        "chunk_count": 2,
        "probe": PROBE_NOT_WIRED,
    }


async def test_request_audio_uses_an_injected_probe(tmp_path: Path) -> None:
    http = FakeHttp(stream_response(b"a"))
    seen: list[str] = []

    async def probe(path: str) -> dict[str, Any]:
        seen.append(path)
        return {"available": True, "duration_seconds": 1.5}

    output = tmp_path / "line.mp3"
    record = await request_audio(
        endpoint=ENDPOINT,
        api_key="k",
        model="m",
        request={},
        output_path=str(output),
        client=http.client,
        probe=probe,
    )
    assert seen == [str(output)]
    assert record["probe"] == {"available": True, "duration_seconds": 1.5}


async def test_request_audio_keeps_the_upstream_status_for_the_retry_rule(tmp_path: Path) -> None:
    http = FakeHttp(text_response("boom", 500, reason="Internal"))
    with pytest.raises(FishError) as raised:
        await request_audio(
            endpoint=ENDPOINT,
            api_key="k",
            model="m",
            request={},
            output_path=str(tmp_path / "x.mp3"),
            client=http.client,
        )
    # requestAudio set error.status to the Fish code (not 502): the A/B retry reads it.
    assert raised.value.status == 500
    assert raised.value.message == "Fish Audio API 오류 (500 Internal)\nboom"


async def test_request_audio_rejects_empty_audio(tmp_path: Path) -> None:
    http = FakeHttp(stream_response(b""))
    with pytest.raises(FishError) as raised:
        await request_audio(
            endpoint=ENDPOINT,
            api_key="k",
            model="m",
            request={},
            output_path=str(tmp_path / "x.mp3"),
            client=http.client,
        )
    assert raised.value.message == "Fish Audio가 빈 오디오를 반환했습니다."
    assert not (tmp_path / "x.mp3").exists()


# ----- the A/B caller -------------------------------------------------------------------------


def build_caller(*, impl: Any, model: Any = None) -> tuple[AbTtsCaller, list[float]]:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    caller = create_ab_tts_caller(
        recipe=RECIPE,
        voice_set=VOICE_SET,
        model=model,
        api_key="fish-key-FAKE",
        request_audio_impl=impl,
        sleep=sleep,
    )
    return caller, waits


async def test_ab_send_passes_the_prepared_payload_and_records_the_request() -> None:
    calls: list[dict[str, Any]] = []

    async def impl(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {"status": "passed", "bytes": 3, "audio_asset_id": "overwritten"}

    caller, waits = build_caller(impl=impl)
    prepared = caller.prepare(profile_id="sad", text="[sad] 줄.", temperature=0.3, top_p=0.4)
    result = await caller.send(
        payload=prepared["payload"], record=prepared["record"], output_path="out.mp3"
    )

    assert calls == [
        {
            "endpoint": ENDPOINT,
            "api_key": "fish-key-FAKE",
            "model": "s2.1-pro-free",
            "request": prepared["payload"],
            "output_path": "out.mp3",
            "probe": None,
        }
    ]
    assert result["audio_asset_id"] is None
    assert result["request"] == prepared["record"]
    assert result["request"]["tts_via"] == "direct"
    assert waits == []


async def test_ab_send_without_a_record_reports_the_payload() -> None:
    async def impl(**_: Any) -> dict[str, Any]:
        return {"status": "passed"}

    caller, _ = build_caller(impl=impl)
    prepared = caller.prepare(profile_id="neutral", text="줄.", temperature=0.3, top_p=0.4)
    result = await caller.send(payload=prepared["payload"], output_path="out.mp3")
    assert result["request"] == prepared["payload"]


async def test_ab_send_model_override_reaches_the_call() -> None:
    calls: list[dict[str, Any]] = []

    async def impl(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {"status": "passed"}

    caller, _ = build_caller(impl=impl, model="s2-pro")
    prepared = caller.prepare(profile_id="neutral", text="줄.")
    await caller.send(payload=prepared["payload"], output_path="out.mp3")
    assert calls[0]["model"] == "s2-pro"


@pytest.mark.parametrize("status", [None, 0, 429, 500, 503])
async def test_ab_send_retries_once_for_transient_failures(status: int | None) -> None:
    attempts: list[int] = []

    async def impl(**_: Any) -> dict[str, Any]:
        attempts.append(1)
        if len(attempts) == 1:
            raise FishError("transient", status=status)
        return {"status": "passed"}

    caller, waits = build_caller(impl=impl)
    prepared = caller.prepare(profile_id="neutral", text="줄.")
    assert await caller.send(payload=prepared["payload"], output_path="o.mp3")
    assert len(attempts) == 2
    assert waits == [1.0]


@pytest.mark.parametrize("status", [400, 401, 404, 422])
async def test_ab_send_does_not_retry_a_request_error(status: int) -> None:
    attempts: list[int] = []

    async def impl(**_: Any) -> dict[str, Any]:
        attempts.append(1)
        raise FishError("bad request", status=status)

    caller, waits = build_caller(impl=impl)
    prepared = caller.prepare(profile_id="neutral", text="줄.")
    with pytest.raises(FishError):
        await caller.send(payload=prepared["payload"], output_path="o.mp3")
    assert len(attempts) == 1
    assert waits == []


async def test_ab_send_gives_up_after_two_attempts() -> None:
    attempts: list[int] = []

    async def impl(**_: Any) -> dict[str, Any]:
        attempts.append(1)
        raise FishError("rate limited", status=429)

    caller, _ = build_caller(impl=impl)
    prepared = caller.prepare(profile_id="neutral", text="줄.")
    with pytest.raises(FishError) as raised:
        await caller.send(payload=prepared["payload"], output_path="o.mp3")
    assert raised.value.status == 429
    assert len(attempts) == 2


def test_is_retryable_matches_the_js_rule() -> None:
    assert is_retryable(FishError("x"))
    assert is_retryable(FishError("x", status=0))
    assert is_retryable(FishError("x", status=429))
    assert is_retryable(FishError("x", status=500))
    assert not is_retryable(FishError("x", status=400))


def test_creating_the_caller_validates_recipe_voice_set_and_key() -> None:
    with pytest.raises(VoiceDomainError, match="FISH_AUDIO_API_KEY"):
        create_ab_tts_caller(recipe=RECIPE, voice_set=VOICE_SET, api_key=None)
    with pytest.raises(VoiceDomainError, match="보이스 세트"):
        create_ab_tts_caller(recipe=RECIPE, voice_set=None, api_key="k")
    with pytest.raises(VoiceDomainError, match="레시피"):
        create_ab_tts_caller(recipe=None, voice_set=VOICE_SET, api_key="k")


# ----- model catalogue --------------------------------------------------------------------------


def voice_item(id_: str, *, state: str = "trained", author: str | None = None) -> dict[str, Any]:
    return {
        "_id": id_,
        "title": f"title-{id_}",
        "languages": ["ko"],
        "task_count": 10,
        "like_count": 2,
        "state": state,
        "author": {"_id": author or f"author-{id_}"},
    }


async def test_search_trained_voices_dedupes_authors_and_skips_untrained() -> None:
    page1 = {
        "items": [
            voice_item("a"),
            voice_item("b", state="training"),
            voice_item("c", author="author-a"),
            voice_item("d"),
        ]
    }
    http = FakeHttp(json_response(page1))
    picked = await search_trained_voices(
        api_key="k", language="ko", limit=2, client=http.client
    )
    assert [item["reference_id"] for item in picked] == ["a", "d"]
    assert picked[0] == {
        "reference_id": "a",
        "title": "title-a",
        "languages": ["ko"],
        "task_count": 10,
        "like_count": 2,
        "author_id": "author-a",
    }
    assert str(http.calls[0].url) == (
        f"{MODEL_ENDPOINT}?language=ko&sort_by=task_count&page_size=50&page_number=1"
    )
    assert http.calls[0].headers["authorization"] == "Bearer k"


@pytest.mark.parametrize("language", ["ko", "hi"])
async def test_search_trained_voices_stops_on_an_empty_page_and_reports_a_shortfall(
    language: str,
) -> None:
    http = FakeHttp(
        json_response({"items": [{**voice_item("a"), "languages": [language]}]}),
        json_response({"items": []}),
    )
    with pytest.raises(FishError) as raised:
        await search_trained_voices(api_key="k", language=language, limit=8, client=http.client)
    assert raised.value.message == f"trained 보이스가 부족합니다 (1/8, language={language})."
    assert len(http.calls) == 2
    assert all(f"language={language}" in str(call.url) for call in http.calls)


async def test_search_trained_voices_reports_an_http_failure() -> None:
    http = FakeHttp(text_response("nope", 401, reason="Unauthorized"))
    with pytest.raises(FishError) as raised:
        await search_trained_voices(api_key="k", language="ko", client=http.client)
    assert raised.value.status == 401
    assert "Fish Audio 보이스 검색 오류 (401 Unauthorized)" in raised.value.message


async def test_request_voice_design_body_and_headers() -> None:
    http = FakeHttp(json_response({"candidates": [{"audio": "..."}]}))
    candidates = await request_voice_design(
        endpoint="https://api.fish.audio/v1/voice-design",
        api_key="k",
        instruction="밝은 목소리",
        reference_text="가" * 200,
        language="ko",
        n=3,
        seed=0,
        client=http.client,
    )
    assert candidates == [{"audio": "..."}]
    body = json.loads(http.calls[0].content)
    assert body["instruction"] == "밝은 목소리"
    assert body["n"] == 3
    assert body["language"] == "ko"
    assert body["seed"] == 0  # `!== undefined && !== null`: zero is kept
    assert body["reference_text"] == "가" * 150
    assert http.calls[0].headers["model"] == "voice-design-1"


async def test_request_voice_design_accepts_a_bare_candidate_array_and_rejects_none() -> None:
    http = FakeHttp(json_response([{"audio": "a"}]))
    assert await request_voice_design(
        endpoint=DESIGN_ENDPOINT, api_key="k", instruction="i", n=1, client=http.client
    ) == [{"audio": "a"}]

    http = FakeHttp(json_response({"candidates": []}))
    with pytest.raises(FishError) as raised:
        await request_voice_design(
            endpoint=DESIGN_ENDPOINT, api_key="k", instruction="i", n=1, client=http.client
        )
    assert raised.value.message == "voice-design 응답에 candidates가 없습니다."

    http = FakeHttp(text_response("bad", 400, reason="Bad Request"))
    with pytest.raises(FishError) as raised:
        await request_voice_design(
            endpoint=DESIGN_ENDPOINT, api_key="k", instruction="i", n=1, client=http.client
        )
    assert raised.value.message == "voice-design 오류 (400 Bad Request)\nbad"


async def test_create_clone_model_sends_voices_and_texts_at_the_same_index(
    tmp_path: Path,
) -> None:
    first, second = tmp_path / "a.wav", tmp_path / "b.mp3"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    cover = tmp_path / "cover.png"
    cover.write_bytes(b"png")

    http = FakeHttp(json_response({"_id": "model-1", "state": "trained", "title": "T"}))
    model = await create_clone_model(
        api_key="k",
        title="T",
        clips=[{"path": str(first), "text": "하나"}, {"path": str(second), "text": "둘"}],
        cover_image_path=str(cover),
        client=http.client,
    )
    assert model == {"reference_id": "model-1", "state": "trained", "title": "T"}
    body = http.calls[0].content.decode("utf-8", errors="replace")
    assert str(http.calls[0].url) == MODEL_ENDPOINT
    assert 'name="type"' in body and "tts" in body
    assert 'name="train_mode"' in body and "fast" in body
    assert 'name="visibility"' in body and "private" in body
    assert 'name="cover_image"; filename="cover.png"' in body
    assert 'name="voices"; filename="a.wav"' in body
    assert 'name="voices"; filename="b.mp3"' in body
    assert body.count('name="texts"') == 2


async def test_create_clone_model_omits_texts_when_one_clip_has_none(tmp_path: Path) -> None:
    clip = tmp_path / "a.wav"
    clip.write_bytes(b"one")
    http = FakeHttp(json_response({"_id": "m"}))
    await create_clone_model(
        api_key="k",
        title="T",
        clips=[{"path": str(clip), "text": "하나"}, {"path": str(clip)}],
        client=http.client,
    )
    assert 'name="texts"' not in http.calls[0].content.decode("utf-8", errors="replace")


async def test_create_clone_model_requires_an_id(tmp_path: Path) -> None:
    clip = tmp_path / "a.wav"
    clip.write_bytes(b"one")
    http = FakeHttp(json_response({"state": "training"}))
    with pytest.raises(FishError) as raised:
        await create_clone_model(
            api_key="k", title="T", clips=[{"path": str(clip)}], client=http.client
        )
    assert raised.value.message == "클론 모델 응답에 _id가 없습니다."

    http = FakeHttp(text_response("nope", 500, reason="Internal"))
    with pytest.raises(FishError) as raised:
        await create_clone_model(
            api_key="k", title="T", clips=[{"path": str(clip)}], client=http.client
        )
    assert raised.value.message == "클론 모델 생성 오류 (500 Internal)\nnope"


async def test_delete_voice_model_targets_the_model_path() -> None:
    http = FakeHttp(httpx.Response(204))
    await delete_voice_model(api_key="k", reference_id="ref/1", client=http.client)
    assert http.calls[0].method == "DELETE"
    assert str(http.calls[0].url) == f"{MODEL_ENDPOINT}/ref%2F1"
    assert http.calls[0].headers["authorization"] == "Bearer k"

    http = FakeHttp(text_response("gone", 404, reason="Not Found"))
    with pytest.raises(FishError) as raised:
        await delete_voice_model(api_key="k", reference_id="r", client=http.client)
    assert raised.value.status == 404


async def test_tts_inline_reference_packs_the_reference_and_writes_the_audio(
    tmp_path: Path,
) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"reference-bytes")
    output = tmp_path / "nested" / "out.mp3"
    packed: list[Any] = []

    def encode(payload: Any) -> bytes:
        packed.append(payload)
        return b"packed"

    http = FakeHttp(httpx.Response(200, content=b"audio"))
    result = await tts_inline_reference(
        api_key="k",
        model="s2.1",
        request={"text": "안녕", "format": "mp3"},
        reference_path=str(reference),
        reference_text="원문",
        output_path=str(output),
        client=http.client,
        encode=encode,
    )
    assert result == {"output": str(output), "bytes": 5}
    assert output.read_bytes() == b"audio"
    assert packed[0]["text"] == "안녕"
    assert packed[0]["references"][0]["audio"] == b"reference-bytes"
    assert packed[0]["references"][0]["text"] == "원문"
    assert http.calls[0].content == b"packed"
    assert http.calls[0].headers["content-type"] == "application/msgpack"
    assert http.calls[0].headers["model"] == "s2.1"


async def test_tts_inline_reference_rejects_empty_audio(tmp_path: Path) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"r")
    http = FakeHttp(httpx.Response(200, content=b""))
    with pytest.raises(FishError) as raised:
        await tts_inline_reference(
            api_key="k",
            model="m",
            request={},
            reference_path=str(reference),
            reference_text="t",
            output_path=str(tmp_path / "o.mp3"),
            client=http.client,
            encode=lambda payload: b"p",
        )
    assert raised.value.message == "인라인 reference TTS가 빈 오디오를 반환했습니다."


@pytest.mark.skipif(
    importlib.util.find_spec("msgpack") is not None, reason="msgpack is installed"
)
async def test_the_default_msgpack_encoder_explains_the_missing_package(tmp_path: Path) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"r")
    http = FakeHttp(httpx.Response(200, content=b"audio"))
    with pytest.raises(FishError, match="msgpack"):
        await tts_inline_reference(
            api_key="k",
            model="m",
            request={},
            reference_path=str(reference),
            reference_text="t",
            output_path=str(tmp_path / "o.mp3"),
            client=http.client,
        )
    assert http.calls == []


def test_guess_mime() -> None:
    assert guess_mime("a.wav") == "audio/wav"
    assert guess_mime("a.mp3") == "audio/mpeg"
    assert guess_mime("a.bin") == "application/octet-stream"


async def test_clone_accepts_clips_as_bytes_in_hand() -> None:
    http = FakeHttp(json_response({"_id": "m-1", "state": "trained", "title": "t"}))
    model = await create_clone_model(
        api_key="k",
        title="vd-1",
        clips=[{"data": b"RIFFxxxxWAVE", "filename": "candidate.wav", "content_type": "audio/wav",
                "text": "안녕"}],
        client=http.client,
    )
    body = http.calls[0].content.decode("utf-8", errors="replace")
    assert model["reference_id"] == "m-1"
    assert 'name="voices"; filename="candidate.wav"' in body
    assert "Content-Type: audio/wav" in body
    assert body.count('name="texts"') == 1


def test_sniff_audio_content_type() -> None:
    from app.storage.keys import sniff_audio_content_type, voice_design_candidate_key

    assert sniff_audio_content_type(b"RIFF\x00\x00\x00\x00WAVEfmt ") == "audio/wav"
    assert sniff_audio_content_type(b"ID3\x04rest") == "audio/mpeg"
    assert sniff_audio_content_type(b"\xff\xfb\x90\x00") == "audio/mpeg"
    assert sniff_audio_content_type(b"OggS") == "application/octet-stream"
    assert voice_design_candidate_key("d", 2, 3, "audio/mpeg") == "voice-designs/d/r2-c3.mp3"
    octet = voice_design_candidate_key("d", 1, 0, "application/octet-stream")
    assert octet == "voice-designs/d/r1-c0.bin"
