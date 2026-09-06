from copy import deepcopy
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
    "51111111-1111-4111-8111-111111111111",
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
    chapters = []
    for number, chapter_uid in enumerate(CHAPTER_UIDS, start=1):
        free_chat = number >= 4
        chapters.append(
            {
                "chapterUid": chapter_uid,
                "chapterSlug": (
                    "draft-character-video-call"
                    if free_chat
                    else f"draft-character-chapter-{number}"
                ),
                "number": number,
                "title": "영상통화" if free_chat else f"{number}장",
                "goal": "자유롭게 통화한다" if free_chat else f"{number}장의 목표",
                "turnLimit": None if free_chat else 15,
                "entryStage": "DATING" if free_chat else stages[number],
                "chapterRevision": f"draft-character-chapter-{number}-v1",
                "mode": "FREE_CHAT" if free_chat else "CHAPTER",
            }
        )
    return {
        "characterUid": character_uid,
        "characterSlug": "draft-character",
        "chapters": chapters,
    }


def _catalog(
    monkeypatch,
    body: dict | None = None,
    *,
    status_code: int = 200,
    error: Exception | None = None,
    configured: bool = True,
) -> list[httpx.Request]:
    requests: list[httpx.Request] = []
    monkeypatch.setattr(
        ledger,
        "get_settings",
        lambda: SimpleNamespace(
            chat_svc_base_url=(
                "http://chat-svc.test" if configured else ""
            ),
            chat_svc_internal_token="test-token",
            chat_svc_timeout_seconds=3.0,
        ),
    )

    def handler(request):
        requests.append(request)
        if error is not None:
            raise error
        return httpx.Response(
            status_code,
            json=(body if body is not None else _catalog_body())
            if status_code == 200
            else None,
        )

    def factory(*args, **kwargs):
        if "transport" not in kwargs:
            kwargs["transport"] = httpx.MockTransport(handler)
        return _REAL_ASYNC_CLIENT(*args, **kwargs)

    monkeypatch.setattr(ledger.httpx, "AsyncClient", factory)
    return requests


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
            row.chapter_slug,
            row.title,
            row.goal,
            row.turn_limit,
            row.chat_chapter_revision,
            row.synced_at,
        )
        for row in rows
    ]


async def _admin_item(app, character_id: int) -> dict:
    response = await _request(app, "GET", "/api/v1/admin/characters")
    assert response.status_code == 200
    return next(item for item in response.json()["items"] if item["id"] == character_id)


async def test_admin_create_exposes_uid_slots_and_derived_chat_ready(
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
        {
            "number": 1,
            "chapterUid": CHAPTER_UIDS[0],
            "chapterSlug": None,
            "mode": "CHAPTER",
            "entryStage": "STRANGER",
            "turnLimit": 10,
        },
        {
            "number": 2,
            "chapterUid": CHAPTER_UIDS[1],
            "chapterSlug": None,
            "mode": "CHAPTER",
            "entryStage": "ACQUAINTANCE",
            "turnLimit": 10,
        },
        {
            "number": 3,
            "chapterUid": CHAPTER_UIDS[2],
            "chapterSlug": None,
            "mode": "CHAPTER",
            "entryStage": "FLIRTING",
            "turnLimit": 10,
        },
        {
            "number": 4,
            "chapterUid": CHAPTER_UIDS[3],
            "chapterSlug": None,
            "mode": "FREE_CHAT",
            "entryStage": "DATING",
            "turnLimit": None,
        },
    ]
    assert response.json()["chatReady"] is False
    assert "chatCharacterId" not in response.json()
    listed = await _admin_item(catalog_app, response.json()["id"])
    assert [slot["turnLimit"] for slot in listed["chapterSlots"]] == [
        10,
        10,
        10,
        None,
    ]


