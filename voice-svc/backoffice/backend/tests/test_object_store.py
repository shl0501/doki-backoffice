"""Object store against a stubbed boto3 client (botocore Stubber, no network)."""

import io
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.response import StreamingBody
from botocore.stub import Stubber

from app.api.errors import ApiError
from app.storage.object_store import (
    ObjectStore,
    S3Config,
    is_missing_object,
    s3_client_kwargs,
)

BUCKET = "voice-backoffice"


@pytest.fixture
def s3() -> Any:
    client = boto3.session.Session().client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="fake-access-key",
        aws_secret_access_key="fake-secret-key",
    )
    yield client
    client.close()


def body(data: bytes) -> StreamingBody:
    return StreamingBody(io.BytesIO(data), len(data))


async def test_put_bytes_uploads_with_content_type(s3: Any) -> None:
    store = ObjectStore(BUCKET, lambda: s3)
    with Stubber(s3) as stub:
        stub.add_response(
            "put_object",
            {},
            {
                "Bucket": BUCKET,
                "Key": "runs/r1/outputs/A-01.mp3",
                "Body": b"ID3 ",
                "ContentType": "audio/mpeg",
            },
        )
        result = await store.put_bytes("runs/r1/outputs/A-01.mp3", b"ID3 ", "audio/mpeg")
        stub.assert_no_pending_responses()
    assert result == {"key": "runs/r1/outputs/A-01.mp3", "bytes": 4}


async def test_get_bytes_reads_the_whole_object(s3: Any) -> None:
    store = ObjectStore(BUCKET, lambda: s3)
    with Stubber(s3) as stub:
        stub.add_response(
            "get_object",
            {"Body": body(b"RIFFdata"), "ContentType": "audio/wav", "ContentLength": 8},
            {"Bucket": BUCKET, "Key": "generation-jobs/j/cand-0.wav"},
        )
        assert await store.get_bytes("generation-jobs/j/cand-0.wav") == b"RIFFdata"


async def test_open_streams_chunks_with_metadata(s3: Any) -> None:
    store = ObjectStore(BUCKET, lambda: s3)
    with Stubber(s3) as stub:
        stub.add_response(
            "get_object",
            {"Body": body(b"hello"), "ContentType": "audio/mpeg", "ContentLength": 5},
            {"Bucket": BUCKET, "Key": "k.mp3"},
        )
        stored = await store.open("k.mp3", chunk_size=2)
        chunks = [chunk async for chunk in stored.chunks]
    assert chunks == [b"he", b"ll", b"o"]
    assert (stored.content_type, stored.content_length) == ("audio/mpeg", 5)


async def test_open_defaults_content_type_and_omits_zero_length(s3: Any) -> None:
    store = ObjectStore(BUCKET, lambda: s3)
    with Stubber(s3) as stub:
        stub.add_response(
            "get_object", {"Body": body(b""), "ContentLength": 0}, {"Bucket": BUCKET, "Key": "e"}
        )
        stored = await store.open("e")
        assert [chunk async for chunk in stored.chunks] == []
    assert stored.content_type == "application/octet-stream"
    assert stored.content_length is None


@pytest.mark.parametrize(("code", "status"), [("NoSuchKey", 404), ("NoSuchBucket", 404)])
@pytest.mark.parametrize("method", ["get_bytes", "open"])
async def test_missing_object_is_api_404(s3: Any, code: str, status: int, method: str) -> None:
    store = ObjectStore(BUCKET, lambda: s3)
    with Stubber(s3) as stub:
        stub.add_client_error("get_object", service_error_code=code, http_status_code=status)
        with pytest.raises(ApiError) as raised:
            await getattr(store, method)("no/such/key.wav")
    assert (raised.value.status, raised.value.message) == (404, "object not found")


async def test_other_s3_errors_propagate(s3: Any) -> None:
    store = ObjectStore(BUCKET, lambda: s3)
    with Stubber(s3) as stub:
        stub.add_client_error("get_object", service_error_code="AccessDenied", http_status_code=403)
        with pytest.raises(ClientError):
            await store.get_bytes("k")


