import asyncio

import pytest
from sqlalchemy import select

from app.config import get_settings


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

    def _upload(*, character_id, category, content, filename, content_type=None):
        asset_id = f"asset{len(store)}"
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
    monkeypatch.setattr("app.services.storage.list_assets", _list)
    monkeypatch.setattr("app.services.storage.delete_asset", _delete)
    return store


async def _token(client, pw="testpw"):
    r = await client.post("/api/v1/admin/login", json={"password": pw})
    return r.json()["access_token"]


def _auth(tok):
    return {"Authorization": f"Bearer {tok}"}


async def _catalog_payload(db, character_id):
    from app.models.character.character import Character
    from app.models.character.character_stage import CharacterStage

    character = await db.get(Character, character_id)
    slots = list(
        await db.scalars(
            select(CharacterStage)
            .where(CharacterStage.character_id == character_id)
            .order_by(CharacterStage.stage_no)
        )
    )
    return {
        "characterUid": str(character.character_uid),
        "chapters": [
            {
                "chapterUid": str(slot.stage_uid),
                "chapterSlug": f"route-chapter-{slot.stage_no}",
                "number": slot.stage_no,
                "title": f"{slot.stage_no}장",
                "goal": f"{slot.stage_no}장의 목표",
                "turnLimit": slot.turn_limit,
                "entryStage": slot.entry_relationship_stage,
                "chapterRevision": f"route-chapter-{slot.stage_no}-v1",
                "mode": "CHAPTER" if slot.mode == "MISSION" else slot.mode,
            }
            for slot in slots
        ],
    }


async def _stored_chapter_state(db, character_id):
    from app.models.character.character_stage import CharacterStage

    slots = list(
        await db.scalars(
            select(CharacterStage)
            .where(CharacterStage.character_id == character_id)
            .order_by(CharacterStage.stage_no)
        )
    )
    return [
        (
            slot.id,
            slot.stage_uid,
            slot.stage_slug,
            slot.stage_no,
            slot.title,
            slot.goal,
            slot.turn_limit,
            slot.chat_content_revision,
            slot.mode,
            slot.entry_relationship_stage,
            slot.synced_at,
        )
        for slot in slots
    ]


def _catalog_result(monkeypatch, payload, *, expected_character_uid=None):
    from app.services.character import ledger

    async def fetch_catalog(character_uid):
        assert str(character_uid) == (
            expected_character_uid or payload["characterUid"]
        )
        return payload

    monkeypatch.setattr(ledger, "fetch_catalog", fetch_catalog)


def _catalog_unavailable(monkeypatch):
    from app.services.character import ledger

    async def fetch_catalog(character_uid):
        raise ledger.CatalogUnavailableError(str(character_uid))

    monkeypatch.setattr(ledger, "fetch_catalog", fetch_catalog)


# ---------------- auth ----------------
async def test_login_rejects_wrong_password(client, admin_pw):
    r = await client.post("/api/v1/admin/login", json={"password": "nope"})
    assert r.status_code == 401


async def test_login_returns_token(client, admin_pw):
    r = await client.post("/api/v1/admin/login", json={"password": "testpw"})
    assert r.status_code == 200 and r.json()["access_token"]


