import json
import logging
import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Path as PathParam, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.api.schemas.admin import (
    LANGUAGE_TAG_PATTERN,
    AdminCharacterCreate,
    AdminCharacterResponse,
    AdminCharacterVoiceCreate,
    AdminCharacterVoiceLanguageSet,
    AdminCharacterVoiceListResponse,
    AdminCharacterVoiceRename,
    AdminCharacterVoiceResponse,
    AdminChapterSlotResponse,
    AuthoringLedgerResponse,
    AdminCharacterUpdate,
    AdminLoginRequest,
    AdminTokenResponse,
    AdminVoiceCharacterItem,
    AdminVoiceCharacterListResponse,
    DeleteResponse,
    MediaAsset,
    MediaListResponse,
    MediaUploadResponse,
    UpdateVideoRequest,
)
from app.api.schemas.chapter import ChapterItem, ChapterSyncResponse
from app.api.schemas.clip import (
    ClipContentFlagsUpdate,
    ClipDeleteResponse,
    ClipItem,
    ClipListResponse,
    ClipSlotItem,
)
from app.db.base import Base
from app.db.session import get_db
from app.models.character.character_clip import ClipMood, ClipPlayType, ClipStage, ClipStatus
from app.models.character.character_media import ProfileUsage
from app.models.character.character_photo import PhotoAccessTier, PhotoStatus
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.gallery.gallery_media import GalleryMedia
from app.models.character.character_video import CallVideoType
from app.services import storage
from app.services.auth import create_admin_token, verify_admin_password
from app.services.character import action as action_service
from app.services.character import availability as availability_service
from app.services.character import clip as clip_service
from app.services.character import stage_sync as stage_sync_service
from app.services.character import ledger as ledger_service
from app.services.character import voice_ledger as voice_ledger_service
from app.services.character import media as media_service
from app.services.character import photo as photo_service
from app.services.character import video as video_service
from app.services import gallery as gallery_service
from app.services import shorts as shorts_service
from app.services import content_editor as content_editor_service
from app.api.schemas.shorts import ShortsCreateResponse
from app.services.media import tags as tag_service
from app.api.schemas.action import (
    ActionContentFlagsUpdate,
    CharacterActionItem,
    CharacterActionListResponse,
)

logger = logging.getLogger("dokilabs.admin")

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


class _AdminCharacterResponse(AdminCharacterResponse):
    chat_ready: bool = PydanticField(
        default=False, serialization_alias="chatReady"
    )


class _AdminCharacterListResponse(BaseModel):
    items: list[_AdminCharacterResponse]

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50MB
ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
ALLOWED_VIDEO_TYPES = {"video/mp4", "video/quicktime", "video/webm"}
ALLOWED_UPLOAD_TYPES = ALLOWED_IMAGE_TYPES | ALLOWED_VIDEO_TYPES

# 이 카테고리로 올리면 파일(S3) + character_video 카탈로그(DB, 설명·트리거 포함)로 기록된다.
CATALOG_CATEGORIES = {"reactions", "chat", "calls"}
# 이 카테고리는 character_media(usage_type=category, content_order 순서)로 기록된다.
PROFILE_CATEGORIES = {"profile"}
# 나머지(shorts·gallery)는 아직 S3 저장만 한다.


def _split_csv(raw: str | None) -> list[str]:
    """쉼표로 구분된 문자열을 중복 제거해 리스트로. 빈 값 무시(트리거·태그 공통)."""
    if not raw:
        return []
    seen: list[str] = []
    for part in raw.split(","):
        v = part.strip()
        if v and v not in seen:
            seen.append(v)
    return seen


# 하위 호환 별칭.
_split_triggers = _split_csv


def _resolve_profile_usages(
    usage_type: str | None, is_video: bool, stage: int | None
) -> list[str]:
    """프로필 업로드의 usage_type 목록을 확정한다.

    쉼표로 여러 개를 줄 수 있다(예: "explore_video,stage_preview"). 그러면 파일은 한 번만
    올라가고 배치 행만 그만큼 생긴다 — 같은 영상을 프로필 영상으로도 단계 미리보기로도
    쓰는 경우다.

    미지정이면 media 종류로 유추(영상→explore_video, 이미지→profile_photo).
    """
    if usage_type is None:
        return [ProfileUsage.EXPLORE_VIDEO if is_video else ProfileUsage.PROFILE_PHOTO]

    usages = [u.strip() for u in usage_type.split(",") if u.strip()]
    if not usages:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="usage_type이 비어 있습니다."
        )
    if len(set(usages)) != len(usages):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="usage_type이 중복됐습니다."
        )
    for usage in usages:
        _validate_profile_usage(usage, is_video, stage)
    return usages


def _validate_profile_usage(usage_type: str, is_video: bool, stage: int | None) -> str:
    if usage_type not in ProfileUsage.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"usage_type은 {sorted(ProfileUsage.ALL)} 중 하나여야 합니다.",
        )
    if usage_type in ProfileUsage.STAGE_SCOPED and stage is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{usage_type}에는 stage(1~3)가 필요합니다.",
        )
    if usage_type in ProfileUsage.VIDEO_ONLY and not is_video:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{usage_type}는 영상 파일이어야 합니다.",
        )
    if usage_type in ProfileUsage.IMAGE_ONLY and is_video:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{usage_type}는 이미지 파일이어야 합니다.",
        )
    return usage_type


@router.post("/login", response_model=AdminTokenResponse)
def admin_login(body: AdminLoginRequest):
    if not verify_admin_password(body.password):
        logger.warning("admin login failed")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="비밀번호가 올바르지 않습니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    logger.info("admin login success")
    return AdminTokenResponse(access_token=create_admin_token())


@router.get(
    "/characters",
    response_model=_AdminCharacterListResponse,
    dependencies=[Depends(require_admin)],
)
async def admin_list_characters(db: AsyncSession = Depends(get_db)):
    """원장 목록과 각 행의 파생 chat-ready 상태."""
    rows = await ledger_service.list_characters(db)
    rows_with_slots = []
    for row in rows:
        slots = await stage_sync_service.list_stages(db, row.id)
        rows_with_slots.append((row, slots))
    readiness = await ledger_service.current_chat_readiness_for_list(
        rows_with_slots
    )
    return _AdminCharacterListResponse(
        items=[
            await _admin_character_response(
                db,
                row,
                slots=slots,
                verified_chat_ready=chat_ready,
            )
            for ((row, slots), chat_ready) in zip(
                rows_with_slots, readiness, strict=True
            )
        ]
    )


@router.get(
    "/characters/{character_id}/authoring-ledger",
    response_model=AuthoringLedgerResponse,
    dependencies=[Depends(require_admin)],
)
async def get_authoring_ledger(character_id: int, db: AsyncSession = Depends(get_db)):
    ledger = await ledger_service.get_authoring_ledger(db, character_id)
    if ledger is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    return AuthoringLedgerResponse.model_validate(ledger)


@router.get(
    "/voices/{voice_id}/characters",
    response_model=AdminVoiceCharacterListResponse,
    dependencies=[Depends(require_admin)],
)
async def list_voice_characters(
    voice_id: uuid.UUID, db: AsyncSession = Depends(get_db)
):
    """음성 묶음의 어느 언어 행이든 이 Voice UUID 를 쓰는 캐릭터 목록(활성 여부 무관, id 순).

    백오피스 voice-svc 가 Voice 를 retire 하기 전에 호출한다. items 가 비어 있지 않거나
    호출이 실패하면 retire 는 막히고, 운영자는 여기 어드민에서 묶음의 그 언어 행을 먼저
    바꾼다(api-svc ADR-0025). 캐릭터가 없는 UUID 도 404 가 아니라 빈 목록이다.
    """
    rows = await ledger_service.list_characters_using_voice(db, voice_id)
    return AdminVoiceCharacterListResponse(
        items=[
            AdminVoiceCharacterItem(id=row.id, name=row.name, handle=row.handle)
            for row in rows
        ]
    )


# ---------------- 캐릭터 음성 묶음(character_voice, ADR-0025) ----------------
_LanguageTag = Annotated[str, PathParam(pattern=LANGUAGE_TAG_PATTERN, max_length=16)]


def _bundle_not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="음성 묶음을 찾을 수 없습니다."
    )


async def _require_bundle_exists(db: AsyncSession, bundle_id: int | None) -> None:
    """캐릭터의 `voiceId` 는 있는 묶음이어야 한다. FK 는 PG 에서만 서므로 여기서 먼저 본다."""
    if bundle_id is not None and not await voice_ledger_service.bundle_exists(db, bundle_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="voiceId: 음성 묶음이 없습니다. 먼저 /character-voices 로 만드세요.",
        )


