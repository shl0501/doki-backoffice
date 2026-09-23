"""S3-compatible object storage (port of ``backoffice/backend/store/object-store.mjs``).

Callers choose the keys; this module never builds them. boto3 is synchronous, so every S3 call
runs in a worker thread. A missing key is ``ApiError(404, "object not found")`` like the legacy
``streamTo``; ``get_bytes`` is new and follows the same rule.
"""

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from botocore.exceptions import ClientError

from app.api.errors import ApiError
from app.config import DEFAULT_S3_REGION, Settings

OBJECT_NOT_FOUND = "object not found"
DEFAULT_CONTENT_TYPE = "application/octet-stream"
STREAM_CHUNK_BYTES = 64 * 1024
MISSING_BUCKET = "S3_BUCKET이 없습니다."
# S3 DeleteObjects takes at most 1000 keys per call.
DELETE_BATCH = 1000


@dataclass(frozen=True)
class S3Config:
    bucket: str
    region: str = DEFAULT_S3_REGION
    endpoint: str | None = None
    force_path_style: bool = False
    access_key_id: str | None = field(default=None, repr=False)
    secret_access_key: str | None = field(default=None, repr=False)


def s3_config_from_settings(settings: Settings) -> S3Config:
    if not settings.s3_bucket:
        raise ValueError(MISSING_BUCKET)
    return S3Config(
        bucket=settings.s3_bucket,
        region=settings.s3_region_value,
        endpoint=settings.s3_endpoint_value,
        force_path_style=settings.s3_path_style,
        access_key_id=settings.s3_access_key_id_value,
        secret_access_key=settings.s3_secret_access_key_value,
    )


def s3_client_kwargs(config: S3Config) -> dict[str, Any]:
    """boto3 client arguments equivalent to the legacy ``S3Client`` options."""

    kwargs: dict[str, Any] = {"region_name": config.region or DEFAULT_S3_REGION}
    if config.endpoint:
        kwargs["endpoint_url"] = config.endpoint
    if config.force_path_style:
        from botocore.config import Config

        kwargs["config"] = Config(s3={"addressing_style": "path"})
    # Explicit credentials only with an access key id; otherwise the default provider chain.
    if config.access_key_id:
        kwargs["aws_access_key_id"] = config.access_key_id
        kwargs["aws_secret_access_key"] = config.secret_access_key
    return kwargs


def build_s3_client(config: S3Config) -> Any:
    import boto3

    return boto3.session.Session().client("s3", **s3_client_kwargs(config))


def is_missing_object(error: BaseException) -> bool:
    """``NoSuchKey`` / ``NotFound`` or an HTTP 404 from S3."""

    if not isinstance(error, ClientError):
        return False
    code = error.response.get("Error", {}).get("Code")
    status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in {"NoSuchKey", "NotFound", "404"} or status == 404


@dataclass(frozen=True)
class StoredObject:
    key: str
    content_type: str
    # None when S3 reported no (or a zero) length; the legacy handler then sent no content-length.
    content_length: int | None
    chunks: AsyncIterator[bytes]


async def _iter_body(body: Any, chunk_size: int) -> AsyncIterator[bytes]:
    try:
        while True:
            chunk = await asyncio.to_thread(body.read, chunk_size)
            if not chunk:
                return
            yield chunk
    finally:
        body.close()


class ObjectStore:
    def __init__(self, bucket: str | None, client_factory: Callable[[], Any]) -> None:
        if not bucket:
            raise ValueError(MISSING_BUCKET)
        self.bucket = bucket
        self._client_factory = client_factory
        self._client: Any = None
        self._client_lock = threading.Lock()

    @classmethod
    def from_config(cls, config: S3Config) -> "ObjectStore":
        return cls(config.bucket, lambda: build_s3_client(config))

    def _s3(self) -> Any:
        # Created on first use, like the legacy lazily imported SDK client.
        with self._client_lock:
            if self._client is None:
                self._client = self._client_factory()
            return self._client

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> dict[str, Any]:
        def put() -> None:
            self._s3().put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

        await asyncio.to_thread(put)
        return {"key": key, "bytes": len(data)}

    async def _get_object(self, key: str) -> dict[str, Any]:
        def get() -> dict[str, Any]:
            return self._s3().get_object(Bucket=self.bucket, Key=key)

        try:
            return await asyncio.to_thread(get)
        except ClientError as error:
            if is_missing_object(error):
                raise ApiError(404, OBJECT_NOT_FOUND) from None
            raise

    async def open(self, key: str, *, chunk_size: int = STREAM_CHUNK_BYTES) -> StoredObject:
        """Fetch an object for streaming. Iterate ``chunks`` to the end (or close it)."""

        response = await self._get_object(key)
        content_type = response.get("ContentType")
        return StoredObject(
            key=key,
            content_type=DEFAULT_CONTENT_TYPE if content_type is None else content_type,
            content_length=response.get("ContentLength") or None,
            chunks=_iter_body(response["Body"], chunk_size),
        )

    async def list_keys(self, prefix: str) -> dict[str, int]:
        """Every key under ``prefix`` with its size (paginated). An empty prefix is refused —
        never list a whole bucket."""

        if not prefix:
            raise ValueError("list_keys needs a prefix")

        def listing() -> dict[str, int]:
            keys: dict[str, int] = {}
            paginator = self._s3().get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                for item in page.get("Contents") or []:
                    keys[item["Key"]] = int(item.get("Size") or 0)
            return keys

        return await asyncio.to_thread(listing)

    async def get_bytes(self, key: str) -> bytes:
        response = await self._get_object(key)
        body = response["Body"]
        try:
            return await asyncio.to_thread(body.read)
        finally:
            body.close()

    async def delete_keys(self, keys: list[str]) -> list[str]:
        """Delete ``keys`` in batches. Returns the keys S3 refused — ``DeleteObjects`` reports a
        partial failure in the response body (``Errors``), never as an exception, so a caller
        that ignores the return value cannot tell "best effort" from "done"."""

        def batch(chunk: list[str]) -> list[str]:
            response = self._s3().delete_objects(
                Bucket=self.bucket,
                Delete={"Objects": [{"Key": key} for key in chunk], "Quiet": True},
            )
            return [str(error.get("Key")) for error in response.get("Errors") or []]

        failed: list[str] = []
        for start in range(0, len(keys), DELETE_BATCH):
            failed.extend(await asyncio.to_thread(batch, keys[start : start + DELETE_BATCH]))
        return failed

    async def delete_prefix(self, prefix: str) -> dict[str, Any]:
        """Everything under ``prefix`` (listed first, so an empty prefix is refused the same
        way). ``{"listed": n, "failed": [keys]}``."""

        keys = list(await self.list_keys(prefix))
        failed = await self.delete_keys(keys) if keys else []
        return {"listed": len(keys), "failed": failed}

    def close(self) -> None:
        with self._client_lock:
            client, self._client = self._client, None
        if client is not None and hasattr(client, "close"):
            client.close()
