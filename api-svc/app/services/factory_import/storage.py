"""S3 — 업로드 주소를 서명해 주고, 올라왔는지 확인하고, 지운다.

키는 api-svc 규칙(ADR-0032)을 따른다: `api-svc/{public|protected}/characters/{id}/{assetId}/{variant}.{ext}`.
assetId 는 이 서비스가 무작위로 정한다. 공개 등급은 api-svc `storage/keys.py` 의 PUBLIC_KINDS 뿐이다.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from app.config import get_settings
from app.services.factory_import.errors import FactoryImportError, Unavailable
from app.services.storage.s3 import CACHE_CONTROL, SERVICE_PREFIX, _client

#: api-svc storage/keys.py PUBLIC_KINDS 와 같다. 여기 없는 종류는 전부 protected 다.
PUBLIC_KINDS = frozenset({"profile_photo", "story_card", "blur_preview"})
UPLOAD_TTL_SECONDS = 3600
_VARIANT = re.compile(r"^[a-z0-9_]+$")
_EXT = re.compile(r"^[a-z0-9]+$")


def _bucket() -> str:
    bucket = get_settings().aws_s3_bucket.strip()
    if not bucket:
        raise Unavailable("미디어 버킷 설정이 없어요(AWS_S3_BUCKET)")
    return bucket


def access_class(kind: str) -> str:
    return "public" if kind in PUBLIC_KINDS else "protected"


def plan_uploads(character_id: int, files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """files: [{ref, asset, kind, variant, ext, contentType}]. 같은 asset 은 같은 폴더에 둔다."""
    if not files:
        raise FactoryImportError("올릴 파일이 없어요")
    assets: dict[str, tuple[str, str]] = {}
    planned = []
    seen_refs = set()
    for item in files:
        ref, asset = item.get("ref"), item.get("asset") or item.get("ref")
        kind, variant, ext = item.get("kind", ""), item.get("variant", "original"), str(item.get("ext", "")).lower()
        content_type = item.get("contentType") or "application/octet-stream"
        if not isinstance(ref, str) or not ref or ref in seen_refs:
            raise FactoryImportError(f"파일 ref 가 비었거나 겹쳐요: {ref}")
        seen_refs.add(ref)
        if not _VARIANT.match(str(variant)) or not _EXT.match(ext):
            raise FactoryImportError(f"{ref}: variant·ext 형식이 아니에요")
        access = access_class(str(kind))
        if asset in assets and assets[asset][1] != access:
            raise FactoryImportError(f"{ref}: 한 자산(asset)에는 한 등급만 둬요")
        asset_id, _ = assets.setdefault(asset, (uuid.uuid4().hex, access))
        key = f"{SERVICE_PREFIX}/{access}/characters/{character_id}/{asset_id}/{variant}.{ext}"
        planned.append({"ref": ref, "key": key, "contentType": content_type})
    return planned


def presign(planned: list[dict[str, Any]]) -> list[dict[str, Any]]:
    bucket, client = _bucket(), _client()
    out = []
    for item in planned:
        url = client.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": bucket,
                "Key": item["key"],
                "ContentType": item["contentType"],
                "CacheControl": CACHE_CONTROL,
            },
            ExpiresIn=UPLOAD_TTL_SECONDS,
        )
        out.append(
            {
                **item,
                "method": "PUT",
                "url": url,
                "headers": {"Content-Type": item["contentType"], "Cache-Control": CACHE_CONTROL},
            }
        )
    return out


def missing_objects(keys: list[tuple[str, int | None]]) -> list[str]:
    """올라오지 않았거나 크기가 다른 키."""
    from botocore.exceptions import ClientError

    bucket, client = _bucket(), _client()
    problems = []
    for key, size in keys:
        try:
            head = client.head_object(Bucket=bucket, Key=key)
        except ClientError:
            problems.append(key)
            continue
        if size is not None and int(head.get("ContentLength", -1)) != size:
            problems.append(f"{key}(크기 {head.get('ContentLength')} ≠ {size})")
    return problems


def delete_objects(keys: list[str]) -> int:
    owned = [k for k in keys if k.startswith(f"{SERVICE_PREFIX}/") and "/characters/" in k]
    if not owned:
        return 0
    bucket, client = _bucket(), _client()
    deleted = 0
    for start in range(0, len(owned), 1000):
        chunk = owned[start : start + 1000]
        result = client.delete_objects(
            Bucket=bucket, Delete={"Objects": [{"Key": k} for k in chunk], "Quiet": True}
        )
        deleted += len(chunk) - len(result.get("Errors") or [])
    return deleted
