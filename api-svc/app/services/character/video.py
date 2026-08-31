from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character import Character
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.character.character_video import CallVideoType, CharacterVideo
from app.models.character.character_video_trigger import CharacterVideoTrigger
from app.services import storage


async def character_exists(db: AsyncSession, character_id: int) -> bool:
    return (
        await db.scalar(select(Character.id).where(Character.id == character_id))
    ) is not None


async def create_video(
    db: AsyncSession,
    *,
    character_id: int,
    context: str,
    key: str,
    size: int,
    is_video: bool,
    description: str | None,
    triggers: list[str],
    emotion: str | None,
    intent: str | None,
    play_type: str | None = None,
    mood_from: str | None = None,
) -> CharacterVideo:
    """S3에 올라간 파일을 media/file_store로 등록하고 character_video 카탈로그 행을 만든다.

    triggers는 각각 character_video_trigger 행으로 저장한다.
    """
    media = Media(media_type="video" if is_video else "image", status="ready")
    db.add(media)
    await db.flush()

    db.add(
        FileStore(
            media_id=media.id,
            variant_type="original",
            key=key,
            size_byte=size,
        )
    )
    cv = CharacterVideo(
        character_id=character_id,
        media_id=media.id,
        context=context,
        play_type=play_type,
        description=description,
        emotion=emotion,
        mood_from=mood_from,
        intent=intent,
    )
    db.add(cv)
    await db.flush()

    for value in triggers:
        db.add(CharacterVideoTrigger(character_video_id=cv.id, value=value))
    await db.flush()
    return cv


async def list_videos(db: AsyncSession, character_id: int, context: str):
    """(CharacterVideo, key) 튜플 목록을 최신순으로 반환(triggers eager-load)."""
    rows = await db.execute(
        select(CharacterVideo, FileStore.key)
        .join(Media, Media.id == CharacterVideo.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == "original"),
        )
        .options(selectinload(CharacterVideo.triggers))
        .where(
            CharacterVideo.character_id == character_id,
            CharacterVideo.context == context,
        )
        .order_by(CharacterVideo.created_at.desc())
    )
    return rows.all()


async def update_video_by_key_prefix(
    db: AsyncSession,
    key_prefix: str,
    *,
    description: str | None,
    triggers: list[str],
    emotion: str | None,
    play_type: str | None = None,
    mood_from: str | None = None,
) -> str | None:
    """key prefix로 character_video를 찾아 설명·감정·트리거·play_type·mood_from을 대체. 성공 시 key 반환, 없으면 None."""
    fs = await db.scalar(select(FileStore).where(FileStore.key.like(f"{key_prefix}%")))
    if fs is None:
        return None
    cv = await db.scalar(
        select(CharacterVideo).where(CharacterVideo.media_id == fs.media_id)
    )
    if cv is None:
        return None
    cv.description = description
    cv.emotion = emotion
    cv.play_type = play_type
    cv.mood_from = mood_from
    await db.execute(
        delete(CharacterVideoTrigger).where(CharacterVideoTrigger.character_video_id == cv.id)
    )
    for value in triggers:
        db.add(CharacterVideoTrigger(character_video_id=cv.id, value=value))
    await db.flush()
    return fs.key


async def call_videos(db: AsyncSession, character_id: int) -> dict:
    """통화 재생용 영상을 play_type별로 묶어서 반환.

    - idle: {무드: [{url, description}]}  (무드=emotion, 없으면 'neutral')
    - speaking: [{url, emotion, description}]
    - reaction: [{url, emotion, triggers, description}]
    """
    rows = await db.execute(
        select(CharacterVideo, FileStore.key)
        .join(Media, Media.id == CharacterVideo.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == "original"),
        )
        .options(selectinload(CharacterVideo.triggers))
        .where(
            CharacterVideo.character_id == character_id,
            CharacterVideo.is_active.is_(True),
            CharacterVideo.play_type.in_(list(CallVideoType.ALL)),
        )
        .order_by(CharacterVideo.emotion, CharacterVideo.id)
    )

    idle: dict[str, list[dict]] = {}
    speaking: list[dict] = []
    reaction: list[dict] = []
    for cv, key in rows.all():
        url = storage.public_url(key)
        if cv.play_type == CallVideoType.IDLE:
            mood = cv.emotion or "neutral"
            idle.setdefault(mood, []).append({"url": url, "description": cv.description})
        elif cv.play_type == CallVideoType.SPEAKING:
            # speaking = mood_from → emotion(도착) 전환
            speaking.append(
                {
                    "url": url,
                    "mood_from": cv.mood_from,
                    "emotion": cv.emotion,
                    "description": cv.description,
                }
            )
        elif cv.play_type == CallVideoType.REACTION:
            reaction.append(
                {
                    "url": url,
                    "emotion": cv.emotion,
                    "triggers": [t.value for t in cv.triggers],
                    "description": cv.description,
                }
            )
    return {"character_id": character_id, "idle": idle, "speaking": speaking, "reaction": reaction}


async def delete_video_by_key_prefix(db: AsyncSession, key_prefix: str) -> int:
    """key가 해당 asset 폴더로 시작하는 미디어의 character_video(+trigger)·file_store·media 삭제."""
    fs = await db.scalar(select(FileStore).where(FileStore.key.like(f"{key_prefix}%")))
    if fs is None:
        return 0
    media_id = fs.media_id
    cv_ids = (
        await db.execute(select(CharacterVideo.id).where(CharacterVideo.media_id == media_id))
    ).scalars().all()
    if cv_ids:
        await db.execute(
            delete(CharacterVideoTrigger).where(
                CharacterVideoTrigger.character_video_id.in_(cv_ids)
            )
        )
    await db.execute(delete(CharacterVideo).where(CharacterVideo.media_id == media_id))
    await db.execute(delete(FileStore).where(FileStore.media_id == media_id))
    await db.execute(delete(Media).where(Media.id == media_id))
    return 1
