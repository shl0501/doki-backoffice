"""테스트 하니스 — api-svc conftest 의 슬림판.

`.env` 를 먼저 무력화한 뒤에 앱을 들여온다. 개발자마다 다른 로컬 설정이 스위트의
통과 여부를 가르면 안 된다.
"""

import os

# 앱을 들여오기 **전에** 정한다. `app.main` 이 import 되는 순간 미들웨어가 선다.
os.environ["ALLOWED_HOSTS"] = ""

import pytest
import pytest_asyncio
from sqlalchemy import BigInteger
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401 — registers all models with Base
from app.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture
def admin_pw(monkeypatch):
    """관리자 비밀번호를 결정적으로 세팅(실제 .env 의존 제거)."""
    monkeypatch.setattr(get_settings(), "admin_password", "testpw", raising=False)
    return "testpw"


@pytest.fixture
def s3_on(monkeypatch):
    """S3를 켜진 것으로 보고 스토리지 함수들을 인메모리 가짜로 대체."""
    store = {}  # asset_id -> asset dict

    monkeypatch.setattr("app.services.storage.s3_enabled", lambda: True)

    def _upload(*, character_id, category, content, filename, content_type=None, asset_id=None):
        asset_id = asset_id or f"asset{len(store)}"
        key = f"api-svc/characters/{character_id}/{category}/{asset_id}/original"
        store[asset_id] = {
            "character_id": character_id, "category": category, "asset_id": asset_id,
            "url": f"https://cdn.test/{key}",
            "variants": [{"variant": "original", "url": f"https://cdn.test/{key}", "size": len(content)}],
            "last_modified": "2026-07-15T00:00:00",
        }
        return {"character_id": character_id, "category": category, "asset_id": asset_id,
                "key": key, "url": store[asset_id]["url"]}

    def _list(character_id, category=None):
        return [a for a in store.values()
                if a["character_id"] == character_id and (category is None or a["category"] == category)]

    def _delete(character_id, category, asset_id):
        return 1 if store.pop(asset_id, None) else 0

    monkeypatch.setattr("app.services.storage.upload", _upload)
    def _upload_content(*, character_id, content, filename, content_type=None):
        asset_id = f"{len(store) + 1:032x}"
        ext = "." + filename.rsplit(".", 1)[-1].lower()
        key = f"api-svc/protected/characters/{character_id}/{asset_id}/original{ext}"
        store[asset_id] = {"character_id": character_id, "key": key, "content": content}
        return {"character_id": character_id, "asset_id": asset_id, "key": key,
                "url": f"https://cdn.test/{key}"}
    monkeypatch.setattr("app.services.storage.upload_content", _upload_content)
    monkeypatch.setattr("app.services.storage.put_bytes", lambda **kwargs: kwargs["key"])
    monkeypatch.setattr("app.services.storage.list_assets", _list)
    monkeypatch.setattr("app.services.storage.delete_asset", _delete)
    return store


# SQLite는 선언 타입이 정확히 "INTEGER"인 PK만 rowid alias로 자동증가시킨다.
# 이 코드베이스는 모든 PK를 BigInteger로 선언하므로, id 없이 INSERT하는 코드가
# 테스트 하니스에서 실패한다. sqlite 방언에 한해 BigInteger를 INTEGER로 렌더링해
# 자동증가를 살린다. 운영 DB(Postgres)는 영향 없음.
@compiles(BigInteger, "sqlite")
def _sqlite_bigint_as_integer(element, compiler, **kw):  # noqa: ANN001, ANN202
    return "INTEGER"


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def client(db):
    from httpx import ASGITransport, AsyncClient

    async def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost"
    ) as c:
        yield c
    app.dependency_overrides.clear()