async def test_login_disabled_when_no_password(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_password", "", raising=False)
    r = await client.post("/api/v1/admin/login", json={"password": "anything"})
    assert r.status_code == 401


async def test_media_requires_admin_token(client, s3_on):
    r = await client.get("/api/v1/admin/characters/42/media")
    assert r.status_code == 401


async def test_authoring_ledger_requires_admin_token(client):
    r = await client.get("/api/v1/admin/characters/1/authoring-ledger")
    assert r.status_code == 401


async def test_authoring_ledger_returns_authoritative_detail(client, db, admin_pw):
    from sqlalchemy import select

    from app.models.character.character_stage import CharacterStage
    from app.services.character import ledger

    character = await ledger.create_character(
        db, name="원장 캐릭터", handle="authoring-ledger-route"
    )
    await db.commit()
    slots = list(
        await db.scalars(
            select(CharacterStage)
            .where(CharacterStage.character_id == character.id)
            .order_by(CharacterStage.stage_no)
        )
    )
    token = await _token(client)

    response = await client.get(
        f"/api/v1/admin/characters/{character.id}/authoring-ledger",
        headers=_auth(token),
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "platformCharacterId": character.id,
        "characterUid": str(character.character_uid),
        "isActive": False,
        "chatEnabled": False,
        "chatReady": False,
        "chapterSlots": [
            {
                "number": 1,
                "chapterUid": str(slots[0].stage_uid),
                "chapterSlug": None,
                "mode": "CHAPTER",
                "entryStage": "STRANGER",
                "turnLimit": 10,
            },
            {
                "number": 2,
                "chapterUid": str(slots[1].stage_uid),
                "chapterSlug": None,
                "mode": "CHAPTER",
                "entryStage": "ACQUAINTANCE",
                "turnLimit": 10,
            },
            {
                "number": 3,
                "chapterUid": str(slots[2].stage_uid),
                "chapterSlug": None,
                "mode": "CHAPTER",
                "entryStage": "FLIRTING",
                "turnLimit": 10,
            },
            {
                "number": 4,
                "chapterUid": str(slots[3].stage_uid),
                "chapterSlug": None,
                "mode": "FREE_CHAT",
                "entryStage": "DATING",
                "turnLimit": None,
            },
        ],
    }


async def test_authoring_ledger_returns_not_found_for_unknown_character(
    client, admin_pw
):
    token = await _token(client)
    response = await client.get(
        "/api/v1/admin/characters/9999/authoring-ledger",
        headers=_auth(token),
    )
    assert response.status_code == 404


async def test_character_create_and_sync_preserve_disabled_activation_flags(
    client, db, admin_pw, monkeypatch
):
    from app.models.character.character import Character

    token = await _token(client)
    created = await client.post(
        "/api/v1/admin/characters",
        headers=_auth(token),
        json={"name": "비활성 초안", "handle": "disabled-draft"},
    )

    assert created.status_code == 201, created.text
    assert created.json()["isActive"] is False
    assert created.json()["chatEnabled"] is False
    character_id = created.json()["id"]
    _catalog_result(monkeypatch, await _catalog_payload(db, character_id))

    synced = await client.post(
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
        headers=_auth(token),
    )

    assert synced.status_code == 200, synced.text
    await db.refresh(await db.get(Character, character_id))
    character = await db.get(Character, character_id)
    assert character.is_active is False
    assert character.chat_enabled is False
    listed = await client.get("/api/v1/admin/characters", headers=_auth(token))
    item = next(row for row in listed.json()["items"] if row["id"] == character_id)
    assert item["isActive"] is False
    assert item["chatEnabled"] is False
    assert item["chatReady"] is True


@pytest.mark.parametrize(
    "stale_catalog",
    ["unavailable", "character_uid", "stage_uid", "layout", "revision"],
)
async def test_list_and_ledger_do_not_report_stale_catalog_ready_or_mutate_slots(
    client, db, admin_pw, monkeypatch, stale_catalog
):
    from app.models.character.character import Character

    token = await _token(client)
    created = await client.post(
        "/api/v1/admin/characters",
        headers=_auth(token),
        json={"name": "오래된 진단", "handle": f"stale-{stale_catalog}"},
    )
    character_id = created.json()["id"]
    initial = await _catalog_payload(db, character_id)
    _catalog_result(monkeypatch, initial)
    synced = await client.post(
        f"/api/v1/admin/characters/{character_id}/chapters/sync",
        headers=_auth(token),
    )
    assert synced.status_code == 200, synced.text
    assert synced.json()["chatReady"] is True
    before = await _stored_chapter_state(db, character_id)

    if stale_catalog == "unavailable":
        _catalog_unavailable(monkeypatch)
    else:
        changed = {
            "characterUid": initial["characterUid"],
            "chapters": [dict(chapter) for chapter in initial["chapters"]],
        }
        if stale_catalog == "character_uid":
            changed["characterUid"] = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        elif stale_catalog == "stage_uid":
            changed["chapters"][0]["chapterUid"] = (
                "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
            )
        elif stale_catalog == "layout":
            changed["chapters"].pop()
        else:
            changed["chapters"][0]["chapterRevision"] = "route-chapter-1-v2"
        _catalog_result(
            monkeypatch,
            changed,
            expected_character_uid=initial["characterUid"],
        )

    listed = await client.get("/api/v1/admin/characters", headers=_auth(token))
    ledger_response = await client.get(
        f"/api/v1/admin/characters/{character_id}/authoring-ledger",
        headers=_auth(token),
    )

    assert listed.status_code == 200, listed.text
    item = next(row for row in listed.json()["items"] if row["id"] == character_id)
    assert item["chatReady"] is False
    assert ledger_response.status_code == 200, ledger_response.text
    assert ledger_response.json()["chatReady"] is False
    assert await _stored_chapter_state(db, character_id) == before
    character = await db.get(Character, character_id)
    await db.refresh(character)
    assert character.is_active is False
    assert character.chat_enabled is False


async def test_character_list_bounds_slow_catalogs_preserves_rows_and_does_not_write(
    client, db, admin_pw, monkeypatch
):
    from app.models.character.character import Character
    from app.services.character import stage_sync, ledger

    characters = []
    catalogs = {}
    for number in range(20):
        character = await ledger.create_character(
            db,
            name=f"대기 제한 {number}",
            handle=f"bounded-list-route-{number}",
        )
        catalog = await _catalog_payload(db, character.id)
        await stage_sync.sync_character_stages(db, character, catalog)
        characters.append(character)
        catalogs[character.character_uid] = catalog
    await db.commit()
    before = {
        character.id: await _stored_chapter_state(db, character.id)
        for character in characters
    }

    real_list_stages = stage_sync.list_stages
    active_db_calls = 0
    max_active_db_calls = 0

    async def guarded_list_stages(session, character_id):
        nonlocal active_db_calls, max_active_db_calls
        active_db_calls += 1
        max_active_db_calls = max(max_active_db_calls, active_db_calls)
        try:
            await asyncio.sleep(0)
            return await real_list_stages(session, character_id)
        finally:
            active_db_calls -= 1

    monkeypatch.setattr(stage_sync, "list_stages", guarded_list_stages)
    monkeypatch.setattr(
        get_settings(), "chat_svc_timeout_seconds", 0.05, raising=False
    )

    successful_uid = characters[0].character_uid
    never_release = asyncio.Event()
    started = set()
    cancelled = set()
    worker_tasks = set()
    active_catalog_calls = 0
    max_active_catalog_calls = 0

    async def fetch_catalog(character_uid):
        nonlocal active_catalog_calls, max_active_catalog_calls
        started.add(character_uid)
        worker_tasks.add(asyncio.current_task())
        active_catalog_calls += 1
        max_active_catalog_calls = max(
            max_active_catalog_calls, active_catalog_calls
        )
        try:
            if character_uid == successful_uid:
                return catalogs[character_uid]
            await never_release.wait()
            raise AssertionError("the slow catalog gate must stay closed")
        except asyncio.CancelledError:
            cancelled.add(character_uid)
            raise
        finally:
            active_catalog_calls -= 1

    monkeypatch.setattr(ledger, "fetch_catalog", fetch_catalog)
    token = await _token(client)

    response = await asyncio.wait_for(
        client.get("/api/v1/admin/characters", headers=_auth(token)),
        timeout=1.0,
    )

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["id"] for item in items] == [
        character.id for character in characters
    ]
    assert [item["chatReady"] for item in items] == [True] + [False] * 19
    assert 1 < len(started) < 20
    assert max_active_catalog_calls <= 8
    assert cancelled == started - {successful_uid}
    assert active_catalog_calls == 0
    assert all(task.done() for task in worker_tasks)
    assert max_active_db_calls == 1
    assert active_db_calls == 0
    for character in characters:
        assert await _stored_chapter_state(db, character.id) == before[character.id]
        persisted = await db.get(Character, character.id)
        await db.refresh(persisted)
        assert persisted.is_active is False
        assert persisted.chat_enabled is False


