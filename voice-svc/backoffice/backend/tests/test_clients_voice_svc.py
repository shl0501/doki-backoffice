"""VoiceSvcClient: URLs, headers, the recipe TTL cache and the unified error shape.

Mirrors the legacy JS tests tests/voice-svc-client.test.mjs and voice-lab http-clients.test.mjs.
"""

import httpx
import pytest

from app.clients.voice_svc import (
    DEFAULT_BASE,
    VoiceSvcClient,
    VoiceSvcError,
    resolve_base,
    strip_trailing_slashes,
)
from tests.http_fakes import FakeHttp, json_response, text_response


def make_client(*replies, **kwargs) -> tuple[VoiceSvcClient, FakeHttp]:
    http = FakeHttp(*replies)
    kwargs.setdefault("base", "http://voice:8787/")
    kwargs.setdefault("token", "bo-token")
    return VoiceSvcClient(client=http.client, **kwargs), http


async def test_backoffice_and_product_faces_use_one_token() -> None:
    client, http = make_client(json_response({"ok": True, "recipe_version": "x"}))
    await client.publish("v-1", {"name": "n"}, idempotency_key="pub-1")
    await client.retire("v-1")
    await client.published("v-1")
    await client.recipe()
    await client.recipe()  # cached — no second request

    assert list(zip(http.methods, http.urls, strict=True)) == [
        ("PUT", "http://voice:8787/api/v1/backoffice/voices/v-1/publish"),
        ("POST", "http://voice:8787/api/v1/backoffice/voices/v-1/retire"),
        ("GET", "http://voice:8787/api/v1/backoffice/voices/v-1"),
        ("GET", "http://voice:8787/api/v1/tts/recipe"),
    ]
    assert http.calls[0].headers["authorization"] == "Bearer bo-token"
    assert http.calls[0].headers["idempotency-key"] == "pub-1"
    assert http.calls[0].headers["content-type"] == "application/json"
    assert http.body(0) == {"name": "n"}
    assert http.body(1) == {}


async def test_delete_is_a_bodiless_backoffice_delete_with_the_same_error_shape() -> None:
    client, http = make_client(
        json_response({"voice_id": "v-1", "deleted": True, "published_openings": 1}),
        json_response({"error": "voice not found"}, 404),
        json_response({"error": "voice is active"}, 409),
    )
    assert (await client.delete("v-1"))["published_openings"] == 1
    assert (http.methods[0], http.urls[0]) == (
        "DELETE",
        "http://voice:8787/api/v1/backoffice/voices/v-1",
    )
    assert http.calls[0].headers["authorization"] == "Bearer bo-token"
    assert "content-type" not in http.calls[0].headers

    for upstream, detail in ((404, "voice not found"), (409, "voice is active")):
        with pytest.raises(VoiceSvcError) as raised:
            await client.delete("v-1")
        assert (raised.value.status, raised.value.upstream_status) == (502, upstream)
        assert raised.value.upstream_body == detail


async def test_publish_without_idempotency_key_sends_no_header() -> None:
    client, http = make_client(json_response({"ok": True}))
    await client.publish("v-1", {"name": "n"})
    assert "idempotency-key" not in http.calls[0].headers


async def test_voice_id_is_url_encoded() -> None:
    client, http = make_client(json_response({}))
    await client.publish("a/b?c", {})
    assert http.urls[0] == "http://voice:8787/api/v1/backoffice/voices/a%2Fb%3Fc/publish"


async def test_product_face_paths_and_asset_bytes() -> None:
    client, http = make_client(
        json_response({"sets": []}),
        json_response({"cues": []}),
        json_response({"lines": []}),
        httpx.Response(200, content=b"\x01\x02"),
    )
    assert await client.voices() == {"sets": []}
    assert await client.voice_capabilities() == {"cues": []}
    assert await client.classify({"lines": [{"index": 0, "text": "안녕"}]}) == {"lines": []}
    assert await client.audio_asset("asset 1") == b"\x01\x02"

    assert http.urls == [
        "http://voice:8787/api/v1/voices",
        "http://voice:8787/api/v1/voice-capabilities",
        "http://voice:8787/api/v1/classify",
        "http://voice:8787/api/v1/tts/assets/asset%201/content",
    ]
    assert http.methods == ["GET", "GET", "POST", "GET"]
    assert http.body(2) == {"lines": [{"index": 0, "text": "안녕"}]}
    assert client.classify_endpoint == "http://voice:8787/api/v1/classify"


