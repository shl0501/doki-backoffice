"""Small, write-capable surface for the isolated character content editor."""

from pathlib import Path

import boto3

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import require_admin
from app.api.routes import admin
from app.config import get_settings
from app.db.session import get_db
from app.models.character.character import Character
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.credit.product import Product, ProductShorts
from app.models.shorts.shorts import Shorts
from app.services import shorts as shorts_service
from app.services import content_editor as editor_service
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
async def list_shorts(character_id: int, before_id: int | None = None, limit: int = Query(50, ge=1, le=100), include_hidden: bool = False, db: AsyncSession = Depends(get_db)):
    stmt = select(Shorts).where(Shorts.character_id == character_id).order_by(Shorts.id.desc()).limit(limit + 1)
    if not include_hidden:
        stmt = stmt.where(Shorts.is_active.is_(True))
    if before_id is not None:
        stmt = stmt.where(Shorts.id < before_id)
    rows = list((await db.scalars(stmt)).all())
    more = len(rows) > limit
    rows = rows[:limit]
    ids = [row.media_id for row in rows]
    videos, thumbs = await _preview_urls(db, ids)
    types = await shorts_service.shorts_media_types(db, ids)
    offer_rows = (await db.execute(
        select(ProductShorts.shorts_id, Product.credit_price)
        .join(Product, Product.id == ProductShorts.product_id)
        .where(ProductShorts.shorts_id.in_([row.id for row in rows]), ProductShorts.is_primary_offer.is_(True))
    )).all() if rows else []
    prices = dict(offer_rows)
    return {"items": [
        {"id": row.id, "character_id": row.character_id, "media_id": row.media_id,
         "caption": row.caption, "sound": row.sound, "created_at": row.created_at,
         "audience_rating": row.audience_rating, "is_paid": row.access_tier == "paid",
         "credit_price": prices.get(row.id, row.unlock_cost), "is_active": row.is_active,
         "media_type": types.get(row.media_id, "video"),
         "video_url": videos.get(row.media_id), "thumbnail_url": thumbs.get(row.media_id)}
        for row in rows
    ], "next_before_id": rows[-1].id if more else None}


@router.get("/characters/{character_id}/posts")
async def list_posts(character_id: int, before_id: int | None = None, limit: int = Query(50, ge=1, le=100), include_hidden: bool = False, db: AsyncSession = Depends(get_db)):
    stmt = (select(Gallery).options(selectinload(Gallery.media_links))
            .where(Gallery.character_id == character_id).order_by(Gallery.id.desc()).limit(limit + 1))
    if not include_hidden:
        stmt = stmt.where(Gallery.is_active.is_(True))
    if before_id is not None:
        stmt = stmt.where(Gallery.id < before_id)
    rows = list((await db.scalars(stmt)).all())
    more = len(rows) > limit
    rows = rows[:limit]
    media_ids = [link.media_id for row in rows for link in row.media_links]
    urls, _ = await _preview_urls(db, media_ids)
    types = await shorts_service.shorts_media_types(db, media_ids)
    twin_rows = (await db.scalars(select(Shorts).where(
        Shorts.character_id == character_id, Shorts.media_id.in_(media_ids)
    ).order_by(Shorts.id))).all() if media_ids else []
    twins = {short.media_id: short for short in twin_rows}
    offer_rows = (await db.execute(
        select(ProductShorts.shorts_id, Product.credit_price)
        .join(Product, Product.id == ProductShorts.product_id)
        .where(ProductShorts.shorts_id.in_([short.id for short in twin_rows]), ProductShorts.is_primary_offer.is_(True))
    )).all() if twin_rows else []
    prices = dict(offer_rows)
    def paid_twin(post):
        return next((twins.get(link.media_id) for link in post.media_links
                     if twins.get(link.media_id) is not None and twins[link.media_id].access_tier == "paid"), None)
    return {"items": [
        {"id": row.id, "character_id": row.character_id, "caption": row.caption,
         "created_at": row.created_at,
         "audience_rating": "ADULT" if row.audience_rating == "ADULT" or any(
             twins.get(link.media_id) is not None and twins[link.media_id].audience_rating == "ADULT"
             for link in row.media_links) else "ALL",
         "is_paid": paid_twin(row) is not None or row.access_tier == "paid",
         "credit_price": (prices.get(paid_twin(row).id, paid_twin(row).unlock_cost)
                          if paid_twin(row) is not None else row.unlock_cost),
         "is_active": row.is_active,
         "media": [{"id": link.media_id, "url": urls.get(link.media_id), "type": types.get(link.media_id)}
                   for link in sorted(row.media_links, key=lambda m: (m.content_order or 0, m.id))]}
        for row in rows
    ], "next_before_id": rows[-1].id if more else None}


class TextEdit(BaseModel):
    caption: str | None = Field(default=None, max_length=5000)
    sound: str | None = Field(default=None, max_length=255)
    audience_rating: str | None = None
    is_paid: bool | None = None
    credit_price: int | None = None
    is_active: bool | None = None


