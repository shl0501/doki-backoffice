"""The isolated editor exposes only character content and preserves shared assets."""

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.config import get_settings
from app.content_main import create_content_app
from app.db.session import get_db
from app.models.character.character import Character
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.shorts.shorts import Shorts
from app.models.credit.product import Product, ProductShorts


async def test_content_app_route_boundary(admin_pw):
    app = create_content_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        assert (await client.get("/content")).status_code == 200
        assert (await client.get("/admin/dashboard")).status_code == 404
        assert (await client.get("/api/v1/admin/db/tables")).status_code == 404
        assert (await client.get("/api/v1/content/characters")).status_code == 401
        token = (await client.post("/api/v1/content/login", json={"password": admin_pw})).json()["access_token"]
        assert token


async def test_content_crud_keeps_shared_media(db, admin_pw):
    character = Character(name="테스트 캐릭터")
    media = Media(media_type="video", status="ready")
    db.add_all([character, media])
    await db.flush()
    db.add(FileStore(media_id=media.id, variant_type="original", key="api-svc/characters/1/gallery/a/original.mp4", size_byte=3))
    gallery = Gallery(character_id=character.id, caption="게시물")
    db.add(gallery)
    await db.flush()
    db.add(GalleryMedia(gallery_id=gallery.id, media_id=media.id, content_order=0))
    shorts = Shorts(character_id=character.id, media_id=media.id, caption="쇼츠")
    db.add(shorts)
    await db.commit()

    app = create_content_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        token = (await client.post("/api/v1/content/login", json={"password": admin_pw})).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        write_headers = {**headers, "X-Content-Admin-Password": admin_pw}
        base = f"/api/v1/content/characters/{character.id}"
        assert (await client.get(base + "/posts", headers=headers)).json()["items"][0]["media"][0]["id"] == media.id
        short_item = (await client.get(base + "/shorts", headers=headers)).json()["items"][0]
        assert short_item["media_id"] == media.id
        assert short_item["media_type"] == "video"
        assert short_item["video_url"]
        assert (await client.patch(base + f"/posts/{gallery.id}", json={"caption": "수정"}, headers=headers)).status_code == 403
        assert (await client.patch(base + f"/posts/{gallery.id}", json={"caption": "수정"}, headers={**headers, "X-Content-Admin-Password": "wrong"})).status_code == 403
        assert (await db.get(Gallery, gallery.id)).caption == "게시물"
        assert (await client.patch(base + f"/posts/{gallery.id}", json={"caption": "수정"}, headers=write_headers)).json()["caption"] == "수정"
        assert (await client.patch(base + f"/shorts/{shorts.id}", json={"caption": "새 쇼츠", "sound": "음악"}, headers=write_headers)).json()["sound"] == "음악"
        assert (await client.delete(base + f"/posts/{gallery.id}", headers=headers)).status_code == 403
        assert (await client.delete(base + f"/posts/{gallery.id}", headers=write_headers)).status_code == 200
        assert await db.get(Media, media.id) is not None
        assert await db.get(Shorts, shorts.id) is not None
        await db.refresh(gallery)
        await db.refresh(shorts)
        assert gallery.is_active is False and shorts.is_active is False
        assert (await client.get(base + "/posts", headers=headers)).json()["items"] == []
        hidden_posts = (await client.get(base + "/posts?include_hidden=true", headers=headers)).json()["items"]
        assert [item["id"] for item in hidden_posts] == [gallery.id]
        assert hidden_posts[0]["is_active"] is False
        assert (await client.delete(base + f"/shorts/{shorts.id}", headers=write_headers)).status_code == 200
        assert (await client.get(base + "/shorts", headers=headers)).json()["items"] == []
        hidden_shorts = (await client.get(base + "/shorts?include_hidden=true", headers=headers)).json()["items"]
        assert [item["id"] for item in hidden_shorts] == [shorts.id]
        assert hidden_shorts[0]["is_active"] is False
        assert await db.get(Media, media.id) is not None
        assert await db.scalar(select(FileStore).where(FileStore.media_id == media.id)) is not None


