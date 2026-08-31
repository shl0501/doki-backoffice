from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.media.media_tag import MediaTag
from app.models.media.tag import Tag


def normalize_tag(name: str) -> str:
    """태그 정규화: 좌우 공백 제거 + 소문자. 사전 중복을 막는 canonical form."""
    return name.strip().lower()


async def get_or_create_tags(db: AsyncSession, names: list[str]) -> list[Tag]:
    """이름 목록을 정규화해 tag 사전에서 찾거나 새로 만든다. 빈/중복 이름은 정리한다."""
    wanted: list[str] = []
    seen: set[str] = set()
    for raw in names:
        norm = normalize_tag(raw)
        if norm and norm not in seen:
            seen.add(norm)
            wanted.append(norm)
    if not wanted:
        return []

    existing = {
        t.name: t
        for t in (await db.scalars(select(Tag).where(Tag.name.in_(wanted)))).all()
    }
    result: list[Tag] = []
    for norm in wanted:
        tag = existing.get(norm)
        if tag is None:
            tag = Tag(name=norm)
            db.add(tag)
            await db.flush()
            existing[norm] = tag
        result.append(tag)
    return result


async def set_media_tags(db: AsyncSession, media_id: int, names: list[str]) -> list[str]:
    """미디어의 태그를 보낸 값으로 전체 대체한다. 저장된 태그 이름 목록을 반환.

    태그 사전(tag)의 행은 지우지 않고 media_tag 연결만 교체한다.
    """
    tags = await get_or_create_tags(db, names)
    await db.execute(delete(MediaTag).where(MediaTag.media_id == media_id))
    for tag in tags:
        db.add(MediaTag(media_id=media_id, tag_id=tag.id))
    await db.flush()
    return [t.name for t in tags]


async def list_tags_for_media(db: AsyncSession, media_id: int) -> list[str]:
    """한 미디어에 붙은 태그 이름 목록."""
    rows = await db.scalars(
        select(Tag.name)
        .join(MediaTag, MediaTag.tag_id == Tag.id)
        .where(MediaTag.media_id == media_id)
        .order_by(Tag.name)
    )
    return list(rows.all())


async def tags_for_media_ids(
    db: AsyncSession, media_ids: list[int]
) -> dict[int, list[str]]:
    """여러 미디어의 태그를 한 번에 조회(N+1 방지). {media_id: [tag_name, ...]}."""
    if not media_ids:
        return {}
    rows = await db.execute(
        select(MediaTag.media_id, Tag.name)
        .join(Tag, Tag.id == MediaTag.tag_id)
        .where(MediaTag.media_id.in_(media_ids))
        .order_by(Tag.name)
    )
    out: dict[int, list[str]] = {}
    for media_id, name in rows.all():
        out.setdefault(media_id, []).append(name)
    return out