async def test_explicit_sync_updates_uid_matched_slots_and_chat_ready(
    catalog_app, session_factory, monkeypatch
):
    requests = _catalog(monkeypatch)
    character_id = await _seed(
        session_factory, name="초안", handle="draft-char"
    )

    response = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )

    assert response.status_code == 200
    assert response.json()["characterUid"] == CHARACTER_UID
    assert response.json()["synced"] == 4
    assert response.json()["chatReady"] is True
    assert response.json()["chapters"][0] == {
        "number": 1,
        "chapterUid": CHAPTER_UIDS[0],
        "chapterSlug": "draft-character-chapter-1",
        "title": "1장",
        "goal": "1장의 목표",
        "turnLimit": 15,
        "mode": "CHAPTER",
        "entryStage": "STRANGER",
    }
    assert response.json()["chapters"][3] == {
        "number": 4,
        "chapterUid": CHAPTER_UIDS[3],
        "chapterSlug": "draft-character-video-call",
        "title": "영상통화",
        "goal": "자유롭게 통화한다",
        "turnLimit": None,
        "mode": "FREE_CHAT",
        "entryStage": "DATING",
    }
    rows = await _chapters(session_factory, character_id)
    assert [row.chapter_slug for row in rows] == [
        "draft-character-chapter-1",
        "draft-character-chapter-2",
        "draft-character-chapter-3",
        "draft-character-video-call",
    ]
    assert all(row.chat_chapter_revision for row in rows)
    assert None not in {row.synced_at for row in rows}
    assert len({row.synced_at for row in rows}) == 1
    admin_item = await _admin_item(catalog_app, character_id)
    assert admin_item["chatReady"] is True
    assert [slot["chapterSlug"] for slot in admin_item["chapterSlots"]] == [
        "draft-character-chapter-1",
        "draft-character-chapter-2",
        "draft-character-chapter-3",
        "draft-character-video-call",
    ]
    assert [slot["turnLimit"] for slot in admin_item["chapterSlots"]] == [
        15,
        15,
        15,
        None,
    ]
    assert len(requests) == 2
    assert {
        request.url.path for request in requests
    } == {f"/v1/characters/{CHARACTER_UID}"}


