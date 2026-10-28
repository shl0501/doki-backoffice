from __future__ import annotations

import mimetypes
import os
from uuid import uuid4

from app.config import get_settings

# ADR-0007: 모든 미디어는 캐릭터 종속. category는 용도 축.
# actions: 캐릭터 고유 행동(유저 클릭 발동) 영상 (ADR-0013).
CATEGORIES = ("shorts", "gallery", "profile", "reactions", "chat", "calls", "actions")

# 자산은 내용이 바뀌면 키(assetId)가 바뀌므로 같은 키의 내용은 변하지 않는다 —
# 영구 캐싱이 안전하다. 이 헤더가 없으면 iOS URLCache 가 보관 기간을 추측하고
# 매번 "아직 유효한가"를 되묻는 왕복이 생긴다.
CACHE_CONTROL = "public, max-age=31536000, immutable"

#: 이 자산들의 메타데이터(file_store)를 소유하는 서비스 = api-svc. 백오피스는 그 이름으로 쓴다.
#: 환경의 미디어 버킷은 하나이고 서비스는 최상위 접두사로 갈린다(infra v3/006, ADR-0007).
#: 상수인 이유는 api-svc `storage/s3.py` 와 같다 — 설정으로 두면 어긋난 값이 다른 배치를 만든다.
SERVICE_PREFIX = "api-svc"


class StorageError(Exception):
    """S3 미설정·업로드·삭제 실패 등 스토리지 계층 오류."""


def service_key(*parts: str) -> str:
    """소유 서비스 접두사 아래의 객체 키를 만든다."""
    tail = "/".join(p.strip("/") for p in parts if p)
    return f"{SERVICE_PREFIX}/{tail}"


def s3_enabled() -> bool:
    """버킷 이름만 있으면 켜진다. 자격은 정적 키(.env)거나 실행 환경의 기본 자격 체인이다."""
    return bool(get_settings().aws_s3_bucket.strip())


def _client():
    try:
        import boto3
    except ImportError as exc:  # pragma: no cover - 의존성 미설치 방어
        raise StorageError("boto3가 설치되어 있지 않습니다. `uv sync`를 실행하세요.") from exc

    s = get_settings()
    kwargs: dict[str, str] = {"region_name": s.aws_s3_region}
    # 정적 키가 있으면 그것을, 없으면 boto3 기본 자격 체인(프로필·역할)을 쓴다.
    if s.aws_access_key_id.strip() and s.aws_secret_access_key.strip():
        kwargs["aws_access_key_id"] = s.aws_access_key_id.strip()
        kwargs["aws_secret_access_key"] = s.aws_secret_access_key.strip()
    # 엔드포인트를 주면 S3 호환 스토리지(R2·MinIO 등)로 붙는다. put/list/delete 는
    # 전부 S3 API 그대로라 호출부는 바뀌지 않는다.
    if s.aws_s3_endpoint_url.strip():
        kwargs["endpoint_url"] = s.aws_s3_endpoint_url.strip().rstrip("/")
    return boto3.client("s3", **kwargs)


def public_url(key: str) -> str:
    """읽기용 공개 URL. `CDN_BASE_URL + key` 조립이 정상 경로다.

    CDN 미설정 시 스토리지 엔드포인트로 폴백하지만, 버킷이 비공개면 그 URL 은 403 이다.
    API 는 200 에 URL 을 담아 돌려주므로 서버 로그에는 아무것도 안 남고 앱에서만
    영상이 안 나온다 — 환경을 새로 세팅할 때 CDN_BASE_URL 을 반드시 채운다.
    """
    s = get_settings()
    key = key.lstrip("/")
    if s.cdn_base_url.strip():
        return f"{s.cdn_base_url.rstrip('/')}/{key}"
    # S3 호환 스토리지는 path-style(엔드포인트/버킷/키)로 조립한다.
    if s.aws_s3_endpoint_url.strip():
        endpoint = s.aws_s3_endpoint_url.strip().rstrip("/")
        return f"{endpoint}/{s.aws_s3_bucket}/{key}"
    return f"https://{s.aws_s3_bucket}.s3.{s.aws_s3_region}.amazonaws.com/{key}"


def _guess_type(filename: str, fallback: str | None) -> str:
    if fallback:
        return fallback
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def _parse_key(key: str) -> dict | None:
    """api-svc/characters/{cid}/{category}/{assetId}/{variant}.{ext} 를 파싱. 규약 밖이면 None.

    `characters` 세그먼트 위치를 찾아 읽으므로 서비스 접두사 유무에 무관하다.
    """
    parts = key.split("/")
    try:
        i = parts.index("characters")
    except ValueError:
        return None
    if len(parts) < i + 5:
        return None
    cid, category, asset_id = parts[i + 1], parts[i + 2], parts[i + 3]
    variant = os.path.splitext(parts[i + 4])[0]
    return {"character_id": cid, "category": category, "asset_id": asset_id, "variant": variant}


def asset_id_from_key(key: str) -> str | None:
    meta = _parse_key(key)
    return meta["asset_id"] if meta else None


def asset_prefix(character_id: int, category: str, asset_id: str) -> str:
    """asset 폴더의 S3 key prefix (DB file_store.key 매칭·S3 삭제 공용).

    DB `file_store.key` 와 시드가 전부 `api-svc/characters/...` 형태다 — 여기와 `upload` 가
    같은 `service_key` 로 만들어야 LIKE 매칭과 S3 삭제가 어긋나지 않는다.
    """
    return service_key("characters", str(character_id), category, asset_id) + "/"


