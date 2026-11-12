"""voice-svc 연결 — 새 Voice 발행 몸통, 이미 발행된 Voice 확인, 지우기 순서. HTTP 는 가짜로 바꾼다."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest

from app.config import get_settings
from app.services.factory_import import voice_svc
from app.services.factory_import.errors import FactoryImportError

FISH = "fb7cdd3886ae42c996842b9470693322"


class FakeVoiceSvc:
    def __init__(self):
        self.voices: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer bo-token"
        path = request.url.path.removeprefix("/api/v1/backoffice")
        self.calls.append((request.method, path))
        parts = path.strip("/").split("/")
        if request.method == "GET" and path == "/voices":
            return httpx.Response(200, json={"voices": [{"publication_status": v["status"]} for v in self.voices.values()]})
        voice_id = parts[1]
        if request.method == "GET":
            v = self.voices.get(voice_id)
            return httpx.Response(200, json={"name": v["name"], "language": v["language"], "publication_status": v["status"]}) if v else httpx.Response(404, json={"error": "not found"})
        if request.method == "PUT" and parts[2] == "publish":
            body = json.loads(request.content)
            assert request.headers["Idempotency-Key"] == body["source"]["publication_id"]
            self.voices[voice_id] = {"name": body["name"], "language": body["language"], "status": "active", "body": body}
            return httpx.Response(201, json={"voice_id": voice_id, "version": 1, "publication_status": "active"})
        if request.method == "POST" and parts[2] == "retire":
            if voice_id not in self.voices:
                return httpx.Response(404, json={})
            self.voices[voice_id]["status"] = "inactive"
            return httpx.Response(200, json={})
        if request.method == "DELETE":
            v = self.voices.get(voice_id)
            if v is None:
                return httpx.Response(404, json={})
            if v["status"] == "active":
                return httpx.Response(409, json={"error": "active"})
            del self.voices[voice_id]
            return httpx.Response(200, json={"deleted": True})
        return httpx.Response(400, json={"error": "unexpected"})


@pytest.fixture
def fake(monkeypatch):
    svc = FakeVoiceSvc()
    monkeypatch.setattr(get_settings(), "voice_service_url", "http://voice.test")
    monkeypatch.setattr(get_settings(), "voice_svc_backoffice_token", "bo-token")
    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.MockTransport(svc), **kwargs)

    monkeypatch.setattr(voice_svc.httpx, "AsyncClient", client)
    return svc


def test_parse_requires_exactly_one_source():
    with pytest.raises(FactoryImportError, match="하나만"):
        voice_svc.parse_voice({})
    with pytest.raises(FactoryImportError, match="하나만"):
        voice_svc.parse_voice({"voiceId": str(uuid.uuid4()), "fishReferenceId": FISH})
    with pytest.raises(FactoryImportError, match="Fish"):
        voice_svc.parse_voice({"fishReferenceId": "has space"})
    assert voice_svc.parse_voice(None) is None
    assert voice_svc.parse_voice({"fishReferenceId": FISH}).language == "ko"


async def test_publish_body_matches_voice_svc_contract(fake):
    request = voice_svc.parse_voice({
        "fishReferenceId": FISH,
        "displayName": "시험 목소리",
        "emotions": [{
            "emotion": "happy", "fishReferenceId": "979d182775804e479ed7806cb12b5670",
            "display_name": "기쁨", "voice_description": "밝다", "labels": ["happy"],
            "best_for": ["축하"], "avoid_for": ["위로"], "default_cues": ["happy"],
        }],
    })
    voice = await voice_svc.publish(request, handle="cf-test", character_name="시험")
    assert voice["created"] is True
    body = fake.voices[voice["voiceId"]]["body"]
    assert body["language"] == "ko" and body["display_name"] == "시험 목소리"
    assert body["baseline"]["provider_reference_id"] == FISH
    assert [e["emotion"] for e in body["emotions"]] == ["neutral", "happy"]
    assert body["emotions"][1]["model"]["provider_reference_id"] == "979d182775804e479ed7806cb12b5670"
    for emotion in body["emotions"]:
        uuid.UUID(emotion["model"]["id"])
        assert all(emotion[k] for k in ("voice_description", "labels", "best_for", "avoid_for", "default_cues"))
    assert len(body["name"]) <= 64

    assert await voice_svc.remove(voice["voiceId"]) is True
    assert fake.voices == {}
    assert fake.calls[-2:] == [("POST", f"/voices/{voice['voiceId']}/retire"), ("DELETE", f"/voices/{voice['voiceId']}")]


async def test_existing_voice_must_be_active_and_same_language(fake):
    vid = str(uuid.uuid4())
    fake.voices[vid] = {"name": "ko-M-2", "language": "ko", "status": "active"}
    voice = await voice_svc.check_existing(voice_svc.parse_voice({"voiceId": vid}))
    assert voice == {"voiceId": vid, "name": "ko-M-2", "created": False}
    with pytest.raises(FactoryImportError, match="언어"):
        await voice_svc.check_existing(voice_svc.parse_voice({"voiceId": vid, "language": "en"}))
    fake.voices[vid]["status"] = "inactive"
    with pytest.raises(FactoryImportError, match="서비스 중"):
        await voice_svc.check_existing(voice_svc.parse_voice({"voiceId": vid}))
    with pytest.raises(FactoryImportError, match="없는 Voice"):
        await voice_svc.check_existing(voice_svc.parse_voice({"voiceId": str(uuid.uuid4())}))


async def test_summary_reports_unreachable_without_settings(monkeypatch):
    monkeypatch.setattr(get_settings(), "voice_service_url", "")
    assert (await voice_svc.summary())["reachable"] is False
