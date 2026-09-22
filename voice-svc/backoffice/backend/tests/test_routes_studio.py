"""Studio relay — the screen reaches the product API's product face only through these paths."""

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.auth import INVALID_OR_MISSING_TOKEN
from app.api.deps import VOICE_SVC_UNAVAILABLE
from app.clients.voice_svc import VoiceSvcError
from app.services.studio_relay import AUTH_REQUIRED, UPSTREAM_UNREACHABLE
from tests.conftest import ALLOWED_ORIGIN, AUTH_HEADER, TOKEN
from tests.route_fakes import CallLog, Stub, route_client

STUDIO = "/api/v1/studio"
SOCKET = f"{STUDIO}/socket"
PRODUCT_URL = "ws://voice:8787/api/v1/tts/studio"
PRODUCT_TOKEN = "product-backoffice-token"


def refused(upstream_status: int | None) -> VoiceSvcError:
    return VoiceSvcError(
        f"제품 API {upstream_status} (http://voice:8787/…): nope",
        status=502,
        upstream_status=upstream_status,
    )


# ── GET relays ───────────────────────────────────────────────────────────────


def json_client(**methods: Any) -> tuple[TestClient, CallLog]:
    log = CallLog()
    return route_client(voice_svc=Stub(log, "voice_svc", **methods)), log


@pytest.mark.parametrize(
    ("path", "method"),
    [("voices", "voices"), ("tones", "tones"), ("voice-capabilities", "voice_capabilities")],
)
def test_the_product_answer_is_relayed_as_is(path: str, method: str) -> None:
    body = {"voices": [{"id": "v-1", "name": "1-ai"}], "has_key": True}
    client, log = json_client(**{method: body})

    response = client.get(f"{STUDIO}/{path}", headers=AUTH_HEADER)

    assert (response.status_code, response.json()) == (200, body)
    assert log.names == [f"voice_svc.{method}"]


def test_the_relay_needs_this_apis_token() -> None:
    client, log = json_client(voices={"voices": []})
    assert client.get(f"{STUDIO}/voices").status_code == 401
    assert log.names == []


def test_a_product_refusal_is_502_with_its_sentence() -> None:
    client, _ = json_client(voices=refused(401))
    response = client.get(f"{STUDIO}/voices", headers=AUTH_HEADER)
    assert response.status_code == 502
    assert response.json()["error"].startswith("제품 API 401")


def test_without_a_product_client_the_relay_is_501() -> None:
    response = route_client().get(f"{STUDIO}/voices", headers=AUTH_HEADER)
    assert (response.status_code, response.json()["error"]) == (501, VOICE_SVC_UNAVAILABLE)


# ── asset stream ─────────────────────────────────────────────────────────────


class FakeAsset:
    def __init__(self, *chunks: bytes, content_type: str, content_length: int | None) -> None:
        self._chunks = chunks
        self.content_type = content_type
        self.content_length = content_length
        self.closed = False

    async def aiter_bytes(self) -> Any:
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


def asset_url(asset_id: str = "asset-1") -> str:
    return f"{STUDIO}/assets/{asset_id}/content"


def test_the_asset_plays_with_the_query_token_and_is_closed() -> None:
    asset = FakeAsset(b"RIFF", b"data", content_type="audio/wav", content_length=8)
    client, log = json_client(open_audio_asset=lambda asset_id: asset)

    passed = client.get(asset_url(), params={"token": TOKEN})
    denied = client.get(asset_url(), params={"token": "wrong"})

    assert (passed.status_code, passed.content) == (200, b"RIFFdata")
    assert passed.headers["content-type"] == "audio/wav"
    assert passed.headers["content-length"] == "8"
    assert asset.closed
    assert log.args("voice_svc.open_audio_asset") == ("asset-1",)
    assert denied.status_code == 401


@pytest.mark.parametrize(
    ("upstream", "expected"), [(404, 404), (409, 409), (401, 502), (None, 502)]
)
def test_asset_refusals_pass_through_only_404_and_409(upstream: int | None, expected: int) -> None:
    client, _ = json_client(open_audio_asset=refused(upstream))
    assert client.get(asset_url(), headers=AUTH_HEADER).status_code == expected


def test_only_the_content_path_accepts_the_query_token() -> None:
    client, _ = json_client(voices={"voices": []})
    assert client.get(f"{STUDIO}/voices", params={"token": TOKEN}).status_code == 401


# ── socket ───────────────────────────────────────────────────────────────────

_CLOSED = object()


class FakeProduct:
    """The product's studio socket: answers each frame type from a script."""

    def __init__(self, **replies: list[Any]) -> None:
        self.replies = {"auth": [{"type": "authed"}], **replies}
        self.url: str | None = None
        self.sent: list[str] = []
        self.closed = False
        self.queue: asyncio.Queue[Any] | None = None

    async def connect(self, url: str) -> "FakeProduct":
        self.url = url
        self.queue = asyncio.Queue()
        return self

    async def send(self, message: str) -> None:
        self.sent.append(message)
        assert self.queue is not None
        for reply in self.replies.get(json.loads(message)["type"], []):
            if reply is _CLOSED:
                self.queue.put_nowait(_CLOSED)
            else:
                self.queue.put_nowait(reply if isinstance(reply, bytes) else json.dumps(reply))

    async def recv(self) -> str | bytes:
        assert self.queue is not None
        item = await self.queue.get()
        if item is _CLOSED:
            raise ConnectionError("closed")
        return item

    async def close(self) -> None:
        self.closed = True
        if self.queue is not None:
            self.queue.put_nowait(_CLOSED)