def upload(
    *,
    character_id: int,
    category: str,
    content: bytes,
    filename: str,
    content_type: str | None = None,
    asset_id: str | None = None,
    variant: str = "original",
) -> dict:
    """단일 원본 파일을 assetId 폴더에 저장하고 asset 메타를 반환한다.

    variant는 같은 asset 폴더 안의 파일 이름이다(기본 original, 역재생본은 reverse).
    asset_id를 주면 그 값을 폴더 이름으로 쓴다(예: 생성 카탈로그의 clip_key). S3 경로만 보고도
    무슨 영상인지 알 수 있고, 같은 클립을 다시 만들면 같은 키에 덮어써져 중복이 생기지 않는다.
    생략하면 기존처럼 uuid를 새로 발급한다.
    """
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_* 값 확인).")

    from botocore.exceptions import BotoCoreError, ClientError

    asset_id = asset_id or uuid4().hex
    ext = os.path.splitext(filename)[1].lower()
    key = service_key("characters", str(character_id), category, asset_id, f"{variant}{ext}")

    try:
        _client().put_object(
            Bucket=get_settings().aws_s3_bucket,
            Key=key,
            Body=content,
            ContentType=_guess_type(filename, content_type),
            CacheControl=CACHE_CONTROL,
        )
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc

    return {
        "character_id": character_id,
        "category": category,
        "asset_id": asset_id,
        "key": key,
        "url": public_url(key),
    }


def upload_content(
    *, character_id: int, content: bytes, filename: str,
    content_type: str | None = None,
) -> dict:
    """Store a new feed/post asset where the live API's signed media URLs can read it.

    The access class is about storage, not the current price: even free feed media
    lives under protected so changing a post to paid never exposes its original.
    """
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_* 값 확인).")
    from botocore.exceptions import BotoCoreError, ClientError

    asset_id = uuid4().hex
    ext = os.path.splitext(filename)[1].lower() or (mimetypes.guess_extension(content_type or "") or "")
    if not ext or not ext[1:].isalnum():
        raise StorageError("파일 확장자를 확인할 수 없습니다.")
    key = service_key("protected", "characters", str(character_id), asset_id, f"original{ext}")
    try:
        _client().put_object(
            Bucket=get_settings().aws_s3_bucket, Key=key, Body=content,
            ContentType=_guess_type(filename, content_type), CacheControl=CACHE_CONTROL,
        )
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc
    return {"character_id": character_id, "asset_id": asset_id, "key": key, "url": public_url(key)}


def exists(key: str) -> bool:
    """키가 이미 있는지. 캐시 적중 확인용이라 실패는 '없음'으로 본다."""
    if not s3_enabled():
        return False

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        _client().head_object(Bucket=get_settings().aws_s3_bucket, Key=key)
        return True
    except (ClientError, BotoCoreError):
        return False


def put_bytes(*, key: str, content: bytes, content_type: str) -> str:
    """키를 직접 지정해 올린다. characters/... 규약 밖의 자산(TTS 음성 등)용.

    캐시 헤더를 붙인다 — 이 자산들은 내용이 바뀌면 키(해시)가 바뀌므로 영구 캐싱이 안전하다.
    """
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_* 값 확인).")

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        _client().put_object(
            Bucket=get_settings().aws_s3_bucket,
            Key=key,
            Body=content,
            ContentType=content_type,
            CacheControl=CACHE_CONTROL,
        )
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc

    return public_url(key)


def list_assets(character_id: int, category: str | None = None) -> list[dict]:
    """캐릭터(+선택 category)의 미디어 asset 목록. variant들을 assetId로 묶어 반환."""
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_* 값 확인).")

    from botocore.exceptions import BotoCoreError, ClientError

    prefix = service_key("characters", str(character_id)) + "/" + (f"{category}/" if category else "")

    try:
        resp = _client().list_objects_v2(Bucket=get_settings().aws_s3_bucket, Prefix=prefix)
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc

    assets: dict[str, dict] = {}
    for obj in resp.get("Contents", []):
        key = obj["Key"]
        if key.endswith("/"):
            continue
        meta = _parse_key(key)
        if meta is None:
            continue
        url = public_url(key)
        last = obj["LastModified"].isoformat() if obj.get("LastModified") else None
        a = assets.setdefault(
            meta["asset_id"],
            {
                "character_id": int(meta["character_id"]),
                "category": meta["category"],
                "asset_id": meta["asset_id"],
                "url": url,
                "variants": [],
                "last_modified": last,
            },
        )
        a["variants"].append({"variant": meta["variant"], "url": url, "size": obj.get("Size", 0)})
        if meta["variant"] == "original":
            a["url"] = url  # 대표 URL은 원본
        if last and (a["last_modified"] is None or last > a["last_modified"]):
            a["last_modified"] = last

    return sorted(assets.values(), key=lambda x: x["last_modified"] or "", reverse=True)


def delete_asset(character_id: int, category: str, asset_id: str) -> int:
    """assetId 폴더 하위 모든 variant를 삭제한다. 삭제한 object 수 반환."""
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_* 값 확인).")

    from botocore.exceptions import BotoCoreError, ClientError

    prefix = asset_prefix(character_id, category, asset_id)
    bucket = get_settings().aws_s3_bucket

    try:
        resp = _client().list_objects_v2(Bucket=bucket, Prefix=prefix)
        keys = [{"Key": o["Key"]} for o in resp.get("Contents", [])]
        if not keys:
            return 0
        _client().delete_objects(Bucket=bucket, Delete={"Objects": keys})
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc

    return len(keys)