async def test_delete_keys_batches_by_1000_and_returns_the_keys_s3_refused(s3: Any) -> None:
    store = ObjectStore(BUCKET, lambda: s3)
    keys = [f"voice-designs/d/r0-c{i}.mp3" for i in range(1001)]
    with Stubber(s3) as stub:
        stub.add_response(
            "delete_objects",
            {"Errors": [{"Key": keys[3], "Code": "AccessDenied", "Message": "no"}]},
            {
                "Bucket": BUCKET,
                "Delete": {"Objects": [{"Key": key} for key in keys[:1000]], "Quiet": True},
            },
        )
        stub.add_response(
            "delete_objects",
            {},
            {"Bucket": BUCKET, "Delete": {"Objects": [{"Key": keys[1000]}], "Quiet": True}},
        )
        failed = await store.delete_keys(keys)
        stub.assert_no_pending_responses()
    # A partial failure is in the body, not an exception — it must surface as a return value.
    assert failed == [keys[3]]


async def test_delete_keys_with_nothing_to_delete_makes_no_call(s3: Any) -> None:
    store = ObjectStore(BUCKET, lambda: s3)
    with Stubber(s3):
        assert await store.delete_keys([]) == []


async def test_delete_prefix_lists_then_deletes_and_refuses_an_empty_prefix(s3: Any) -> None:
    store = ObjectStore(BUCKET, lambda: s3)
    with Stubber(s3) as stub:
        stub.add_response(
            "list_objects_v2",
            {
                "Contents": [
                    {"Key": "generation-jobs/j/a.wav", "Size": 1},
                    {"Key": "generation-jobs/j/b.wav", "Size": 2},
                ]
            },
            {"Bucket": BUCKET, "Prefix": "generation-jobs/j/"},
        )
        stub.add_response(
            "delete_objects",
            {},
            {
                "Bucket": BUCKET,
                "Delete": {
                    "Objects": [
                        {"Key": "generation-jobs/j/a.wav"},
                        {"Key": "generation-jobs/j/b.wav"},
                    ],
                    "Quiet": True,
                },
            },
        )
        assert await store.delete_prefix("generation-jobs/j/") == {"listed": 2, "failed": []}
        stub.assert_no_pending_responses()

    with pytest.raises(ValueError, match="prefix"):
        await store.delete_prefix("")


async def test_delete_prefix_with_no_objects_deletes_nothing(s3: Any) -> None:
    store = ObjectStore(BUCKET, lambda: s3)
    with Stubber(s3) as stub:
        stub.add_response("list_objects_v2", {}, {"Bucket": BUCKET, "Prefix": "voice-designs/x/"})
        assert await store.delete_prefix("voice-designs/x/") == {"listed": 0, "failed": []}
        stub.assert_no_pending_responses()


def test_is_missing_object_recognises_head_404() -> None:
    error = ClientError(
        {"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}}, "HeadObject"
    )
    assert is_missing_object(error)
    assert not is_missing_object(ValueError("x"))


def test_client_is_created_lazily_once() -> None:
    created: list[object] = []

    def factory() -> object:
        created.append(object())
        return created[-1]

    store = ObjectStore(BUCKET, factory)
    assert created == []
    assert store._s3() is store._s3()
    assert len(created) == 1


def test_bucket_is_required() -> None:
    with pytest.raises(ValueError, match="S3_BUCKET"):
        ObjectStore("", lambda: None)


def test_client_kwargs_follow_the_legacy_options() -> None:
    minimal = s3_client_kwargs(S3Config(bucket="b"))
    assert minimal == {"region_name": "us-east-1"}

    full = s3_client_kwargs(
        S3Config(
            bucket="b",
            region="ap-northeast-2",
            endpoint="http://localhost:9010",
            force_path_style=True,
            access_key_id="fake-id",
            secret_access_key="fake-secret",
        )
    )
    assert full["region_name"] == "ap-northeast-2"
    assert full["endpoint_url"] == "http://localhost:9010"
    assert full["config"].s3 == {"addressing_style": "path"}
    assert (full["aws_access_key_id"], full["aws_secret_access_key"]) == ("fake-id", "fake-secret")

    # A secret without an access key id is ignored (default credential chain), like the JS client.
    assert "aws_secret_access_key" not in s3_client_kwargs(
        S3Config(bucket="b", secret_access_key="s")
    )
    assert "fake-secret" not in repr(
        S3Config(bucket="b", access_key_id="i", secret_access_key="fake-secret")
    )