def socket_client(product: Any, *, connect: Any = None) -> TestClient:
    voice_svc = SimpleNamespace(studio_socket_url=PRODUCT_URL, token=PRODUCT_TOKEN)
    return route_client(voice_svc=voice_svc, studio_connect=connect or product.connect)


ORIGIN = {"origin": ALLOWED_ORIGIN}


def test_frames_are_relayed_in_order_with_the_product_token() -> None:
    product = FakeProduct(
        synthesize=[
            {"type": "line-start", "index": 0},
            b"\x01\x02",
            b"\x03",
            {"type": "line-end", "index": 0},
            {"type": "done", "summary": {"status": "completed"}},
        ]
    )
    synthesize = json.dumps({"type": "synthesize", "lines": [{"index": 0, "text": "안녕"}]})

    with socket_client(product).websocket_connect(SOCKET, headers=ORIGIN) as socket:
        socket.send_json({"type": "auth", "token": TOKEN})
        assert socket.receive_json() == {"type": "authed"}
        socket.send_text(synthesize)
        received = [
            socket.receive_json(),
            socket.receive_bytes(),
            socket.receive_bytes(),
            socket.receive_json(),
            socket.receive_json(),
        ]

    assert received == [
        {"type": "line-start", "index": 0},
        b"\x01\x02",
        b"\x03",
        {"type": "line-end", "index": 0},
        {"type": "done", "summary": {"status": "completed"}},
    ]
    assert product.url == PRODUCT_URL
    assert json.loads(product.sent[0]) == {"type": "auth", "token": PRODUCT_TOKEN}
    assert product.sent[1] == synthesize
    assert product.closed


def test_a_wrong_token_never_opens_the_product_socket() -> None:
    product = FakeProduct()
    with socket_client(product).websocket_connect(SOCKET, headers=ORIGIN) as socket:
        socket.send_json({"type": "auth", "token": "wrong"})
        assert socket.receive_json() == {"type": "failed", "message": INVALID_OR_MISSING_TOKEN}
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
    assert closed.value.code == 1008
    assert product.url is None


def test_the_first_frame_must_be_auth() -> None:
    product = FakeProduct()
    with socket_client(product).websocket_connect(SOCKET, headers=ORIGIN) as socket:
        socket.send_json({"type": "classify", "text": "x"})
        assert socket.receive_json() == {"type": "failed", "message": AUTH_REQUIRED}
    assert product.url is None


def test_a_foreign_origin_is_refused_at_the_handshake() -> None:
    product = FakeProduct()
    with pytest.raises(WebSocketDisconnect) as refused_:
        with socket_client(product).websocket_connect(
            SOCKET, headers={"origin": "https://evil.example"}
        ):
            pass
    assert refused_.value.code == 1008
    assert product.url is None


def test_a_caller_without_origin_goes_on_to_the_token_check() -> None:
    product = FakeProduct()
    with socket_client(product).websocket_connect(SOCKET) as socket:
        socket.send_json({"type": "auth", "token": TOKEN})
        assert socket.receive_json() == {"type": "authed"}


def test_a_repeated_auth_is_answered_here_and_not_forwarded() -> None:
    product = FakeProduct()
    with socket_client(product).websocket_connect(SOCKET, headers=ORIGIN) as socket:
        socket.send_json({"type": "auth", "token": TOKEN})
        assert socket.receive_json() == {"type": "authed"}
        socket.send_json({"type": "auth", "token": TOKEN})
        assert socket.receive_json() == {"type": "authed"}
    assert [json.loads(text)["type"] for text in product.sent] == ["auth"]


def test_an_unreachable_product_is_a_failed_frame() -> None:
    async def unreachable(url: str) -> Any:
        raise OSError("connection refused")

    with socket_client(None, connect=unreachable).websocket_connect(
        SOCKET, headers=ORIGIN
    ) as socket:
        socket.send_json({"type": "auth", "token": TOKEN})
        assert socket.receive_json() == {"type": "failed", "message": UPSTREAM_UNREACHABLE}
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
    assert closed.value.code == 1011


def test_a_product_refusal_reaches_the_screen_and_ends_the_session() -> None:
    product = FakeProduct(auth=[{"type": "failed", "message": "invalid token"}, _CLOSED])
    with socket_client(product).websocket_connect(SOCKET, headers=ORIGIN) as socket:
        socket.send_json({"type": "auth", "token": TOKEN})
        assert socket.receive_json() == {"type": "failed", "message": "invalid token"}
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
    assert product.closed