@router.get(
    "/character-voices",
    response_model=AdminCharacterVoiceListResponse,
    dependencies=[Depends(require_admin)],
)
async def list_character_voices(db: AsyncSession = Depends(get_db)):
    rows = await voice_ledger_service.list_bundles(db)
    return AdminCharacterVoiceListResponse(
        items=[AdminCharacterVoiceResponse.from_row(row) for row in rows]
    )


@router.post(
    "/character-voices",
    response_model=AdminCharacterVoiceResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_character_voice(
    body: AdminCharacterVoiceCreate, db: AsyncSession = Depends(get_db)
):
    row = await voice_ledger_service.create_bundle(
        db, name=body.name, languages=body.languages
    )
    await db.commit()
    return AdminCharacterVoiceResponse.from_row(row)


@router.get(
    "/character-voices/{bundle_id}",
    response_model=AdminCharacterVoiceResponse,
    dependencies=[Depends(require_admin)],
)
async def get_character_voice(bundle_id: int, db: AsyncSession = Depends(get_db)):
    row = await voice_ledger_service.get_bundle(db, bundle_id)
    if row is None:
        raise _bundle_not_found()
    return AdminCharacterVoiceResponse.from_row(row)


@router.patch(
    "/character-voices/{bundle_id}",
    response_model=AdminCharacterVoiceResponse,
    dependencies=[Depends(require_admin)],
)
async def rename_character_voice(
    bundle_id: int, body: AdminCharacterVoiceRename, db: AsyncSession = Depends(get_db)
):
    row = await voice_ledger_service.rename_bundle(db, bundle_id, name=body.name)
    if row is None:
        raise _bundle_not_found()
    await db.commit()
    return AdminCharacterVoiceResponse.from_row(row)


@router.put(
    "/character-voices/{bundle_id}/languages/{language}",
    response_model=AdminCharacterVoiceResponse,
    dependencies=[Depends(require_admin)],
)
async def set_character_voice_language(
    bundle_id: int,
    language: _LanguageTag,
    body: AdminCharacterVoiceLanguageSet,
    db: AsyncSession = Depends(get_db),
):
    """묶음의 한 언어에 voice-svc Voice UUID 를 넣거나 바꾼다(upsert).

    UUID 가 voice-svc 에 있는지는 확인하지 않는다 — 잘못 넣으면 그 언어의 통화 음성이
    voice-svc 400 으로 자막 폴백이 된다(ADR-0018 accepted debt 를 잇는다).
    """
    row = await voice_ledger_service.set_language(
        db, bundle_id, language=language, voice_id=body.voice_id
    )
    if row is None:
        raise _bundle_not_found()
    await db.commit()
    return AdminCharacterVoiceResponse.from_row(row)


@router.delete(
    "/character-voices/{bundle_id}/languages/{language}",
    response_model=AdminCharacterVoiceResponse,
    dependencies=[Depends(require_admin)],
)
async def remove_character_voice_language(
    bundle_id: int, language: _LanguageTag, db: AsyncSession = Depends(get_db)
):
    """언어 행을 지운다. 그 언어 회원의 통화는 이제 409 로 거절된다."""
    row = await voice_ledger_service.remove_language(db, bundle_id, language=language)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="음성 묶음 또는 그 언어 행을 찾을 수 없습니다.",
        )
    await db.commit()
    return AdminCharacterVoiceResponse.from_row(row)


@router.delete(
    "/character-voices/{bundle_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def delete_character_voice(bundle_id: int, db: AsyncSession = Depends(get_db)):
    """묶음을 지운다(언어 행도 함께). 캐릭터가 쓰는 묶음은 409 — 캐릭터의 `voiceId` 를 먼저 바꾼다."""
    try:
        deleted = await voice_ledger_service.delete_bundle(db, bundle_id)
    except voice_ledger_service.VoiceBundleInUse as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "voice_bundle_in_use",
                "message": "이 음성 묶음을 쓰는 캐릭터가 있습니다.",
                "characterIds": error.character_ids,
            },
        )
    if not deleted:
        raise _bundle_not_found()
    await db.commit()


async def _admin_character_response(
    db: AsyncSession,
    row,
    *,
    slots=None,
    verified_chat_ready: bool | None = None,
) -> _AdminCharacterResponse:
    if slots is None:
        slots = await stage_sync_service.list_stages(db, row.id)
    response = _AdminCharacterResponse.model_validate(row)
    chat_ready = (
        await ledger_service.current_chat_ready(row, slots)
        if verified_chat_ready is None
        else verified_chat_ready
    )
    bundle = (
        await voice_ledger_service.get_bundle(db, row.voice_id)
        if row.voice_id is not None
        else None
    )
    return response.model_copy(
        update={
            "chapter_slots": [
                AdminChapterSlotResponse.model_validate(slot) for slot in slots
            ],
            "chat_ready": chat_ready,
            "voice_bundle": (
                AdminCharacterVoiceResponse.from_row(bundle) if bundle is not None else None
            ),
        }
    )


_CHAPTER_SYNC_STATUS = {
    "empty": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "stage_mismatch": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "uid_mismatch": status.HTTP_422_UNPROCESSABLE_ENTITY,
}


async def _sync_chapters_or_raise(db: AsyncSession, row, payload: dict | None):
    if payload is None:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "catalog_unavailable",
                "message": "chat-svc 카탈로그 본문을 읽을 수 없습니다.",
            },
        )
    try:
        return await stage_sync_service.sync_character_stages(
            db, row, payload
        )
    except stage_sync_service.StageSyncError as error:
        await db.rollback()
        raise HTTPException(
            status_code=_CHAPTER_SYNC_STATUS[error.code],
            detail={"code": error.code, "message": error.message},
        )


async def _fetch_catalog_or_raise(db: AsyncSession, row) -> dict:
    try:
        return await ledger_service.fetch_catalog(row.character_uid)
    except ledger_service.CatalogNotFoundError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "uid_mismatch",
                "message": "chat-svc에 원장 characterUid가 발행되지 않았습니다.",
            },
        )
    except ledger_service.CatalogUnavailableError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "catalog_unavailable",
                "message": "chat-svc 카탈로그를 확인할 수 없습니다.",
            },
        )


async def _require_activation_allowed(db: AsyncSession, row) -> None:
    payload = await _fetch_catalog_or_raise(db, row)
    chapters = await _sync_chapters_or_raise(db, row, payload)
    if not availability_service.is_chat_ready(chapters):
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "not_chat_ready",
                "message": "현재 chat-svc catalog 리비전 동기화가 완료되지 않았습니다.",
            },
        )


@router.post(
    "/characters/{character_id}/chapters/sync",
    response_model=ChapterSyncResponse,
    dependencies=[Depends(require_admin)],
)
async def sync_character_stages(
    character_id: int, db: AsyncSession = Depends(get_db)
):
    row = await ledger_service.get_character_for_update(db, character_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    payload = await _fetch_catalog_or_raise(db, row)
    chapters = await _sync_chapters_or_raise(db, row, payload)
    await db.commit()
    return ChapterSyncResponse(
        character_uid=row.character_uid,
        synced_at=chapters[0].synced_at,
        synced=len(chapters),
        chat_ready=availability_service.is_chat_ready(chapters),
        chapters=[ChapterItem.model_validate(chapter) for chapter in chapters],
    )


@router.post(
    "/characters",
    response_model=_AdminCharacterResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def admin_create_character(
    body: AdminCharacterCreate, db: AsyncSession = Depends(get_db)
):
    data = body.model_dump(exclude={"name", "handle", "voice_id"}, exclude_none=True)
    await _require_bundle_exists(db, body.voice_id)
    try:
        row = await ledger_service.create_character(
            db, name=body.name, handle=body.handle, voice_id=body.voice_id, **data
        )
        activation_requested = body.is_active or body.chat_enabled
        if activation_requested:
            await _require_activation_allowed(db, row)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="고유값 충돌(handle 중복)",
        )
    return await _admin_character_response(
        db,
        row,
        verified_chat_ready=True if activation_requested else None,
    )


@router.patch(
    "/characters/{character_id}",
    response_model=_AdminCharacterResponse,
    dependencies=[Depends(require_admin)],
)
async def admin_update_character(
    character_id: int, body: AdminCharacterUpdate, db: AsyncSession = Depends(get_db)
):
    if "is_active" in body.model_fields_set and body.is_active is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="isActive는 null일 수 없습니다. true 또는 false를 보내세요.",
        )
    if "chat_enabled" in body.model_fields_set and body.chat_enabled is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="chatEnabled는 null일 수 없습니다. true 또는 false를 보내세요.",
        )
    if "audience_rating" in body.model_fields_set and body.audience_rating is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="audienceRating은 null일 수 없습니다. ALL 또는 ADULT를 보내세요.",
        )
    current = await ledger_service.get_character_for_update(db, character_id)
    if current is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    final_is_active = (
        body.is_active if "is_active" in body.model_fields_set else current.is_active
    )
    final_chat_enabled = (
        body.chat_enabled
        if "chat_enabled" in body.model_fields_set
        else current.chat_enabled
    )
    immediate_chat_disable = (
        body.model_fields_set == {"chat_enabled"} and body.chat_enabled is False
    )
    activation_verified = not immediate_chat_disable and (
        final_is_active or final_chat_enabled
    )
    if activation_verified:
        await _require_activation_allowed(db, current)
    if "voice_id" in body.model_fields_set:
        await _require_bundle_exists(db, body.voice_id)
    fields = {k: getattr(body, k) for k in body.model_fields_set}
    try:
        row = await ledger_service.update_character(db, character_id, **fields)
        assert row is not None
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="고유값 충돌(handle 중복)",
        )
    return await _admin_character_response(
        db,
        row,
        verified_chat_ready=(
            False if immediate_chat_disable else True if activation_verified else None
        ),
    )


