"""Shape checks for the backoffice voice ledger seed (``resources/voice/seed-data/voices/*.json``).

Port of ``backoffice/backend/lib/voice-seed.mjs``. The seed uses the same UUIDs as the product
repository's seed v4, so both ledgers point at the same voices. No database, no network.
"""

import logging
import re
from typing import Any

from app.domain.js_values import (
    is_js_integer,
    is_js_object,
    js_string,
    js_trim,
    js_truthy,
    obj_get,
)
from app.domain.voice.languages import DEFAULT_VOICE_LANGUAGE, LANGUAGE_TAG

_log = logging.getLogger(__name__)

_UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_REFERENCE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_EMOTION_ID = re.compile(r"[a-z0-9][a-z0-9_-]*", re.IGNORECASE)
_CLASSIFICATION_KEYS = ("labels", "best_for", "avoid_for", "default_cues")


class VoiceSeedError(ValueError):
    """The seed file is malformed; nothing is loaded."""


def _pattern_ok(pattern: re.Pattern[str], value: Any) -> bool:
    # ``PATTERN.test(value || "")``: falsy values test the empty string, others their String().
    candidate = js_string(value) if js_truthy(value) else ""
    return pattern.fullmatch(candidate) is not None


def _uuid(value: Any, path: str) -> None:
    if not _pattern_ok(_UUID, value):
        raise VoiceSeedError(f"{path}는 UUID여야 합니다.")


def _text(value: Any, path: str) -> None:
    if not isinstance(value, str) or not js_trim(value):
        raise VoiceSeedError(f"{path}가 필요합니다.")


