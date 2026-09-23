"""Character ledger CRUD and the UID-only chat-svc catalog boundary."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from sqlalchemy import BigInteger, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401 -- expose every table to Base.metadata.create_all
from app.db.base import Base
from app.models.character.character_stage import CharacterStage
from app.services.character import stage_sync, ledger


CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")


def test_character_stage_copies_product_constraint_contract():
    assert {constraint.name for constraint in CharacterStage.__table__.constraints} == {
        None,
        "uq_character_stage_no",
        "uq_character_stage_uid",
        "uq_character_stage_character_id",
        "ck_character_stage_no",
        "ck_character_stage_turn_limit",
        "ck_character_stage_mode",
        "ck_character_stage_entry_relationship",
        "ck_character_stage_mode_contract",
    }
    mode_contract = next(
        constraint
        for constraint in CharacterStage.__table__.constraints
        if constraint.name == "ck_character_stage_mode_contract"
    )
    # 열 사이의 규칙은 하나다 — 자유 통화의 판별자는 `turn_limit` 부재이고 `mode` 가
    # 그것과 어긋나면 안 된다. 편성(챕터 수·번호와 단계의 짝)은 강제하지 않는다.
    contract_sql = str(mode_contract.sqltext)
    assert "turn_limit IS NULL" in contract_sql
    assert "FREE_CHAT" in contract_sql
    assert "BETWEEN" not in contract_sql


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # noqa: ARG001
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


async def test_create_character_issues_uid_and_slots_without_a_voice(db):
    row = await ledger.create_character(db, name="테스트", handle="test-char")
    slots = list(
        await db.scalars(
            select(CharacterStage)
            .where(CharacterStage.character_id == row.id)
            .order_by(CharacterStage.stage_no)
        )
    )

    # 음성 묶음은 따로 만든다(voice_ledger) — 지정하지 않으면 NULL(위임 통화는 409), placeholder 를 만들지 않는다.
    assert row.voice_id is None
    assert row.character_uid is not None
    assert [(slot.stage_no, slot.mode, slot.entry_relationship_stage) for slot in slots] == [
        (1, "MISSION", "STRANGER"),
        (2, "MISSION", "ACQUAINTANCE"),
        (3, "MISSION", "FLIRTING"),
        (4, "FREE_CHAT", "DATING"),
    ]
    assert len({slot.stage_uid for slot in slots}) == 4
    assert [slot.turn_limit for slot in slots] == [10, 10, 10, None]


async def test_create_character_pins_the_given_voice_bundle(db):
    from app.services.character import voice_ledger

    bundle = await voice_ledger.create_bundle(
        db, name="b", languages={"ko": UUID("61a12029-bc92-4753-97b5-1eb3c71b962c")}
    )
    row = await ledger.create_character(db, name="B", handle="b-char", voice_id=bundle.id)
    assert row.voice_id == bundle.id


async def test_voice_bundle_language_rows_are_upserted_and_removed(db):
    from app.services.character import voice_ledger

    ko = UUID("61a12029-bc92-4753-97b5-1eb3c71b962c")
    en = UUID("7c1f8f3e-2a6b-4d1c-9e5f-0b2a4c6d8e10")
    bundle = await voice_ledger.create_bundle(db, name="b", languages={"ko": ko})

    bundle = await voice_ledger.set_language(db, bundle.id, language="en", voice_id=en)
    assert {item.language: item.voice_id for item in bundle.languages} == {"ko": ko, "en": en}
    bundle = await voice_ledger.set_language(db, bundle.id, language="ko", voice_id=en)
    assert {item.language: item.voice_id for item in bundle.languages} == {"ko": en, "en": en}
    bundle = await voice_ledger.remove_language(db, bundle.id, language="ko")
    assert [item.language for item in bundle.languages] == ["en"]
    assert await voice_ledger.remove_language(db, bundle.id, language="ko") is None
    assert await voice_ledger.set_language(db, 9999, language="ko", voice_id=ko) is None


async def test_voice_bundle_in_use_refuses_deletion(db):
    from app.services.character import voice_ledger

    bundle = await voice_ledger.create_bundle(db, name="b", languages={})
    row = await ledger.create_character(db, name="B", handle="b-char", voice_id=bundle.id)

    with pytest.raises(voice_ledger.VoiceBundleInUse) as error:
        await voice_ledger.delete_bundle(db, bundle.id)
    assert error.value.character_ids == [row.id]

    await ledger.update_character(db, row.id, voice_id=None)
    assert await voice_ledger.delete_bundle(db, bundle.id) is True
    assert await voice_ledger.get_bundle(db, bundle.id) is None
    assert await voice_ledger.delete_bundle(db, bundle.id) is False


async def test_update_character_changes_mutable_metadata(db):
    row = await ledger.create_character(db, name="테스트", handle="test-char")

    updated = await ledger.update_character(db, row.id, name="변경", description=None)

    assert updated is row
    assert row.name == "변경"
    assert row.description is None


async def test_update_missing_character_returns_none(db):
    assert await ledger.update_character(db, 9999, name="x") is None


async def test_list_characters_orders_by_ledger_id(db):
    first = await ledger.create_character(db, name="첫째", handle="first")
    second = await ledger.create_character(db, name="둘째", handle="second")

    rows = await ledger.list_characters(db)

    assert [row.id for row in rows] == [first.id, second.id]


async def test_get_authoring_ledger_projects_authoritative_identity_and_slots(db):
    character = await ledger.create_character(
        db, name="테스트", handle="authoring-ledger", is_active=True
    )

    result = await ledger.get_authoring_ledger(db, character.id)

    assert result is not None
    assert result.platform_character_id == character.id
    assert result.character_uid == character.character_uid
    assert result.is_active is True
    assert result.chat_ready is False
    assert [slot.stage_no for slot in result.stage_slots] == [1, 2, 3, 4]
    assert [slot.mode for slot in result.stage_slots] == [
        "MISSION", "MISSION", "MISSION", "FREE_CHAT"
    ]
    assert [slot.entry_relationship_stage for slot in result.stage_slots] == [
        "STRANGER", "ACQUAINTANCE", "FLIRTING", "DATING"
    ]
    assert [slot.turn_limit for slot in result.stage_slots] == [10, 10, 10, None]


async def test_get_authoring_ledger_returns_none_for_missing_character(db):
    assert await ledger.get_authoring_ledger(db, character_id=9999) is None


async def test_get_authoring_ledger_returns_additional_free_chat_slots_in_order(db):
    character = await ledger.create_character(
        db, name="테스트", handle="authoring-ledger-extra-slot"
    )
    db.add(
        CharacterStage(character_id=character.id, mode="FREE_CHAT", entry_relationship_stage="DATING", turn_limit=None, stage_no=5)
    )
    await db.flush()

    result = await ledger.get_authoring_ledger(db, character.id)

    assert result is not None
    assert [slot.stage_no for slot in result.stage_slots] == [1, 2, 3, 4, 5]
    assert [slot.mode for slot in result.stage_slots] == [
        "MISSION", "MISSION", "MISSION", "FREE_CHAT", "FREE_CHAT"
    ]
    assert [slot.entry_relationship_stage for slot in result.stage_slots] == [
        "STRANGER", "ACQUAINTANCE", "FLIRTING", "DATING", "DATING"
    ]
    assert [slot.turn_limit for slot in result.stage_slots] == [10, 10, 10, None, None]


async def test_get_authoring_ledger_rejects_a_stale_remote_revision_without_writes(
    db, monkeypatch
):
    character = await ledger.create_character(
        db, name="테스트", handle="authoring-ledger-stale-revision"
    )
    slots = await stage_sync.list_stages(db, character.id)
    catalog = {
        "characterUid": str(character.character_uid),
        "chapters": [
            {
                "chapterUid": str(slot.stage_uid),
                "chapterSlug": f"chapter-{slot.stage_no}",
                "number": slot.stage_no,
                "title": f"{slot.stage_no}장",
                "goal": f"{slot.stage_no}장의 목표",
                "turnLimit": slot.turn_limit,
                "entryStage": slot.entry_relationship_stage,
                "chapterRevision": f"chapter-{slot.stage_no}-v1",
                "mode": "CHAPTER" if slot.mode == "MISSION" else slot.mode,
            }
            for slot in slots
        ],
    }
    await stage_sync.sync_character_stages(db, character, catalog)
    before = [
        (
            slot.title,
            slot.goal,
            slot.chat_content_revision,
            slot.synced_at,
        )
        for slot in slots
    ]
    stale = deepcopy(catalog)
    stale["chapters"][0]["chapterRevision"] = "chapter-1-v2"

    async def fetch_catalog(character_uid):
        assert character_uid == character.character_uid
        return stale

    monkeypatch.setattr(ledger, "fetch_catalog", fetch_catalog)

    result = await ledger.get_authoring_ledger(db, character.id)

    assert result is not None
    assert result.chat_ready is False
    refreshed = await stage_sync.list_stages(db, character.id)
    assert [
        (slot.title, slot.goal, slot.chat_content_revision, slot.synced_at)
        for slot in refreshed
    ] == before


async def test_list_readiness_bounds_catalog_work_and_awaits_cancellation(
    db, monkeypatch
):
    inputs = []
    catalogs = {}
    for number in range(12):
        character = await ledger.create_character(
            db,
            name=f"목록 {number}",
            handle=f"bounded-readiness-{number}",
        )
        slots = await stage_sync.list_stages(db, character.id)
        catalog = {
            "characterUid": str(character.character_uid),
            "chapters": [
                {
                    "chapterUid": str(slot.stage_uid),
                    "chapterSlug": f"chapter-{slot.stage_no}",
                    "number": slot.stage_no,
                    "title": f"{slot.stage_no}장",
                    "goal": f"{slot.stage_no}장의 목표",
                    "turnLimit": slot.turn_limit,
                    "entryStage": slot.entry_relationship_stage,
                    "chapterRevision": f"chapter-{slot.stage_no}-v1",
                    "mode": "CHAPTER" if slot.mode == "MISSION" else slot.mode,
                }
                for slot in slots
            ],
        }
        await stage_sync.sync_character_stages(db, character, catalog)
        inputs.append((character, slots))
        catalogs[character.character_uid] = catalog

    successful_uid = inputs[0][0].character_uid
    never_release = asyncio.Event()
    started = set()
    cancelled = set()
    worker_tasks = set()
    active = 0
    max_active = 0

    async def fetch_catalog(character_uid):
        nonlocal active, max_active
        started.add(character_uid)
        worker_tasks.add(asyncio.current_task())
        active += 1
        max_active = max(max_active, active)
        try:
            if character_uid == successful_uid:
                return catalogs[character_uid]
            await never_release.wait()
            raise AssertionError("the slow catalog gate must stay closed")
        except asyncio.CancelledError:
            cancelled.add(character_uid)
            raise
        finally:
            active -= 1

    monkeypatch.setattr(ledger, "fetch_catalog", fetch_catalog)
    monkeypatch.setattr(
        ledger,
        "get_settings",
        lambda: SimpleNamespace(chat_svc_timeout_seconds=0.01),
    )

    result = await ledger.current_chat_readiness_for_list(inputs)

    assert result == [
        True,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
    ]
    assert 1 < len(started) < 12
    assert max_active < 12
    assert cancelled == started - {successful_uid}
    assert active == 0
    assert all(task.done() for task in worker_tasks)


def _chat_settings(base: str = "http://chat-svc.test", token: str = "test-token"):
    return SimpleNamespace(
        chat_svc_base_url=base,
        chat_svc_internal_token=token,
        chat_svc_timeout_seconds=3.0,
    )


def _install_transport(monkeypatch, handler):
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(ledger.httpx, "AsyncClient", factory)


async def test_fetch_catalog_calls_uid_path_once_with_internal_headers(monkeypatch):
    requests = []
    body = {"characterUid": str(CHARACTER_UID), "chapters": []}

    def handler(request):
        requests.append(request)
        assert request.url.path == (
            "/v1/characters/11111111-1111-4111-8111-111111111111"
        )
        assert request.headers["X-User-Id"] == "admin-catalog-check"
        assert request.headers["X-RQC-Internal-Token"] == "test-token"
        return httpx.Response(200, json=body)

    monkeypatch.setattr(ledger, "get_settings", lambda: _chat_settings())
    _install_transport(monkeypatch, handler)

    result = await ledger.fetch_catalog(CHARACTER_UID)

    assert result == body
    assert len(requests) == 1


@pytest.mark.parametrize("status_code", [500, 503])
async def test_fetch_catalog_maps_upstream_errors_to_unavailable(
    monkeypatch, status_code
):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(status_code)

    monkeypatch.setattr(ledger, "get_settings", lambda: _chat_settings())
    _install_transport(monkeypatch, handler)

    with pytest.raises(ledger.CatalogUnavailableError):
        await ledger.fetch_catalog(CHARACTER_UID)

    assert len(requests) == 1


async def test_fetch_catalog_maps_404_to_uid_not_found_without_retry(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(404)

    monkeypatch.setattr(ledger, "get_settings", lambda: _chat_settings())
    _install_transport(monkeypatch, handler)

    with pytest.raises(ledger.CatalogNotFoundError):
        await ledger.fetch_catalog(CHARACTER_UID)

    assert len(requests) == 1


async def test_fetch_catalog_maps_timeout_to_unavailable_without_retry(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        raise httpx.ReadTimeout("timeout", request=request)

    monkeypatch.setattr(ledger, "get_settings", lambda: _chat_settings())
    _install_transport(monkeypatch, handler)

    with pytest.raises(ledger.CatalogUnavailableError):
        await ledger.fetch_catalog(CHARACTER_UID)

    assert len(requests) == 1


@pytest.mark.parametrize(
    "settings",
    [_chat_settings(base=""), _chat_settings(token="")],
)
async def test_fetch_catalog_requires_complete_configuration(monkeypatch, settings):
    monkeypatch.setattr(ledger, "get_settings", lambda: settings)

    def boom(*args, **kwargs):
        raise AssertionError("incomplete configuration must not make a request")

    monkeypatch.setattr(ledger.httpx, "AsyncClient", boom)

    with pytest.raises(ledger.CatalogUnavailableError):
        await ledger.fetch_catalog(CHARACTER_UID)


async def test_stage_sync_preserves_display_and_identity(db):
    row = await ledger.create_character(db, name="stage", handle="stage-sync")
    stages = await stage_sync.list_stages(db, row.id)
    stage = stages[0]
    stage.display_name = "Display label"
    stage.intro_story = "Intro story"
    stage.appearance_note = "Wardrobe"
    uid = stage.stage_uid
    payload = {
        "characterUid": str(row.character_uid),
        "chapters": [{
            "chapterUid": str(s.stage_uid), "chapterSlug": None,
            "number": s.stage_no, "mode": "CHAPTER" if s.mode == "MISSION" else "FREE_CHAT",
            "entryStage": s.entry_relationship_stage, "turnLimit": s.turn_limit,
            "title": "Synchronized title", "goal": "Goal", "chapterRevision": "revision-1",
        } for s in stages],
    }
    await stage_sync.apply_stages(db, row.id, row.character_uid, stage_sync.parse_stages(payload))
    assert stage.stage_uid == uid
    assert stage.display_name == "Display label"
    assert stage.intro_story == "Intro story"
    assert stage.appearance_note == "Wardrobe"
    assert stage.title == "Synchronized title"
