from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character import Character
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.shorts.shorts import Shorts
from app.models.shorts.shorts_like import ShortsLike
from app.services import storage
from app.services.common.cursor import encode_cursor


async def get_shorts(
    db: AsyncSession,
    *,
    cursor_id: int | None = None,
    limit: int = 20,
    excluded_character_ids: set[int] | None = None,
) -> tuple[list[Shorts], str | None]:
    stmt = (
        select(Shorts)
        # 비활성 캐릭터의 쇼츠는 피드에서 뺀다. 행은 남겨 둔다 — 다시 열면 돌아온다.
        .join(Character, Character.id == Shorts.character_id)
        .options(selectinload(Shorts.character))
        .where(Character.is_active.is_(True))
        .order_by(Shorts.id.desc())
    )
    # 차단한 캐릭터의 쇼츠는 그 회원에게 안 나온다. 비활성 숨김과 별개다 —
    # 하나는 서비스가 안 여는 것이고, 하나는 그 사람이 안 보겠다고 한 것이다.
    if excluded_character_ids:
        stmt = stmt.where(Shorts.character_id.notin_(excluded_character_ids))
    if cursor_id is not None:
        stmt = stmt.where(Shorts.id < cursor_id)
    stmt = stmt.limit(limit + 1)
    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})
    return rows, next_cursor


async def shorts_video_urls(db: AsyncSession, media_ids: list[int]) -> dict[int, str]:
    """media_id -> 재생 URL. 목록이 영상을 실제로 틀 수 있게 원본 variant의 키를 준다.

    media_id만 내려주면 클라이언트가 파일 위치를 알 방법이 없어 재생되지 않는다.
    """
    if not media_ids:
        return {}
    rows = await db.execute(
        select(FileStore.media_id, FileStore.key).where(
            FileStore.media_id.in_(media_ids), FileStore.variant_type == "original"
        )
    )
    return {media_id: storage.public_url(key) for media_id, key in rows.all()}


async def shorts_media_types(db: AsyncSession, media_ids: list[int]) -> dict[int, str]:
    """media_id -> "video" / "image".

    쇼츠는 영상만 있는 자리였는데, 사진 게시글도 쇼츠로 내보내게 되면서 클라이언트가
    무엇을 받았는지 알아야 한다 — 사진을 영상 재생기에 넣으면 검은 화면만 뜬다.
    """
    if not media_ids:
        return {}
    rows = await db.execute(select(Media.id, Media.media_type).where(Media.id.in_(media_ids)))
    return {media_id: (media_type or "video") for media_id, media_type in rows.all()}


async def shorts_dimensions(db: AsyncSession, media_ids: list[int]) -> dict[int, tuple[int, int]]:
    """media_id -> (가로, 세로).

    목록을 원본 비율대로 놓으려면 그림을 받기 전에 크기를 알아야 한다. 받아 보고
    정하면 칸이 다 뜬 뒤에 레이아웃이 한 번 더 튄다.
    """
    if not media_ids:
        return {}
    rows = await db.execute(
        select(FileStore.media_id, FileStore.width, FileStore.height).where(
            FileStore.media_id.in_(media_ids), FileStore.variant_type == "original"
        )
    )
    return {m: (w, h) for m, w, h in rows.all() if w and h}


async def shorts_thumbnail_urls(db: AsyncSession, media_ids: list[int]) -> dict[int, str]:
    """media_id -> 썸네일 URL. 썸네일이 없는 영상은 키가 아예 빠진다.

    목록·그리드는 이 값이 있으면 그림 한 장만 받아 그린다. 없으면 클라이언트가 영상을
    직접 열어 첫 프레임을 쓰는데, 한 화면에 여러 개를 깔 때 그만큼 느려진다.
    """
    if not media_ids:
        return {}
    rows = await db.execute(
        select(FileStore.media_id, FileStore.key).where(
            FileStore.media_id.in_(media_ids), FileStore.variant_type == "thumb"
        )
    )
    return {media_id: storage.public_url(key) for media_id, key in rows.all()}


