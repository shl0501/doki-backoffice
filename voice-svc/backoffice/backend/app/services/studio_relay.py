"""The Studio socket relay — browser ↔ this API ↔ the product API's ``WS /api/v1/tts/studio``.

The product API is internal-only (no ALB, no CDN origin), so the screen cannot reach it. This
relay keeps the product socket's protocol byte for byte — the screen's ``useSocket`` is unchanged —
and swaps only the credentials: the browser proves itself with **this** API's token, and the relay
opens the product socket with the product token, which never reaches a browser.

Order of a session:

1. The upgrade carries an ``Origin`` → it must be in ``ALLOWED_ORIGINS``, else the handshake is
   refused. Browsers do not apply CORS to sockets, so this is the only origin check there is. No
   ``Origin`` (a non-browser caller) goes on to the token check.
2. The first frame must be ``{"type":"auth","token":…}`` with this API's token, within
   ``AUTH_TIMEOUT_SECONDS``. Anything else → ``failed`` and close.
3. Open the product socket and send it the product token's auth frame. Its ``authed`` (or
   ``failed``) reaches the browser like any other frame.
4. Pump both ways until either side ends. Product → browser keeps text and binary frames **in
   order** — a PCM chunk belongs to the line between ``line-start`` and ``line-end``. Browser →
   product forwards text only (the product ignores binary). A later ``auth`` frame is answered
   here and not forwarded: the browser's token is not the product's.

Contract: ``backoffice/backend/docs/contract/v1.md`` §``WS /studio/socket``.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Collection
from typing import Any, Protocol

from starlette.websockets import WebSocket, WebSocketDisconnect

from app.api.auth import INVALID_OR_MISSING_TOKEN, Auth

logger = logging.getLogger(__name__)

AUTH_TIMEOUT_SECONDS = 10.0
UPSTREAM_OPEN_TIMEOUT_SECONDS = 10.0

AUTH_REQUIRED = "인증이 필요합니다. 첫 프레임으로 토큰을 보내세요."
UPSTREAM_UNREACHABLE = "제품 API 스튜디오 소켓에 닿지 못했습니다."

# RFC 6455 close codes.
POLICY_VIOLATION = 1008
INTERNAL_ERROR = 1011


class Upstream(Protocol):
    """The product socket as the relay uses it (``websockets`` ``ClientConnection`` fits)."""

    async def send(self, message: str) -> None: ...

    async def recv(self) -> str | bytes: ...

    async def close(self) -> None: ...


Connect = Callable[[str], Awaitable[Upstream]]


async def connect_upstream(url: str) -> Upstream:
    """Open the product socket. No frame-size cap: PCM chunks are as large as the product sends."""

    from websockets.asyncio.client import connect

    return await connect(url, max_size=None, open_timeout=UPSTREAM_OPEN_TIMEOUT_SECONDS)


def _frame(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def _fail(client: WebSocket, message: str, code: int) -> None:
    try:
        await client.send_text(
            json.dumps({"type": "failed", "message": message}, ensure_ascii=False)
        )
        await client.close(code=code)
    except (WebSocketDisconnect, RuntimeError):
        pass


async def _authenticate(client: WebSocket, auth: Auth) -> bool:
    try:
        message = await asyncio.wait_for(client.receive(), AUTH_TIMEOUT_SECONDS)
    except TimeoutError:
        await _fail(client, AUTH_REQUIRED, POLICY_VIOLATION)
        return False
    if message["type"] == "websocket.disconnect":
        return False
    frame = _frame(message.get("text") or "")
    if frame is None or frame.get("type") != "auth":
        await _fail(client, AUTH_REQUIRED, POLICY_VIOLATION)
        return False
    token = frame.get("token")
    if auth.check_token(token if isinstance(token, str) else None):
        await _fail(client, INVALID_OR_MISSING_TOKEN, POLICY_VIOLATION)
        return False
    return True


async def _browser_to_product(client: WebSocket, upstream: Upstream) -> None:
    while True:
        message = await client.receive()
        if message["type"] == "websocket.disconnect":
            return
        text = message.get("text")
        if text is None:
            continue  # the product ignores binary from its caller
        frame = _frame(text)
        if frame is not None and frame.get("type") == "auth":
            await client.send_text(json.dumps({"type": "authed"}))
            continue
        await upstream.send(text)


async def _product_to_browser(client: WebSocket, upstream: Upstream) -> None:
    while True:
        try:
            message = await upstream.recv()
        except Exception:  # noqa: BLE001 - the product closed or dropped; the session ends
            return
        if isinstance(message, bytes):
            await client.send_bytes(message)
        else:
            await client.send_text(message)


async def relay_studio(
    client: WebSocket,
    *,
    auth: Auth,
    allowed_origins: Collection[str],
    upstream_url: str,
    upstream_token: str | None,
    connect: Connect = connect_upstream,
) -> None:
    origin = client.headers.get("origin")
    if origin is not None and origin not in allowed_origins:
        await client.close(code=POLICY_VIOLATION)
        return
    await client.accept()
    if not await _authenticate(client, auth):
        return
    try:
        upstream = await connect(upstream_url)
    except Exception as error:  # noqa: BLE001 - any connect failure is "unreachable" to the screen
        logger.warning("studio relay: upstream connect failed (%s): %s", upstream_url, error)
        await _fail(client, UPSTREAM_UNREACHABLE, INTERNAL_ERROR)
        return
    try:
        # The product answers `authed` even with its auth off, so the screen's wait always ends.
        await upstream.send(json.dumps({"type": "auth", "token": upstream_token or ""}))
        pumps = [
            asyncio.create_task(_browser_to_product(client, upstream)),
            asyncio.create_task(_product_to_browser(client, upstream)),
        ]
        done, pending = await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            error = task.exception()
            if error is not None and not isinstance(error, WebSocketDisconnect):
                logger.warning("studio relay ended with an error: %s", error)
    finally:
        try:
            await upstream.close()
        except Exception:  # noqa: BLE001 - already closed is fine
            pass
        try:
            await client.close()
        except (WebSocketDisconnect, RuntimeError):
            pass