def _storage_guard():
    if not storage.s3_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="이미지 저장소(S3)가 설정되지 않았습니다. .env의 AWS_* 값을 확인하세요.",
        )


def _check_category(category: str) -> str:
    if category not in storage.CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"category는 {list(storage.CATEGORIES)} 중 하나여야 합니다.",
        )
    return category


@router.get(
    "/characters/{character_id}/media",
    response_model=MediaListResponse,
    dependencies=[Depends(require_admin)],
)
async def list_media(
    character_id: int,
    category: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """캐릭터의 미디어 목록. category 지정 시 해당 용도만.

    카탈로그 카테고리(reactions·chat·calls)는 DB(character_video)에서 설명과 함께 조회한다.
    """
    _storage_guard()
    if category is not None:
        _check_category(category)

    if category in CATALOG_CATEGORIES:
        rows = await video_service.list_videos(db, character_id, category)
        items = [
            MediaAsset(
                character_id=character_id,
                category=category,
                asset_id=storage.asset_id_from_key(key) or "",
                url=storage.public_url(key),
                description=cv.description,
                triggers=[t.value for t in cv.triggers],
                emotion=cv.emotion,
                intent=cv.intent,
                play_type=cv.play_type,
                mood_from=cv.mood_from,
                last_modified=cv.created_at.isoformat() if cv.created_at else None,
            )
            for cv, key in rows
        ]
        return MediaListResponse(items=items, count=len(items))

    if category in PROFILE_CATEGORIES:
        rows = await media_service.list_media_links(
            db, character_id, ProfileUsage.ALL
        )
        tag_map = await tag_service.tags_for_media_ids(
            db, [cm.media_id for cm, _ in rows]
        )
        items = [
            MediaAsset(
                character_id=character_id,
                category=category,
                asset_id=storage.asset_id_from_key(key) or "",
                url=storage.public_url(key),
                content_order=cm.content_order,
                usage_type=cm.usage_type,
                tags=tag_map.get(cm.media_id, []),
                media_id=cm.media_id,
            )
            for cm, key in rows
        ]
        return MediaListResponse(items=items, count=len(items))

    try:
        items = await run_in_threadpool(storage.list_assets, character_id, category)
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return MediaListResponse(items=[MediaAsset(**i) for i in items], count=len(items))


@router.post(
    "/characters/{character_id}/media",
    response_model=MediaUploadResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def upload_media(
    character_id: int,
    category: str = Form(...),
    file: UploadFile = File(...),
    description: str | None = Form(None),
    trigger: str | None = Form(None),
    emotion: str | None = Form(None),
    intent: str | None = Form(None),
    usage_type: str | None = Form(None),
    stage: int | None = Form(None),
    play_type: str | None = Form(None),
    mood_from: str | None = Form(None),
    tags: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """캐릭터의 특정 용도(category)로 미디어 업로드.

    카탈로그 카테고리(reactions·chat·calls)면 설명·메타를 받아 character_video로 함께 기록한다.
    profile이면 usage_type(explore_video|profile_photo|stage_preview)으로 슬롯을 구분하고,
    tags(쉼표 구분)로 추천용 태그를 media에 붙인다.

    usage_type에 쉼표로 여러 슬롯을 주면 파일은 한 번만 올라가고 배치 행만 그만큼 생긴다
    (자산 1 : 배치 N). 예를 들어 `usage_type=explore_video,stage_preview` 와 `stage=3`이면
    영상 한 편이 프로필 영상이자 3단계 미리보기가 되고, S3에는 파일이 하나만 남는다.

    stage는 stage_preview 슬롯에 필수다(1~3). 다른 슬롯의 행에는 NULL로 들어간다.
    """
    _storage_guard()
    _check_category(category)

    if file.content_type not in ALLOWED_UPLOAD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"지원하지 않는 형식입니다: {file.content_type}",
        )

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="파일이 너무 큽니다(최대 50MB).",
        )

    is_catalog = category in CATALOG_CATEGORIES
    is_profile = category in PROFILE_CATEGORIES
    if (is_catalog or is_profile) and not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"존재하지 않는 캐릭터입니다: {character_id}",
        )
    if play_type is not None and play_type not in CallVideoType.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"play_type은 {sorted(CallVideoType.ALL)} 중 하나여야 합니다.",
        )
    if stage is not None and stage not in ClipStage.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"stage는 {sorted(ClipStage.ALL)} 중 하나여야 합니다.",
        )

    try:
        result = await run_in_threadpool(
            storage.upload,
            character_id=character_id,
            category=category,
            content=content,
            filename=file.filename or "upload",
            content_type=file.content_type,
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    is_video = file.content_type in ALLOWED_VIDEO_TYPES
    video_id = None
    content_order = None
    resolved_usage = None
    media_id = None
    tag_names: list[str] = []
    trigger_list = _split_csv(trigger)
    if is_catalog:
        cv = await video_service.create_video(
            db,
            character_id=character_id,
            context=category,
            key=result["key"],
            size=len(content),
            is_video=is_video,
            description=description,
            triggers=trigger_list,
            emotion=emotion,
            intent=intent,
            play_type=play_type,
            mood_from=mood_from,
        )
        await db.commit()
        video_id = cv.id
    elif is_profile:
        resolved_usages = _resolve_profile_usages(usage_type, is_video, stage)
        resolved_usage = ",".join(resolved_usages)
        cm = await media_service.create_media_link(
            db,
            character_id=character_id,
            usage_type=resolved_usages,
            key=result["key"],
            size=len(content),
            is_video=is_video,
            stage=stage,
        )
        await db.flush()
        tag_names = await tag_service.set_media_tags(db, cm.media_id, _split_csv(tags))
        await db.commit()
        content_order = cm.content_order
        media_id = cm.media_id

    logger.info(
        "admin media uploaded | character=%s category=%s key=%s video_id=%s order=%s "
        "usage=%s stage=%s tags=%s",
        character_id, category, result["key"], video_id, content_order, resolved_usage,
        stage, tag_names,
    )
    return MediaUploadResponse(
        **result, video_id=video_id, description=description,
        triggers=trigger_list if is_catalog else [], content_order=content_order,
        usage_type=resolved_usage, stage=stage if is_profile else None, tags=tag_names,
        media_id=media_id,
    )


@router.delete(
    "/characters/{character_id}/media/{asset_id}",
    response_model=DeleteResponse,
    dependencies=[Depends(require_admin)],
)
async def delete_media(
    character_id: int,
    asset_id: str,
    category: str,
    db: AsyncSession = Depends(get_db),
):
    """캐릭터의 특정 미디어(assetId) 삭제. 하위 variant 전부 제거.

    카탈로그 카테고리면 character_video·media·file_store 행도 함께 삭제한다.
    """
    _storage_guard()
    _check_category(category)
    try:
        removed = await run_in_threadpool(storage.delete_asset, character_id, category, asset_id)
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    db_removed = 0
    if category in CATALOG_CATEGORIES:
        prefix = storage.asset_prefix(character_id, category, asset_id)
        db_removed = await video_service.delete_video_by_key_prefix(db, prefix)
        await db.commit()
    elif category in PROFILE_CATEGORIES:
        prefix = storage.asset_prefix(character_id, category, asset_id)
        db_removed = await media_service.delete_media_link_by_key_prefix(db, prefix)
        await db.commit()

    logger.info("admin media deleted | character=%s category=%s asset=%s s3=%s db=%s",
                character_id, category, asset_id, removed, db_removed)
    return DeleteResponse(deleted=(removed > 0 or db_removed > 0), asset_id=asset_id, removed=removed)


@router.patch(
    "/characters/{character_id}/media/{asset_id}",
    response_model=MediaAsset,
    dependencies=[Depends(require_admin)],
)
async def update_media(
    character_id: int,
    asset_id: str,
    category: str,
    body: UpdateVideoRequest,
    db: AsyncSession = Depends(get_db),
):
    """카탈로그 미디어의 설명·트리거·감정 수정(character_video)."""
    _check_category(category)
    if category not in CATALOG_CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="설명·트리거는 카탈로그 카테고리(reactions·chat·calls)에서만 수정할 수 있습니다.",
        )
    triggers: list[str] = []
    for value in body.triggers:
        v = (value or "").strip()
        if v and v not in triggers:
            triggers.append(v)

    key = await video_service.update_video_by_key_prefix(
        db, storage.asset_prefix(character_id, category, asset_id),
        description=body.description, triggers=triggers, emotion=body.emotion,
        play_type=body.play_type, mood_from=body.mood_from,
    )
    if key is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="미디어를 찾을 수 없습니다.")
    await db.commit()
    logger.info("admin media updated | character=%s category=%s asset=%s", character_id, category, asset_id)
    return MediaAsset(
        character_id=character_id, category=category, asset_id=asset_id,
        url=storage.public_url(key), description=body.description,
        triggers=triggers, emotion=body.emotion, play_type=body.play_type,
        mood_from=body.mood_from,
    )