async def test_the_asset_deletion_queue_is_not_ported() -> None:
    # Plan item (a): the product API removed those routes; the client must not know them.
    client, _ = make_client()
    for gone in ("pending_asset_deletions", "complete_asset_deletion"):
        assert not hasattr(client, gone), gone


async def test_recipe_cache_expires_after_the_ttl() -> None:
    now = [1000.0]
    client, http = make_client(
        json_response({"recipe_version": "1"}),
        json_response({"recipe_version": "2"}),
        clock=lambda: now[0],
    )
    assert await client.recipe() == {"recipe_version": "1"}
    now[0] += 59.9
    assert await client.recipe() == {"recipe_version": "1"}
    assert len(http.calls) == 1
    now[0] += 0.2
    assert await client.recipe() == {"recipe_version": "2"}
    assert len(http.calls) == 2


async def test_non_2xx_carries_status_502_and_the_upstream_code() -> None:
    client, _ = make_client(json_response({"error": "duplicate name"}, 409))
    with pytest.raises(VoiceSvcError) as raised:
        await client.publish("v", {})
    error = raised.value
    assert error.status == 502
    assert error.upstream_status == 409
    assert error.upstream_body == "duplicate name"
    assert error.message == (
        "제품 API 409 (http://voice:8787/api/v1/backoffice/voices/v/publish): duplicate name"
    )


async def test_error_detail_falls_back_to_message_then_body_then_text() -> None:
    client, _ = make_client(json_response({"message": "nope"}, 500))
    with pytest.raises(VoiceSvcError) as raised:
        await client.retire("v")
    assert raised.value.upstream_body == "nope"

    client, _ = make_client(json_response({"a": 1}, 500))
    with pytest.raises(VoiceSvcError) as raised:
        await client.retire("v")
    assert raised.value.upstream_body == '{"a":1}'

    client, _ = make_client(text_response("x" * 900, 502))
    with pytest.raises(VoiceSvcError) as raised:
        await client.retire("v")
    assert raised.value.upstream_body == "x" * 500


async def test_connection_failure_and_timeout_have_no_upstream_status() -> None:
    for failure in (httpx.ConnectError("ECONNREFUSED"), httpx.ReadTimeout("timed out")):
        client, _ = make_client(failure)
        with pytest.raises(VoiceSvcError) as raised:
            await client.retire("v")
        assert raised.value.status == 502
        assert raised.value.upstream_status is None
        assert raised.value.message.startswith("제품 API 에 닿지 못했습니다")
        assert isinstance(raised.value.__cause__, httpx.HTTPError)


async def test_non_json_success_body_is_an_error_not_a_silent_none() -> None:
    client, _ = make_client(text_response("not json", 200))
    with pytest.raises(VoiceSvcError) as raised:
        await client.published("v")
    assert raised.value.status == 502
    assert "JSON" in raised.value.message


async def test_recipe_failure_is_not_cached() -> None:
    client, http = make_client(json_response({"error": "boom"}, 500), json_response({"ok": 1}))
    with pytest.raises(VoiceSvcError):
        await client.recipe()
    assert await client.recipe() == {"ok": 1}
    assert len(http.calls) == 2


async def test_without_a_token_no_authorization_header_is_sent() -> None:
    client, http = make_client(json_response({}), token=None)
    await client.voices()
    assert "authorization" not in http.calls[0].headers