@router.patch("/characters/{character_id}/shorts/{shorts_id}", dependencies=[Depends(require_write_password)])
async def edit_shorts(character_id: int, shorts_id: int, body: TextEdit, db: AsyncSession = Depends(get_db)):
    row = await db.scalar(select(Shorts).where(Shorts.id == shorts_id, Shorts.character_id == character_id))
    if row is None:
        raise HTTPException(404, "쇼츠를 찾을 수 없습니다.")
    if "caption" in body.model_fields_set:
        row.caption = body.caption
    if "sound" in body.model_fields_set:
        row.sound = body.sound
    if body.model_fields_set & {"caption", "audience_rating", "is_paid", "credit_price", "is_active"}:
        paid = body.is_paid if body.is_paid is not None else row.access_tier == "paid"
        price = body.credit_price if body.credit_price is not None else row.unlock_cost
        await editor_service.apply_flags(
            db, row, audience_rating=body.audience_rating or row.audience_rating,
            is_paid=paid, credit_price=price,
            is_active=body.is_active if body.is_active is not None else row.is_active,
            caption=body.caption if "caption" in body.model_fields_set else None,
        )
    await db.commit()
    return {"id": row.id, "caption": row.caption, "sound": row.sound,
            "audience_rating": row.audience_rating, "is_paid": row.access_tier == "paid",
            "credit_price": row.unlock_cost, "is_active": row.is_active}


@router.patch("/characters/{character_id}/posts/{post_id}", dependencies=[Depends(require_write_password)])
async def edit_post(character_id: int, post_id: int, body: TextEdit, db: AsyncSession = Depends(get_db)):
    if "sound" in body.model_fields_set:
        raise HTTPException(422, "게시물에는 사운드 항목이 없습니다.")
    row = await db.scalar(select(Gallery).where(Gallery.id == post_id, Gallery.character_id == character_id))
    if row is None:
        raise HTTPException(404, "게시물을 찾을 수 없습니다.")
    if "caption" in body.model_fields_set:
        row.caption = body.caption
    if body.model_fields_set & {"caption", "audience_rating", "is_paid", "credit_price", "is_active"}:
        shorts = await editor_service.twin_shorts(db, row)
        if not shorts:
            media_ids = (await db.scalars(select(GalleryMedia.media_id).where(
                GalleryMedia.gallery_id == row.id
            ))).all()
            for media_id in media_ids:
                shorts.append(await shorts_service.create_shorts(
                    db, character_id=character_id, media_id=media_id, caption=row.caption
                ))
        for short in shorts:
            await editor_service.apply_flags(
                db, short, audience_rating=body.audience_rating or row.audience_rating,
                is_paid=body.is_paid if body.is_paid is not None else short.access_tier == "paid",
                credit_price=body.credit_price if body.credit_price is not None else short.unlock_cost,
                is_active=body.is_active if body.is_active is not None else row.is_active,
                caption=row.caption if "caption" in body.model_fields_set else None,
            )
        if not shorts:
            row.audience_rating = body.audience_rating or row.audience_rating
            row.is_active = body.is_active if body.is_active is not None else row.is_active
    await db.commit()
    return {"id": row.id, "caption": row.caption, "audience_rating": row.audience_rating,
            "is_paid": row.access_tier == "paid", "credit_price": row.unlock_cost, "is_active": row.is_active}


@router.delete("/characters/{character_id}/shorts/{shorts_id}", dependencies=[Depends(require_write_password)])
async def delete_shorts(character_id: int, shorts_id: int, db: AsyncSession = Depends(get_db)):
    row = await db.scalar(select(Shorts).where(Shorts.id == shorts_id, Shorts.character_id == character_id))
    if row is None:
        raise HTTPException(404, "쇼츠를 찾을 수 없습니다.")
    await editor_service.apply_flags(db, row, audience_rating=row.audience_rating,
                                     is_paid=row.access_tier == "paid", credit_price=row.unlock_cost,
                                     is_active=False)
    await db.commit()
    return {"hidden": True}


@router.delete("/characters/{character_id}/posts/{post_id}", dependencies=[Depends(require_write_password)])
async def delete_post(character_id: int, post_id: int, db: AsyncSession = Depends(get_db)):
    row = await db.scalar(select(Gallery).where(Gallery.id == post_id, Gallery.character_id == character_id))
    if row is None:
        raise HTTPException(404, "게시물을 찾을 수 없습니다.")
    row.is_active = False
    for short in await editor_service.twin_shorts(db, row):
        await editor_service.apply_flags(db, short, audience_rating=short.audience_rating,
                                         is_paid=short.access_tier == "paid", credit_price=short.unlock_cost,
                                         is_active=False)
    await db.commit()
    return {"hidden": True}


# Reuse the established upload paths, with this app's restricted route set.
router.add_api_route("/characters/{character_id}/shorts", admin.create_shorts_admin,
                     methods=["POST"], dependencies=[Depends(require_admin), Depends(require_write_password)], status_code=201)
router.add_api_route("/characters/{character_id}/posts", admin.upload_gallery_post,
                     methods=["POST"], dependencies=[Depends(require_admin), Depends(require_write_password)], status_code=201)
