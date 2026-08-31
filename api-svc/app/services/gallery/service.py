from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_like import GalleryLike
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services import storage
from app.services.common.cursor import encode_cursor


async def get_galleries(
    db: AsyncSession, *, character_id: int, cursor_id: int | None = None, limit: int = 20
) -> tuple[list[Gallery], dict[int, int], str | None]:
    stmt = (
        select(Gallery)
        .options(selectinload(Gallery.media_links))
        .where(Gallery.character_id == character_id)
        .order_by(Gallery.id.desc())
    )
    if cursor_id is not None:
        stmt = stmt.where(Gallery.id < cursor_id)
    stmt = stmt.limit(limit + 1)
    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})

    like_counts: dict[int, int] = {}
    if rows:
        result = await db.execute(
            select(GalleryLike.gallery_id, func.count(GalleryLike.id))
            .where(GalleryLike.gallery_id.in_([g.id for g in rows]))
            .group_by(GalleryLike.gallery_id)
        )
        like_counts = {gid: cnt for gid, cnt in result.all()}
    return rows, like_counts, next_cursor


async def liked_gallery_ids(db: AsyncSession, member_id: int, ids: list[int]) -> set[int]:
    if not ids:
        return set()
    rows = await db.execute(
        select(GalleryLike.gallery_id).where(
            GalleryLike.member_id == member_id, GalleryLike.gallery_id.in_(ids)
        )
    )
    return set(rows.scalars().all())


def media_ids_in_order(gallery: Gallery) -> list[int]:
    links = sorted(gallery.media_links, key=lambda m: (m.content_order or 0, m.id))
    return [m.media_id for m in links]


async def like_gallery(db: AsyncSession, *, member_id: int, gallery_id: int) -> int | None:
    gallery = await db.get(Gallery, gallery_id)
    if gallery is None:
        return None
    exists = await db.scalar(
        select(GalleryLike.id).where(
            GalleryLike.member_id == member_id, GalleryLike.gallery_id == gallery_id
        )
    )
    if exists is None:
        db.add(GalleryLike(member_id=member_id, gallery_id=gallery_id))
        await db.flush()
    return await _count(db, gallery_id)


async def unlike_gallery(db: AsyncSession, *, member_id: int, gallery_id: int) -> int | None:
    gallery = await db.get(Gallery, gallery_id)
    if gallery is None:
        return None
    row = await db.scalar(
        select(GalleryLike).where(
            GalleryLike.member_id == member_id, GalleryLike.gallery_id == gallery_id
        )
    )
    if row is not None:
        await db.delete(row)
        await db.flush()
    return await _count(db, gallery_id)


async def _count(db: AsyncSession, gallery_id: int) -> int:
    count = await db.scalar(
        select(func.count(GalleryLike.id)).where(GalleryLike.gallery_id == gallery_id)
    )
    return int(count or 0)


THUMB = "thumb"
LARGE = "large"


async def media_thumb_urls_for_galleries(
    db: AsyncSession, gallery_ids: list[int]
) -> dict[int, list[str]]:
    """gallery_id -> 그리드용 축소본 URL 목록(content_order 순).

    그리드 셀은 화면 1/3 폭이라 2MB 원본이 필요 없다. 한 화면에 열몇 장이 깔리므로
    원본을 쓰면 35MB 가 한 번에 나간다. 썸네일이 없는 장은 원본으로 떨어진다.
    """
    if not gallery_ids:
        return {}
    rows = await db.execute(
        select(
            GalleryMedia.gallery_id,
            GalleryMedia.media_id,
            GalleryMedia.content_order,
            GalleryMedia.id,
            FileStore.key,
            FileStore.variant_type,
        )
        .join(Media, Media.id == GalleryMedia.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id)
            & (FileStore.variant_type.in_([THUMB, "original"])),
        )
        .where(GalleryMedia.gallery_id.in_(gallery_ids))
        .order_by(
            GalleryMedia.gallery_id,
            GalleryMedia.content_order,
            GalleryMedia.id,
            # thumb 이 먼저 오게 해서 같은 미디어면 축소본을 집는다.
            (FileStore.variant_type != THUMB),
        )
    )
    # (갤러리, 미디어) 조합당 첫 행만 — 정렬 덕에 그게 썸네일이다.
    seen: set[tuple[int, int]] = set()
    out: dict[int, list[str]] = {}
    for gallery_id, media_id, _order, _gm_id, key, _variant in rows.all():
        if (gallery_id, media_id) in seen:
            continue
        seen.add((gallery_id, media_id))
        out.setdefault(gallery_id, []).append(storage.public_url(key))
    return out


