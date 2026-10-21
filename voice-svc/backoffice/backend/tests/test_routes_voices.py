"""``/voices`` and ``/voice-emotion-models`` routes — the whole Voice production ledger face.

Covers every ``runCatalog.js`` binding from ``listVoices`` to ``auditionVoice``: the status codes,
the response wrappers, the ledger's own 400/404/409 travelling out unchanged, the 501s of a
partially wired deployment, and the audition stream with its attribution headers.
"""

import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import AUDITION_UNAVAILABLE, LEDGER_UNAVAILABLE, PUBLISHER_UNAVAILABLE
from app.api.errors import ApiError
from app.api.routes.voices import MODEL_NOT_FOUND, VOICE_NOT_FOUND
from tests.conftest import AUTH_HEADER
from tests.route_fakes import (
    BASELINE_ID,
    MODEL_ID,
    PUBLICATION_ID,
    VOICE_ID,
    CallLog,
    FakeSpeech,
    Stub,
    route_client,
)

VOICES = "/api/v1/voices"
MODELS = "/api/v1/voice-emotion-models"
CREATED_AT = dt.datetime(2026, 9, 1, 12, 0, 0, 500000, tzinfo=dt.UTC)

VOICE_ROW = {
    "id": VOICE_ID,
    "name": "1-ai",
    "publication_status": "active",
    "published_version": 3,
    "published_at": CREATED_AT,
    "created_at": CREATED_AT,
}

LEDGER_DEFAULTS: dict[str, Any] = {
    "create_voice": {"voice": VOICE_ROW, "baseline": {"id": BASELINE_ID, "version": 1}},
    "list_voices": [{**VOICE_ROW, "baseline_count": 1, "model_count": 7, "draft_revision": None}],
    "get_voice": {
        **VOICE_ROW,
        "baselines": [{"id": BASELINE_ID, "version": 1, "created_at": CREATED_AT}],
        "emotions": [],
        "emotion_models": [],
        "draft": None,
        "published": None,
        "publications": [],
    },
    "add_baseline": {"id": BASELINE_ID, "version": 2, "created_at": CREATED_AT},
    "upsert_emotion": {"id": "e-1", "emotion": "sad", "display_name": "슬픔"},
    "review_model": {"id": MODEL_ID, "review_status": "approved"},
    "update_model": {"id": MODEL_ID, "active": False},
    "save_draft": {"id": "draft-1", "revision": 2, "emotion_model_ids": [MODEL_ID]},
    "audition_target": {"voice_id": VOICE_ID, "kind": "baseline", "baseline_id": BASELINE_ID},
}

PUBLISHER_DEFAULTS: dict[str, Any] = {
    "publish": {
        "publication": {"id": PUBLICATION_ID, "version": 4, "replayed": False},
        "voice": VOICE_ROW,
    },
    "retry": {
        "publication": {"id": PUBLICATION_ID, "version": 4, "replayed": True},
        "voice": VOICE_ROW,
    },
    "retire": {"voice": {**VOICE_ROW, "publication_status": "inactive"}},
    "delete": {
        "deleted": {
            "voice_id": VOICE_ID,
            "name": "1-ai",
            "published_version": 3,
            "design_ids": [],
            "job_ids": [],
        },
        "published_openings": 2,
        "objects": {"prefixes": [], "listed": 0, "failed": []},
        "fish": None,
    },
}


def voices_client(
    *,
    ledger: Any = "wired",
    publisher: Any = "wired",
    audition: Any = "wired",
    speech: Any = None,
    **overrides: Any,
) -> tuple[TestClient, CallLog]:
    log = CallLog()
    if ledger == "wired":
        ledger = Stub(log, "ledger", **{**LEDGER_DEFAULTS, **overrides})
    if publisher == "wired":
        publisher = Stub(log, "publisher", **{**PUBLISHER_DEFAULTS, **overrides})
    if audition == "wired":
        result = speech if speech is not None else _speech()
        # Hand back the very object (a stream has identity), instead of Stub's deep copy.
        scripted = result if isinstance(result, BaseException) else (lambda *_a, **_k: result)
        audition = Stub(log, "audition", speak=scripted)
        audition.__dict__["enabled"] = True
    return route_client(voice_ledger=ledger, publisher=publisher, audition=audition), log


