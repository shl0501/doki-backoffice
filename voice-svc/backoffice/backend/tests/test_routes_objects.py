"""``GET /objects?key=…`` — the S3 proxy the ``<audio>`` elements play from."""

from typing import Any

from fastapi.testclient import TestClient

from app.api.errors import ApiError
from app.api.routes.objects import KEY_REQUIRED
from app.storage.object_store import OBJECT_NOT_FOUND
from tests.conftest import AUTH_HEADER, TOKEN
from tests.route_fakes import CallLog, FakeStoredObject, Stub, route_client

OBJECTS = "/api/v1/objects"
KEY = "runs/20260809-211209/calls/1-A-0.mp3"


def objects_client(open_result: Any) -> tuple[TestClient, CallLog]:
    log = CallLog()
    return route_client(objects=Stub(log, "objects", open=open_result)), log


def stored(*chunks: bytes, content_type: str = "audio/mpeg", length: int | None = None) -> Any:
    return lambda key, **kwargs: FakeStoredObject(chunks, content_type, length)


def test_object_is_streamed_with_its_content_type_and_length() -> None:
    client, log = objects_client(stored(b"ID3", b"audio", length=8))
    response = client.get(OBJECTS, params={"key": KEY}, headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.content == b"ID3audio"
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.headers["content-length"] == "8"
    assert log.args("objects.open") == (KEY,)


def test_an_unknown_length_sends_no_content_length() -> None:
    client, _ = objects_client(stored(b"x", content_type="application/octet-stream"))
    response = client.get(OBJECTS, params={"key": KEY}, headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert "content-length" not in response.headers


def test_a_missing_key_is_400_before_the_store_is_touched() -> None:
    client, log = objects_client(stored(b"x"))
    for response in (
        client.get(OBJECTS, headers=AUTH_HEADER),
        client.get(OBJECTS, params={"key": ""}, headers=AUTH_HEADER),
    ):
        assert response.status_code == 400
        assert response.json() == {"error": KEY_REQUIRED}
    assert log.calls == []


def test_a_key_the_bucket_does_not_have_is_404() -> None:
    client, _ = objects_client(ApiError(404, OBJECT_NOT_FOUND))
    response = client.get(OBJECTS, params={"key": KEY}, headers=AUTH_HEADER)

    assert response.status_code == 404
    assert response.json() == {"error": OBJECT_NOT_FOUND}


def test_the_query_token_plays_audio_without_a_header() -> None:
    client, _ = objects_client(stored(b"ID3"))
    passed = client.get(OBJECTS, params={"key": KEY, "token": TOKEN})
    denied = client.get(OBJECTS, params={"key": KEY, "token": "wrong"})
    anonymous = client.get(OBJECTS, params={"key": KEY})

    assert (passed.status_code, passed.content) == (200, b"ID3")
    assert denied.status_code == 401
    assert anonymous.status_code == 401


def test_the_first_token_parameter_is_the_one_compared() -> None:
    client, _ = objects_client(stored(b"ID3"))
    # URLSearchParams.get() returns the first occurrence; Starlette's own .get() returns the last.
    assert client.get(f"{OBJECTS}?key={KEY}&token={TOKEN}&token=wrong").status_code == 200
    assert client.get(f"{OBJECTS}?key={KEY}&token=wrong&token={TOKEN}").status_code == 401


def test_the_first_key_parameter_wins() -> None:
    client, log = objects_client(stored(b"ID3"))
    client.get(f"{OBJECTS}?key=first.mp3&key=second.mp3", headers=AUTH_HEADER)
    assert log.args("objects.open") == ("first.mp3",)