# ---- 캐릭터 고유 행동(character_action) — 유저 클릭 발동 (ADR-0013) ----
def _action_item(a, key: str) -> CharacterActionItem:
    return CharacterActionItem(
        id=a.id,
        label=a.label,
        icon=a.icon,
        description=a.description,
        sort_order=a.sort_order,
        is_active=a.is_active,
        url=storage.public_url(key),
        asset_id=storage.asset_id_from_key(key),
        access_tier=a.access_tier,
        audience_rating=a.audience_rating,
        action_category=a.action_category,
    )


@router.get(
    "/characters/{character_id}/actions",
    response_model=CharacterActionListResponse,
    dependencies=[Depends(require_admin)],
)
async def list_actions(character_id: int, db: AsyncSession = Depends(get_db)):
    """캐릭터 고유 행동 목록(순서대로)."""
    rows = await action_service.list_actions(db, character_id)
    items = [_action_item(a, key) for a, key in rows]
    return CharacterActionListResponse(
        character_id=character_id, actions=items, count=len(items)
    )


@router.post(
    "/characters/{character_id}/actions",
    response_model=CharacterActionItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_action(
    character_id: int,
    file: UploadFile = File(...),
    label: str = Form(...),
    icon: str | None = Form(None),
    description: str | None = Form(None),
    sort_order: int | None = Form(None),
    access_tier: str = Form("free"),
    audience_rating: str = Form("ALL"),
    action_category: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """캐릭터 고유 행동 영상 업로드 + character_action 등록. 유저가 통화 화면에서 버튼으로 발동한다."""
    _storage_guard()
    if not (label or "").strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="label(버튼 이름)은 필수입니다."
        )
    if access_tier not in {"free", "paid"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="access_tier는 free 또는 paid여야 합니다.",
        )
    if audience_rating not in {"ALL", "ADULT"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="audience_rating은 ALL 또는 ADULT여야 합니다.",
        )
    if action_category is not None and action_category not in {
        "aegyo",
        "touch",
        "sexy",
        "private",
    }:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="action_category는 aegyo, touch, sexy, private 중 하나여야 합니다.",
        )
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"존재하지 않는 캐릭터입니다: {character_id}",
        )
    if file.content_type not in ALLOWED_UPLOAD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"지원하지 않는 형식입니다: {file.content_type}",
        )
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="파일이 너무 큽니다(최대 50MB).",
        )
    try:
        result = await run_in_threadpool(
            storage.upload,
            character_id=character_id,
            category="actions",
            content=content,
            filename=file.filename or "upload",
            content_type=file.content_type,
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    is_video = file.content_type in ALLOWED_VIDEO_TYPES
    action = await action_service.create_action(
        db,
        character_id=character_id,
        key=result["key"],
        size=len(content),
        is_video=is_video,
        label=label.strip(),
        icon=(icon or "").strip() or None,
        description=(description or "").strip() or None,
        sort_order=sort_order,
        access_tier=access_tier,
        audience_rating=audience_rating,
        action_category=action_category,
    )
    await db.commit()
    logger.info(
        "admin action created | character=%s label=%s key=%s",
        character_id, action.label, result["key"],
    )
    return _action_item(action, result["key"])


@router.patch(
    "/characters/{character_id}/actions/{asset_id}/content-flags",
    response_model=CharacterActionItem,
    dependencies=[Depends(require_admin)],
)
async def update_action_content_flags(
    character_id: int,
    asset_id: str,
    body: ActionContentFlagsUpdate,
    db: AsyncSession = Depends(get_db),
):
    """레거시 특별행동의 유료·성인 표시를 DB에 저장한다."""
    prefix = storage.asset_prefix(character_id, "actions", asset_id)
    stored = await action_service.get_action_by_key_prefix(db, prefix)
    if stored is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="행동 영상을 찾을 수 없습니다.",
        )
    action, key = stored
    if body.access_tier is not None:
        action.access_tier = body.access_tier
    if body.audience_rating is not None:
        action.audience_rating = body.audience_rating
    if "action_category" in body.model_fields_set:
        action.action_category = body.action_category
    await db.commit()
    return _action_item(action, key)


@router.delete(
    "/characters/{character_id}/actions/{asset_id}",
    response_model=DeleteResponse,
    dependencies=[Depends(require_admin)],
)
async def delete_action(
    character_id: int, asset_id: str, db: AsyncSession = Depends(get_db)
):
    """캐릭터 고유 행동 삭제(S3 + character_action·media·file_store)."""
    _storage_guard()
    try:
        removed = await run_in_threadpool(
            storage.delete_asset, character_id, "actions", asset_id
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    prefix = storage.asset_prefix(character_id, "actions", asset_id)
    db_removed = await action_service.delete_action_by_key_prefix(db, prefix)
    await db.commit()
    logger.info("admin action deleted | character=%s asset=%s", character_id, asset_id)
    return DeleteResponse(
        deleted=(removed > 0 or db_removed > 0), asset_id=asset_id, removed=removed
    )


# ---- 캐릭터 영상 자산/배치 (character_clip, ADR-0014) ----
CLIP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")
CLIP_CATEGORY = "calls"


def _parse_clip_key(clip_key: str) -> str:
    """clip_key는 S3 폴더 이름이 되므로 소문자·숫자·_·- 만 허용한다."""
    value = (clip_key or "").strip()
    if not CLIP_KEY_RE.match(value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="clip_key는 소문자·숫자·밑줄·하이픈만 쓸 수 있습니다(예: cheek_poke).",
        )
    return value


def _parse_json_field(raw: str | None, field: str, expected: type):
    if raw is None or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"{field}가 올바른 JSON이 아닙니다."
        ) from exc
    if not isinstance(parsed, expected):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field}는 {expected.__name__} 형태여야 합니다.",
        )
    return parsed


def _parse_slots(
    raw: str | None, play_type: str | None, mood_from: str | None = None
) -> list[dict]:
    """slots(JSON 배열) 또는 play_type(단일) 중 하나로 배치를 받는다.

    play_type 단일 형태로 받을 때도 mood_from을 함께 실어야 한다. speaking 클립은
    'mood_from → mood' 전환이라 이 값이 빠지면 무드 전환 정보가 사라진다.
    """
    slots = _parse_json_field(raw, "slots", list)
    if slots is None:
        slots = [{"play_type": play_type, "mood_from": mood_from}] if play_type else []
    if not slots:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="play_type 또는 slots로 재생 역할을 최소 1개 지정해야 합니다.",
        )

    seen: set[str] = set()
    for slot in slots:
        if not isinstance(slot, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="slots 항목은 객체여야 합니다."
            )
        pt = slot.get("play_type")
        if pt not in ClipPlayType.ALL:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"play_type은 {sorted(ClipPlayType.ALL)} 중 하나여야 합니다.",
            )
        if pt in seen:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"play_type이 중복됐습니다: {pt}",
            )
        seen.add(pt)
        if pt == ClipPlayType.ACTION and not (slot.get("label") or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="action 슬롯에는 label(버튼 이름)이 필요합니다.",
            )
    return slots