async def test_character_patch_explicitly_enables_ready_discovery_and_chat(
    client, db, admin_pw, monkeypatch
):
    from app.models.character.character import Character

    token = await _token(client)
    created = await client.post(
        "/api/v1/admin/characters",
        headers=_auth(token),
        json={"name": "준비된 초안", "handle": "ready-draft"},
    )
    character_id = created.json()["id"]
    _catalog_result(monkeypatch, await _catalog_payload(db, character_id))

    activated = await client.patch(
        f"/api/v1/admin/characters/{character_id}",
        headers=_auth(token),
        json={"isActive": True, "chatEnabled": True},
    )

    assert activated.status_code == 200, activated.text
    assert activated.json()["isActive"] is True
    assert activated.json()["chatEnabled"] is True
    character = await db.get(Character, character_id)
    await db.refresh(character)
    assert character.is_active is True
    assert character.chat_enabled is True


async def test_character_audience_rating_defaults_to_all_and_can_be_set_to_adult(
    client, db, admin_pw
):
    from app.models.character.character import Character

    token = await _token(client)
    created = await client.post(
        "/api/v1/admin/characters",
        headers=_auth(token),
        json={"name": "등급 테스트", "handle": "audience-test"},
    )

    assert created.status_code == 201, created.text
    assert created.json()["audienceRating"] == "ALL"
    character_id = created.json()["id"]

    updated = await client.patch(
        f"/api/v1/admin/characters/{character_id}",
        headers=_auth(token),
        json={"audienceRating": "ADULT"},
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["audienceRating"] == "ADULT"
    character = await db.get(Character, character_id)
    await db.refresh(character)
    assert character.audience_rating == "ADULT"

    invalid = await client.patch(
        f"/api/v1/admin/characters/{character_id}",
        headers=_auth(token),
        json={"audienceRating": "TEEN"},
    )
    assert invalid.status_code == 422


async def test_character_patch_rolls_back_metadata_and_activation_when_not_ready(
    client, db, admin_pw, monkeypatch
):
    from app.models.character.character import Character

    token = await _token(client)
    created = await client.post(
        "/api/v1/admin/characters",
        headers=_auth(token),
        json={"name": "원래 이름", "handle": "rollback-draft"},
    )
    character_id = created.json()["id"]
    payload = await _catalog_payload(db, character_id)
    payload["chapters"].pop()
    _catalog_result(monkeypatch, payload)

    rejected = await client.patch(
        f"/api/v1/admin/characters/{character_id}",
        headers=_auth(token),
        json={"name": "저장되면 안 됨", "isActive": True, "chatEnabled": True},
    )

    assert rejected.status_code == 422, rejected.text
    character = await db.get(Character, character_id)
    await db.refresh(character)
    assert character.name == "원래 이름"
    assert character.is_active is False
    assert character.chat_enabled is False


async def test_chat_disable_only_bypasses_catalog_for_an_active_character(
    client, db, admin_pw, monkeypatch
):
    from app.models.character.character import Character
    from app.services.character import ledger

    character = await ledger.create_character(
        db,
        name="즉시 차단",
        handle="immediate-chat-disable",
        is_active=True,
        chat_enabled=True,
    )
    await db.commit()
    token = await _token(client)
    _catalog_result(monkeypatch, await _catalog_payload(db, character.id))
    synced = await client.post(
        f"/api/v1/admin/characters/{character.id}/chapters/sync",
        headers=_auth(token),
    )
    assert synced.status_code == 200, synced.text
    before = await _stored_chapter_state(db, character.id)
    catalog_calls = []

    async def forbid_catalog_fetch(character_uid):
        catalog_calls.append(character_uid)
        raise AssertionError("emergency chat disable must not fetch the catalog")

    monkeypatch.setattr(ledger, "fetch_catalog", forbid_catalog_fetch)

    disabled = await client.patch(
        f"/api/v1/admin/characters/{character.id}",
        headers=_auth(token),
        json={"chatEnabled": False},
    )

    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["chatReady"] is False
    assert catalog_calls == []
    await db.refresh(character)
    assert character.is_active is True
    assert character.chat_enabled is False
    assert await _stored_chapter_state(db, character.id) == before


async def test_mixed_chat_disable_patch_keeps_final_state_check_and_rolls_back(
    client, db, admin_pw, monkeypatch
):
    from app.models.character.character import Character
    from app.services.character import ledger

    character = await ledger.create_character(
        db,
        name="기존 이름",
        handle="mixed-disable-rollback",
        is_active=True,
        chat_enabled=True,
    )
    await db.commit()
    _catalog_unavailable(monkeypatch)
    token = await _token(client)

    rejected = await client.patch(
        f"/api/v1/admin/characters/{character.id}",
        headers=_auth(token),
        json={"name": "저장되면 안 됨", "chatEnabled": False},
    )

    assert rejected.status_code == 503, rejected.text
    await db.refresh(character)
    assert character.name == "기존 이름"
    assert character.is_active is True
    assert character.chat_enabled is True


async def test_active_character_metadata_patch_revalidates_and_rolls_back(
    client, db, admin_pw, monkeypatch
):
    from app.models.character.character import Character
    from app.services.character import ledger

    character = await ledger.create_character(
        db,
        name="활성 이름",
        handle="active-metadata-rollback",
        is_active=True,
        chat_enabled=True,
    )
    await db.commit()
    _catalog_unavailable(monkeypatch)
    token = await _token(client)

    rejected = await client.patch(
        f"/api/v1/admin/characters/{character.id}",
        headers=_auth(token),
        json={"name": "저장되면 안 됨"},
    )

    assert rejected.status_code == 503, rejected.text
    await db.refresh(character)
    assert character.name == "활성 이름"
    assert character.is_active is True
    assert character.chat_enabled is True


@pytest.mark.parametrize("field", ["isActive", "chatEnabled"])
async def test_character_activation_flags_reject_explicit_null(
    client, db, admin_pw, field
):
    from app.services.character import ledger

    character = await ledger.create_character(
        db, name="널 거부", handle=f"null-{field.lower()}"
    )
    await db.commit()
    token = await _token(client)

    rejected = await client.patch(
        f"/api/v1/admin/characters/{character.id}",
        headers=_auth(token),
        json={field: None},
    )

    assert rejected.status_code == 422


async def test_user_access_token_is_not_admin(client, s3_on):
    # 서명·iss·exp 는 유효하지만 type 이 admin 이 아닌 토큰 — 게이트가 type 을 본다.
    from datetime import datetime, timedelta, timezone

    import jwt

    settings = get_settings()
    now = datetime.now(timezone.utc)
    member_token = jwt.encode(
        {"sub": "1", "iss": settings.app_name, "iat": now,
         "exp": now + timedelta(minutes=5), "type": "access"},
        settings.jwt_secret,
        algorithm="HS256",
    )
    r = await client.get("/api/v1/admin/characters/42/media",
                         headers=_auth(member_token))
    assert r.status_code == 401


# ---------------- Voice 사용처 조회(retire 가드용) ----------------
VOICE_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
VOICE_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


async def _bundle(db, name, **languages):
    """음성 묶음 하나(언어 → Voice UUID). 캐릭터는 `voice_id=bundle.id` 로 가리킨다."""
    from uuid import UUID

    from app.services.character import voice_ledger

    return await voice_ledger.create_bundle(
        db, name=name, languages={tag: UUID(value) for tag, value in languages.items()}
    )


async def test_voice_characters_requires_admin_token(client):
    r = await client.get(f"/api/v1/admin/voices/{VOICE_A}/characters")
    assert r.status_code == 401


async def test_voice_characters_rejects_non_uuid(client, admin_pw):
    token = await _token(client)
    r = await client.get(
        "/api/v1/admin/voices/not-a-uuid/characters", headers=_auth(token)
    )
    assert r.status_code == 422


async def test_voice_characters_empty_for_unused_voice(client, db, admin_pw):
    from app.services.character import ledger

    other = await _bundle(db, "other", ko=VOICE_B)
    await ledger.create_character(
        db, name="다른 목소리", handle="voice-unused-other", voice_id=other.id
    )
    await db.commit()
    token = await _token(client)

    r = await client.get(
        f"/api/v1/admin/voices/{VOICE_A}/characters", headers=_auth(token)
    )

    assert r.status_code == 200, r.text
    assert r.json() == {"items": []}


async def test_voice_characters_lists_only_characters_using_that_voice(
    client, db, admin_pw
):
    from app.services.character import ledger

    shared = await _bundle(db, "shared", ko=VOICE_A)
    other = await _bundle(db, "other", ko=VOICE_B)
    first = await ledger.create_character(
        db, name="첫째", handle="voice-shared-1", voice_id=shared.id
    )
    await ledger.create_character(
        db, name="다른 목소리", handle="voice-other", voice_id=other.id
    )
    await ledger.create_character(db, name="묶음 없음", handle="voice-null")
    second = await ledger.create_character(
        db, name="둘째", handle="voice-shared-2", voice_id=shared.id
    )
    await db.commit()
    token = await _token(client)

    r = await client.get(
        f"/api/v1/admin/voices/{VOICE_A}/characters", headers=_auth(token)
    )

    assert r.status_code == 200, r.text
    assert r.json() == {
        "items": [
            {"id": first.id, "name": "첫째", "handle": "voice-shared-1"},
            {"id": second.id, "name": "둘째", "handle": "voice-shared-2"},
        ]
    }


async def test_voice_characters_sees_every_language_row_once(client, db, admin_pw):
    """en 행으로만 쓰는 캐릭터도 사용처다. 두 언어가 같은 Voice 여도 한 줄이다(retire 가드 fail-closed)."""
    from app.services.character import ledger

    en_only = await _bundle(db, "en-only", ko=VOICE_B, en=VOICE_A)
    both = await _bundle(db, "both", ko=VOICE_A, en=VOICE_A)
    first = await ledger.create_character(db, name="영어만", handle="voice-en", voice_id=en_only.id)
    second = await ledger.create_character(db, name="둘 다", handle="voice-both", voice_id=both.id)
    await db.commit()
    token = await _token(client)

    r = await client.get(
        f"/api/v1/admin/voices/{VOICE_A}/characters", headers=_auth(token)
    )

    assert [item["id"] for item in r.json()["items"]] == [first.id, second.id]


async def test_voice_characters_includes_inactive_characters(client, db, admin_pw):
    from app.services.character import ledger

    bundle = await _bundle(db, "a", ko=VOICE_A)
    active = await ledger.create_character(
        db,
        name="활성",
        handle="voice-active",
        voice_id=bundle.id,
        is_active=True,
    )
    inactive = await ledger.create_character(
        db,
        name="비활성",
        handle="voice-inactive",
        voice_id=bundle.id,
        is_active=False,
    )
    await db.commit()
    token = await _token(client)

    r = await client.get(
        f"/api/v1/admin/voices/{VOICE_A}/characters", headers=_auth(token)
    )

    assert r.status_code == 200, r.text
    assert [item["id"] for item in r.json()["items"]] == [active.id, inactive.id]


# ---------------- 캐릭터 음성 묶음 CRUD(character_voice, ADR-0025) ----------------
async def test_character_voice_crud_round_trip(client, db, admin_pw):
    token = await _token(client)

    created = await client.post(
        "/api/v1/admin/character-voices",
        headers=_auth(token),
        json={"name": "비비안", "languages": {"ko": VOICE_A}},
    )
    assert created.status_code == 201, created.text
    bundle_id = created.json()["id"]
    assert created.json() == {"id": bundle_id, "name": "비비안", "languages": {"ko": VOICE_A}}

    # 언어 행 upsert — 새 언어는 추가, 있는 언어는 교체.
    put_en = await client.put(
        f"/api/v1/admin/character-voices/{bundle_id}/languages/en",
        headers=_auth(token),
        json={"voiceId": VOICE_B},
    )
    assert put_en.status_code == 200, put_en.text
    assert put_en.json()["languages"] == {"en": VOICE_B, "ko": VOICE_A}
    put_ko = await client.put(
        f"/api/v1/admin/character-voices/{bundle_id}/languages/ko",
        headers=_auth(token),
        json={"voiceId": VOICE_B},
    )
    assert put_ko.json()["languages"] == {"en": VOICE_B, "ko": VOICE_B}

    renamed = await client.patch(
        f"/api/v1/admin/character-voices/{bundle_id}",
        headers=_auth(token),
        json={"name": "비비안 v2"},
    )
    assert renamed.status_code == 200 and renamed.json()["name"] == "비비안 v2"

    listed = await client.get("/api/v1/admin/character-voices", headers=_auth(token))
    assert listed.json() == {"items": [renamed.json()]}

    removed = await client.delete(
        f"/api/v1/admin/character-voices/{bundle_id}/languages/en", headers=_auth(token)
    )
    assert removed.status_code == 200 and removed.json()["languages"] == {"ko": VOICE_B}
    missing = await client.delete(
        f"/api/v1/admin/character-voices/{bundle_id}/languages/en", headers=_auth(token)
    )
    assert missing.status_code == 404

    deleted = await client.delete(
        f"/api/v1/admin/character-voices/{bundle_id}", headers=_auth(token)
    )
    assert deleted.status_code == 204
    assert (
        await client.get(f"/api/v1/admin/character-voices/{bundle_id}", headers=_auth(token))
    ).status_code == 404


@pytest.mark.parametrize("language", ["hi", "hi-IN", "fr"])
async def test_character_voice_accepts_valid_language_tags_without_an_allowlist(
    client, admin_pw, language
):
    # 실제 Voice를 조회하거나 발행하지 않는 인메모리 SQLite 계약 테스트입니다.
    from uuid import uuid4

    token = await _token(client)
    voice_id = str(uuid4())
    created = await client.post(
        "/api/v1/admin/character-voices", headers=_auth(token),
        json={"name": "언어 매핑 테스트", "languages": {language: voice_id}},
    )
    assert created.status_code == 201, created.text
    bundle_id = created.json()["id"]
    replacement_id = str(uuid4())
    updated = await client.put(
        f"/api/v1/admin/character-voices/{bundle_id}/languages/{language}",
        headers=_auth(token), json={"voiceId": replacement_id},
    )
    assert updated.status_code == 200
    assert updated.json()["languages"] == {language: replacement_id}
    listed = await client.get(f"/api/v1/admin/character-voices/{bundle_id}", headers=_auth(token))
    assert listed.json()["languages"] == {language: replacement_id}
    removed = await client.delete(
        f"/api/v1/admin/character-voices/{bundle_id}/languages/{language}", headers=_auth(token)
    )
    assert removed.status_code == 200 and removed.json()["languages"] == {}


async def test_character_voice_rejects_bad_language_tags(client, admin_pw):
    token = await _token(client)

    bad_create = await client.post(
        "/api/v1/admin/character-voices",
        headers=_auth(token),
        json={"name": "x", "languages": {"KO": VOICE_A}},
    )
    assert bad_create.status_code == 422
    created = await client.post(
        "/api/v1/admin/character-voices", headers=_auth(token), json={"name": "x"}
    )
    bundle_id = created.json()["id"]
    bad_put = await client.put(
        f"/api/v1/admin/character-voices/{bundle_id}/languages/ko-KR-x-toolong",
        headers=_auth(token),
        json={"voiceId": VOICE_A},
    )
    assert bad_put.status_code == 422


async def test_character_voice_in_use_cannot_be_deleted(client, db, admin_pw):
    from app.services.character import ledger

    bundle = await _bundle(db, "in-use", ko=VOICE_A)
    character = await ledger.create_character(db, name="사용 중", handle="voice-in-use", voice_id=bundle.id)
    await db.commit()
    token = await _token(client)

    r = await client.delete(f"/api/v1/admin/character-voices/{bundle.id}", headers=_auth(token))

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["characterIds"] == [character.id]


async def test_character_voice_id_on_character_must_point_at_a_bundle(client, db, admin_pw):
    token = await _token(client)

    created = await client.post(
        "/api/v1/admin/characters",
        headers=_auth(token),
        json={"name": "묶음 없음", "handle": "no-bundle", "voiceId": 999},
    )
    assert created.status_code == 422

    bundle = await _bundle(db, "b", ko=VOICE_A, en=VOICE_B)
    await db.commit()
    created = await client.post(
        "/api/v1/admin/characters",
        headers=_auth(token),
        json={"name": "묶음 있음", "handle": "with-bundle", "voiceId": bundle.id},
    )
    assert created.status_code == 201, created.text
    assert created.json()["voiceId"] == bundle.id
    assert created.json()["voice"] == {"id": bundle.id, "name": "b", "languages": {"en": VOICE_B, "ko": VOICE_A}}

    character_id = created.json()["id"]
    cleared = await client.patch(
        f"/api/v1/admin/characters/{character_id}",
        headers=_auth(token),
        json={"voiceId": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["voiceId"] is None and cleared.json()["voice"] is None


# ---------------- character-scoped media CRUD ----------------
async def test_upload_list_delete_scoped_to_character_and_category(client, admin_pw, s3_on):
    tok = await _token(client)

    up = await client.post("/api/v1/admin/characters/42/media", headers=_auth(tok),
                           data={"category": "shorts"},
                           files={"file": ("clip.mp4", b"\x00\x00fakevideo", "video/mp4")})
    assert up.status_code == 201
    body = up.json()
    assert body["character_id"] == 42 and body["category"] == "shorts"
    asset_id = body["asset_id"]
    assert body["key"].startswith("api-svc/characters/42/shorts/")

    # 캐릭터+카테고리 필터 목록
    lst = await client.get("/api/v1/admin/characters/42/media?category=shorts", headers=_auth(tok))
    assert lst.status_code == 200 and lst.json()["count"] == 1
    assert lst.json()["items"][0]["asset_id"] == asset_id

    # 다른 캐릭터엔 안 보임
    other = await client.get("/api/v1/admin/characters/99/media", headers=_auth(tok))
    assert other.json()["count"] == 0

    # 삭제
    dele = await client.delete(f"/api/v1/admin/characters/42/media/{asset_id}?category=shorts",
                               headers=_auth(tok))
    assert dele.status_code == 200 and dele.json()["deleted"] is True

    lst2 = await client.get("/api/v1/admin/characters/42/media", headers=_auth(tok))
    assert lst2.json()["count"] == 0


async def test_upload_rejects_invalid_category(client, admin_pw, s3_on):
    tok = await _token(client)
    r = await client.post("/api/v1/admin/characters/42/media", headers=_auth(tok),
                          data={"category": "bogus"},
                          files={"file": ("a.png", b"x", "image/png")})
    assert r.status_code == 422


async def test_upload_rejects_unsupported_type(client, admin_pw, s3_on):
    tok = await _token(client)
    r = await client.post("/api/v1/admin/characters/42/media", headers=_auth(tok),
                          data={"category": "gallery"},
                          files={"file": ("a.txt", b"x", "text/plain")})
    assert r.status_code == 415


async def test_media_503_when_storage_disabled(client, admin_pw, monkeypatch):
    monkeypatch.setattr("app.services.storage.s3_enabled", lambda: False)
    tok = await _token(client)
    r = await client.get("/api/v1/admin/characters/42/media", headers=_auth(tok))
    assert r.status_code == 503


# ---------------- catalog(chat/call) 영상 + 설명(DB 연동) ----------------
async def _seed_character(db):
    from app.models.character.character import Character
    char = Character(name="테스트캐릭터"); db.add(char); await db.flush()
    return char.id


async def test_catalog_upload_stores_description_and_triggers(client, db, admin_pw, s3_on):
    from sqlalchemy import func, select
    from app.models.character.character_video import CharacterVideo
    from app.models.character.character_video_trigger import CharacterVideoTrigger
    cid = await _seed_character(db)
    tok = await _token(client)

    up = await client.post(f"/api/v1/admin/characters/{cid}/media", headers=_auth(tok),
                           data={"category": "calls", "description": "밝게 인사하며 손 흔드는 영상",
                                 "trigger": "greeting, 인사, greeting", "emotion": "happy"},
                           files={"file": ("hi.mp4", b"\x00\x00vid", "video/mp4")})
    assert up.status_code == 201, up.text
    body = up.json()
    assert body["video_id"] is not None
    assert body["description"] == "밝게 인사하며 손 흔드는 영상"
    assert body["triggers"] == ["greeting", "인사"]  # 중복 제거

    # character_video + trigger 행 확인
    cv = await db.get(CharacterVideo, body["video_id"])
    assert cv is not None and cv.context == "calls" and cv.emotion == "happy"
    trigs = (await db.execute(
        select(CharacterVideoTrigger.value).where(
            CharacterVideoTrigger.character_video_id == cv.id))).scalars().all()
    assert sorted(trigs) == sorted(["greeting", "인사"])

    # 목록이 설명·트리거와 함께 반환
    lst = await client.get(f"/api/v1/admin/characters/{cid}/media?category=calls", headers=_auth(tok))
    item = lst.json()["items"][0]
    assert item["description"] == "밝게 인사하며 손 흔드는 영상"
    assert sorted(item["triggers"]) == sorted(["greeting", "인사"])

    # 삭제 시 character_video·trigger 모두 제거
    dele = await client.delete(
        f"/api/v1/admin/characters/{cid}/media/{body['asset_id']}?category=calls", headers=_auth(tok))
    assert dele.status_code == 200 and dele.json()["deleted"] is True
    assert await db.get(CharacterVideo, body["video_id"]) is None
    assert (await db.scalar(select(func.count()).select_from(CharacterVideoTrigger))) == 0


async def test_catalog_update_description_and_triggers(client, db, admin_pw, s3_on):
    from sqlalchemy import select
    from app.models.character.character_video_trigger import CharacterVideoTrigger
    cid = await _seed_character(db)
    tok = await _token(client)

    up = await client.post(f"/api/v1/admin/characters/{cid}/media", headers=_auth(tok),
                           data={"category": "calls", "description": "원래 설명", "trigger": "인사"},
                           files={"file": ("hi.mp4", b"vid", "video/mp4")})
    asset_id = up.json()["asset_id"]

    # 수정 (설명·트리거 전체 대체)
    patch = await client.patch(
        f"/api/v1/admin/characters/{cid}/media/{asset_id}?category=calls", headers=_auth(tok),
        json={"description": "수정된 설명", "triggers": ["greeting", "hello"], "emotion": "happy"})
    assert patch.status_code == 200, patch.text
    assert patch.json()["description"] == "수정된 설명"
    assert sorted(patch.json()["triggers"]) == ["greeting", "hello"]

    # DB 반영 확인 (트리거 교체됨)
    trigs = (await db.execute(select(CharacterVideoTrigger.value))).scalars().all()
    assert sorted(trigs) == ["greeting", "hello"]

    # 목록에도 반영
    lst = await client.get(f"/api/v1/admin/characters/{cid}/media?category=calls", headers=_auth(tok))
    item = lst.json()["items"][0]
    assert item["description"] == "수정된 설명"
    assert sorted(item["triggers"]) == ["greeting", "hello"]


async def test_update_rejects_noncatalog_category(client, db, admin_pw, s3_on):
    tok = await _token(client)
    r = await client.patch("/api/v1/admin/characters/42/media/whatever?category=gallery",
                           headers=_auth(tok), json={"description": "x", "triggers": []})
    assert r.status_code == 400


async def test_catalog_upload_unknown_character_404(client, db, admin_pw, s3_on):
    tok = await _token(client)
    r = await client.post("/api/v1/admin/characters/999999/media", headers=_auth(tok),
                          data={"category": "calls", "description": "x"},
                          files={"file": ("hi.mp4", b"vid", "video/mp4")})
    assert r.status_code == 404


# ---------------- profile → character_media (여러 장·순서) ----------------
async def test_profile_upload_creates_ordered_character_media(client, db, admin_pw, s3_on):
    from sqlalchemy import select
    from app.models.character.character_media import CharacterMedia
    cid = await _seed_character(db)
    tok = await _token(client)

    orders = []
    for i in range(3):
        up = await client.post(f"/api/v1/admin/characters/{cid}/media", headers=_auth(tok),
                               data={"category": "profile"},
                               files={"file": (f"p{i}.png", b"x" * (i + 1), "image/png")})
        assert up.status_code == 201, up.text
        orders.append(up.json()["content_order"])
    assert orders == [0, 1, 2]  # 업로드 순서대로 순번

    # 이미지 프로필은 usage_type=profile_photo로 저장된다.
    rows = (await db.execute(
        select(CharacterMedia.content_order).where(
            CharacterMedia.character_id == cid,
            CharacterMedia.usage_type == "profile_photo",
        ).order_by(CharacterMedia.content_order))).scalars().all()
    assert rows == [0, 1, 2]

    # 목록은 순서대로, usage_type도 함께 내려온다.
    lst = await client.get(f"/api/v1/admin/characters/{cid}/media?category=profile", headers=_auth(tok))
    assert lst.json()["count"] == 3
    assert [it["content_order"] for it in lst.json()["items"]] == [0, 1, 2]
    assert {it["usage_type"] for it in lst.json()["items"]} == {"profile_photo"}

    # 삭제 시 character_media 행도 제거
    aid = lst.json()["items"][0]["asset_id"]
    dele = await client.delete(f"/api/v1/admin/characters/{cid}/media/{aid}?category=profile", headers=_auth(tok))
    assert dele.json()["deleted"] is True
    lst2 = await client.get(f"/api/v1/admin/characters/{cid}/media?category=profile", headers=_auth(tok))
    assert lst2.json()["count"] == 2


async def test_profile_distinguishes_explore_video_and_photo_with_tags(client, db, admin_pw, s3_on):
    cid = await _seed_character(db)
    tok = await _token(client)

    # 영상 프로필 → explore_video로 유추, 태그 저장(정규화: 소문자·trim)
    vid = await client.post(f"/api/v1/admin/characters/{cid}/media", headers=_auth(tok),
                            data={"category": "profile", "tags": "Cute, Summer , cute"},
                            files={"file": ("intro.mp4", b"x" * 10, "video/mp4")})
    assert vid.status_code == 201, vid.text
    assert vid.json()["usage_type"] == "explore_video"
    assert vid.json()["tags"] == ["cute", "summer"]  # 소문자·중복 제거

    # 사진 프로필 → profile_photo로 유추
    pic = await client.post(f"/api/v1/admin/characters/{cid}/media", headers=_auth(tok),
                            data={"category": "profile"},
                            files={"file": ("face.png", b"x", "image/png")})
    assert pic.json()["usage_type"] == "profile_photo"

    # usage_type과 media 종류가 어긋나면 400
    bad = await client.post(f"/api/v1/admin/characters/{cid}/media", headers=_auth(tok),
                            data={"category": "profile", "usage_type": "explore_video"},
                            files={"file": ("face2.png", b"x", "image/png")})
    assert bad.status_code == 400, bad.text

    # 목록에 두 종류가 태그와 함께 내려온다.
    lst = await client.get(f"/api/v1/admin/characters/{cid}/media?category=profile", headers=_auth(tok))
    by_usage = {it["usage_type"]: it for it in lst.json()["items"]}
    assert set(by_usage) == {"explore_video", "profile_photo"}
    assert by_usage["explore_video"]["tags"] == ["cute", "summer"]


# ---------------- DB 뷰어 ----------------
async def test_db_viewer_tables_and_rows(client, db, admin_pw, s3_on):
    cid = await _seed_character(db)
    tok = await _token(client)
    tabs = await client.get("/api/v1/admin/db/tables", headers=_auth(tok))
    names = [t["name"] for t in tabs.json()["tables"]]
    assert "character" in names and "character_video" in names

    rows = await client.get("/api/v1/admin/db/tables/character", headers=_auth(tok))
    assert rows.status_code == 200
    assert "id" in rows.json()["columns"]
    assert rows.json()["total"] >= 1


async def test_db_viewer_unknown_table_404(client, admin_pw):
    tok = await _token(client)
    r = await client.get("/api/v1/admin/db/tables/no_such_table", headers=_auth(tok))
    assert r.status_code == 404


async def test_db_viewer_requires_admin(client, admin_pw):
    r = await client.get("/api/v1/admin/db/tables")
    assert r.status_code == 401


async def test_noncatalog_upload_does_not_touch_db(client, db, admin_pw, s3_on):
    from sqlalchemy import func, select
    from app.models.character.character_video import CharacterVideo
    tok = await _token(client)
    r = await client.post("/api/v1/admin/characters/42/media", headers=_auth(tok),
                          data={"category": "gallery", "description": "무시됨"},
                          files={"file": ("a.png", b"x", "image/png")})
    assert r.status_code == 201
    assert r.json()["video_id"] is None
    count = await db.scalar(select(func.count()).select_from(CharacterVideo))
    assert count == 0