async def test_content_create_with_existing_media_and_uploaded_post(db, admin_pw, s3_on):
    character = Character(name="업로드 캐릭터")
    media = Media(media_type="video", status="ready")
    db.add_all([character, media])
    await db.flush()
    db.add(FileStore(media_id=media.id, variant_type="original", key="api-svc/characters/1/gallery/a/original.mp4", size_byte=3))
    await db.commit()
    app = create_content_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        token = (await client.post("/api/v1/content/login", json={"password": admin_pw})).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        write_headers = {**headers, "X-Content-Admin-Password": admin_pw}
        base = f"/api/v1/content/characters/{character.id}"
        assert (await client.post(base + "/shorts", data={"media_id": str(media.id)}, headers=headers)).status_code == 403
        short = await client.post(base + "/shorts", data={"media_id": str(media.id), "caption": "첫 쇼츠"}, headers=write_headers)
        assert short.status_code == 201
        assert short.json()["media_id"] == media.id
        post = await client.post(base + "/posts", data={"caption": "첫 게시물"},
                                 files=[("files", ("hello.jpg", b"jpg", "image/jpeg"))], headers=write_headers)
        assert post.status_code == 201
        assert post.json()["caption"] == "첫 게시물"
        posts = (await client.get(base + "/posts", headers=headers)).json()["items"]
        assert len(posts) == 2  # the existing-media short and the new upload each have a post
        assert post.json()["shorts_ids"]
        assert next(item for item in posts if item["id"] == post.json()["gallery_id"])["media"][0]["id"] == (
            await db.scalar(select(Shorts.media_id).where(Shorts.id == post.json()["shorts_ids"][0]))
        )
        assert next(iter(s3_on.values()))["key"].startswith(f"api-svc/protected/characters/{character.id}/")


async def test_paid_short_creates_profile_post_and_real_offer(db, admin_pw, s3_on):
    character = Character(name="유료 콘텐츠 캐릭터")
    db.add(character)
    await db.commit()
    app = create_content_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        token = (await client.post("/api/v1/content/login", json={"password": admin_pw})).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}", "X-Content-Admin-Password": admin_pw}
        base = f"/api/v1/content/characters/{character.id}"
        response = await client.post(base + "/shorts", data={
            "caption": "전용 영상", "audience_rating": "ADULT", "is_paid": "true", "credit_price": "40"
        }, files={"file": ("video.mp4", b"video", "video/mp4")}, headers=headers)
        assert response.status_code == 201, response.text
        short_id = response.json()["id"]
        short = await db.get(Shorts, short_id)
        post = (await db.scalars(select(Gallery).join(GalleryMedia).where(GalleryMedia.media_id == short.media_id))).one()
        assert (short.access_tier, short.audience_rating, short.unlock_cost) == ("paid", "ADULT", 40)
        assert (post.access_tier, post.audience_rating, post.unlock_cost) == ("paid", "ADULT", 40)
        offer = (await db.scalars(select(Product).join(ProductShorts).where(ProductShorts.shorts_id == short_id))).one()
        assert (offer.credit_price, offer.price_version, offer.is_active) == (40, 1, True)
        listed_post = (await client.get(base + "/posts", headers=headers)).json()["items"][0]
        assert listed_post["is_paid"] is True and listed_post["credit_price"] == 40
        assert listed_post["audience_rating"] == "ADULT"
        downgrade = await client.post(base + "/shorts", data={"media_id": str(short.media_id)}, headers=headers)
        assert downgrade.status_code == 422
        await db.refresh(short)
        assert short.access_tier == "paid" and short.audience_rating == "ADULT"
        edited = await client.patch(base + f"/shorts/{short_id}", json={"credit_price": 50}, headers=headers)
        assert edited.status_code == 200, edited.text
        await db.refresh(offer)
        assert (offer.credit_price, offer.price_version) == (50, 2)
        assert (await db.get(Gallery, post.id)).unlock_cost == 50
        assert (await client.delete(base + f"/shorts/{short_id}", headers=headers)).status_code == 200
        await db.refresh(offer)
        await db.refresh(post)
        assert offer.is_active is False and post.is_active is False