def _clip_item(clip, fs) -> ClipItem:
    return ClipItem(
        id=clip.id,
        clip_key=clip.clip_key,
        stage=clip.character_stage.stage_no,
        generation=clip.generation,
        title=clip.title,
        description=clip.description,
        mood=clip.mood,
        status=clip.status,
        access_tier=clip.access_tier,
        audience_rating=clip.audience_rating,
        action_category=clip.action_category,
        source=clip.source,
        url=storage.public_url(fs.key),
        key=fs.key,
        width=fs.width,
        height=fs.height,
        duration=fs.length,
        triggers=[t.value for t in clip.triggers],
        slots=[
            ClipSlotItem(
                play_type=s.play_type,
                mood_from=s.mood_from,
                label=s.label,
                icon=s.icon,
                sort_order=s.sort_order,
                is_active=s.is_active,
            )
            for s in clip.slots
        ],
        meta=clip.meta,
    )


@router.post(
    "/characters/{character_id}/clips",
    response_model=ClipItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def upload_clip(
    character_id: int,
    file: UploadFile = File(...),
    clip_key: str = Form(...),
    stage: int = Form(ClipStage.DEFAULT),
    generation: str = Form("v1"),
    play_type: str | None = Form(None),
    slots: str | None = Form(None),
    # speaking 클립의 시작 무드(mood_from → mood 전환). play_type 단일 형태에서 쓴다.
    mood_from: str | None = Form(None),
    title: str | None = Form(None),
    description: str | None = Form(None),
    mood: str | None = Form(None),
    clip_status: str = Form(ClipStatus.DRAFT),
    access_tier: str | None = Form(None),
    audience_rating: str | None = Form(None),
    action_category: str | None = Form(None),
    source: str | None = Form(None),
    trigger: str | None = Form(None),
    width: int | None = Form(None),
    height: int | None = Form(None),
    duration: int | None = Form(None),
    meta: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """영상 1편을 캐릭터 자산(character_clip)으로 등록한다.

    S3 키의 asset 폴더가 clip_key라 경로만 봐도 무슨 영상인지 알 수 있고, 같은
    clip_key·stage·generation을 다시 올리면 파일과 행이 늘지 않고 갱신된다(ADR-0014).
    재생 역할은 slots(JSON 배열) 또는 play_type(단일)으로 지정한다.

    stage는 관계 단계(1..3)다. 단계마다 의상·장소가 다른 세트를 한 벌씩 두므로 clip_key가
    같아도 단계가 다르면 별개의 자산이고, S3 폴더도 갈린다.
    """
    _storage_guard()
    key_value = _parse_clip_key(clip_key)
    slot_list = _parse_slots(slots, play_type, mood_from)
    meta_dict = _parse_json_field(meta, "meta", dict)

    if stage not in ClipStage.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"stage는 {sorted(ClipStage.ALL)} 중 하나여야 합니다.",
        )
    if mood is not None and mood not in ClipMood.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"mood는 {sorted(ClipMood.ALL)} 중 하나여야 합니다.",
        )
    if clip_status not in ClipStatus.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"status는 {sorted(ClipStatus.ALL)} 중 하나여야 합니다.",
        )
    if access_tier is not None and access_tier not in {"free", "paid"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="access_tier는 free 또는 paid여야 합니다.",
        )
    if audience_rating is not None and audience_rating not in {"ALL", "ADULT"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="audience_rating은 ALL 또는 ADULT여야 합니다.",
        )
    if action_category is not None and action_category not in {
        "aegyo",
        "touch",
        "sexy",
        "private",
    }:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="action_category는 aegyo, touch, sexy, private 중 하나여야 합니다.",
        )
    if file.content_type not in ALLOWED_UPLOAD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"지원하지 않는 형식입니다: {file.content_type}",
        )
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"존재하지 않는 캐릭터입니다: {character_id}",
        )

    from app.services.character.stage_lookup import require_stage_id
    try:
        await require_stage_id(db, character_id, stage)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="파일이 너무 큽니다(최대 50MB).",
        )

    try:
        result = await run_in_threadpool(
            storage.upload,
            character_id=character_id,
            category=CLIP_CATEGORY,
            content=content,
            filename=file.filename or "upload",
            content_type=file.content_type,
            asset_id=clip_service.asset_id_for(key_value, stage),
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    clip = await clip_service.register_clip(
        db,
        character_id=character_id,
        clip_key=key_value,
        key=result["key"],
        size=len(content),
        is_video=file.content_type in ALLOWED_VIDEO_TYPES,
        stage=stage,
        generation=generation,
        title=title,
        description=description,
        mood=mood,
        status=clip_status,
        access_tier=access_tier,
        audience_rating=audience_rating,
        action_category=action_category,
        source=source,
        meta=meta_dict,
        width=width,
        height=height,
        duration=duration,
        slots=slot_list,
        triggers=_split_csv(trigger),
    )
    await db.commit()

    rows = await clip_service.list_clips(db, character_id)
    stored = next((r for r in rows if r[0].id == clip.id), None)
    logger.info(
        "admin clip registered | character=%s clip_key=%s stage=%s slots=%s key=%s",
        character_id, key_value, stage, [s["play_type"] for s in slot_list], result["key"],
    )
    return _clip_item(*stored)


@router.get(
    "/characters/{character_id}/clips",
    response_model=ClipListResponse,
    dependencies=[Depends(require_admin)],
)
async def list_clips(
    character_id: int,
    clip_status: str | None = None,
    stage: int | None = None,
    db: AsyncSession = Depends(get_db),
):
    """캐릭터 영상 자산 목록. status로 draft·live·retired를, stage로 단계를 걸러 볼 수 있다.

    stage를 생략하면 모든 단계를 함께 준다. 어느 단계에 무엇이 있는지 세는 용도라 기본을
    전체로 둔다.
    """
    if clip_status is not None and clip_status not in ClipStatus.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"status는 {sorted(ClipStatus.ALL)} 중 하나여야 합니다.",
        )
    if stage is not None and stage not in ClipStage.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"stage는 {sorted(ClipStage.ALL)} 중 하나여야 합니다.",
        )
    rows = await clip_service.list_clips(db, character_id, status=clip_status, stage=stage)
    items = [_clip_item(clip, fs) for clip, fs in rows]
    return ClipListResponse(character_id=character_id, items=items, count=len(items))


@router.patch(
    "/characters/{character_id}/clips/{clip_key}/content-flags",
    response_model=ClipItem,
    dependencies=[Depends(require_admin)],
)
async def update_clip_content_flags(
    character_id: int,
    clip_key: str,
    body: ClipContentFlagsUpdate,
    stage: int = ClipStage.DEFAULT,
    db: AsyncSession = Depends(get_db),
):
    """특별행동 클립의 유료·성인 표시를 DB에 저장한다."""
    key_value = _parse_clip_key(clip_key)
    if stage not in ClipStage.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"stage는 {sorted(ClipStage.ALL)} 중 하나여야 합니다.",
        )
    clip = await clip_service.get_clip(db, character_id, key_value, stage=stage)
    if clip is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="클립을 찾을 수 없습니다.",
        )
    if body.access_tier is not None:
        clip.access_tier = body.access_tier
    if body.audience_rating is not None:
        clip.audience_rating = body.audience_rating
    if "action_category" in body.model_fields_set:
        clip.action_category = body.action_category
    clip_service.invalidate_call_clips(character_id)
    await db.commit()
    rows = await clip_service.list_clips(db, character_id, stage=stage)
    stored = next(row for row in rows if row[0].id == clip.id)
    return _clip_item(*stored)


