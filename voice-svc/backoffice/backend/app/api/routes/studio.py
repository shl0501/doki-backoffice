"""Studio relay — the screen's only way to the product API's product face.

The product API is internal-only, so the browser cannot call it: the 제작실 (Studio) and Blind
audio come through here instead. Each path relays one product call with the product token
(``VOICE_SVC_BACKOFFICE_TOKEN``), which never reaches a browser. Nothing is stored and nothing here
is billed by this API — classification and synthesis are billed to the product API, as before.

- ``GET /studio/voices``·``/studio/tones``·``/studio/voice-capabilities`` — the product's answer
  as is.
  (``GET /voices`` here is the production ledger; the published list lives under ``/studio``.)
- ``GET /studio/assets/:id/content`` — a TTS asset streamed to an ``<audio>`` element, so the
  gate also accepts ``?token=``. The product's 404/409 pass through; any other refusal is 502.
- ``WS /studio/socket`` — ``app.services.studio_relay``.

Contract: ``backoffice/backend/docs/contract/v1.md`` §Studio 중계.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Request, Response, WebSocket
from fastapi.responses import StreamingResponse

from app.api.deps import voice_svc
from app.api.errors import ApiError
from app.api.paths import STUDIO_ASSETS_PREFIX, STUDIO_PREFIX, STUDIO_SOCKET_PATH
from app.api.wire import js_response
from app.clients.voice_svc import VoiceSvcError
from app.services.studio_relay import connect_upstream, relay_studio

router = APIRouter()

# The product's asset states the screen can act on ("no such asset", "not stored yet").
_PASSED_THROUGH = frozenset({404, 409})


async def _relay_json(request: Request, call: Callable[[Any], Awaitable[Any]]) -> Response:
    client = voice_svc(request)
    try:
        return js_response(await call(client))
    except VoiceSvcError as error:
        raise ApiError(502, error.message) from error


@router.get(f"{STUDIO_PREFIX}/voices")
async def studio_voices(request: Request) -> Response:
    """Published, active voices — the product's ``GET /voices``."""

    return await _relay_json(request, lambda client: client.voices())


@router.get(f"{STUDIO_PREFIX}/tones")
async def studio_tones(request: Request) -> Response:
    return await _relay_json(request, lambda client: client.tones())


@router.get(f"{STUDIO_PREFIX}/voice-capabilities")
async def studio_voice_capabilities(request: Request) -> Response:
    return await _relay_json(request, lambda client: client.voice_capabilities())


async def _chunks(stream: Any) -> AsyncIterator[bytes]:
    try:
        async for chunk in stream.aiter_bytes():
            yield chunk
    finally:
        await stream.aclose()


@router.get(f"{STUDIO_ASSETS_PREFIX}/{{asset_id}}/content")
async def studio_asset_content(request: Request, asset_id: str) -> Response:
    client = voice_svc(request)
    try:
        stream = await client.open_audio_asset(asset_id)
    except VoiceSvcError as error:
        status = error.upstream_status if error.upstream_status in _PASSED_THROUGH else 502
        raise ApiError(status, error.message) from error
    headers = (
        {"content-length": str(stream.content_length)} if stream.content_length is not None else {}
    )
    return StreamingResponse(_chunks(stream), media_type=stream.content_type, headers=headers)


@router.websocket(STUDIO_SOCKET_PATH)
async def studio_socket(websocket: WebSocket) -> None:
    state = websocket.app.state
    try:
        client = voice_svc(websocket)
    except ApiError:
        await websocket.close(code=1011)
        return
    await relay_studio(
        websocket,
        auth=state.auth,
        allowed_origins=state.settings.allowed_origins,
        upstream_url=client.studio_socket_url,
        upstream_token=client.token,
        # Tests put a fake product socket here; production opens a real one.
        connect=getattr(state, "studio_connect", None) or connect_upstream,
    )
