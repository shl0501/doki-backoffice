"""Small, write-capable surface for the isolated character content editor."""

from pathlib import Path

import boto3

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import require_admin
from app.api.routes import admin
from app.config import get_settings
from app.db.session import get_db
from app.models.character.character import Character
from app.models.gallery.gallery import Gallery
from app.models.media.file_store import FileStore
from app.models.shorts.shorts import Shorts
from app.services import shorts as shorts_service
from app.services import storage
from app.services.auth import verify_admin_password

router = APIRouter(prefix="/api/v1/content", dependencies=[Depends(require_admin)])
page_router = APIRouter()
_PAGE = Path(__file__).resolve().parents[2] / "static" / "content_admin.html"


def require_write_password(
    request: Request,
    password: str | None = Header(default=None, alias="X-Content-Admin-Password"),
) -> None:
    """Require a fresh password for every content mutation, even with a valid token."""
    forwarded = request.headers.get("x-forwarded-for", "")
    client = forwarded.rsplit(",", 1)[-1].strip() if forwarded else request.client.host
    limiter = request.app.state.login_limiter
    retry_after = limiter.retry_after(client)
    if retry_after:
        raise HTTPException(429, "잠시 후 다시 시도하세요.", headers={"Retry-After": str(retry_after)})
    if not password or not verify_admin_password(password):
        limiter.failed(client)
        raise HTTPException(403, "변경하려면 비밀번호를 다시 입력해 주세요.")
    limiter.succeeded(client)


async def _preview_urls(db: AsyncSession, media_ids: list[int]) -> tuple[dict[int, str], dict[int, str]]:
    if not media_ids:
        return {}, {}
    files = (await db.execute(select(FileStore.media_id, FileStore.variant_type, FileStore.key).where(
        FileStore.media_id.in_(media_ids), FileStore.variant_type.in_(["original", "thumb"])
    ))).all()
    settings = get_settings()
    s3 = boto3.client("s3", region_name=settings.aws_s3_region) if settings.aws_s3_bucket else None
    originals, thumbs = {}, {}
    for media_id, variant, key in files:
        if not key:
            continue
        url = (s3.generate_presigned_url("get_object", Params={"Bucket": settings.aws_s3_bucket, "Key": key}, ExpiresIn=900)
               if s3 else storage.public_url(key))
        (thumbs if variant == "thumb" else originals)[media_id] = url
    return originals, thumbs


@page_router.get("/content", response_class=HTMLResponse, include_in_schema=False)
def content_page():
    return HTMLResponse(_PAGE.read_text(encoding="utf-8"))


@router.get("/characters")
async def characters(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Character.id, Character.name, Character.is_active).order_by(Character.id))).all()
    return {"items": [{"id": id_, "name": name, "active": active} for id_, name, active in rows]}


@router.get("/characters/{character_id}/shorts")
async def list_shorts(character_id: int, before_id: int | None = None, limit: int = Query(50, ge=1, le=100), db: AsyncSession = Depends(get_db)):
    stmt = select(Shorts).where(Shorts.character_id == character_id).order_by(Shorts.id.desc()).limit(limit + 1)
    if before_id is not None:
        stmt = stmt.where(Shorts.id < before_id)
    rows = list((await db.scalars(stmt)).all())
    more = len(rows) > limit
    rows = rows[:limit]
    ids = [row.media_id for row in rows]
    videos, thumbs = await _preview_urls(db, ids)
    return {"items": [
        {"id": row.id, "character_id": row.character_id, "media_id": row.media_id,
         "caption": row.caption, "sound": row.sound, "created_at": row.created_at,
         "video_url": videos.get(row.media_id), "thumbnail_url": thumbs.get(row.media_id)}
        for row in rows
    ], "next_before_id": rows[-1].id if more else None}