@router.post(
    "/characters/{character_id}/gallery",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def upload_gallery_post(
    character_id: int,
    files: list[UploadFile] = File(...),
    caption: str | None = Form(None),
    audience_rating: str = Form("ALL"),
    is_paid: bool = Form(False),
    credit_price: int | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """캐릭터 게시글(갤러리) 1개 업로드. S3 저장 + gallery/gallery_media/media 기록.

    기존에는 S3에만 올라가고 DB에 남지 않아 프로필 게시글에 뜨지 않았다.
    """
    _storage_guard()
    content_editor_service.validate_flags(audience_rating, is_paid, credit_price)
    if is_paid and len(files) != 1:
        raise HTTPException(422, "유료 게시물은 미디어 한 개로 등록해 주세요.")
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"존재하지 않는 캐릭터입니다: {character_id}",
        )
    uploaded: list[tuple[str, int, bool]] = []
    urls: list[str] = []
    for file in files:
        if file.content_type not in ALLOWED_UPLOAD_TYPES:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=f"지원하지 않는 형식입니다: {file.content_type}",
            )
        content = await file.read()
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="파일이 너무 큽니다(최대 50MB).",
            )
        try:
            result = await run_in_threadpool(
                storage.upload_content,
                character_id=character_id,
                content=content,
                filename=file.filename or "upload",
                content_type=file.content_type,
            )
        except storage.StorageError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        uploaded.append(
            (result["key"], len(content), file.content_type in ALLOWED_VIDEO_TYPES)
        )
        urls.append(result["url"])

    gallery = await gallery_service.create_gallery_post(
        db,
        character_id=character_id,
        files=uploaded,
        caption=(caption or "").strip() or None,
    )
    media_ids = (await db.scalars(select(GalleryMedia.media_id).where(
        GalleryMedia.gallery_id == gallery.id
    ).order_by(GalleryMedia.content_order, GalleryMedia.id))).all()
    shorts_ids = []
    for media_id in media_ids:
        short = await shorts_service.create_shorts(
            db, character_id=character_id, media_id=media_id, caption=gallery.caption
        )
        await content_editor_service.apply_flags(
            db, short, audience_rating=audience_rating, is_paid=is_paid,
            credit_price=credit_price, caption=gallery.caption,
        )
        shorts_ids.append(short.id)
    await db.commit()
    logger.info(
        "admin gallery post created | character=%s gallery_id=%s media=%s",
        character_id, gallery.id, len(urls),
    )
    return {
        "gallery_id": gallery.id,
        "character_id": character_id,
        "caption": gallery.caption,
        "urls": urls,
        "shorts_ids": shorts_ids,
    }


@router.delete(
    "/characters/{character_id}/gallery/{gallery_id}",
    dependencies=[Depends(require_admin)],
)
async def delete_gallery_post(
    character_id: int,
    gallery_id: int,
    db: AsyncSession = Depends(get_db),
):
    """게시글 삭제(S3 + gallery·gallery_media·media·file_store)."""
    _storage_guard()
    keys = await gallery_service.delete_gallery_post(
        db, character_id=character_id, gallery_id=gallery_id
    )
    if keys is None:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"게시글을 찾을 수 없습니다: {gallery_id}"
        )
    # 게시글 하나에 사진이 여러 장이라 전부 지운다.
    for key in keys:
        asset_id = storage.asset_id_from_key(key)
        if not asset_id:
            continue
        try:
            await run_in_threadpool(storage.delete_asset, character_id, "gallery", asset_id)
        except storage.StorageError as exc:
            await db.rollback()
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    await db.commit()
    logger.info("admin gallery deleted | character=%s gallery_id=%s", character_id, gallery_id)
    return {"deleted": True, "gallery_id": gallery_id}


@router.post(
    "/characters/{character_id}/clips/{clip_key}/reverse",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def upload_clip_reverse(
    character_id: int,
    clip_key: str,
    stage: int = Form(ClipStage.DEFAULT),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """발화 클립의 역재생본을 같은 asset 폴더에 reverse variant로 올린다.

    통화 화면은 정재생 T초 뒤 이 파일의 (길이-T) 지점부터 이어 재생해 되감는다.
    실시간 역재생과 달리 정방향 디코딩이라 끊기지 않는다.

    clip_key가 단계마다 겹치므로 stage로 어느 세트의 클립인지 지정한다.
    """
    _storage_guard()
    key_value = _parse_clip_key(clip_key)

    if stage not in ClipStage.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"stage는 {sorted(ClipStage.ALL)} 중 하나여야 합니다.",
        )
    clip = await clip_service.get_clip(db, character_id, key_value, stage=stage)
    if clip is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"클립을 찾을 수 없습니다: {key_value} (stage={stage})",
        )
    if file.content_type not in ALLOWED_VIDEO_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"역재생본은 영상이어야 합니다: {file.content_type}",
        )

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="파일이 너무 큽니다(최대 50MB).",
        )

    try:
        result = await run_in_threadpool(
            storage.upload,
            character_id=character_id,
            category=CLIP_CATEGORY,
            content=content,
            filename=file.filename or "reverse.mp4",
            content_type=file.content_type,
            asset_id=clip_service.asset_id_for(key_value, stage),
            variant=clip_service.REVERSE,
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    await clip_service.set_reverse_variant(
        db, media_id=clip.media_id, key=result["key"], size=len(content)
    )
    await db.commit()
    logger.info(
        "admin clip reverse uploaded | character=%s clip_key=%s stage=%s key=%s",
        character_id, key_value, stage, result["key"],
    )
    return {"clip_key": key_value, "stage": stage, "key": result["key"], "url": result["url"]}


@router.delete(
    "/characters/{character_id}/clips/{clip_key}",
    response_model=ClipDeleteResponse,
    dependencies=[Depends(require_admin)],
)
async def delete_clip(
    character_id: int,
    clip_key: str,
    stage: int = ClipStage.DEFAULT,
    db: AsyncSession = Depends(get_db),
):
    """자산 삭제(S3 + character_clip·slot·trigger·media·file_store).

    clip_key가 단계마다 겹치므로 stage로 어느 세트를 지울지 지정한다. 생략하면 1단계다.
    """
    _storage_guard()
    key_value = _parse_clip_key(clip_key)
    if stage not in ClipStage.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"stage는 {sorted(ClipStage.ALL)} 중 하나여야 합니다.",
        )
    deleted_key = await clip_service.delete_clip(db, character_id, key_value, stage=stage)
    if deleted_key is None:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"클립을 찾을 수 없습니다: {key_value} (stage={stage})",
        )
    try:
        removed = await run_in_threadpool(
            storage.delete_asset,
            character_id,
            CLIP_CATEGORY,
            clip_service.asset_id_for(key_value, stage),
        )
    except storage.StorageError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    await db.commit()
    logger.info(
        "admin clip deleted | character=%s clip_key=%s stage=%s", character_id, key_value, stage
    )
    return ClipDeleteResponse(deleted=True, clip_key=key_value, stage=stage, removed=removed)


# ---- DB 뷰어 (관리자 전용, 읽기 전용) ----
def _serialize(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    return str(v)


@router.get("/db/tables", dependencies=[Depends(require_admin)])
async def db_tables(db: AsyncSession = Depends(get_db)):
    """모든 테이블 이름과 행 수."""
    out = []
    for name, table in sorted(Base.metadata.tables.items()):
        count = await db.scalar(select(func.count()).select_from(table))
        out.append({"name": name, "count": int(count or 0)})
    return {"tables": out}


@router.get("/db/tables/{name}", dependencies=[Depends(require_admin)])
async def db_table_rows(
    name: str,
    limit: int = 100,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
):
    """특정 테이블의 행 조회(읽기 전용). 테이블명은 메타데이터로 화이트리스트 검증."""
    table = Base.metadata.tables.get(name)
    if table is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="테이블을 찾을 수 없습니다.")
    limit = max(1, min(limit, 500))
    offset = max(0, offset)
    columns = [c.name for c in table.columns]
    total = await db.scalar(select(func.count()).select_from(table))
    stmt = select(table).limit(limit).offset(offset)
    pk = list(table.primary_key.columns)
    if pk:
        stmt = stmt.order_by(*pk)
    result = await db.execute(stmt)
    rows = [[_serialize(v) for v in row] for row in result.all()]
    return {
        "table": name, "columns": columns, "rows": rows,
        "total": int(total or 0), "limit": limit, "offset": offset,
    }


@router.get("/db/schema", dependencies=[Depends(require_admin)])
async def db_schema():
    """전체 테이블·컬럼·외래키 스키마(메타데이터 기반) — 관계도(ERD)용."""
    tables = []
    for name, table in sorted(Base.metadata.tables.items()):
        columns = []
        for col in table.columns:
            fk_target = None
            if col.foreign_keys:
                fk = next(iter(col.foreign_keys))
                fk_target = fk.column.table.name
            columns.append({
                "name": col.name,
                "type": str(col.type),
                "pk": bool(col.primary_key),
                "nullable": bool(col.nullable),
                "fk": fk_target,
            })
        tables.append({"name": name, "columns": columns})
    return {"tables": tables}