async def shorts_variant_urls(
    db: AsyncSession, media_ids: list[int]
) -> dict[int, dict[str, str]]:
    """media_id -> {변형 이름: URL}. 회선에 따라 클라이언트가 고른다.

    `original` 은 원본 화질, `standard` 는 압축본이다. 썸네일·역재생본은 재생 대상이
    아니므로 뺀다.
    """
    if not media_ids:
        return {}
    playable = ("hq", "original", "standard", "low")
    rows = await db.execute(
        select(FileStore.media_id, FileStore.variant_type, FileStore.key).where(
            FileStore.media_id.in_(media_ids), FileStore.variant_type.in_(playable)
        )
    )
    out: dict[int, dict[str, str]] = {}
    for media_id, variant, key in rows.all():
        out.setdefault(media_id, {})[variant] = storage.public_url(key)
    return out


async def set_thumbnail(db: AsyncSession, *, media_id: int, key: str, size: int) -> FileStore:
    """썸네일 file_store 행을 만들거나 갱신한다(한 media 에 thumb 은 하나만 둔다)."""
    fs = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == "thumb"
        )
    )
    if fs is None:
        fs = FileStore(media_id=media_id, variant_type="thumb", key=key, size_byte=size)
        db.add(fs)
    else:
        fs.key = key
        fs.size_byte = size
    await db.flush()
    return fs


async def create_shorts(
    db: AsyncSession,
    *,
    character_id: int,
    media_id: int,
    caption: str | None = None,
    sound: str | None = None,
) -> Shorts:
    """이미 등록된 media를 쇼츠 피드에 올린다(자산 1 : 배치 N).

    갤러리 게시글로 올린 영상을 그대로 쇼츠에도 태울 수 있게, 파일을 다시 올리지 않고
    media_id만 참조한다. 같은 (character, media)가 이미 있으면 그 행을 돌려준다.
    """
    existing = await db.scalar(
        select(Shorts).where(Shorts.character_id == character_id, Shorts.media_id == media_id)
    )
    if existing is not None:
        if caption is not None:
            existing.caption = caption
        if sound is not None:
            existing.sound = sound
        await db.flush()
        return existing
    row = Shorts(character_id=character_id, media_id=media_id, caption=caption, sound=sound)
    db.add(row)
    await db.flush()
    return row


async def liked_shorts_ids(db: AsyncSession, member_id: int, ids: list[int]) -> set[int]:
    if not ids:
        return set()
    rows = await db.execute(
        select(ShortsLike.shorts_id).where(
            ShortsLike.member_id == member_id, ShortsLike.shorts_id.in_(ids)
        )
    )
    return set(rows.scalars().all())


async def like_shorts(db: AsyncSession, *, member_id: int, shorts_id: int) -> int | None:
    shorts = await db.get(Shorts, shorts_id)
    if shorts is None:
        return None
    exists = await db.scalar(
        select(ShortsLike.id).where(
            ShortsLike.member_id == member_id, ShortsLike.shorts_id == shorts_id
        )
    )
    if exists is None:
        db.add(ShortsLike(member_id=member_id, shorts_id=shorts_id))
        await db.flush()
        await db.execute(
            update(Shorts)
            .where(Shorts.id == shorts_id)
            .values(like_count=func.coalesce(Shorts.like_count, 0) + 1)
        )
        await db.flush()
    return await _like_count(db, shorts_id)


async def unlike_shorts(db: AsyncSession, *, member_id: int, shorts_id: int) -> int | None:
    shorts = await db.get(Shorts, shorts_id)
    if shorts is None:
        return None
    row = await db.scalar(
        select(ShortsLike).where(
            ShortsLike.member_id == member_id, ShortsLike.shorts_id == shorts_id
        )
    )
    if row is not None:
        await db.delete(row)
        await db.flush()
        await db.execute(
            update(Shorts)
            .where(Shorts.id == shorts_id)
            .values(like_count=func.coalesce(Shorts.like_count, 0) - 1)
        )
        await db.flush()
    return await _like_count(db, shorts_id)


async def _like_count(db: AsyncSession, shorts_id: int) -> int:
    # 원자적 UPDATE 후 ORM 객체는 stale이므로 재조회 + coalesce
    val = await db.scalar(select(Shorts.like_count).where(Shorts.id == shorts_id))
    return int(val or 0)
