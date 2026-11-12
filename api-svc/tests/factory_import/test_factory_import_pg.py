"""넣기 서비스 — 실제 PostgreSQL(api-svc·chat-svc 마이그레이션을 올린 일회용 DB)에서 확인한다.

  FACTORY_IMPORT_TEST_API_DSN=postgresql+asyncpg://.../api
  FACTORY_IMPORT_TEST_CHAT_DSN=postgresql+asyncpg://.../chat

두 값이 없으면 건너뛴다. api DB 에는 시드 캐릭터가, chat DB 에는 발행본(head)이 있어야 한다.
S3 는 가짜로 바꾼다.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings
from app.services.factory_import import db, service, storage
from app.services.factory_import.errors import Conflict, FactoryImportError

API_DSN = os.environ.get("FACTORY_IMPORT_TEST_API_DSN")
CHAT_DSN = os.environ.get("FACTORY_IMPORT_TEST_CHAT_DSN")
pytestmark = pytest.mark.skipif(not (API_DSN and CHAT_DSN), reason="일회용 PostgreSQL DSN 이 없다")

TESTER = 1


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@pytest.fixture
async def engines(monkeypatch):
    api = create_async_engine(API_DSN)
    chat = create_async_engine(CHAT_DSN)
    db.use_engines(api, chat)
    monkeypatch.setattr(get_settings(), "factory_import_segments_wait_seconds", 0.0)
    monkeypatch.setattr(get_settings(), "factory_import_public_api_base_url", "")
    async with api.begin() as conn:
        await conn.execute(
            sa.text("UPDATE app_config SET value = :v WHERE key = 'content.segments'"),
            {"v": json.dumps({"preview_member_ids": [99], "pilot_member_ids": [TESTER], "characters": {"1": "new"}})},
        )
    yield api, chat
    await db.dispose()


@pytest.fixture
def fake_s3(monkeypatch):
    deleted: list[str] = []
    monkeypatch.setattr(storage, "missing_objects", lambda keys: [])
    monkeypatch.setattr(storage, "delete_objects", lambda keys: deleted.extend(keys) or len(keys))
    return deleted


async def _membership(chat) -> tuple[str, set, set]:
    async with chat.connect() as conn:
        head = (await conn.execute(sa.text("SELECT release_id FROM content.content_release_head"))).scalar_one()
        chars = {
            tuple(r)
            for r in await conn.execute(
                sa.text(
                    "SELECT character_uid::text, locale, character_version_id FROM content.release_characters "
                    "WHERE release_id = :r"
                ),
                {"r": head},
            )
        }
        chaps = {
            tuple(r)
            for r in await conn.execute(
                sa.text(
                    "SELECT chapter_uid::text, locale, chapter_version_id FROM content.release_chapters "
                    "WHERE release_id = :r"
                ),
                {"r": head},
            )
        }
    return head, chars, chaps


async def _payload(tag: str) -> dict:
    uid = str(uuid.uuid4())
    handle = f"cf-test-{tag}-{uid[:8]}"
    counts = {
        "character_voice": 1, "character_voice_language": 1, "character": 1, "character_stage": 2,
        "character_profile_card": 1, "media": 3, "file_store": 3, "character_media": 2,
        "character_clip": 1, "character_clip_slot": 1, "character_clip_trigger": 1, "character_video": 1,
    }
    ids = await service.reserve(counts)
    cid = ids["character"][0]
    voice = ids["character_voice"][0]
    s1, s2 = ids["character_stage"]
    m_photo, m_explore, m_clip = ids["media"]
    planned = storage.plan_uploads(
        cid,
        [
            {"ref": "hero", "kind": "profile_photo", "ext": "png", "contentType": "image/png"},
            {"ref": "intro", "kind": "explore_video", "ext": "mp4", "contentType": "video/mp4"},
            {"ref": "idle", "kind": "call_clip", "ext": "mp4", "contentType": "video/mp4"},
        ],
    )
    key = {p["ref"]: p["key"] for p in planned}
    assert key["hero"].startswith(f"api-svc/public/characters/{cid}/")
    assert key["idle"].startswith(f"api-svc/protected/characters/{cid}/")
    stage_uids = [str(uuid.uuid4()), str(uuid.uuid4())]
    tables = {
        "character_voice": {"columns": ["id", "name"], "rows": [[voice, handle]]},
        "character_voice_language": {
            "columns": ["id", "character_voice_id", "language", "voice_id"],
            "rows": [[ids["character_voice_language"][0], voice, "ko", "105badef-01c2-43d8-a840-65682b91c911"]],
        },
        "character": {
            "columns": ["id", "character_uid", "handle", "name", "gender", "age", "audience_rating",
                        "voice_id", "call_enabled", "chat_enabled", "is_active", "not_in_schema"],
            "rows": [[cid, uid, handle, "시험 캐릭터", "여성", "24", "ALL", voice, True, True, False, "x"]],
        },
        "character_profile_card": {
            "columns": ["id", "character_id", "locale", "name", "updated_at"],
            "rows": [[ids["character_profile_card"][0], cid, "ko", "시험 캐릭터", "2026-11-12T00:00:00+09:00"]],
        },
        "character_stage": {
            "columns": ["id", "stage_uid", "character_id", "stage_no", "mode", "entry_relationship_stage",
                        "title", "goal", "turn_limit", "chat_content_revision", "synced_at"],
            "rows": [
                [s1, stage_uids[0], cid, 1, "MISSION", "STRANGER", "만남", "알아 간다", 10, "rev-1", "2026-11-12T00:00:00Z"],
                [s2, stage_uids[1], cid, 2, "FREE_CHAT", "DATING", "통화", "자유 대화", None, "rev-2", "2026-11-12T00:00:00Z"],
            ],
        },
        "media": {
            "columns": ["id", "media_type", "status"],
            "rows": [[m_photo, "image", "ready"], [m_explore, "video", "ready"], [m_clip, "video", "ready"]],
        },
        "file_store": {
            "columns": ["id", "media_id", "variant_type", "key", "source_ref", "size_byte"],
            "rows": [
                [ids["file_store"][0], m_photo, "original", key["hero"], key["hero"], 10],
                [ids["file_store"][1], m_explore, "original", key["intro"], key["intro"], 20],
                [ids["file_store"][2], m_clip, "original", key["idle"], key["idle"], 30],
            ],
        },
        "character_media": {
            "columns": ["id", "character_id", "media_id", "usage_type", "content_order", "character_stage_id"],
            "rows": [
                [ids["character_media"][0], cid, m_photo, "profile_photo", 0, None],
                [ids["character_media"][1], cid, m_explore, "explore_video", 0, None],
            ],
        },
        "character_clip": {
            "columns": ["id", "character_stage_id", "media_id", "clip_key", "generation", "mood", "status",
                        "access_tier", "audience_rating"],
            "rows": [[ids["character_clip"][0], s1, m_clip, "idle_calm", "f1", "calm", "live", "free", "ALL"]],
        },
        "character_clip_slot": {
            "columns": ["id", "clip_id", "play_type", "is_active"],
            "rows": [[ids["character_clip_slot"][0], ids["character_clip"][0], "idle", True]],
        },
        "character_clip_trigger": {
            "columns": ["id", "clip_id", "value"],
            "rows": [[ids["character_clip_trigger"][0], ids["character_clip"][0], "인사"]],
        },
        "character_video": {
            "columns": ["id", "character_id", "media_id", "context", "play_type", "is_active"],
            "rows": [[ids["character_video"][0], cid, m_clip, "call", "idle", True]],
        },
    }
    chat = {
        "characterVersions": [
            {"characterUid": uid, "revision": f"{handle}-r1", "slug": handle, "name": "시험 캐릭터",
             "tagline": "한 줄", "displayOrder": 900, "persona": {"schemaVersion": "test"}, "payloadHash": _h(handle)}
        ],
        "chapterVersions": [
            {"chapterUid": stage_uids[i], "revision": f"{handle}-c{i}", "sourceChapterRevision": f"src-{i}",
             "slug": None, "number": i + 1, "title": f"챕터 {i}", "goal": "목표", "turnLimit": 10 if i == 0 else None,
             "entryStage": "STRANGER" if i == 0 else "DATING", "kernelReady": True, "payload": {"n": i},
             "payloadHash": _h(f"{handle}-c{i}")}
            for i in range(2)
        ],
        "generationProfiles": [{"revision": f"{handle}-g", "payload": {"g": 1}, "payloadHash": _h(f"{handle}-g")}],
        "releaseCharacters": [
            {"characterUid": uid, "locale": "ko", "characterRevision": f"{handle}-r1", "displayOrder": 900}
        ],
        "releaseChapters": [
            {"characterUid": uid, "chapterUid": stage_uids[i], "locale": "ko", "chapterRevision": f"{handle}-c{i}",
             "generationProfileRevision": f"{handle}-g", "number": i + 1}
            for i in range(2)
        ],
    }
    return {
        "characterUid": uid,
        "handle": handle,
        "api": {"tables": tables},
        "chat": chat,
        "enable": {"chat": True, "call": True},
        "expiresAt": "2026-11-12T13:00:00+09:00",
    }


async def _segments(api) -> dict:
    async with api.connect() as conn:
        raw = (await conn.execute(sa.text("SELECT value FROM app_config WHERE key = 'content.segments'"))).scalar_one()
    return json.loads(raw)


async def test_import_then_remove_leaves_other_content_untouched(engines, fake_s3):
    api, chat = engines
    head0, chars0, chaps0 = await _membership(chat)
    payload = await _payload("full")

    result = await service.import_character(payload)
    cid = result["characterId"]
    assert result["status"] == "PUBLISHED"
    assert any("not_in_schema" in w for w in result["warnings"])

    async with api.connect() as conn:
        row = (
            await conn.execute(
                sa.text("SELECT is_active, chat_enabled, call_enabled, voice_id FROM character WHERE id = :id"),
                {"id": cid},
            )
        ).one()
        assert tuple(row[:3]) == (True, True, True)
        triggers = (
            await conn.execute(
                sa.text("SELECT count(*) FROM character_clip_trigger t JOIN character_clip c ON c.id = t.clip_id "
                        "JOIN character_stage s ON s.id = c.character_stage_id WHERE s.character_id = :id"),
                {"id": cid},
            )
        ).scalar_one()
        assert triggers == 1
    seg = await _segments(api)
    assert seg["characters"][str(cid)] == "pilot" and seg["characters"]["1"] == "new"

    head1, chars1, chaps1 = await _membership(chat)
    assert head1 != head0 and head1 == result["releaseId"]
    assert {r for r in chars1 if r[0] != payload["characterUid"]} == chars0
    assert {r for r in chaps1 if r[0] not in {c["chapterUid"] for c in payload["chat"]["releaseChapters"]}} == chaps0
    assert len(chars1) == len(chars0) + 1 and len(chaps1) == len(chaps0) + 2

    listed = await service.list_imported()
    assert any(c["characterId"] == cid and c["status"] == "PUBLISHED" for c in listed)

    removed = await service.remove_character(cid)
    assert removed["deleted"]["character"] == 1 and removed["deleted"]["media"] == 3
    assert sorted(fake_s3) == sorted(r[3] for r in payload["api"]["tables"]["file_store"]["rows"])
    head2, chars2, chaps2 = await _membership(chat)
    assert chars2 == chars0 and chaps2 == chaps0 and head2 != head1
    async with api.connect() as conn:
        left = (
            await conn.execute(
                sa.text("SELECT (SELECT count(*) FROM character WHERE id = :id), "
                        "(SELECT count(*) FROM media WHERE id = ANY(:m)), "
                        "(SELECT count(*) FROM character_voice WHERE name = :h)"),
                {"id": cid, "m": [r[0] for r in payload["api"]["tables"]["media"]["rows"]], "h": payload["handle"]},
            )
        ).one()
        assert tuple(left) == (0, 0, 0)
    seg = await _segments(api)
    assert str(cid) not in seg["characters"] and seg["characters"]["1"] == "new"
    assert all(c["characterId"] != cid for c in await service.list_imported())


async def test_rejects_rows_of_another_character(engines, fake_s3):
    payload = await _payload("scope")
    payload["api"]["tables"]["character_media"]["rows"][0][1] = 1  # 시드 캐릭터 1 의 행
    with pytest.raises(FactoryImportError, match="이번 캐릭터"):
        await service.import_character(payload)
    payload = await _payload("table")
    payload["api"]["tables"]["member"] = {"columns": ["id"], "rows": [[1]]}
    with pytest.raises(FactoryImportError, match="받지 않는 표"):
        await service.import_character(payload)


async def test_chat_failure_rolls_back_api_rows_and_segment(engines, fake_s3):
    api, chat = engines
    head0, chars0, _ = await _membership(chat)
    async with chat.connect() as conn:
        foreign_chapter = (await conn.execute(sa.text("SELECT chapter_uid::text FROM content.chapters LIMIT 1"))).scalar_one()
    payload = await _payload("rollback")
    payload["chat"]["chapterVersions"][0]["chapterUid"] = foreign_chapter
    payload["chat"]["releaseChapters"][0]["chapterUid"] = foreign_chapter
    cid = payload["api"]["tables"]["character"]["rows"][0][0]
    with pytest.raises(Conflict, match="다른 캐릭터"):
        await service.import_character(payload)
    async with api.connect() as conn:
        assert (await conn.execute(sa.text("SELECT count(*) FROM character WHERE id = :id"), {"id": cid})).scalar_one() == 0
    assert str(cid) not in (await _segments(api))["characters"]
    head1, chars1, _ = await _membership(chat)
    assert head1 == head0 and chars1 == chars0


async def test_remove_refuses_characters_not_imported_here(engines, fake_s3):
    with pytest.raises(FactoryImportError, match="이 서비스가 넣은"):
        await service.remove_character(1)
from tests.factory_import.test_factory_import_voice import FISH, fake  # noqa: E402,F401


async def test_import_publishes_fish_voice_and_links_character(engines, fake_s3, fake):
    api, _chat = engines
    payload = await _payload("voice")
    tables = payload["api"]["tables"]
    tables.pop("character_voice")
    tables.pop("character_voice_language")
    ch = tables["character"]
    ch["rows"][0][ch["columns"].index("voice_id")] = None
    payload["voice"] = {"fishReferenceId": FISH, "displayName": "시험 목소리"}

    result = await service.import_character(payload)
    cid, voice = result["characterId"], result["voice"]
    assert voice["created"] is True and voice["voiceId"] in fake.voices
    async with api.connect() as conn:
        row = (
            await conn.execute(
                sa.text(
                    "SELECT l.language, l.voice_id::text FROM character c "
                    "JOIN character_voice_language l ON l.character_voice_id = c.voice_id WHERE c.id = :id"
                ),
                {"id": cid},
            )
        ).one()
    assert tuple(row) == ("ko", voice["voiceId"])
    assert (await service.list_imported())[-1]["voice"]["voiceId"] == voice["voiceId"]

    removed = await service.remove_character(cid)
    assert removed["voice"]["removed"] is True and fake.voices == {}
    async with api.connect() as conn:
        left = (
            await conn.execute(sa.text("SELECT count(*) FROM character_voice WHERE name = :h"), {"h": payload["handle"]})
        ).scalar_one()
    assert left == 0


async def test_failed_import_unpublishes_new_voice(engines, fake_s3, fake):
    payload = await _payload("voicefail")
    payload["voice"] = {"fishReferenceId": FISH}
    with pytest.raises(FactoryImportError, match="음성 묶음 행"):
        await service.import_character(payload)
    assert fake.voices == {}

    payload = await _payload("voicerollback")
    tables = payload["api"]["tables"]
    tables.pop("character_voice")
    tables.pop("character_voice_language")
    ch = tables["character"]
    ch["rows"][0][ch["columns"].index("voice_id")] = None
    payload["voice"] = {"fishReferenceId": FISH}
    payload["chat"]["chapterVersions"][0]["chapterUid"] = str(uuid.uuid4())
    with pytest.raises(FactoryImportError):
        await service.import_character(payload)
    assert fake.voices == {}
    async with engines[0].connect() as conn:
        assert (
            await conn.execute(sa.text("SELECT count(*) FROM character WHERE handle = :h"), {"h": payload["handle"]})
        ).scalar_one() == 0