async def test_base_url_fallbacks_and_trailing_slashes() -> None:
    assert resolve_base(None, None) == DEFAULT_BASE
    assert resolve_base(None, "http://fallback:8787") == "http://fallback:8787"
    assert resolve_base("http://primary:8787/", "http://fallback:8787") == "http://primary:8787"
    # An empty string counts as unset, like JS `||`.
    assert resolve_base("", "http://fallback:8787/") == "http://fallback:8787"
    assert strip_trailing_slashes("http://x:1///") == "http://x:1"
    assert VoiceSvcClient(base="http://x:8787//").base == "http://x:8787"


async def test_timeouts_come_from_the_client_configuration() -> None:
    seen: list[float | None] = []

    def record(request: httpx.Request) -> httpx.Response:
        timeout = request.extensions.get("timeout") or {}
        seen.append(timeout.get("read"))
        return json_response({})

    client, _ = make_client(record, timeout=30.0, product_timeout=120.0)
    await client.published("v")
    await client.voices()
    assert seen == [30.0, 120.0]


async def test_an_owned_client_is_created_lazily_and_closed() -> None:
    client = VoiceSvcClient(base="http://voice:8787")
    assert client._client is None
    await client.aclose()  # no client was created: closing is a no-op
    transport = httpx.MockTransport(lambda request: json_response({}))
    client._client = httpx.AsyncClient(transport=transport)
    await client.aclose()
    assert client._client is None


# ----- Studio relay --------------------------------------------------------------------------


async def test_tones_is_a_product_face_get() -> None:
    client, http = make_client(json_response({"tones": {"sad": {"hue": "blue"}}}))
    assert await client.tones() == {"tones": {"sad": {"hue": "blue"}}}
    assert (http.methods, http.urls) == (["GET"], ["http://voice:8787/api/v1/tones"])
    assert http.calls[0].headers["authorization"] == "Bearer bo-token"


async def test_open_audio_asset_streams_the_body_with_its_type_and_length() -> None:
    client, http = make_client(
        httpx.Response(
            200,
            content=b"RIFFdata",
            headers={"content-type": "audio/wav", "content-length": "8"},
        )
    )
    stream = await client.open_audio_asset("asset 1")
    chunks = [chunk async for chunk in stream.aiter_bytes()]
    await stream.aclose()

    assert b"".join(chunks) == b"RIFFdata"
    assert (stream.content_type, stream.content_length) == ("audio/wav", 8)
    assert http.urls == ["http://voice:8787/api/v1/tts/assets/asset%201/content"]
    assert http.calls[0].headers["authorization"] == "Bearer bo-token"


async def test_open_audio_asset_defaults_the_type_for_raw_pcm() -> None:
    client, _ = make_client(httpx.Response(200, content=b"\x00\x01"))
    stream = await client.open_audio_asset("a")
    assert stream.content_type == "application/octet-stream"
    await stream.aclose()


async def test_open_audio_asset_refusal_keeps_the_upstream_status() -> None:
    client, _ = make_client(json_response({"error": "asset not stored", "status": "pending"}, 409))
    with pytest.raises(VoiceSvcError) as caught:
        await client.open_audio_asset("a")
    error = caught.value
    assert (error.status, error.upstream_status) == (502, 409)
    assert "asset not stored" in error.message


async def test_open_audio_asset_connect_failure_has_no_upstream_status() -> None:
    client, _ = make_client(httpx.ConnectError("refused"))
    with pytest.raises(VoiceSvcError) as caught:
        await client.open_audio_asset("a")
    assert (caught.value.status, caught.value.upstream_status) == (502, None)


def test_studio_socket_url_swaps_the_scheme() -> None:
    assert (
        VoiceSvcClient("http://voice:8787/").studio_socket_url
        == "ws://voice:8787/api/v1/tts/studio"
    )
    assert (
        VoiceSvcClient("https://voice.internal").studio_socket_url
        == "wss://voice.internal/api/v1/tts/studio"
    )
    assert VoiceSvcClient("http://v", "t").token == "t"
    assert VoiceSvcClient("http://v", "").token is None