@router.get("/characters/{character_id}/posts")
async def list_posts(character_id: int, before_id: int | None = None, limit: int = Query(50, ge=1, le=100), db: AsyncSession = Depends(get_db)):
    stmt = (select(Gallery).options(selectinload(Gallery.media_links))
            .where(Gallery.character_id == character_id).order_by(Gallery.id.desc()).limit(limit + 1))
    if before_id is not None:
        stmt = stmt.where(Gallery.id < before_id)
    rows = list((await db.scalars(stmt)).all())
    more = len(rows) > limit
    rows = rows[:limit]
    media_ids = [link.media_id for row in rows for link in row.media_links]
    urls, _ = await _preview_urls(db, media_ids)
    types = await shorts_service.shorts_media_types(db, media_ids)
    return {"items": [
        {"id": row.id, "character_id": row.character_id, "caption": row.caption,
         "created_at": row.created_at,
         "media": [{"id": link.media_id, "url": urls.get(link.media_id), "type": types.get(link.media_id)}
                   for link in sorted(row.media_links, key=lambda m: (m.content_order or 0, m.id))]}
        for row in rows
    ], "next_before_id": rows[-1].id if more else None}


class TextEdit(BaseModel):
    caption: str | None = Field(default=None, max_length=5000)
    sound: str | None = Field(default=None, max_length=255)


@router.patch("/characters/{character_id}/shorts/{shorts_id}", dependencies=[Depends(require_write_password)])
async def edit_shorts(character_id: int, shorts_id: int, body: TextEdit, db: AsyncSession = Depends(get_db)):
    row = await db.scalar(select(Shorts).where(Shorts.id == shorts_id, Shorts.character_id == character_id))
    if row is None:
        raise HTTPException(404, "쇼츠를 찾을 수 없습니다.")
    if "caption" in body.model_fields_set:
        row.caption = body.caption
    if "sound" in body.model_fields_set:
        row.sound = body.sound
    await db.commit()
    return {"id": row.id, "caption": row.caption, "sound": row.sound}


@router.patch("/characters/{character_id}/posts/{post_id}", dependencies=[Depends(require_write_password)])
async def edit_post(character_id: int, post_id: int, body: TextEdit, db: AsyncSession = Depends(get_db)):
    if "sound" in body.model_fields_set:
        raise HTTPException(422, "게시물에는 사운드 항목이 없습니다.")
    row = await db.scalar(select(Gallery).where(Gallery.id == post_id, Gallery.character_id == character_id))
    if row is None:
        raise HTTPException(404, "게시물을 찾을 수 없습니다.")
    if "caption" in body.model_fields_set:
        row.caption = body.caption
    await db.commit()
    return {"id": row.id, "caption": row.caption}


@router.delete("/characters/{character_id}/shorts/{shorts_id}", dependencies=[Depends(require_write_password)])
async def delete_shorts(character_id: int, shorts_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(delete(Shorts).where(Shorts.id == shorts_id, Shorts.character_id == character_id))
    if not result.rowcount:
        raise HTTPException(404, "쇼츠를 찾을 수 없습니다.")
    await db.commit()
    return {"deleted": True}


@router.delete("/characters/{character_id}/posts/{post_id}", dependencies=[Depends(require_write_password)])
async def delete_post(character_id: int, post_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(delete(Gallery).where(Gallery.id == post_id, Gallery.character_id == character_id))
    if not result.rowcount:
        raise HTTPException(404, "게시물을 찾을 수 없습니다.")
    # Unlink the post only. Its media may also be referenced by Shorts or chat.
    await db.commit()
    return {"deleted": True}


# Reuse the established upload paths, with this app's restricted route set.
router.add_api_route("/characters/{character_id}/shorts", admin.create_shorts_admin,
                     methods=["POST"], dependencies=[Depends(require_admin), Depends(require_write_password)], status_code=201)
router.add_api_route("/characters/{character_id}/posts", admin.upload_gallery_post,
                     methods=["POST"], dependencies=[Depends(require_admin), Depends(require_write_password)], status_code=201)