def _speech(*chunks: bytes, content_type: str = "audio/mpeg", headers: Any = None) -> Any:
    from app.services.voice_audition import Audition

    stream = FakeSpeech(*(chunks or (b"ID3", b"audio")), content_type=content_type)
    return Audition(
        content_type=content_type,
        headers=headers
        if headers is not None
        else {
            "x-voice-id": VOICE_ID,
            "x-tts-reference-id": "ref-m",
            "x-recipe-version": "2026-08-21.1",
            "x-emotion-model-id": MODEL_ID,
        },
        stream=stream,
    )


# ── registration, baselines, emotions ────────────────────────────────────────


def test_create_voice_is_201_with_voice_and_baseline() -> None:
    client, log = voices_client()
    body = {"name": "1-ai", "language": "en", "baseline": {"provider_reference_id": "ref"}}
    response = client.post(VOICES, json=body, headers=AUTH_HEADER)

    assert response.status_code == 201
    assert response.json()["voice"]["id"] == VOICE_ID
    assert response.json()["baseline"]["version"] == 1
    # The body reaches the ledger untouched: every rule lives there.
    assert log.args("ledger.create_voice") == (body,)


def test_a_duplicate_voice_name_keeps_the_ledger_409() -> None:
    client, _ = voices_client(create_voice=ApiError(409, "voice name already exists: 1-ai"))
    response = client.post(VOICES, json={"name": "1-ai"}, headers=AUTH_HEADER)
    assert response.status_code == 409
    assert response.json() == {"error": "voice name already exists: 1-ai"}


def test_list_voices_is_wrapped() -> None:
    client, _ = voices_client()
    body = client.get(VOICES, headers=AUTH_HEADER).json()
    assert list(body) == ["voices"]
    assert body["voices"][0]["baseline_count"] == 1


def test_one_voice_is_returned_unwrapped_and_missing_is_404() -> None:
    client, _ = voices_client()
    body = client.get(f"{VOICES}/{VOICE_ID}", headers=AUTH_HEADER).json()
    assert body["id"] == VOICE_ID
    assert set(body) >= {
        "baselines",
        "emotions",
        "emotion_models",
        "draft",
        "published",
        "publications",
    }

    gone, _ = voices_client(get_voice=None)
    response = gone.get(f"{VOICES}/{VOICE_ID}", headers=AUTH_HEADER)
    assert response.status_code == 404
    assert response.json() == {"error": VOICE_NOT_FOUND}


def test_a_voice_id_that_is_not_a_uuid_keeps_the_ledger_400() -> None:
    client, _ = voices_client(get_voice=ApiError(400, "voice_id must be a UUID"))
    response = client.get(f"{VOICES}/not-a-uuid", headers=AUTH_HEADER)
    assert response.status_code == 400
    assert response.json() == {"error": "voice_id must be a UUID"}


def test_add_baseline_is_201() -> None:
    client, log = voices_client()
    response = client.post(
        f"{VOICES}/{VOICE_ID}/baselines",
        json={"provider_reference_id": "ref2"},
        headers=AUTH_HEADER,
    )
    assert response.status_code == 201
    assert response.json()["version"] == 2
    assert log.args("ledger.add_baseline") == (VOICE_ID, {"provider_reference_id": "ref2"})


BASE_CANDIDATE = f"{VOICES}/{VOICE_ID}/baselines/{BASELINE_ID}/base-candidate"


@pytest.mark.parametrize(("created", "status"), [(True, 201), (False, 200)])
def test_base_candidate_is_201_when_made_and_200_when_it_existed(
    created: bool, status: int
) -> None:
    model = {"id": MODEL_ID, "emotion": "neutral", "review_status": "approved", "created": created}
    client, log = voices_client(ensure_base_candidate=model)
    response = client.post(BASE_CANDIDATE, json={"reviewed_by": "op"}, headers=AUTH_HEADER)
    assert response.status_code == status
    assert response.json() == model
    body = {"reviewed_by": "op"}
    assert log.args("ledger.ensure_base_candidate") == (VOICE_ID, BASELINE_ID, body)


