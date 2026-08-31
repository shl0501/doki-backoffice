"""채팅 사진 자산(character_photo) 등록·조회·해금.

통화 클립의 clip.py와 같은 얼개다. 다른 점은 두 가지다.

  1. 고르는 축이 scenario·mood 둘뿐이다. scenario가 배경·의상·시간대를 통째로 묶는다.
  2. 유료 구분(access_tier)이 있어, 잠긴 사진은 해금 전에는 원본 URL을 내주지 않는다.
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character_photo import (
    CharacterPhoto,
    PhotoAccessTier,
    PhotoStatus,
)
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.member.member_photo_unlock import MemberPhotoUnlock
from app.services.storage import s3 as storage

ORIGINAL = "original"


async def register_photo(
    db: AsyncSession,
    *,
    character_id: int,
    photo_key: str,
    scenario: str,
    key: str,
    size: int,
    mood: str | None = None,
    title: str | None = None,
    description: str | None = None,
    sort_order: int | None = None,
    access_tier: str = PhotoAccessTier.DEFAULT,
    unlock_cost: int | None = None,
    status: str = PhotoStatus.DRAFT,
    source: str | None = None,
    meta: dict[str, Any] | None = None,
    width: int | None = None,
    height: int | None = None,
) -> CharacterPhoto:
    """S3에 올라간 사진을 자산으로 등록한다. 같은 photo_key면 갱신한다.

    파이프라인이 같은 세트를 다시 돌려도 행과 파일이 늘어나지 않는다. 이미 해금한 사람이
    있는 사진을 다시 올려도 해금 기록은 그대로 남는다(같은 행을 갱신하므로).
    """
    photo = await db.scalar(
        select(CharacterPhoto).where(
            CharacterPhoto.character_id == character_id,
            CharacterPhoto.photo_key == photo_key,
        )
    )

    if photo is None:
        media = Media(media_type="image", status="ready")
        db.add(media)
        await db.flush()
        photo = CharacterPhoto(
            character_id=character_id, media_id=media.id, photo_key=photo_key, scenario=scenario
        )
        db.add(photo)
        media_id = media.id
    else:
        media_id = photo.media_id

    photo.scenario = scenario
    photo.mood = mood
    photo.title = title
    photo.description = description
    photo.sort_order = sort_order
    photo.access_tier = access_tier
    photo.unlock_cost = unlock_cost if access_tier == PhotoAccessTier.PAID else None
    photo.status = status
    photo.source = source
    photo.meta = meta

    fs = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == ORIGINAL
        )
    )
    if fs is None:
        fs = FileStore(media_id=media_id, variant_type=ORIGINAL, key=key, size_byte=size)
        db.add(fs)
    fs.key = key
    fs.size_byte = size
    fs.width = width
    fs.height = height

    await db.flush()
    return photo


def _select_photos(character_id: int):
    return (
        select(CharacterPhoto, FileStore)
        .join(FileStore, FileStore.media_id == CharacterPhoto.media_id)
        .where(
            CharacterPhoto.character_id == character_id,
            FileStore.variant_type == ORIGINAL,
        )
        .options(selectinload(CharacterPhoto.unlocks))
    )


async def list_photos(
    db: AsyncSession,
    character_id: int,
    *,
    status: str | None = None,
    scenario: str | None = None,
) -> list[tuple[CharacterPhoto, FileStore]]:
    stmt = _select_photos(character_id)
    if status:
        stmt = stmt.where(CharacterPhoto.status == status)
    if scenario:
        stmt = stmt.where(CharacterPhoto.scenario == scenario)
    stmt = stmt.order_by(
        CharacterPhoto.scenario, CharacterPhoto.sort_order.nulls_last(), CharacterPhoto.id
    )
    return list((await db.execute(stmt)).all())


async def unlocked_photo_ids(db: AsyncSession, member_id: int | None) -> set[int]:
    """이 회원이 이미 푼 사진 id들. 비로그인이면 빈 집합."""
    if member_id is None:
        return set()
    rows = await db.scalars(
        select(MemberPhotoUnlock.character_photo_id).where(
            MemberPhotoUnlock.member_id == member_id
        )
    )
    return set(rows)


async def chat_photos(
    db: AsyncSession,
    character_id: int,
    *,
    member_id: int | None = None,
    scenario: str | None = None,
) -> dict:
    """채팅에 쓸 사진 목록. 잠긴 사진은 원본 URL을 빼고 내려보낸다.

    locked=True면 클라이언트가 가림 처리(모자이크·블러)를 하고 해금 버튼을 띄운다.
    URL을 아예 안 주는 이유는, 주고 나서 가리면 네트워크 탭에서 그냥 보이기 때문이다.
    """
    rows = await list_photos(db, character_id, status=PhotoStatus.LIVE, scenario=scenario)
    unlocked = await unlocked_photo_ids(db, member_id)

    items: list[dict] = []
    for photo, fs in rows:
        is_paid = photo.access_tier == PhotoAccessTier.PAID
        locked = is_paid and photo.id not in unlocked
        items.append(
            {
                "photo_id": photo.id,
                "photo_key": photo.photo_key,
                "scenario": photo.scenario,
                "mood": photo.mood,
                "title": photo.title,
                "description": photo.description,
                "sort_order": photo.sort_order,
                "access_tier": photo.access_tier,
                "unlock_cost": photo.unlock_cost,
                "locked": locked,
                "url": None if locked else storage.public_url(fs.key),
            }
        )
    return {"character_id": character_id, "photos": items}


async def get_photo(db: AsyncSession, photo_id: int) -> CharacterPhoto | None:
    return await db.scalar(select(CharacterPhoto).where(CharacterPhoto.id == photo_id))


async def photo_url(db: AsyncSession, photo: CharacterPhoto) -> str | None:
    fs = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == photo.media_id, FileStore.variant_type == ORIGINAL
        )
    )
    return storage.public_url(fs.key) if fs else None


async def already_unlocked(db: AsyncSession, member_id: int, photo_id: int) -> bool:
    row = await db.scalar(
        select(MemberPhotoUnlock).where(
            MemberPhotoUnlock.member_id == member_id,
            MemberPhotoUnlock.character_photo_id == photo_id,
        )
    )
    return row is not None


async def record_unlock(
    db: AsyncSession,
    *,
    member_id: int,
    photo_id: int,
    spent_credit: int | None,
    credit_history_id: int | None = None,
) -> MemberPhotoUnlock:
    """해금을 기록한다. 이미 있으면 그대로 돌려준다(이중 결제 방지)."""
    row = await db.scalar(
        select(MemberPhotoUnlock).where(
            MemberPhotoUnlock.member_id == member_id,
            MemberPhotoUnlock.character_photo_id == photo_id,
        )
    )
    if row is not None:
        return row
    row = MemberPhotoUnlock(
        member_id=member_id,
        character_photo_id=photo_id,
        spent_credit=spent_credit,
        credit_history_id=credit_history_id,
    )
    db.add(row)
    await db.flush()
    return row


async def delete_photo(db: AsyncSession, character_id: int, photo_key: str) -> str | None:
    """자산과 딸린 file_store·media·해금 기록을 지운다. 지웠으면 S3 key를 반환한다."""
    photo = await db.scalar(
        select(CharacterPhoto).where(
            CharacterPhoto.character_id == character_id,
            CharacterPhoto.photo_key == photo_key,
        )
    )
    if photo is None:
        return None
    fs = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == photo.media_id, FileStore.variant_type == ORIGINAL
        )
    )
    key = fs.key if fs else None
    media_id = photo.media_id
    await db.delete(photo)
    await db.flush()
    await db.execute(delete(FileStore).where(FileStore.media_id == media_id))
    await db.execute(delete(Media).where(Media.id == media_id))
    return key