def _strings(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise VoiceSeedError(f"{path}는 문자열 배열이어야 합니다.")
    return value


def _positive(value: Any, path: str) -> None:
    if not is_js_integer(value) or value < 1:
        raise VoiceSeedError(f"{path}은 양의 정수여야 합니다.")


def validate_voice_seed(config: Any) -> Any:
    """Validate one seed file and return it unchanged. Raises :class:`VoiceSeedError`."""

    if not is_js_object(config):
        raise VoiceSeedError("seed 는 JSON 객체여야 합니다.")
    version = obj_get(config, "version")
    if not (is_js_integer(version) and version == 1):
        raise VoiceSeedError("backoffice voice seed version은 1이어야 합니다.")
    _uuid(obj_get(config, "voice_id"), "voice_id")
    _text(obj_get(config, "name"), "name")
    # language 는 2026-09-25 에 들어왔고 형식 버전은 올리지 않았다 — 없으면 ko 로 채우되 경고를
    # 남기고,
    # 다음 seed 개정에서 필수로 올린다. 있으면 문법만 본다(허용 목록은 발행이 정한다).
    language = obj_get(config, "language")
    if language is None:
        config["language"] = DEFAULT_VOICE_LANGUAGE
        _log.warning(
            "%s: seed 에 language 가 없어 %s 로 읽습니다 — 다음 개정에서 필수입니다.",
            obj_get(config, "name"),
            DEFAULT_VOICE_LANGUAGE,
        )
    elif not isinstance(language, str) or LANGUAGE_TAG.fullmatch(language) is None:
        raise VoiceSeedError("language는 ko·en·ja 같은 언어 태그여야 합니다.")

    baseline = obj_get(config, "baseline")
    if not is_js_object(baseline):
        raise VoiceSeedError("baseline이 필요합니다.")
    _uuid(obj_get(baseline, "id"), "baseline.id")
    _positive(obj_get(baseline, "version"), "baseline.version")
    if not _pattern_ok(_REFERENCE_ID, obj_get(baseline, "provider_reference_id")):
        raise VoiceSeedError("baseline.provider_reference_id는 Fish 모델 ID 형식이어야 합니다.")
    # 사람이 알아보는 말 — 선택. 있으면 원장 컬럼의 상한 안이어야 한다.
    for source, key, limit in (
        (config, "display_name", 64),
        (config, "description", 1000),
        (baseline, "provider_title", 200),
        (baseline, "provider_description", 2000),
    ):
        value = obj_get(source, key)
        if value is not None and (
            not isinstance(value, str) or not value.strip() or len(value.strip()) > limit
        ):
            raise VoiceSeedError(
                f"{key}는 비어 있지 않은 {limit}자 이하 문자열이어야 합니다(선택)."
            )

    publication = obj_get(config, "publication")
    if not is_js_object(publication):
        raise VoiceSeedError("publication이 필요합니다.")
    _uuid(obj_get(publication, "id"), "publication.id")
    _positive(obj_get(publication, "version"), "publication.version")
    _uuid(obj_get(publication, "voice_version_id"), "publication.voice_version_id")

    emotions = obj_get(config, "emotions")
    if not isinstance(emotions, list) or not emotions:
        raise VoiceSeedError("emotions는 비어 있을 수 없습니다.")

    seen_emotions: set[str] = set()
    seen_ids: set[str] = set()
    seen_models: set[str] = set()
    for entry in emotions:
        emotion = obj_get(entry, "emotion")
        path = f"emotions[{'?' if emotion is None else js_string(emotion)}]"
        if not _pattern_ok(_EMOTION_ID, emotion):
            raise VoiceSeedError(f"{path}.emotion 형식이 잘못됐습니다.")
        _uuid(obj_get(entry, "id"), f"{path}.id")
        for key in ("display_name", "voice_description"):
            _text(obj_get(entry, key), f"{path}.{key}")
        for key in _CLASSIFICATION_KEYS:
            if not _strings(obj_get(entry, key), f"{path}.{key}"):
                raise VoiceSeedError(f"{path}.{key}는 비어 있을 수 없습니다 — 분류 근거다.")
        if (
            isinstance(entry, dict)
            and "prosody" in entry
            and not isinstance(entry["prosody"], dict)
        ):
            raise VoiceSeedError(f"{path}.prosody는 객체여야 합니다.")
        model = obj_get(entry, "model")
        if not is_js_object(model):
            raise VoiceSeedError(f"{path}.model이 필요합니다.")
        _uuid(obj_get(model, "id"), f"{path}.model.id")
        _positive(obj_get(model, "version"), f"{path}.model.version")
        if not _pattern_ok(_REFERENCE_ID, obj_get(model, "provider_reference_id")):
            raise VoiceSeedError(
                f"{path}.model.provider_reference_id는 Fish 모델 ID 형식이어야 합니다."
            )

        entry_id = js_string(obj_get(entry, "id"))
        model_id = js_string(obj_get(model, "id"))
        emotion_key = js_string(emotion)
        if emotion_key in seen_emotions:
            raise VoiceSeedError(f"중복 emotion입니다: {emotion_key}")
        if entry_id in seen_ids:
            raise VoiceSeedError(f"중복 emotion id입니다: {entry_id}")
        if model_id in seen_models:
            raise VoiceSeedError(f"중복 model id입니다: {model_id}")
        seen_emotions.add(emotion_key)
        seen_ids.add(entry_id)
        seen_models.add(model_id)
    return config


def _provider(value: Any) -> Any:
    return "fish" if value is None else value


def seed_publish_payload(config: dict[str, Any]) -> dict[str, Any]:
    """The publish body this seed would have sent; stored as ``voice_publications.payload``."""

    baseline = config["baseline"]
    publication = config["publication"]
    emotions = []
    for entry in config["emotions"]:
        model = entry["model"]
        item: dict[str, Any] = {
            "emotion": entry.get("emotion"),
            "display_name": entry.get("display_name"),
            "voice_description": entry.get("voice_description"),
            "labels": entry.get("labels"),
            "best_for": entry.get("best_for"),
            "avoid_for": entry.get("avoid_for"),
            "default_cues": entry.get("default_cues"),
        }
        if js_truthy(entry.get("prosody")):
            item["prosody"] = entry["prosody"]
        item["model"] = {
            "id": model.get("id"),
            "version": model.get("version"),
            "provider": _provider(model.get("provider")),
            "provider_reference_id": model.get("provider_reference_id"),
        }
        emotions.append(item)
    payload: dict[str, Any] = {"name": config.get("name")}
    # validate_voice_seed 가 채운 뒤에는 늘 있다. 없는 것은 Node 시절 parity golden 입력뿐이라
    # 그때만 키를 뺀다.
    if config.get("language") is not None:
        payload["language"] = config["language"]
    payload.update(
        {
            "baseline": {
                "id": baseline.get("id"),
                "version": baseline.get("version"),
                "provider": _provider(baseline.get("provider")),
                "provider_reference_id": baseline.get("provider_reference_id"),
            },
            "emotions": emotions,
            "source": {
                "publication_id": publication.get("id"),
                "draft_id": None,
                "draft_revision": None,
            },
            "published_by": "seed",
        }
    )
    return payload
