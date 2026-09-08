from __future__ import annotations

from collections.abc import Sequence
from app.services.character.stage_lookup import require_stage_id

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_media import CharacterMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.media.media_tag import MediaTag


async def attach_usage(
    db: AsyncSession,
    *,
    character_id: int,
    media_id: int,
    usage_type: str,
    stage: int | None = None,
) -> CharacterMedia:
    """이미 등록된 media에 배치(character_media 행)를 하나 더 단다.

    같은 (character, usage_type, stage) 조합이 이미 있으면 그 행이 가리키는 media만 바꾼다.
    단계 미리보기처럼 슬롯 하나에 한 편만 있어야 하는 자리를 교체할 때 행이 늘지 않는다.
    """
    stage_id = await require_stage_id(db, character_id, stage) if stage is not None else None
    if stage is not None:
        existing = await db.scalar(
            select(CharacterMedia).where(
                CharacterMedia.character_id == character_id,
                CharacterMedia.usage_type == usage_type,
                CharacterMedia.character_stage_id == stage_id,
            )
        )
        if existing is not None:
            existing.media_id = media_id
            await db.flush()
            return existing

    current_max = await db.scalar(
        select(func.max(CharacterMedia.content_order)).where(
            CharacterMedia.character_id == character_id,
            CharacterMedia.usage_type == usage_type,
        )
    )
    cm = CharacterMedia(
        character_id=character_id,
        media_id=media_id,
        usage_type=usage_type,
        content_order=0 if current_max is None else current_max + 1,
        character_stage_id=stage_id,
    )
    db.add(cm)
    await db.flush()
    return cm


async def create_media_link(
    db: AsyncSession,
    *,
    character_id: int,
    usage_type: str | Sequence[str],
    key: str,
    size: int,
    is_video: bool,
    stage: int | None = None,
) -> CharacterMedia:
    """S3 파일을 media/file_store로 등록하고 character_media에 연결한다.

    content_order는 같은 character·usage_type의 다음 순번(append)으로 매긴다.

    usage_type에 여러 값을 주면 media·file_store는 하나만 만들고 배치 행만 그만큼 단다
    (자산 1 : 배치 N, ADR-0014). 영상 한 편을 프로필 영상으로도 단계 미리보기로도 쓸 때
    S3에 같은 파일을 두 번 올리지 않기 위한 것이다. 반환값은 첫 번째 배치 행이다.

    stage는 STAGE_SCOPED 슬롯(stage_preview·stage_success·stage_fail)에만 붙고,
    나머지 슬롯의 행은 NULL로 남는다.
    """
    from app.models.character.character_media import ProfileUsage

    usage_types = [usage_type] if isinstance(usage_type, str) else list(usage_type)
    if not usage_types:
        raise ValueError("usage_type이 비어 있다.")

    media = Media(media_type="video" if is_video else "image", status="ready")
    db.add(media)
    await db.flush()

    db.add(FileStore(media_id=media.id, variant_type="original", key=key, size_byte=size))

    links = [
        await attach_usage(
            db,
            character_id=character_id,
            media_id=media.id,
            usage_type=ut,
            stage=stage if ut in ProfileUsage.STAGE_SCOPED else None,
        )
        for ut in usage_types
    ]
    return links[0]


async def list_media_links(
    db: AsyncSession, character_id: int, usage_type: str | Sequence[str]
):
    """(CharacterMedia, key) 튜플을 content_order 순으로 반환.

    usage_type은 단일 값 또는 값 목록(예: 프로필의 explore_video·profile_photo 전체)을 받는다.
    """
    usage_types = [usage_type] if isinstance(usage_type, str) else list(usage_type)
    rows = await db.execute(
        select(CharacterMedia, FileStore.key)
        .join(Media, Media.id == CharacterMedia.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == "original"),
        )
        .where(
            CharacterMedia.character_id == character_id,
            CharacterMedia.usage_type.in_(usage_types),
        )
        .order_by(CharacterMedia.content_order, CharacterMedia.id)
    )
    return rows.all()


async def delete_media_link_by_key_prefix(db: AsyncSession, key_prefix: str) -> int:
    """key prefix로 character_media·file_store·media 행을 삭제."""
    fs = await db.scalar(select(FileStore).where(FileStore.key.like(f"{key_prefix}%")))
    if fs is None:
        return 0
    media_id = fs.media_id
    await db.execute(delete(MediaTag).where(MediaTag.media_id == media_id))
    await db.execute(delete(CharacterMedia).where(CharacterMedia.media_id == media_id))
    await db.execute(delete(FileStore).where(FileStore.media_id == media_id))
    await db.execute(delete(Media).where(Media.id == media_id))
    return 1


async def stage_result_video_url(
    db: AsyncSession, character_id: int, *, stage: int, cleared: bool
) -> str | None:
    """그 단계 미션의 결말 영상 URL. 성패에 맞는 슬롯을 고른다(ADR-0015).

    통화가 끝나 판정이 나오면 그 결과를 화면으로 보여 주는 자리다. 아직 안 만든 단계면
    None 이고, 호출부는 결말 영상 없이 넘어간다 — 영상이 없다고 판정이 막히면 안 된다.
    """
    from app.models.character.character_media import ProfileUsage
    from app.services.storage import s3 as storage

    usage = ProfileUsage.STAGE_SUCCESS if cleared else ProfileUsage.STAGE_FAIL
    for cm, key in await list_media_links(db, character_id, usage):
        # 한 단계에 한 편이다. 여러 행이면 content_order 가 앞선 것을 쓴다
        # (list_media_links 가 그 순서로 준다) — 다른 화면들과 같은 규칙이다.
        if cm.character_stage is not None and cm.character_stage.stage_no == stage:
            return storage.public_url(key)
    return None
