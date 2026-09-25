from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_action import CharacterAction
from app.models.media.file_store import FileStore
from app.models.media.media import Media


async def create_action(
    db: AsyncSession,
    *,
    character_id: int,
    key: str,
    size: int,
    is_video: bool,
    label: str,
    icon: str | None,
    description: str | None,
    sort_order: int | None,
    access_tier: str = "free",
    audience_rating: str = "ALL",
    action_category: str | None = None,
) -> CharacterAction:
    """S3에 올라간 행동 영상을 media/file_store로 등록하고 character_action 행을 만든다.

    sort_order 미지정 시 같은 캐릭터의 다음 순번(append)으로 매긴다.
    """
    media = Media(media_type="video" if is_video else "image", status="ready")
    db.add(media)
    await db.flush()

    db.add(FileStore(media_id=media.id, variant_type="original", key=key, size_byte=size))

    if sort_order is None:
        current_max = await db.scalar(
            select(func.max(CharacterAction.sort_order)).where(
                CharacterAction.character_id == character_id
            )
        )
        sort_order = 0 if current_max is None else current_max + 1

    action = CharacterAction(
        character_id=character_id,
        media_id=media.id,
        label=label,
        icon=icon,
        description=description,
        sort_order=sort_order,
        access_tier=access_tier,
        audience_rating=audience_rating,
        action_category=action_category,
    )
    db.add(action)
    await db.flush()
    return action


async def list_actions(
    db: AsyncSession, character_id: int, *, active_only: bool = False
):
    """(CharacterAction, key) 튜플을 sort_order 순으로 반환."""
    stmt = (
        select(CharacterAction, FileStore.key)
        .join(Media, Media.id == CharacterAction.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == "original"),
        )
        .where(CharacterAction.character_id == character_id)
        .order_by(CharacterAction.sort_order, CharacterAction.id)
    )
    if active_only:
        stmt = stmt.where(CharacterAction.is_active.is_(True))
    rows = await db.execute(stmt)
    return rows.all()


async def get_action_by_key_prefix(db: AsyncSession, key_prefix: str):
    """S3 asset prefix에 해당하는 (CharacterAction, key)를 반환한다."""
    stmt = (
        select(CharacterAction, FileStore.key)
        .join(Media, Media.id == CharacterAction.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == "original"),
        )
        .where(FileStore.key.like(f"{key_prefix}%"))
    )
    row = await db.execute(stmt)
    return row.first()


async def delete_action_by_key_prefix(db: AsyncSession, key_prefix: str) -> int:
    """key prefix로 character_action·file_store·media 행을 삭제."""
    fs = await db.scalar(select(FileStore).where(FileStore.key.like(f"{key_prefix}%")))
    if fs is None:
        return 0
    media_id = fs.media_id
    await db.execute(delete(CharacterAction).where(CharacterAction.media_id == media_id))
    await db.execute(delete(FileStore).where(FileStore.media_id == media_id))
    await db.execute(delete(Media).where(Media.id == media_id))
    return 1