# ---- 관리자 페이지(HTML) — 백엔드가 개발/운영 편의로 서빙 ----
page_router = APIRouter(tags=["admin"])
_STATIC_DIR = Path(__file__).resolve().parents[2] / "static"
_ADMIN_HTML = _STATIC_DIR / "admin.html"
_ACTIONS_HTML = _STATIC_DIR / "actions.html"
_PHOTOS_HTML = _STATIC_DIR / "photos.html"


@page_router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin_page():
    return HTMLResponse(_ADMIN_HTML.read_text(encoding="utf-8"))


@page_router.get("/admin/actions", response_class=HTMLResponse, include_in_schema=False)
def actions_page():
    return HTMLResponse(_ACTIONS_HTML.read_text(encoding="utf-8"))


@page_router.get("/admin/photos", response_class=HTMLResponse, include_in_schema=False)
def photos_page():
    """채팅 사진(character_photo) 관리 화면. 등록·목록·삭제를 한 자리에서 한다."""
    return HTMLResponse(_PHOTOS_HTML.read_text(encoding="utf-8"))


# ---- 채팅 사진(character_photo) ----
PHOTO_CATEGORY = "chat"


@router.post(
    "/characters/{character_id}/photos",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def upload_photo(
    character_id: int,
    file: UploadFile = File(...),
    photo_key: str = Form(...),
    scenario: str = Form(...),
    mood: str | None = Form(None),
    title: str | None = Form(None),
    description: str | None = Form(None),
    sort_order: int | None = Form(None),
    access_tier: str = Form(PhotoAccessTier.DEFAULT),
    unlock_cost: int | None = Form(None),
    photo_status: str = Form(PhotoStatus.DRAFT),
    source: str | None = Form(None),
    width: int | None = Form(None),
    height: int | None = Form(None),
    meta: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """사진 1장을 캐릭터의 채팅 사진 자산으로 등록한다.

    S3 키의 asset 폴더가 photo_key라 경로만 봐도 어떤 사진인지 알 수 있고, 같은 photo_key를
    다시 올리면 파일과 행이 늘지 않고 갱신된다(character_clip과 같은 규칙).
    유료 사진은 access_tier='paid' + unlock_cost로 표시한다.
    """
    _storage_guard()
    key_value = _parse_clip_key(photo_key)
    meta_dict = _parse_json_field(meta, "meta", dict)

    if access_tier not in PhotoAccessTier.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"access_tier는 {sorted(PhotoAccessTier.ALL)} 중 하나여야 합니다.",
        )
    if photo_status not in PhotoStatus.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"status는 {sorted(PhotoStatus.ALL)} 중 하나여야 합니다.",
        )
    if access_tier == PhotoAccessTier.PAID and not unlock_cost:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="유료 사진은 unlock_cost가 있어야 합니다.",
        )
    if file.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"사진은 이미지여야 합니다: {file.content_type}",
        )
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"존재하지 않는 캐릭터입니다: {character_id}",
        )

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="파일이 너무 큽니다(최대 50MB).",
        )

    try:
        result = await run_in_threadpool(
            storage.upload,
            character_id=character_id,
            category=PHOTO_CATEGORY,
            content=content,
            filename=file.filename or "upload",
            content_type=file.content_type,
            asset_id=key_value,
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    photo = await photo_service.register_photo(
        db,
        character_id=character_id,
        photo_key=key_value,
        scenario=scenario,
        key=result["key"],
        size=len(content),
        mood=mood,
        title=title,
        description=description,
        sort_order=sort_order,
        access_tier=access_tier,
        unlock_cost=unlock_cost,
        status=photo_status,
        source=source,
        meta=meta_dict,
        width=width,
        height=height,
    )
    await db.commit()
    logger.info(
        "admin photo uploaded | character=%s photo_key=%s tier=%s cost=%s",
        character_id, key_value, access_tier, unlock_cost,
    )
    return {
        "id": photo.id,
        "photo_key": photo.photo_key,
        "scenario": photo.scenario,
        "mood": photo.mood,
        "access_tier": photo.access_tier,
        "unlock_cost": photo.unlock_cost,
        "status": photo.status,
        "url": result["url"],
        "key": result["key"],
    }


@router.get(
    "/characters/{character_id}/photos",
    dependencies=[Depends(require_admin)],
)
async def list_photos_admin(
    character_id: int,
    scenario: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """관리용 사진 목록. 잠긴 사진도 URL을 그대로 보여 준다(검수용)."""
    rows = await photo_service.list_photos(db, character_id, scenario=scenario)
    return {
        "character_id": character_id,
        "photos": [
            {
                "id": p.id,
                "photo_key": p.photo_key,
                "scenario": p.scenario,
                "mood": p.mood,
                "title": p.title,
                "sort_order": p.sort_order,
                "access_tier": p.access_tier,
                "unlock_cost": p.unlock_cost,
                "status": p.status,
                "unlock_count": len(p.unlocks),
                "url": storage.public_url(fs.key),
            }
            for p, fs in rows
        ],
    }


@router.delete(
    "/characters/{character_id}/photos/{photo_key}",
    dependencies=[Depends(require_admin)],
)
async def delete_photo_admin(
    character_id: int, photo_key: str, db: AsyncSession = Depends(get_db)
):
    """사진 자산과 S3 파일을 지운다. 해금 기록도 함께 사라진다."""
    _storage_guard()
    key_value = _parse_clip_key(photo_key)
    deleted_key = await photo_service.delete_photo(db, character_id, key_value)
    if deleted_key is None:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"사진을 찾을 수 없습니다: {key_value}"
        )
    try:
        removed = await run_in_threadpool(
            storage.delete_asset, character_id, PHOTO_CATEGORY, key_value
        )
    except storage.StorageError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    await db.commit()
    logger.info("admin photo deleted | character=%s photo_key=%s", character_id, key_value)
    return {"deleted": True, "photo_key": key_value, "removed": removed}


# ---- 쇼츠(shorts) ----
@router.post(
    "/characters/{character_id}/shorts",
    response_model=ShortsCreateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_shorts_admin(
    character_id: int,
    media_id: int | None = Form(None),
    caption: str | None = Form(None),
    sound: str | None = Form(None),
    audience_rating: str = Form("ALL"),
    is_paid: bool = Form(False),
    credit_price: int | None = Form(None),
    file: UploadFile | None = File(None),
    thumbnail: UploadFile | None = File(None),
    db: AsyncSession = Depends(get_db),
):
    """영상을 쇼츠 피드에 올린다. `media_id` 로 이미 있는 자산을 걸거나, `file` 로 새로 올린다.

    **media_id** — 갤러리 게시글에 올린 영상을 그대로 쇼츠에도 태우는 기본 사용법이다.
    파일을 새로 받지 않으므로 S3에 같은 파일이 두 번 올라가지 않는다(자산 1 : 배치 N).

    **file** — 갤러리에는 안 띄우고 쇼츠에만 둘 영상이다. 게시글을 거치지 않으면 media 행을
    만들 자리가 없어서, 여기서 S3 업로드와 media·file_store 기록까지 함께 한다.
    `character_media` 행은 만들지 않는다 — 쇼츠는 media 를 직접 가리키고, 프로필 슬롯처럼
    배치가 필요한 자리가 아니다.

    같은 (character, media) 조합이 이미 있으면 그 행의 캡션·사운드만 갱신한다.
    """
    if (media_id is None) == (file is None):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="media_id 와 file 중 정확히 하나를 주어야 합니다.",
        )
    content_editor_service.validate_flags(audience_rating, is_paid, credit_price)
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"존재하지 않는 캐릭터입니다: {character_id}",
        )

    if file is not None:
        _storage_guard()
        if file.content_type not in ALLOWED_UPLOAD_TYPES:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=f"지원하지 않는 형식입니다: {file.content_type}",
            )
        content = await file.read()
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="파일이 너무 큽니다(최대 50MB).",
            )
        result = await run_in_threadpool(
            storage.upload_content,
            character_id=character_id,
            content=content,
            filename=file.filename or "original.mp4",
            content_type=file.content_type,
        )
        media = Media(media_type="video", status="ready")
        db.add(media)
        await db.flush()
        db.add(FileStore(
            media_id=media.id, variant_type="original",
            key=result["key"], size_byte=len(content),
        ))
        await db.flush()
        media_id = media.id

    original_key = await db.scalar(select(FileStore.key).where(
        FileStore.media_id == media_id, FileStore.variant_type == "original"
    ))
    if not original_key or f"/characters/{character_id}/" not in original_key:
        raise HTTPException(status_code=422, detail="캐릭터의 원본 미디어를 찾을 수 없습니다.")
    urls = await shorts_service.shorts_video_urls(db, [media_id])
    if media_id not in urls:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"원본 파일이 없는 media 입니다: {media_id}",
        )

    # 썸네일은 주면 쓰고, 안 주면 달지 않는다. 없으면 클라이언트가 영상 첫 프레임으로 떨어진다.
    # (백엔드 이미지에 ffmpeg 이 없어 여기서 프레임을 뽑지는 않는다.)
    if thumbnail is not None:
        _storage_guard()
        if thumbnail.content_type not in ALLOWED_IMAGE_TYPES:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=f"지원하지 않는 형식입니다: {thumbnail.content_type}",
            )
        thumb_bytes = await thumbnail.read()
        if len(thumb_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="파일이 너무 큽니다(최대 50MB).",
            )
        thumb_ext = Path(thumbnail.filename or "thumb.jpg").suffix.lower()
        thumb_key = f"{original_key.rsplit('/', 1)[0]}/thumb{thumb_ext}"
        await run_in_threadpool(
            storage.put_bytes, key=thumb_key, content=thumb_bytes,
            content_type=thumbnail.content_type,
        )
        await shorts_service.set_thumbnail(
            db, media_id=media_id, key=thumb_key, size=len(thumb_bytes)
        )

    row = await shorts_service.create_shorts(
        db, character_id=character_id, media_id=media_id, caption=caption, sound=sound
    )
    existing_posts = await content_editor_service.twin_posts(db, row)
    if (row.access_tier == "paid" or any(post.access_tier == "paid" for post in existing_posts)) and not is_paid:
        raise HTTPException(422, "기존 유료 미디어는 새 등록으로 무료로 바꿀 수 없습니다. 수정에서 변경해 주세요.")
    if (row.audience_rating == "ADULT" or any(post.audience_rating == "ADULT" for post in existing_posts)) and audience_rating != "ADULT":
        raise HTTPException(422, "기존 성인 미디어는 새 등록으로 전체 이용가로 바꿀 수 없습니다. 수정에서 변경해 주세요.")
    await content_editor_service.ensure_post(db, row)
    await content_editor_service.apply_flags(
        db, row, audience_rating=audience_rating, is_paid=is_paid,
        credit_price=credit_price, caption=caption,
    )
    await db.commit()
    thumbs = await shorts_service.shorts_thumbnail_urls(db, [media_id])
    logger.info("admin shorts created | character=%s media=%s id=%s", character_id, media_id, row.id)
    return ShortsCreateResponse(
        id=row.id,
        character_id=row.character_id,
        media_id=row.media_id,
        caption=row.caption,
        sound=row.sound,
        video_url=urls.get(media_id),
        thumbnail_url=thumbs.get(media_id),
    )