def test_labels_patch_goes_through_the_publisher() -> None:
    result = {"voice": {**VOICE_ROW, "display_name": "맑은 여성"}, "product": "updated"}
    client, log = voices_client(update_labels=result)
    response = client.patch(
        f"{VOICES}/{VOICE_ID}", json={"display_name": "맑은 여성"}, headers=AUTH_HEADER
    )
    assert response.status_code == 200
    assert response.json()["product"] == "updated"
    assert log.args("publisher.update_labels") == (VOICE_ID, {"display_name": "맑은 여성"})


def test_provider_labels_are_read_again_on_request() -> None:
    refreshed = {"baseline": {"id": BASELINE_ID, "provider_title": "ko-F-1"}}
    client, log = voices_client(refresh_provider_labels=refreshed)
    response = client.post(
        f"{VOICES}/{VOICE_ID}/baselines/{BASELINE_ID}/provider-labels", headers=AUTH_HEADER
    )
    assert response.status_code == 200
    assert response.json() == refreshed
    assert log.args("publisher.refresh_provider_labels") == (VOICE_ID, BASELINE_ID)


def test_a_new_voice_gets_its_fish_labels_best_effort() -> None:
    refreshed = {"baseline": {"id": BASELINE_ID, "version": 1, "provider_title": "ko-F-1"}}
    client, log = voices_client(refresh_provider_labels=refreshed)
    body = {"name": "ko-F-1", "baseline": {"provider_reference_id": "r"}}
    response = client.post(VOICES, json=body, headers=AUTH_HEADER)
    assert response.status_code == 201
    assert response.json()["baseline"]["provider_title"] == "ko-F-1"

    failing, _ = voices_client(refresh_provider_labels=ApiError(502, "Fish 403"))
    response = failing.post(VOICES, json=body, headers=AUTH_HEADER)
    assert response.status_code == 201  # 등록은 이미 끝났다 — 이름·묘사는 비어 있을 뿐
    assert "provider_title" not in response.json()["baseline"]


def test_emotion_upsert_passes_the_decoded_name() -> None:
    client, log = voices_client()
    response = client.put(
        f"{VOICES}/{VOICE_ID}/emotions/sad", json={"display_name": "슬픔"}, headers=AUTH_HEADER
    )
    assert response.status_code == 200
    assert log.args("ledger.upsert_emotion") == (VOICE_ID, "sad", {"display_name": "슬픔"})


def test_an_url_encoded_emotion_name_is_decoded_once() -> None:
    client, log = voices_client()
    client.put(f"{VOICES}/{VOICE_ID}/emotions/sad%20soft", json={}, headers=AUTH_HEADER)
    assert log.args("ledger.upsert_emotion")[1] == "sad soft"


# ── review and pruning ───────────────────────────────────────────────────────


def test_review_returns_the_model_and_an_unknown_model_is_404() -> None:
    client, log = voices_client()
    response = client.patch(
        f"{MODELS}/{MODEL_ID}/review", json={"review_status": "approved"}, headers=AUTH_HEADER
    )
    assert response.status_code == 200
    assert response.json()["review_status"] == "approved"
    assert log.args("ledger.review_model") == (MODEL_ID, {"review_status": "approved"})

    gone, _ = voices_client(review_model=None)
    missing = gone.patch(
        f"{MODELS}/{MODEL_ID}/review", json={"review_status": "approved"}, headers=AUTH_HEADER
    )
    assert missing.status_code == 404
    assert missing.json() == {"error": MODEL_NOT_FOUND}


def test_pruning_patch_returns_the_model_and_an_unknown_model_is_404() -> None:
    client, log = voices_client()
    patch = {"active": False, "reason": "상한 초과"}
    response = client.patch(f"{MODELS}/{MODEL_ID}", json=patch, headers=AUTH_HEADER)
    assert response.status_code == 200
    assert log.args("ledger.update_model") == (MODEL_ID, patch)

    gone, _ = voices_client(update_model=None)
    missing = gone.patch(f"{MODELS}/{MODEL_ID}", json={"active": True}, headers=AUTH_HEADER)
    assert missing.status_code == 404
    assert missing.json() == {"error": MODEL_NOT_FOUND}


