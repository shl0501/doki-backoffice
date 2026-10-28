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
        assert (await client.get(base + "/shorts", headers=headers)).json()["items"][0]["media_id"] == media.id
        assert (await client.patch(base + f"/posts/{gallery.id}", json={"caption": "수정"}, headers=headers)).status_code == 403
        assert (await client.patch(base + f"/posts/{gallery.id}", json={"caption": "수정"}, headers={**headers, "X-Content-Admin-Password": "wrong"})).status_code == 403
        assert (await db.get(Gallery, gallery.id)).caption == "게시물"
        assert (await client.patch(base + f"/posts/{gallery.id}", json={"caption": "수정"}, headers=write_headers)).json()["caption"] == "수정"
        assert (await client.patch(base + f"/shorts/{shorts.id}", json={"caption": "새 쇼츠", "sound": "음악"}, headers=write_headers)).json()["sound"] == "음악"
        assert (await client.delete(base + f"/posts/{gallery.id}", headers=headers)).status_code == 403
        assert (await client.delete(base + f"/posts/{gallery.id}", headers=write_headers)).status_code == 200
        assert await db.get(Media, media.id) is not None
        assert await db.get(Shorts, shorts.id) is not None
        assert (await client.delete(base + f"/shorts/{shorts.id}", headers=write_headers)).status_code == 200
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
        assert len((await client.get(base + "/posts", headers=headers)).json()["items"]) == 1
