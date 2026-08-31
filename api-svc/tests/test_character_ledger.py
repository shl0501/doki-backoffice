"""원장 CRUD — 백오피스가 캐릭터를 만들고 chat-svc 매핑을 관리하는 경로."""
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import BigInteger, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401 — Base.metadata.create_all 이 모든 테이블을 보게 한다.
from app.db.base import Base
from app.models.character.character_chapter import CharacterChapter
from app.models.media.voice import Voice
from app.services.character import ledger


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # noqa: ARG001
    # SQLite는 INTEGER PRIMARY KEY 만 자동증가한다. BIGINT 로 렌더하면 id 가 NULL 이 된다.
    return "INTEGER"


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


async def test_create_character_makes_placeholder_voice(db):
    row = await ledger.create_character(db, name="테스트", handle="test-char")
    assert row.id is not None
    assert row.voice_id is not None            # placeholder voice 자동 생성
    voice = await db.get(Voice, row.voice_id)
    assert voice is not None
    assert voice.description == "test-char default voice"
    assert row.chat_character_id is None       # 기본은 위임 안 함


async def test_create_character_issues_one_uid_and_exactly_three_slot_uids(db):
    row = await ledger.create_character(db, name="테스트", handle="three-slots")
    slots = list(
        await db.scalars(
            select(CharacterChapter)
            .where(CharacterChapter.character_id == row.id)
            .order_by(CharacterChapter.number)
        )
    )

    assert row.character_uid is not None
    assert [slot.number for slot in slots] == [1, 2, 3]
    assert len({slot.chapter_uid for slot in slots}) == 3


async def test_create_character_reuses_given_voice(db):
    first = await ledger.create_character(db, name="A", handle="a-char")
    row = await ledger.create_character(db, name="B", handle="b-char", voice_id=first.voice_id)
    assert row.voice_id == first.voice_id


async def test_update_character_sets_and_clears_mapping(db):
    row = await ledger.create_character(db, name="테스트", handle="test-char")
    updated = await ledger.update_character(db, row.id, chat_character_id="test-char")
    assert updated.chat_character_id == "test-char"
    cleared = await ledger.update_character(db, row.id, chat_character_id=None)
    assert cleared.chat_character_id is None


async def test_update_missing_character_returns_none(db):
    assert await ledger.update_character(db, 9999, name="x") is None


async def test_list_characters_includes_mapping(db):
    await ledger.create_character(db, name="테스트", handle="test-char",
                                  chat_character_id=None)
    rows = await ledger.list_characters(db)
    assert len(rows) == 1 and rows[0].handle == "test-char"


def _chat_settings(base: str = "http://chat-svc.test") -> SimpleNamespace:
    return SimpleNamespace(
        chat_svc_base_url=base,
        chat_svc_internal_token="test-token",
        chat_svc_timeout_seconds=3.0,
    )


def _async_client_returning(status_code: int):
    """httpx.AsyncClient 가 항상 이 상태 코드를 내게 한다."""
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(
            lambda request: httpx.Response(
                status_code, json={} if status_code == 200 else None
            )
        )
        return real(*args, **kwargs)

    return factory


class _TimeoutClient:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, *args, **kwargs):
        raise httpx.TimeoutException("timeout")


async def test_verify_chat_slug_true_on_200(monkeypatch):
    monkeypatch.setattr(ledger, "get_settings", lambda: _chat_settings())
    monkeypatch.setattr(ledger.httpx, "AsyncClient", _async_client_returning(200))
    assert await ledger.verify_chat_slug("published") is True


async def test_verify_chat_slug_false_on_404(monkeypatch):
    monkeypatch.setattr(ledger, "get_settings", lambda: _chat_settings())
    monkeypatch.setattr(ledger.httpx, "AsyncClient", _async_client_returning(404))
    assert await ledger.verify_chat_slug("missing") is False


async def test_verify_chat_slug_none_when_unconfigured(monkeypatch):
    monkeypatch.setattr(ledger, "get_settings", lambda: _chat_settings(base=""))

    def boom(*args, **kwargs):
        raise AssertionError("chat-svc 미설정이면 호출하면 안 된다")

    monkeypatch.setattr(ledger.httpx, "AsyncClient", boom)
    assert await ledger.verify_chat_slug("any") is None


async def test_verify_chat_slug_none_on_timeout(monkeypatch):
    monkeypatch.setattr(ledger, "get_settings", lambda: _chat_settings())
    monkeypatch.setattr(ledger.httpx, "AsyncClient", _TimeoutClient)
    assert await ledger.verify_chat_slug("any") is None
