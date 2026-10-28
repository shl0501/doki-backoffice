"""Keep a feed item, its profile post, and its paid offer in sync."""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credit.product import Product, ProductShorts
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_media import GalleryMedia
from app.models.shorts.shorts import Shorts


def validate_flags(audience_rating: str, is_paid: bool, credit_price: int | None) -> None:
    if audience_rating not in {"ALL", "ADULT"}:
        raise HTTPException(422, "이용 등급은 ALL 또는 ADULT여야 합니다.")
    if is_paid and (credit_price is None or credit_price <= 0):
        raise HTTPException(422, "유료 콘텐츠에는 양수 크레딧 가격이 필요합니다.")


async def twin_posts(db: AsyncSession, shorts: Shorts) -> list[Gallery]:
    return list((await db.scalars(
        select(Gallery).join(GalleryMedia, GalleryMedia.gallery_id == Gallery.id)
        .where(GalleryMedia.media_id == shorts.media_id, Gallery.character_id == shorts.character_id)
    )).all())


async def twin_shorts(db: AsyncSession, gallery: Gallery) -> list[Shorts]:
    return list((await db.scalars(
        select(Shorts).join(GalleryMedia, GalleryMedia.media_id == Shorts.media_id)
        .where(GalleryMedia.gallery_id == gallery.id, Shorts.character_id == gallery.character_id)
        .order_by(Shorts.id)
    )).all())


async def ensure_post(db: AsyncSession, shorts: Shorts) -> Gallery:
    existing = await twin_posts(db, shorts)
    if existing:
        return existing[0]
    post = Gallery(character_id=shorts.character_id, caption=shorts.caption)
    db.add(post)
    await db.flush()
    db.add(GalleryMedia(gallery_id=post.id, media_id=shorts.media_id, content_order=0))
    await db.flush()
    return post


async def primary_offer(db: AsyncSession, shorts_id: int) -> Product | None:
    return await db.scalar(
        select(Product).join(ProductShorts, ProductShorts.product_id == Product.id)
        .where(ProductShorts.shorts_id == shorts_id, ProductShorts.is_primary_offer.is_(True))
        .order_by(Product.id.desc())
    )


async def apply_flags(
    db: AsyncSession, shorts: Shorts, *, audience_rating: str,
    is_paid: bool, credit_price: int | None, is_active: bool = True,
    caption: str | None = None,
) -> None:
    offer = await primary_offer(db, shorts.id)
    credit_price = credit_price or (offer.credit_price if offer is not None and is_paid else None)
    validate_flags(audience_rating, is_paid, credit_price)
    posts = await twin_posts(db, shorts)
    if is_paid:
        for post in posts:
            media_count = len((await db.scalars(
                select(GalleryMedia.id).where(GalleryMedia.gallery_id == post.id)
            )).all())
            if media_count != 1:
                raise HTTPException(422, "유료 게시물은 미디어 한 개로 등록해 주세요.")
    shorts.audience_rating = audience_rating
    shorts.access_tier = "paid" if is_paid else "free"
    shorts.unlock_cost = credit_price if is_paid else None
    shorts.is_active = is_active
    if caption is not None:
        shorts.caption = caption
    for post in posts:
        post.audience_rating = audience_rating
        post.access_tier = shorts.access_tier
        post.unlock_cost = shorts.unlock_cost
        post.is_active = is_active
        if caption is not None:
            post.caption = caption

    if not is_paid:
        if offer is not None:
            offer.is_active = False
        return
    assert credit_price is not None
    if offer is None:
        offer = Product(
            code=f"shorts-admin-{shorts.id}", product_type="shorts",
            name=f"쇼츠 #{shorts.id} (캐릭터 {shorts.character_id})",
            credit_price=credit_price, price_version=1, is_active=is_active,
        )
        db.add(offer)
        await db.flush()
        db.add(ProductShorts(product_id=offer.id, shorts_id=shorts.id, is_primary_offer=True))
    else:
        if offer.credit_price != credit_price:
            offer.credit_price = credit_price
            offer.price_version += 1
        offer.is_active = is_active
    await db.flush()