def test_a_rejected_review_without_a_reason_keeps_the_ledger_400() -> None:
    client, _ = voices_client(
        review_model=ApiError(400, "rejection_reason is required when rejected")
    )
    response = client.patch(
        f"{MODELS}/{MODEL_ID}/review", json={"review_status": "rejected"}, headers=AUTH_HEADER
    )
    assert response.status_code == 400
    assert response.json() == {"error": "rejection_reason is required when rejected"}


# ── draft ────────────────────────────────────────────────────────────────────


def test_draft_save_returns_the_draft() -> None:
    client, log = voices_client()
    body = {"baseline_id": BASELINE_ID, "emotion_model_ids": [MODEL_ID], "expected_revision": 1}
    response = client.put(f"{VOICES}/{VOICE_ID}/draft", json=body, headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.json()["revision"] == 2
    assert log.args("ledger.save_draft") == (VOICE_ID, body)


def test_a_draft_revision_conflict_is_409() -> None:
    client, _ = voices_client(save_draft=ApiError(409, "draft revision conflict"))
    response = client.put(
        f"{VOICES}/{VOICE_ID}/draft",
        json={"baseline_id": BASELINE_ID, "emotion_model_ids": []},
        headers=AUTH_HEADER,
    )
    assert response.status_code == 409
    assert response.json() == {"error": "draft revision conflict"}


# ── publish, retry, retire ───────────────────────────────────────────────────


def test_publish_hands_the_body_to_the_publisher() -> None:
    client, log = voices_client()
    response = client.post(
        f"{VOICES}/{VOICE_ID}/publish", json={"expected_revision": 2}, headers=AUTH_HEADER
    )
    assert response.status_code == 200
    assert response.json()["publication"]["version"] == 4
    assert log.args("publisher.publish") == (VOICE_ID, {"expected_revision": 2})


def test_publish_without_a_body_sends_an_empty_object() -> None:
    client, log = voices_client()
    assert client.post(f"{VOICES}/{VOICE_ID}/publish", headers=AUTH_HEADER).status_code == 200
    assert log.args("publisher.publish") == (VOICE_ID, {})


def test_a_refused_publication_is_502_with_only_the_message() -> None:
    from app.services.voice_publisher import PublishError

    refused = PublishError(
        502,
        "제품 API 가 발행을 거절했습니다 (400): emotions must be a non-empty array",
        upstream_status=400,
        publication_id=PUBLICATION_ID,
        outcome="failed",
    )
    client, _ = voices_client(publish=refused)
    response = client.post(f"{VOICES}/{VOICE_ID}/publish", json={}, headers=AUTH_HEADER)

    assert response.status_code == 502
    # Contract (d): every failure body is exactly {"error": "<message>"}.
    assert response.json() == {"error": refused.message}


def test_retry_names_the_publication() -> None:
    client, log = voices_client()
    response = client.post(
        f"{VOICES}/{VOICE_ID}/publications/{PUBLICATION_ID}/retry", headers=AUTH_HEADER
    )
    assert response.status_code == 200
    assert response.json()["publication"]["replayed"] is True
    assert log.args("publisher.retry") == (VOICE_ID, PUBLICATION_ID)


def test_retire_returns_the_voice() -> None:
    client, log = voices_client()
    response = client.post(f"{VOICES}/{VOICE_ID}/retire", headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.json()["voice"]["publication_status"] == "inactive"
    assert log.args("publisher.retire") == (VOICE_ID,)


def test_a_voice_in_use_is_409_with_the_characters_beside_the_error() -> None:
    from app.clients.api_svc import VoiceCharacter
    from app.services.voice_publisher import VoiceInUseError

    blocked = VoiceInUseError(
        [
            VoiceCharacter(id=7, name="루나", handle="luna"),
            VoiceCharacter(id=9, name=None, handle=None),
        ]
    )
    client, _ = voices_client(retire=blocked)
    response = client.post(f"{VOICES}/{VOICE_ID}/retire", headers=AUTH_HEADER)

    assert response.status_code == 409
    body = response.json()
    assert set(body) == {"error", "characters"}
    assert "루나" in body["error"] and "api-svc" in body["error"]
    assert body["characters"] == [
        {"id": 7, "name": "루나", "handle": "luna"},
        {"id": 9, "name": None, "handle": None},
    ]


def test_a_guard_that_cannot_confirm_blocks_the_retire_with_a_plain_error() -> None:
    from app.clients.api_svc import NOT_CONFIGURED

    client, _ = voices_client(retire=ApiError(503, NOT_CONFIGURED))
    response = client.post(f"{VOICES}/{VOICE_ID}/retire", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json() == {"error": NOT_CONFIGURED}


def test_lock_contention_is_409() -> None:
    from app.db.voice_ledger_repository import LOCK_BUSY

    client, _ = voices_client(publish=ApiError(409, LOCK_BUSY))
    response = client.post(f"{VOICES}/{VOICE_ID}/publish", json={}, headers=AUTH_HEADER)
    assert response.status_code == 409
    assert response.json() == {"error": LOCK_BUSY}


# ── delete ───────────────────────────────────────────────────────────────────


def test_delete_returns_what_the_publisher_removed() -> None:
    client, log = voices_client()
    response = client.delete(f"{VOICES}/{VOICE_ID}", headers=AUTH_HEADER)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"deleted", "published_openings", "objects", "fish"}
    assert body["deleted"]["voice_id"] == VOICE_ID
    assert body["published_openings"] == 2
    assert log.args("publisher.delete") == (VOICE_ID,)
    assert log.calls[0].kwargs == {"purge_remote": False}


def test_delete_purge_remote_is_only_the_literal_true() -> None:
    for query, expected in (("?purge_remote=true", True), ("?purge_remote=1", False), ("", False)):
        client, log = voices_client()
        client.delete(f"{VOICES}/{VOICE_ID}{query}", headers=AUTH_HEADER)
        assert log.calls[0].kwargs == {"purge_remote": expected}, query


def test_delete_of_a_voice_in_use_is_409_with_the_characters() -> None:
    from app.clients.api_svc import VoiceCharacter
    from app.services.voice_publisher import VoiceInUseError

    blocked = VoiceInUseError([VoiceCharacter(id=7, name="루나", handle="luna")])
    client, _ = voices_client(delete=blocked)
    response = client.delete(f"{VOICES}/{VOICE_ID}", headers=AUTH_HEADER)

    assert response.status_code == 409
    body = response.json()
    assert set(body) == {"error", "characters"}
    assert body["characters"] == [{"id": 7, "name": "루나", "handle": "luna"}]


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (409, "voice must be retired before deletion"),
        (404, VOICE_NOT_FOUND),
        (503, "FISH_AUDIO_API_KEY 가 없어 Fish 모델을 지울 수 없습니다."),
    ],
)
def test_delete_passes_the_service_errors_through(status: int, message: str) -> None:
    client, _ = voices_client(delete=ApiError(status, message))
    response = client.delete(f"{VOICES}/{VOICE_ID}", headers=AUTH_HEADER)
    assert response.status_code == status
    assert response.json() == {"error": message}


