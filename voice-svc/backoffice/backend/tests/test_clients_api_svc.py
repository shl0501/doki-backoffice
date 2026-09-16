"""api-svc character lookup: nullable fields, and every failure surfacing as "cannot confirm"."""

import httpx
import pytest

from app.clients.api_svc import (
    ApiSvcClient,
    VoiceCharacter,
    VoiceUsageUnavailable,
    parse_characters,
)
from tests.http_fakes import FakeHttp, json_response, text_response

VOICE_ID = "3f1c9a12-0b6d-4f4e-9a6a-5f6f0f1e2d3c"
EXPECTED_URL = f"http://api-svc:8000/api/v1/admin/voices/{VOICE_ID}/characters"


def make_client(*replies, **kwargs) -> tuple[ApiSvcClient, FakeHttp]:
    http = FakeHttp(*replies)
    kwargs.setdefault("base_url", "http://api-svc:8000/")
    kwargs.setdefault("admin_token", "admin-jwt")
    return ApiSvcClient(client=http.client, **kwargs), http


async def test_lookup_sends_the_admin_bearer_to_the_contract_path() -> None:
    items = [{"id": 7, "name": "루나", "handle": "luna"}]
    client, http = make_client(json_response({"items": items}))
    characters = await client.voice_characters(VOICE_ID)

    assert characters == [VoiceCharacter(id=7, name="루나", handle="luna")]
    assert http.methods == ["GET"]
    assert http.urls == [EXPECTED_URL]
    assert http.calls[0].headers["authorization"] == "Bearer admin-jwt"


async def test_name_and_handle_may_be_null() -> None:
    client, _ = make_client(
        json_response(
            {
                "items": [
                    {"id": 1, "name": None, "handle": "only-handle"},
                    {"id": 2, "name": None, "handle": None},
                ]
            }
        )
    )
    characters = await client.voice_characters(VOICE_ID)
    assert characters == [
        VoiceCharacter(id=1, name=None, handle="only-handle"),
        VoiceCharacter(id=2, name=None, handle=None),
    ]
    # Display fallback: name -> handle -> id.
    assert [character.label for character in characters] == ["only-handle", "2"]
    assert VoiceCharacter(id=3, name="이름", handle="h").label == "이름"


async def test_an_unused_voice_is_an_empty_list_not_a_404() -> None:
    client, _ = make_client(json_response({"items": []}))
    assert await client.voice_characters(VOICE_ID) == []


@pytest.mark.parametrize("status", [401, 403, 404, 422, 500, 503])
async def test_any_non_200_is_cannot_confirm(status: int) -> None:
    client, _ = make_client(json_response({"items": []}, status))
    with pytest.raises(VoiceUsageUnavailable) as raised:
        await client.voice_characters(VOICE_ID)
    assert raised.value.status == 502
    assert raised.value.upstream_status == status
    assert "확인해 주지 않았습니다" in raised.value.message


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("timed out"),
        httpx.ConnectTimeout("timed out"),
    ],
)
async def test_transport_failures_are_cannot_confirm(failure: Exception) -> None:
    client, _ = make_client(failure)
    with pytest.raises(VoiceUsageUnavailable) as raised:
        await client.voice_characters(VOICE_ID)
    assert raised.value.status == 502
    assert raised.value.upstream_status is None
    assert raised.value.message.startswith("api-svc 에 닿지 못해")
    assert isinstance(raised.value.__cause__, httpx.HTTPError)


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"characters": []},
        {"items": {}},
        {"items": [{"name": "이름"}]},
        {"items": [{"id": "7"}]},
        {"items": [{"id": True}]},
        {"items": [{"id": 1, "name": 5}]},
        {"items": [{"id": 1, "handle": []}]},
        {"items": ["nope"]},
    ],
)
async def test_an_unreadable_200_body_is_cannot_confirm(body: object) -> None:
    client, _ = make_client(json_response(body))
    with pytest.raises(VoiceUsageUnavailable) as raised:
        await client.voice_characters(VOICE_ID)
    assert raised.value.status == 502
    assert raised.value.message.endswith("확인할 수 없습니다.")


async def test_a_non_json_200_is_cannot_confirm() -> None:
    client, _ = make_client(text_response("not json"))
    with pytest.raises(VoiceUsageUnavailable):
        await client.voice_characters(VOICE_ID)


async def test_extra_fields_are_ignored_and_ids_keep_their_order() -> None:
    parsed = parse_characters(
        {"items": [{"id": 9, "name": "a", "handle": "h", "active": False}, {"id": 2}]}
    )
    assert [character.id for character in parsed] == [9, 2]
    assert parsed[1] == VoiceCharacter(id=2, name=None, handle=None)


async def test_base_url_trailing_slash_and_timeout() -> None:
    seen: list[float | None] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append((request.extensions.get("timeout") or {}).get("read"))
        return json_response({"items": []})

    client, _ = make_client(record, base_url="http://api-svc:8000///", timeout=1.5)
    assert client.base_url == "http://api-svc:8000"
    await client.voice_characters(VOICE_ID)
    assert seen == [1.5]


async def test_an_owned_client_is_closed() -> None:
    client = ApiSvcClient("http://api-svc:8000", "t")
    await client.aclose()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    await client.aclose()
    assert client._client is None
