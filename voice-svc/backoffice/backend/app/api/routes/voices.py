"""Voice production ledger: registration, baselines, emotions, review, draft, publish, audition.

Port of ``http/v1/voice-routes.mjs``. The runner's bulk candidate registration
(``POST /voices/:id/emotion-models/bulk``) is gone with the rest of the runner protocol; every
path the screen uses stays. Validation and state transitions live in the ledger repository and
in ``app.services.voice_publisher`` — this module only adapts HTTP to them.

Contract: ``backoffice/backend/docs/contract/v1.md`` §Voice 제작 원장.
"""

from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse

from app.api.deps import audition, publisher, voice_ledger
from app.api.errors import ApiError, error_response
from app.api.paths import API_PREFIX
from app.api.wire import first_query, js_response, read_body
from app.services.voice_production import BaseOnlyProduction
from app.services.voice_publisher import VoiceInUseError

router = APIRouter()

VOICES = f"{API_PREFIX}/voices"
MODELS = f"{API_PREFIX}/voice-emotion-models"

VOICE_NOT_FOUND = "voice not found"
MODEL_NOT_FOUND = "emotion model not found"


# ── voices ───────────────────────────────────────────────────────────────────


@router.post(VOICES, status_code=201)
async def create_voice(request: Request) -> Response:
    """The ledger mints ``voices.id`` and baseline v1 in one transaction."""

    ledger = voice_ledger(request)
    body: Any = await read_body(request)
    return js_response(await ledger.create_voice(body), 201)


@router.get(VOICES)
async def list_voices(request: Request) -> Response:
    ledger = voice_ledger(request)
    return js_response({"voices": await ledger.list_voices()})


@router.get(f"{VOICES}/{{voice_id}}")
async def get_voice(request: Request, voice_id: str) -> Response:
    ledger = voice_ledger(request)
    voice = await ledger.get_voice(voice_id)
    if not voice:
        raise ApiError(404, VOICE_NOT_FOUND)
    return js_response(voice)


@router.post(f"{VOICES}/{{voice_id}}/baselines", status_code=201)
async def add_baseline(request: Request, voice_id: str) -> Response:
    ledger = voice_ledger(request)
    body: Any = await read_body(request)
    return js_response(await ledger.add_baseline(voice_id, body), 201)


@router.post(f"{VOICES}/{{voice_id}}/baselines/{{baseline_id}}/base-candidate")
async def base_candidate(request: Request, voice_id: str, baseline_id: str) -> Response:
    """The current production method: the baseline as the one approved ``neutral`` candidate.
    201 when it was made now, 200 when it already existed."""

    production = BaseOnlyProduction(voice_ledger(request))
    body: Any = await read_body(request)
    model = await production.produce(voice_id, baseline_id, body)
    return js_response(model, 201 if model.get("created") else 200)


@router.put(f"{VOICES}/{{voice_id}}/emotions/{{emotion}}")
async def upsert_emotion(request: Request, voice_id: str, emotion: str) -> Response:
    """The classifier's routing evidence. Empty fields here are a 400 from the product API at
    publish time."""

    ledger = voice_ledger(request)
    body: Any = await read_body(request)
    return js_response(await ledger.upsert_emotion(voice_id, emotion, body))


@router.put(f"{VOICES}/{{voice_id}}/draft")
async def save_draft(request: Request, voice_id: str) -> Response:
    """One open draft per voice, with optimistic locking on ``expected_revision``."""

    ledger = voice_ledger(request)
    body: Any = await read_body(request)
    return js_response(await ledger.save_draft(voice_id, body))


# ── emotion models ───────────────────────────────────────────────────────────


@router.patch(f"{MODELS}/{{model_id}}/review")
async def review_model(request: Request, model_id: str) -> Response:
    ledger = voice_ledger(request)
    body: Any = await read_body(request)
    model = await ledger.review_model(model_id, body)
    if not model:
        raise ApiError(404, MODEL_NOT_FOUND)
    return js_response(model)


@router.patch(f"{MODELS}/{{model_id}}")
async def update_model(request: Request, model_id: str) -> Response:
    """Activity flag and evidence writes; the registry pruning CLI uses this path too."""

    ledger = voice_ledger(request)
    body: Any = await read_body(request)
    updated = await ledger.update_model(model_id, body)
    if not updated:
        raise ApiError(404, MODEL_NOT_FOUND)
    return js_response(updated)


# ── publication ──────────────────────────────────────────────────────────────


@router.post(f"{VOICES}/{{voice_id}}/publish")
async def publish_voice(request: Request, voice_id: str) -> Response:
    service = publisher(request)
    body: Any = await read_body(request)
    return js_response(await service.publish(voice_id, body))


@router.post(f"{VOICES}/{{voice_id}}/publications/{{publication_id}}/retry")
async def retry_publication(request: Request, voice_id: str, publication_id: str) -> Response:
    service = publisher(request)
    return js_response(await service.retry(voice_id, publication_id))


@router.post(f"{VOICES}/{{voice_id}}/retire")
async def retire_voice(request: Request, voice_id: str) -> Response:
    """Take the Voice out of service. Refused while any character still uses it: the 409 body
    carries the standard ``error`` sentence plus the ``characters`` the screen lists."""

    service = publisher(request)
    try:
        return js_response(await service.retire(voice_id))
    except VoiceInUseError as error:
        return _in_use(error)


@router.delete(f"{VOICES}/{{voice_id}}")
async def delete_voice(request: Request, voice_id: str) -> Response:
    """Hard delete — product row (if ever published), the whole ledger, production S3 objects.
    An active Voice is 409 (retire first); characters still using it are 409 with the list, as
    for retire. ``?purge_remote=true`` also deletes the Fish clone models nobody else uses."""

    service = publisher(request)
    purge_remote = first_query(request, "purge_remote") == "true"
    try:
        return js_response(await service.delete(voice_id, purge_remote=purge_remote))
    except VoiceInUseError as error:
        return _in_use(error)


def _in_use(error: VoiceInUseError) -> Response:
    return error_response(
        error.status,
        error.message,
        characters=[
            {"id": character.id, "name": character.name, "handle": character.handle}
            for character in error.characters
        ],
    )


# ── audition ─────────────────────────────────────────────────────────────────


async def _audio(result: Any) -> AsyncIterator[bytes]:
    try:
        async for chunk in result.stream.aiter_bytes():
            yield chunk
    finally:
        await result.aclose()


@router.post(f"{VOICES}/{{voice_id}}/audition")
async def audition_voice(request: Request, voice_id: str) -> Response:
    """The one paid call in this backend (Fish, once). Nothing is stored."""

    service = audition(request)
    body: Any = await read_body(request)
    result = await service.speak(voice_id, body)
    return StreamingResponse(
        _audio(result), media_type=result.content_type, headers=result.headers
    )