# ── audition ─────────────────────────────────────────────────────────────────


def test_audition_streams_the_audio_with_its_attribution_headers() -> None:
    client, log = voices_client()
    body = {"text": "안녕하세요", "emotion_model_id": MODEL_ID}
    response = client.post(f"{VOICES}/{VOICE_ID}/audition", json=body, headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.content == b"ID3audio"
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.headers["x-emotion-model-id"] == MODEL_ID
    assert response.headers["x-tts-reference-id"] == "ref-m"
    assert response.headers["x-recipe-version"] == "2026-08-21.1"
    assert log.args("audition.speak") == (VOICE_ID, body)


def test_audition_closes_the_upstream_stream() -> None:
    speech = _speech(b"ID3")
    client, _ = voices_client(speech=speech)
    client.post(f"{VOICES}/{VOICE_ID}/audition", json={"text": "x"}, headers=AUTH_HEADER)
    assert speech.stream.closed is True


def test_audition_without_a_fish_key_is_503() -> None:
    from app.clients.fish import MISSING_KEY_AUDITION

    client, _ = voices_client(speech=ApiError(503, MISSING_KEY_AUDITION))
    response = client.post(f"{VOICES}/{VOICE_ID}/audition", json={"text": "x"}, headers=AUTH_HEADER)
    assert response.status_code == 503
    assert response.json() == {"error": MISSING_KEY_AUDITION}
    # A JSON error, so the frontend's fetchBlob can read body.error.
    assert response.headers["content-type"].startswith("application/json")


def test_audition_body_errors_come_from_the_service() -> None:
    client, _ = voices_client(speech=ApiError(400, "text is required"))
    response = client.post(f"{VOICES}/{VOICE_ID}/audition", json={}, headers=AUTH_HEADER)
    assert response.status_code == 400
    assert response.json() == {"error": "text is required"}


# ── partially wired deployments ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", VOICES),
        ("post", VOICES),
        ("get", f"{VOICES}/{VOICE_ID}"),
        ("post", f"{VOICES}/{VOICE_ID}/baselines"),
        ("post", BASE_CANDIDATE),
        ("put", f"{VOICES}/{VOICE_ID}/emotions/sad"),
        ("put", f"{VOICES}/{VOICE_ID}/draft"),
        ("patch", f"{MODELS}/{MODEL_ID}"),
        ("patch", f"{MODELS}/{MODEL_ID}/review"),
    ],
)
def test_without_a_ledger_the_voice_face_is_501(method: str, path: str) -> None:
    client, _ = voices_client(ledger=None)
    response = getattr(client, method)(path, headers=AUTH_HEADER)
    assert response.status_code == 501
    assert response.json() == {"error": LEDGER_UNAVAILABLE}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", f"{VOICES}/{VOICE_ID}/publish"),
        ("post", f"{VOICES}/{VOICE_ID}/publications/{PUBLICATION_ID}/retry"),
        ("post", f"{VOICES}/{VOICE_ID}/retire"),
        ("delete", f"{VOICES}/{VOICE_ID}"),
    ],
)
def test_without_a_publisher_publication_paths_are_501(method: str, path: str) -> None:
    client, _ = voices_client(publisher=None)
    response = getattr(client, method)(path, headers=AUTH_HEADER)
    assert response.status_code == 501
    assert response.json() == {"error": PUBLISHER_UNAVAILABLE}


