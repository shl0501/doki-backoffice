"""voice-svc 발행 원장 — 공장 캐릭터의 목소리를 Fish 모델 id 로 발행하거나, 이미 발행된 Voice 를 확인한다.

voice-svc 의 backoffice 면(`/api/v1/backoffice`, Bearer BACKOFFICE_TOKEN)을 VPC 안에서 부른다.
계약: voice-svc `server/docs/contract/backoffice-api-v1.md`. Voice UUID 는 원래 backoffice Voice Lab 이
발급하고 publish 로 넘긴다 — 여기서도 같은 방식으로 이 서비스가 UUID 를 만들어 publish 한다.

공장 Voice 는 감정 하나(neutral)짜리다. 시드의 한국어 기본 Voice(ko-M-*, ko-F-*)와 같은 모양이다.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import get_settings
from app.services.factory_import.errors import Conflict, FactoryImportError, Unavailable

PREFIX = "/api/v1/backoffice"
FISH_REFERENCE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
LANGUAGE = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I)

#: 분류기가 읽는 칸. 비면 voice-svc 가 publish 를 400 으로 막는다. 시드 ko-M-2 의 neutral 과 같다.
NEUTRAL = {
    "emotion": "neutral",
    "display_name": "중립",
    "voice_description": "캐릭터의 기준 음색. 일상 대화와 감정 변화가 크지 않은 문장에 사용한다.",
    "labels": ["neutral", "calm", "relaxed"],
    "best_for": ["일상 대화", "설명", "차분한 독백"],
    "avoid_for": ["격한 분노", "오열", "비명"],
    "default_cues": ["calm"],
}
_EMOTION_TEXT = ("display_name", "voice_description")
_EMOTION_LISTS = ("labels", "best_for", "avoid_for", "default_cues")


@dataclass(frozen=True)
class VoiceRequest:
    """공장이 보낸 목소리. voice_id 가 있으면 이미 발행된 Voice, 없으면 fish_reference_id 로 새로 발행한다."""

    language: str
    voice_id: str | None = None
    fish_reference_id: str | None = None
    display_name: str | None = None
    description: str | None = None
    emotions: tuple[dict[str, Any], ...] = ()


def parse_voice(raw: Any) -> VoiceRequest | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise FactoryImportError("voice 는 객체여야 해요")
    language = str(raw.get("language") or "ko")
    if not LANGUAGE.match(language):
        raise FactoryImportError(f"voice.language 형식이 아니에요: {language}")
    voice_id = raw.get("voiceId")
    reference = raw.get("fishReferenceId")
    if bool(voice_id) == bool(reference):
        raise FactoryImportError("voice 에는 voiceId(이미 발행된 Voice) 또는 fishReferenceId(새로 발행) 중 하나만 넣어요")
    if voice_id and not _UUID.match(str(voice_id)):
        raise FactoryImportError(f"voice.voiceId 가 UUID 가 아니에요: {voice_id}")
    if reference and not FISH_REFERENCE.match(str(reference)):
        raise FactoryImportError(f"voice.fishReferenceId 가 Fish 모델 id 형식이 아니에요: {reference}")
    emotions = []
    for index, item in enumerate(raw.get("emotions") or []):
        if voice_id:
            raise FactoryImportError("voice.emotions 는 fishReferenceId 로 새로 발행할 때만 받아요")
        if not isinstance(item, dict) or not FISH_REFERENCE.match(str(item.get("fishReferenceId") or "")):
            raise FactoryImportError(f"voice.emotions[{index}] 에 fishReferenceId 가 필요해요")
        if not re.match(r"^[a-z0-9][a-z0-9_-]*$", str(item.get("emotion") or ""), re.I):
            raise FactoryImportError(f"voice.emotions[{index}].emotion 형식이 아니에요")
        for key in _EMOTION_TEXT:
            if not str(item.get(key) or "").strip():
                raise FactoryImportError(f"voice.emotions[{index}].{key} 가 필요해요")
        for key in _EMOTION_LISTS:
            value = item.get(key)
            if not isinstance(value, list) or not value or not all(isinstance(v, str) and v.strip() for v in value):
                raise FactoryImportError(f"voice.emotions[{index}].{key} 는 비지 않은 문자열 목록이어야 해요")
        emotions.append(item)
    names = [e["emotion"] for e in emotions]
    if "neutral" in names or len(names) != len(set(names)):
        raise FactoryImportError("voice.emotions 의 emotion 이 겹쳐요(neutral 은 기본으로 들어가요)")
    return VoiceRequest(
        language=language,
        voice_id=str(voice_id) if voice_id else None,
        fish_reference_id=str(reference) if reference else None,
        display_name=(str(raw["displayName"]).strip()[:64] or None) if raw.get("displayName") else None,
        description=(str(raw["description"]).strip()[:1000] or None) if raw.get("description") else None,
        emotions=tuple(emotions),
    )


def _client() -> httpx.AsyncClient:
    s = get_settings()
    base = s.voice_service_url.strip().rstrip("/")
    token = s.voice_svc_backoffice_token.strip()
    if not base or not token:
        raise Unavailable("voice-svc 접속 설정이 없어요(VOICE_SERVICE_URL·VOICE_SVC_BACKOFFICE_TOKEN)")
    return httpx.AsyncClient(
        base_url=base + PREFIX, headers={"Authorization": f"Bearer {token}"}, timeout=15
    )


def _error(res: httpx.Response, what: str) -> FactoryImportError:
    try:
        detail = res.json().get("message") or res.json().get("error")
    except ValueError:
        detail = None
    message = f"voice-svc {what} 실패(HTTP {res.status_code}{': ' + str(detail)[:200] if detail else ''})"
    if res.status_code == 409:
        return Conflict(message)
    if res.status_code >= 500:
        return Unavailable(message)
    return FactoryImportError(message)


async def summary() -> dict[str, Any]:
    """state 화면용. 닿는지와 발행된 Voice 수."""
    try:
        async with _client() as client:
            res = await client.get("/voices")
    except Unavailable as exc:
        return {"reachable": False, "detail": exc.message}
    except httpx.HTTPError as exc:
        return {"reachable": False, "detail": type(exc).__name__}
    if res.status_code != 200:
        return {"reachable": False, "detail": f"HTTP {res.status_code}"}
    voices = res.json().get("voices") or []
    return {"reachable": True, "voices": len(voices), "active": sum(v.get("publication_status") == "active" for v in voices)}


async def check_existing(request: VoiceRequest) -> dict[str, Any]:
    async with _client() as client:
        res = await client.get(f"/voices/{request.voice_id}")
    if res.status_code == 404:
        raise FactoryImportError(f"voice-svc 에 없는 Voice 예요: {request.voice_id}")
    if res.status_code != 200:
        raise _error(res, "Voice 조회")
    voice = res.json()
    if voice.get("publication_status") != "active":
        raise FactoryImportError(f"서비스 중이 아닌 Voice 예요({voice.get('name')})")
    if voice.get("language") != request.language:
        raise FactoryImportError(
            f"Voice 언어({voice.get('language')})가 요청 언어({request.language})와 달라요"
        )
    return {"voiceId": request.voice_id, "name": voice.get("name"), "created": False}


def publish_body(request: VoiceRequest, *, handle: str, character_name: str | None) -> tuple[str, dict[str, Any]]:
    voice_id = str(uuid.uuid4())
    title = f"pf-{handle}"[:55] + "-" + voice_id[:8]
    emotions = [{**NEUTRAL, "fishReferenceId": request.fish_reference_id}, *request.emotions]
    body = {
        "name": title,
        "display_name": request.display_name or (character_name or handle)[:64],
        "description": request.description,
        "language": request.language,
        "baseline": {
            "id": str(uuid.uuid4()),
            "version": 1,
            "provider": "fish",
            "provider_reference_id": request.fish_reference_id,
            "provider_title": title,
        },
        "emotions": [
            {
                **{k: e[k] for k in ("emotion", *_EMOTION_TEXT, *_EMOTION_LISTS)},
                **({"prosody": e["prosody"]} if e.get("prosody") else {}),
                "model": {
                    "id": str(uuid.uuid4()),
                    "version": 1,
                    "provider": "fish",
                    "provider_reference_id": e["fishReferenceId"],
                },
            }
            for e in emotions
        ],
        "source": {"publication_id": str(uuid.uuid4())},
        "published_by": "factory-import",
    }
    return voice_id, body


async def publish(request: VoiceRequest, *, handle: str, character_name: str | None) -> dict[str, Any]:
    voice_id, body = publish_body(request, handle=handle, character_name=character_name)
    async with _client() as client:
        res = await client.put(
            f"/voices/{voice_id}/publish",
            json=body,
            headers={"Idempotency-Key": body["source"]["publication_id"]},
        )
    if res.status_code not in (200, 201):
        raise _error(res, "Voice 발행")
    return {"voiceId": voice_id, "name": body["name"], "created": True, "version": res.json().get("version")}


async def remove(voice_id: str) -> bool:
    """이 서비스가 발행한 Voice 를 내리고 지운다. 이미 없으면 False."""
    async with _client() as client:
        res = await client.post(f"/voices/{voice_id}/retire")
        if res.status_code == 404:
            return False
        if res.status_code != 200:
            raise _error(res, "Voice 내리기")
        res = await client.delete(f"/voices/{voice_id}")
    if res.status_code == 404:
        return False
    if res.status_code != 200:
        raise _error(res, "Voice 지우기")
    return True