def test_admin_chapter_contract_is_explicit_in_openapi(catalog_app):
    openapi = catalog_app.openapi()
    schemas = openapi["components"]["schemas"]

    create_schema_ref = openapi["paths"]["/api/v1/admin/characters"]["post"][
        "responses"
    ]["201"]["content"]["application/json"]["schema"]["$ref"]
    create_schema = schemas[create_schema_ref.rsplit("/", 1)[-1]]
    slot_schema_ref = create_schema["properties"]["chapterSlots"]["items"]["$ref"]
    slot_properties = schemas[slot_schema_ref.rsplit("/", 1)[-1]]["properties"]
    assert {
        "number",
        "chapterUid",
        "chapterSlug",
        "mode",
        "entryStage",
        "turnLimit",
    } <= slot_properties.keys()
    slug_types = {
        variant.get("type")
        for variant in slot_properties["chapterSlug"]["anyOf"]
    }
    assert slug_types == {"string", "null"}
    slot_turn_limit_types = {
        variant.get("type")
        for variant in slot_properties["turnLimit"]["anyOf"]
    }
    assert slot_turn_limit_types == {"integer", "null"}

    sync_schema_ref = openapi["paths"][
        "/api/v1/admin/characters/{character_id}/chapters/sync"
    ]["post"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    sync_properties = schemas[sync_schema_ref.rsplit("/", 1)[-1]]["properties"]
    assert {"characterUid", "syncedAt", "synced", "chatReady", "chapters"} <= (
        sync_properties.keys()
    )
    assert sync_properties["chatReady"]["type"] == "boolean"
    chapter_schema_ref = sync_properties["chapters"]["items"]["$ref"]
    chapter_properties = schemas[chapter_schema_ref.rsplit("/", 1)[-1]]["properties"]
    assert {"mode", "entryStage"} <= chapter_properties.keys()
    turn_limit_types = {
        variant.get("type")
        for variant in chapter_properties["turnLimit"]["anyOf"]
    }
    assert turn_limit_types == {"integer", "null"}


@pytest.mark.parametrize(
    "invalid_case",
    [
        "character_uid",
        "chapter_uid",
        "duplicate_uid",
        "missing_slot",
        "number_mismatch",
    ],
)
async def test_uid_or_slot_mismatch_returns_422_without_mutating_existing_rows(
    catalog_app, session_factory, monkeypatch, invalid_case
):
    character_id = await _seed(
        session_factory, name="초안", handle=f"invalid-{invalid_case}"
    )
    _catalog(monkeypatch)
    seeded = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )
    assert seeded.status_code == 200
    before = await _catalog_state(session_factory, character_id)

    body = deepcopy(_catalog_body())
    body["chapters"][0]["title"] = "바뀌면 안 됨"
    if invalid_case == "character_uid":
        body["characterUid"] = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    elif invalid_case == "chapter_uid":
        body["chapters"][1]["chapterUid"] = (
            "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        )
    elif invalid_case == "duplicate_uid":
        body["chapters"][1]["chapterUid"] = body["chapters"][0]["chapterUid"]
    elif invalid_case == "missing_slot":
        body["chapters"].pop()
    elif invalid_case == "number_mismatch":
        body["chapters"][0]["number"], body["chapters"][1]["number"] = 2, 1
        body["chapters"][0]["entryStage"] = "ACQUAINTANCE"
        body["chapters"][1]["entryStage"] = "STRANGER"

    _catalog(monkeypatch, body)
    response = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "uid_mismatch"
    assert await _catalog_state(session_factory, character_id) == before


@pytest.mark.parametrize(
    ("case", "expected_code"),
    [
        ("missing_free_chat", "uid_mismatch"),
        ("missing_free_chat_revision", "stage_mismatch"),
        ("null_free_chat_revision", "stage_mismatch"),
        ("blank_free_chat_revision", "stage_mismatch"),
        ("whitespace_free_chat_revision", "stage_mismatch"),
        ("free_chat_with_turn_limit", "stage_mismatch"),
    ],
)
async def test_activation_rolls_back_when_free_chat_is_not_ready(
    catalog_app, session_factory, monkeypatch, case, expected_code
):
    character_id = await _seed(
        session_factory, name="초안", handle="not-ready"
    )
    _catalog(monkeypatch)
    seeded = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )
    assert seeded.status_code == 200
    before = await _catalog_state(session_factory, character_id)

    body = deepcopy(_catalog_body())
    body["chapters"][0]["title"] = "롤백 대상"
    if case == "missing_free_chat":
        body["chapters"].pop()
    elif case == "missing_free_chat_revision":
        body["chapters"][3].pop("chapterRevision")
    elif case == "null_free_chat_revision":
        body["chapters"][3]["chapterRevision"] = None
    elif case == "blank_free_chat_revision":
        body["chapters"][3]["chapterRevision"] = ""
    elif case == "whitespace_free_chat_revision":
        body["chapters"][3]["chapterRevision"] = "   "
    elif case == "free_chat_with_turn_limit":
        body["chapters"][3]["turnLimit"] = 10
    else:
        body["chapters"][3]["entryStage"] = "FLIRTING"
    _catalog(monkeypatch, body)
    response = await _request(
        catalog_app,
        "PATCH",
        f"/api/v1/admin/characters/{character_id}",
        json={"isActive": True},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == expected_code
    async with session_factory() as session:
        character = await session.get(Character, character_id)
        assert character.is_active is False
    assert await _catalog_state(session_factory, character_id) == before


async def test_ordinary_patch_on_active_character_resyncs_catalog(
    catalog_app, session_factory, monkeypatch
):
    character_id = await _seed(
        session_factory, name="기존 이름", handle="active-resync", is_active=True
    )
    body = _catalog_body()
    body["chapters"][0]["title"] = "재동기화됨"
    requests = _catalog(monkeypatch, body)

    response = await _request(
        catalog_app,
        "PATCH",
        f"/api/v1/admin/characters/{character_id}",
        json={"name": "새 이름"},
    )

    assert response.status_code == 200
    assert response.json()["name"] == "새 이름"
    assert response.json()["chatReady"] is True
    assert len(requests) == 1
    assert (await _chapters(session_factory, character_id))[0].title == "재동기화됨"


@pytest.mark.parametrize(
    ("failure", "expected_status", "expected_code"),
    [
        ("uid_mismatch", 422, "uid_mismatch"),
        ("catalog_unavailable", 503, "catalog_unavailable"),
    ],
)
async def test_ordinary_patch_on_active_character_rolls_back_on_catalog_failure(
    catalog_app,
    session_factory,
    monkeypatch,
    failure,
    expected_status,
    expected_code,
):
    character_id = await _seed(
        session_factory, name="기존 이름", handle=f"active-{failure}", is_active=True
    )
    before = await _catalog_state(session_factory, character_id)
    if failure == "uid_mismatch":
        body = _catalog_body(character_uid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
        _catalog(monkeypatch, body)
    else:
        _catalog(monkeypatch, status_code=503)

    response = await _request(
        catalog_app,
        "PATCH",
        f"/api/v1/admin/characters/{character_id}",
        json={"name": "저장되면 안 됨"},
    )

    assert response.status_code == expected_status
    assert response.json()["detail"]["code"] == expected_code
    async with session_factory() as session:
        character = await session.get(Character, character_id)
        assert character.name == "기존 이름"
        assert character.is_active is True
    assert await _catalog_state(session_factory, character_id) == before


@pytest.mark.parametrize(
    "slug_mode", ["missing", "empty", "duplicate", "long"]
)
async def test_slug_aliases_never_block_sync_or_activation(
    catalog_app, session_factory, monkeypatch, slug_mode
):
    body = _catalog_body()
    if slug_mode == "missing":
        body.pop("characterSlug")
        for chapter in body["chapters"]:
            chapter.pop("chapterSlug")
    elif slug_mode == "empty":
        body["characterSlug"] = ""
        for chapter in body["chapters"]:
            chapter["chapterSlug"] = ""
    elif slug_mode == "long":
        body["characterSlug"] = "character-" + "x" * 1000
        for chapter in body["chapters"]:
            chapter["chapterSlug"] = "chapter-" + "x" * 1000
    else:
        body["characterSlug"] = "same-alias"
        for chapter in body["chapters"]:
            chapter["chapterSlug"] = "same-alias"
    _catalog(monkeypatch, body)
    character_id = await _seed(
        session_factory, name="초안", handle=f"slug-{slug_mode}"
    )

    response = await _request(
        catalog_app,
        "PATCH",
        f"/api/v1/admin/characters/{character_id}",
        json={"isActive": True},
    )

    assert response.status_code == 200
    assert response.json()["isActive"] is True
    assert response.json()["chatReady"] is True
    expected = {
        "missing": None,
        "empty": "",
        "duplicate": "same-alias",
        "long": "chapter-" + "x" * 1000,
    }[slug_mode]
    assert [row.chapter_slug for row in await _chapters(session_factory, character_id)] == [
        expected,
        expected,
        expected,
        expected,
    ]


async def test_alias_change_resyncs_same_uid_rows_without_changing_readiness(
    catalog_app, session_factory, monkeypatch
):
    character_id = await _seed(
        session_factory, name="초안", handle="alias-change"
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

    body = _catalog_body()
    body["characterSlug"] = "renamed-character-alias"
    for number, chapter in enumerate(body["chapters"], start=1):
        chapter["chapterSlug"] = f"renamed-{number}"
        chapter["title"] = f"새 {number}장"
        chapter["chapterRevision"] = f"chapter-{number}-v2"
    _catalog(monkeypatch, body)
    synced = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )

    assert synced.status_code == 200
    after = await _catalog_state(session_factory, character_id)
    assert [(row[0], row[1]) for row in after] == [
        (row[0], row[1]) for row in before
    ]
    assert [row[2] for row in after] == [
        "renamed-1",
        "renamed-2",
        "renamed-3",
        "renamed-4",
    ]
    assert [row[3] for row in after] == ["새 1장", "새 2장", "새 3장", "새 4장"]
    item = await _admin_item(catalog_app, character_id)
    assert item["isActive"] is True
    assert item["chatReady"] is True


async def test_activation_fetches_uid_catalog_exactly_once_with_internal_headers(
    catalog_app, session_factory, monkeypatch
):
    requests = _catalog(monkeypatch)
    character_id = await _seed(
        session_factory, name="초안", handle="activation-fetch"
    )

    response = await _request(
        catalog_app,
        "PATCH",
        f"/api/v1/admin/characters/{character_id}",
        json={"isActive": True},
    )

    assert response.status_code == 200
    assert response.json()["chatReady"] is True
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "GET"
    assert request.url.path == f"/v1/characters/{CHARACTER_UID}"
    assert request.headers["X-User-Id"] == "admin-catalog-check"
    assert request.headers["X-RQC-Internal-Token"] == "test-token"


@pytest.mark.parametrize(
    ("status_code", "expected_status", "expected_detail"),
    [
        (
            404,
            422,
            {
                "code": "uid_mismatch",
                "message": "chat-svc에 원장 characterUid가 발행되지 않았습니다.",
            },
        ),
        (
            500,
            503,
            {
                "code": "catalog_unavailable",
                "message": "chat-svc 카탈로그를 확인할 수 없습니다.",
            },
        ),
    ],
)
async def test_admin_maps_catalog_http_failures_without_slug_fallback(
    catalog_app,
    session_factory,
    monkeypatch,
    status_code,
    expected_status,
    expected_detail,
):
    requests = _catalog(monkeypatch, status_code=status_code)
    character_id = await _seed(
        session_factory, name="초안", handle=f"status-{status_code}"
    )

    response = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )

    assert response.status_code == expected_status
    assert response.json() == {"detail": expected_detail}
    assert len(requests) == 1
    assert requests[0].url.path == f"/v1/characters/{CHARACTER_UID}"


async def test_admin_maps_timeout_and_missing_configuration_to_503(
    catalog_app, session_factory, monkeypatch
):
    character_id = await _seed(
        session_factory, name="초안", handle="unavailable"
    )
    timeout_request = httpx.Request(
        "GET", f"http://chat-svc.test/v1/characters/{CHARACTER_UID}"
    )
    requests = _catalog(
        monkeypatch,
        error=httpx.ReadTimeout("timeout", request=timeout_request),
    )
    timeout = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )
    assert timeout.status_code == 503
    assert timeout.json() == {
        "detail": {
            "code": "catalog_unavailable",
            "message": "chat-svc 카탈로그를 확인할 수 없습니다.",
        }
    }
    assert len(requests) == 1

    _catalog(monkeypatch, configured=False)
    unconfigured = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )
    assert unconfigured.status_code == 503
    assert unconfigured.json() == {
        "detail": {
            "code": "catalog_unavailable",
            "message": "chat-svc 카탈로그를 확인할 수 없습니다.",
        }
    }


async def test_admin_maps_missing_catalog_payload_to_nested_503_and_rolls_back(
    catalog_app, session_factory, monkeypatch
):
    character_id = await _seed(
        session_factory, name="원래 이름", handle="missing-payload"
    )
    real_get_character_for_update = ledger.get_character_for_update

    async def dirty_character_before_sync(db, requested_character_id):
        row = await real_get_character_for_update(db, requested_character_id)
        row.name = "롤백되어야 함"
        await db.flush()
        return row

    async def missing_payload(character_uid):
        return None

    monkeypatch.setattr(
        ledger, "get_character_for_update", dirty_character_before_sync
    )
    monkeypatch.setattr(ledger, "fetch_catalog", missing_payload)

    response = await _request(
        catalog_app,
        "POST",
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
    )

    assert response.status_code == 503
    assert response.json() == {
        "detail": {
            "code": "catalog_unavailable",
            "message": "chat-svc 카탈로그 본문을 읽을 수 없습니다.",
        }
    }
    async with session_factory() as session:
        character = await session.get(Character, character_id)
        assert character.name == "원래 이름"