def test_without_an_audition_service_the_path_is_501() -> None:
    client, _ = voices_client(audition=None)
    response = client.post(f"{VOICES}/{VOICE_ID}/audition", json={"text": "x"}, headers=AUTH_HEADER)
    assert response.status_code == 501
    assert response.json() == {"error": AUDITION_UNAVAILABLE}


# ── gate ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", VOICES),
        ("post", VOICES),
        ("get", f"{VOICES}/{VOICE_ID}"),
        ("post", f"{VOICES}/{VOICE_ID}/baselines"),
        ("post", BASE_CANDIDATE),
        ("put", f"{VOICES}/{VOICE_ID}/emotions/sad"),
        ("put", f"{VOICES}/{VOICE_ID}/draft"),
        ("post", f"{VOICES}/{VOICE_ID}/publish"),
        ("post", f"{VOICES}/{VOICE_ID}/publications/{PUBLICATION_ID}/retry"),
        ("post", f"{VOICES}/{VOICE_ID}/retire"),
        ("delete", f"{VOICES}/{VOICE_ID}"),
        ("post", f"{VOICES}/{VOICE_ID}/audition"),
        ("patch", f"{MODELS}/{MODEL_ID}"),
        ("patch", f"{MODELS}/{MODEL_ID}/review"),
    ],
)
def test_the_whole_voice_face_sits_behind_the_token(method: str, path: str) -> None:
    client, log = voices_client()
    assert getattr(client, method)(path).status_code == 401
    assert log.calls == []