# ---- 미디어 썸네일 ----
@router.post(
    "/media/{media_id}/thumbnail",
    dependencies=[Depends(require_admin)],
)
async def set_media_thumbnail(
    media_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """어떤 media 든 썸네일(thumb variant)을 달아 준다.

    갤러리 그리드는 `thumb` 이 있으면 그걸, 없으면 원본을 내려준다. 사진은 올릴 때
    축소본이 함께 생기지만 **영상은 원본뿐이라 그리드가 mp4 를 이미지로 그리려다
    검은 칸이 된다.** 그 자리를 채우는 용도다.

    백엔드 이미지에 ffmpeg 이 없어 여기서 프레임을 뽑지는 않는다. 뽑은 그림을 받아
    영상과 같은 asset 폴더에 `thumb.jpg` 로 넣는다.
    """
    _storage_guard()
    if file.content_type not in ALLOWED_UPLOAD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"지원하지 않는 형식입니다: {file.content_type}",
        )
    origin = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == "original"
        )
    )
    if origin is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"원본 파일이 없는 media 입니다: {media_id}",
        )

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="파일이 너무 큽니다(최대 50MB).",
        )

    # 원본 키가 characters/{cid}/{category}/{asset}/original.ext 이므로 그대로 되짚는다.
    parts = origin.key.split("/")
    character_id, category, asset_id = int(parts[-4]), parts[-3], parts[-2]
    result = await run_in_threadpool(
        storage.upload,
        character_id=character_id,
        category=category,
        content=content,
        filename=file.filename or "thumb.jpg",
        content_type=file.content_type,
        asset_id=asset_id,
        variant="thumb",
    )
    await shorts_service.set_thumbnail(
        db, media_id=media_id, key=result["key"], size=len(content)
    )
    await db.commit()
    logger.info("admin media thumbnail set | media=%s key=%s", media_id, result["key"])
    return {"media_id": media_id, "key": result["key"], "url": storage.public_url(result["key"])}


@router.post(
    "/media/{media_id}/variant",
    dependencies=[Depends(require_admin)],
)
async def set_media_variant(
    media_id: int,
    variant_type: str = Form(...),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """media 에 화질 변형을 달아 준다(예: standard = 압축본).

    같은 영상을 여러 화질로 두고 회선에 따라 골라 쓰기 위한 것이다. `original` 은
    건드리지 않고, 그 옆에 `standard.mp4` 처럼 나란히 올린다.

        characters/{cid}/shorts/{asset}/original.mp4   원본 화질
                                       /standard.mp4   압축본

    `original` 과 `thumb` 은 전용 경로가 따로 있으므로 여기서는 받지 않는다.
    """
    reserved = {"original", "thumb", "reverse"}
    if variant_type in reserved or not re.fullmatch(r"[a-z0-9_]{2,20}", variant_type):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"variant_type 이 올바르지 않습니다(예약어 {sorted(reserved)} 제외, 소문자·숫자·밑줄).",
        )
    _storage_guard()
    if file.content_type not in ALLOWED_UPLOAD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"지원하지 않는 형식입니다: {file.content_type}",
        )
    origin = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == "original"
        )
    )
    if origin is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"원본 파일이 없는 media 입니다: {media_id}",
        )
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="파일이 너무 큽니다(최대 50MB).",
        )

    parts = origin.key.split("/")
    character_id, category, asset_id = int(parts[-4]), parts[-3], parts[-2]
    result = await run_in_threadpool(
        storage.upload,
        character_id=character_id,
        category=category,
        content=content,
        filename=file.filename or f"{variant_type}.mp4",
        content_type=file.content_type,
        asset_id=asset_id,
        variant=variant_type,
    )
    fs = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == variant_type
        )
    )
    if fs is None:
        db.add(FileStore(media_id=media_id, variant_type=variant_type,
                         key=result["key"], size_byte=len(content)))
    else:
        fs.key = result["key"]
        fs.size_byte = len(content)
    await db.commit()
    logger.info("admin media variant set | media=%s variant=%s key=%s",
                media_id, variant_type, result["key"])
    return {"media_id": media_id, "variant_type": variant_type,
            "key": result["key"], "url": storage.public_url(result["key"])}


@router.post(
    "/media/{media_id}/original",
    dependencies=[Depends(require_admin)],
)
async def replace_media_original(
    media_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """원본 파일을 **같은 S3 키에** 덮어쓴다(내용만 교체, 주소는 그대로).

    faststart 처럼 화질은 그대로 두고 파일 구조만 바꿀 때 쓴다. 키가 안 바뀌므로
    갤러리·쇼츠 어디서도 주소를 고칠 필요가 없다.

    다만 CDN 엣지에 옛 파일이 남아 있으면 만료될 때까지 그것이 나간다. 화질이 같은
    교체에는 문제가 없지만, **내용이 달라지는 교체에는 쓰면 안 된다**(그때는 새 asset 으로
    올리고 DB 를 갈아 끼워야 한다).
    """
    _storage_guard()
    if file.content_type not in ALLOWED_UPLOAD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"지원하지 않는 형식입니다: {file.content_type}",
        )
    origin = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == "original"
        )
    )
    if origin is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"원본 파일이 없는 media 입니다: {media_id}",
        )
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="파일이 너무 큽니다(최대 50MB).",
        )

    parts = origin.key.split("/")
    character_id, category, asset_id = int(parts[-4]), parts[-3], parts[-2]
    result = await run_in_threadpool(
        storage.upload,
        character_id=character_id,
        category=category,
        content=content,
        filename=file.filename or "original.mp4",
        content_type=file.content_type,
        asset_id=asset_id,
        variant="original",
    )
    origin.size_byte = len(content)
    await db.commit()
    logger.info("admin media original replaced | media=%s key=%s bytes=%s",
                media_id, result["key"], len(content))
    return {"media_id": media_id, "key": result["key"],
            "size_byte": len(content), "url": storage.public_url(result["key"])}