async def media_urls_for_galleries(
    db: AsyncSession, gallery_ids: list[int]
) -> dict[int, list[str]]:
    """gallery_id -> 미디어 URL 목록(content_order 순).

    응답에 media_id만 주면 클라이언트가 그릴 수 없어 URL까지 함께 내려준다.
    """
    return {
        gid: [url for url, _ in pairs]
        for gid, pairs in (await media_entries_for_galleries(db, gallery_ids)).items()
    }


async def media_entries_for_galleries(
    db: AsyncSession, gallery_ids: list[int]
) -> dict[int, list[tuple[str, str]]]:
    """gallery_id -> (URL, media_type) 목록(content_order 순).

    타입까지 주는 이유가 있다. 게시글에는 사진과 영상이 섞이는데 URL 만 받으면
    클라이언트가 전부 이미지로 그려서 영상이 빈칸으로 남는다(확장자 추측은
    CDN 경로 규약에 기대는 것이라 약하다).
    """
    if not gallery_ids:
        return {}
    rows = await db.execute(
        select(
            GalleryMedia.gallery_id,
            GalleryMedia.media_id,
            FileStore.key,
            Media.media_type,
        )
        .join(Media, Media.id == GalleryMedia.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id)
            & (FileStore.variant_type.in_([LARGE, "original"])),
        )
        .where(GalleryMedia.gallery_id.in_(gallery_ids))
        .order_by(
            GalleryMedia.gallery_id,
            GalleryMedia.content_order,
            GalleryMedia.id,
            # 전체화면은 large(JPEG)로 충분하다. 원본 PNG 는 같은 해상도에 7~8배 무겁다.
            (FileStore.variant_type != LARGE),
        )
    )
    seen: set[tuple[int, int]] = set()
    out: dict[int, list[tuple[str, str]]] = {}
    for gallery_id, media_id, key, media_type in rows.all():
        if (gallery_id, media_id) in seen:
            continue
        seen.add((gallery_id, media_id))
        out.setdefault(gallery_id, []).append(
            (storage.public_url(key), media_type or "image")
        )
    return out


async def create_gallery_post(
    db: AsyncSession, *, character_id: int, files: list[tuple[str, int, bool]],
    caption: str | None = None,
) -> Gallery:
    """게시글 1개를 만든다. files는 (key, size, is_video) 목록 — 여러 장이 한 글로 묶인다.

    게시글은 사진 여러 장을 묶는 단위라, 넘어온 순서를 content_order로 그대로 남긴다.
    """
    gallery = Gallery(character_id=character_id, caption=caption)
    db.add(gallery)
    await db.flush()

    for order, (key, size, is_video) in enumerate(files):
        media = Media(media_type="video" if is_video else "image", status="ready")
        db.add(media)
        await db.flush()
        db.add(FileStore(media_id=media.id, variant_type="original", key=key, size_byte=size))
        db.add(GalleryMedia(gallery_id=gallery.id, media_id=media.id, content_order=order))

    await db.flush()
    return gallery


async def delete_gallery_post(
    db: AsyncSession, *, character_id: int, gallery_id: int
) -> list[str] | None:
    """게시글과 딸린 gallery_media·file_store·media를 지운다.

    지웠으면 S3 key 목록을 반환한다 — 게시글 하나에 사진이 여러 장이라
    첫 장만 돌려주면 나머지가 S3에 남는다. 없는 게시글이면 None.
    """
    gallery = await db.scalar(
        select(Gallery).where(Gallery.id == gallery_id, Gallery.character_id == character_id)
    )
    if gallery is None:
        return None

    rows = (await db.execute(
        select(FileStore.key, GalleryMedia.media_id)
        .join(GalleryMedia, GalleryMedia.media_id == FileStore.media_id)
        .where(GalleryMedia.gallery_id == gallery_id)
        .order_by(GalleryMedia.content_order, GalleryMedia.id)
    )).all()
    keys = [key for key, _ in rows]
    media_ids = [media_id for _, media_id in rows]

    await db.delete(gallery)  # gallery_media·gallery_like는 FK CASCADE
    await db.flush()
    if media_ids:
        await db.execute(delete(FileStore).where(FileStore.media_id.in_(media_ids)))
        await db.execute(delete(Media).where(Media.id.in_(media_ids)))
    await db.flush()
    return keys
