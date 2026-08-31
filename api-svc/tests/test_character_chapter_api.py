from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.deps import require_admin
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
from app.models.character.character import Character
from app.models.character.character_chapter import CharacterChapter
from app.services.character import chapter_sync, ledger


CHARACTER_UID = "11111111-1111-4111-8111-111111111111"
CHAPTER_UIDS = (
    "21111111-1111-4111-8111-111111111111",
    "31111111-1111-4111-8111-111111111111",
    "41111111-1111-4111-8111-111111111111",
)
_REAL_ASYNC_CLIENT = httpx.AsyncClient


@pytest.fixture
async def session_factory(monkeypatch):
    real_create_character = ledger.create_character

    async def create_character_with_fixed_uids(db, **fields):
        row = await real_create_character(db, **fields)
        row.character_uid = UUID(CHARACTER_UID)
        slots = await chapter_sync.list_chapters(db, row.id)
        for slot, chapter_uid in zip(slots, CHAPTER_UIDS, strict=True):
            slot.chapter_uid = UUID(chapter_uid)
        await db.flush()
        return row

    monkeypatch.setattr(ledger, "create_character", create_character_with_fixed_uids)
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def catalog_app(session_factory):
    app = create_app()

    async def override_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_admin] = lambda: None
    return app


async def _request(app, method: str, url: str, **kwargs) -> httpx.Response:
    async with _REAL_ASYNC_CLIENT(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as client:
        return await client.request(method, url, **kwargs)


def _catalog_body(*, character_uid: str = CHARACTER_UID) -> dict:
    stages = {1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}
    return {
        "characterUid": character_uid,
        "chapters": [
            {
                "chapterId": f"CHAPTER_{number}",
                "chapterUid": CHAPTER_UIDS[number - 1],
                "number": number,
                "title": f"{number}장",
                "goal": f"{number}장의 목표",
                "turnLimit": 15,
                "entryStage": stages[number],
            }
            for number in (1, 2, 3)
        ],
    }


def _catalog(monkeypatch, body: dict | None = None) -> None:
    monkeypatch.setattr(
        ledger,
        "get_settings",
        lambda: SimpleNamespace(
            chat_svc_base_url="http://chat-svc.test",
            chat_svc_internal_token="test-token",
            chat_svc_timeout_seconds=3.0,
        ),
    )

    def factory(*args, **kwargs):
        if "transport" not in kwargs:
            kwargs["transport"] = httpx.MockTransport(
                lambda request: httpx.Response(
                    200, json=body if body is not None else _catalog_body()
                )
            )
        return _REAL_ASYNC_CLIENT(*args, **kwargs)

    monkeypatch.setattr(ledger.httpx, "AsyncClient", factory)


def _invalid_catalog(case: str) -> dict:
    body = _catalog_body()
    if case == "duplicate_chapter_id":
        body["chapters"][1]["chapterId"] = body["chapters"][0]["chapterId"]
    elif case == "long_chapter_id":
        body["chapters"][0]["chapterId"] = "c" * 201
    elif case == "long_title":
        body["chapters"][0]["title"] = "t" * 201
    elif case == "long_revision":
        body["chapters"][0]["chapterRevision"] = "r" * 201
    elif case == "large_turn_limit":
        body["chapters"][0]["turnLimit"] = 32768
    else:
        raise AssertionError(f"unknown invalid catalog case: {case}")
    return body


async def _seed(session_factory, **fields) -> int:
    async with session_factory() as session:
        row = await ledger.create_character(session, **fields)
        await session.commit()
        return row.id


async def _chapters(session_factory, character_id: int) -> list[CharacterChapter]:
    async with session_factory() as session:
        return list(
            await session.scalars(
                select(CharacterChapter)
                .where(CharacterChapter.character_id == character_id)
                .order_by(CharacterChapter.number)
            )
        )


async def _catalog_state(session_factory, character_id: int):
    rows = await _chapters(session_factory, character_id)
    return [
        (
            row.id,
            row.chapter_uid,
            row.chat_chapter_id,
            row.title,
            row.goal,
            row.turn_limit,
            row.chat_chapter_revision,
            row.synced_at,
        )
        for row in rows
    ]


async def test_admin_create_exposes_character_uid_and_three_chapter_slots(
    catalog_app, monkeypatch
):
    _catalog(monkeypatch)

    response = await _request(
        catalog_app,
        "POST",
        "/api/v1/admin/characters",
        json={"name": "초안", "handle": "draft-char"},
    )

    assert response.status_code == 201
    assert response.json()["characterUid"] == CHARACTER_UID
    assert response.json()["chapterSlots"] == [
        {"number": number, "chapterUid": chapter_uid}
        for number, chapter_uid in enumerate(CHAPTER_UIDS, start=1)
    ]


async def test_character_uid_mismatch_rolls_back_explicit_sync(
    catalog_app, session_factory, monkeypatch
):
    _catalog(
        monkeypatch,
        _catalog_body(character_uid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
    )
    character_id = await _seed(
        session_factory,
        name="초안",
        handle="draft-char",
        chat_character_id="draft-char",
    )

    response = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )

    assert response.status_code == 422
    assert all(row.title is None for row in await _chapters(session_factory, character_id))


async def test_activation_uses_catalog_validation_and_commits_chapters_atomically(
    catalog_app, session_factory, monkeypatch
):
    character_id = await _seed(
        session_factory,
        name="초안",
        handle="draft-char",
        chat_character_id="draft-char",
    )
    _catalog(
        monkeypatch,
        _catalog_body(character_uid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
    )
    rejected = await _request(
        catalog_app,
        "PATCH",
        f"/api/v1/admin/characters/{character_id}",
        json={"isActive": True},
    )
    async with session_factory() as session:
        row = await session.get(Character, character_id)
        assert row.is_active is False
    assert rejected.status_code == 422
    assert all(row.title is None for row in await _chapters(session_factory, character_id))

    _catalog(monkeypatch)
    accepted = await _request(
        catalog_app,
        "PATCH",
        f"/api/v1/admin/characters/{character_id}",
        json={"isActive": True},
    )

    assert accepted.status_code == 200
    assert accepted.json()["isActive"] is True
    assert [row.title for row in await _chapters(session_factory, character_id)] == [
        "1장",
        "2장",
        "3장",
    ]


@pytest.mark.parametrize(
    "invalid_case",
    [
        "duplicate_chapter_id",
        "long_chapter_id",
        "long_title",
        "long_revision",
        "large_turn_limit",
    ],
)
async def test_activation_rejects_database_invalid_catalog_without_mutation(
    catalog_app, session_factory, monkeypatch, invalid_case
):
    character_id = await _seed(
        session_factory,
        name="초안",
        handle="activation-validation",
        chat_character_id="activation-validation",
    )
    _catalog(monkeypatch)
    seeded = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )
    assert seeded.status_code == 200
    before = await _catalog_state(session_factory, character_id)

    _catalog(monkeypatch, _invalid_catalog(invalid_case))
    response = await _request(
        catalog_app,
        "PATCH",
        f"/api/v1/admin/characters/{character_id}",
        json={"isActive": True},
    )

    assert response.status_code == 422
    async with session_factory() as session:
        character = await session.get(Character, character_id)
        assert character.is_active is False
    assert await _catalog_state(session_factory, character_id) == before


@pytest.mark.parametrize(
    "invalid_case",
    [
        "duplicate_chapter_id",
        "long_chapter_id",
        "long_title",
        "long_revision",
        "large_turn_limit",
    ],
)
async def test_explicit_sync_rejects_database_invalid_catalog_without_mutation(
    catalog_app, session_factory, monkeypatch, invalid_case
):
    character_id = await _seed(
        session_factory,
        name="공개",
        handle="sync-validation",
        chat_character_id="sync-validation",
    )
    _catalog(monkeypatch)
    activated = await _request(
        catalog_app,
        "PATCH",
        f"/api/v1/admin/characters/{character_id}",
        json={"isActive": True},
    )
    assert activated.status_code == 200
    before = await _catalog_state(session_factory, character_id)

    _catalog(monkeypatch, _invalid_catalog(invalid_case))
    response = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )

    assert response.status_code == 422
    async with session_factory() as session:
        character = await session.get(Character, character_id)
        assert character.is_active is True
    assert await _catalog_state(session_factory, character_id) == before


