from uuid import uuid4

import pytest

from app.services.character import ledger
from app.services.character.availability import is_chat_ready
from app.services.character.chapter_sync import (
    ChapterSyncError,
    apply_chapters,
    list_chapters,
    parse_chapters,
    sync_character_chapters,
)


ENTRY_STAGES = {1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}


def _payload(character_uid: str, chapter_uids: list[str]) -> dict:
    return {
        "characterUid": character_uid,
        "chapters": [
            {
                "chapterUid": chapter_uids[number - 1],
                "chapterSlug": f"chapter-{number}",
                "number": number,
                "title": f"{number}장",
                "goal": f"{number}장의 목표",
                "turnLimit": 15,
                "entryStage": ENTRY_STAGES[number],
                "chapterRevision": f"chapter-{number}-v1",
            }
            for number in (1, 2, 3)
        ],
    }


async def _character_and_payload(db):
    character = await ledger.create_character(db, name="테스트", handle="catalog-test")
    slots = await list_chapters(db, character.id)
    payload = _payload(
        str(character.character_uid), [str(slot.chapter_uid) for slot in slots]
    )
    return character, slots, payload


def test_parse_requires_exact_three_chapter_stage_chain():
    character_uid = str(uuid4())
    chapter_uids = [str(uuid4()) for _ in range(3)]
    payload = _payload(character_uid, chapter_uids)
    payload["chapters"][1]["entryStage"] = "STRANGER"

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "stage_mismatch"


def test_parse_rejects_duplicate_chapter_uids():
    duplicate_uid = str(uuid4())
    payload = _payload(
        str(uuid4()), [duplicate_uid, duplicate_uid, str(uuid4())]
    )

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "uid_mismatch"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("title", "t" * 201),
        ("chapterRevision", "r" * 201),
    ],
)
def test_parse_rejects_content_larger_than_database_columns(field, value):
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(3)])
    payload["chapters"][0][field] = value

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "stage_mismatch"


def test_parse_rejects_turn_limit_above_smallint_range():
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(3)])
    payload["chapters"][0]["turnLimit"] = 32768

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "stage_mismatch"


def test_parse_accepts_turn_limit_boundaries_and_nullable_revision():
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(3)])
    payload["chapters"][0]["turnLimit"] = 1
    payload["chapters"][1]["turnLimit"] = 32767
    payload["chapters"][2]["chapterRevision"] = None

    parsed = parse_chapters(payload)

    assert [chapter.turn_limit for chapter in parsed.chapters] == [1, 32767, 15]
    assert parsed.chapters[2].chat_chapter_revision is None


async def test_apply_preserves_slot_identity_and_updates_only_content(db):
    character, slots, payload = await _character_and_payload(db)
    before = [(slot.id, slot.chapter_uid) for slot in slots]

    result = await apply_chapters(
        db, character.id, str(character.character_uid), parse_chapters(payload)
    )

    after = await list_chapters(db, character.id)
    assert [(slot.id, slot.chapter_uid) for slot in after] == before
    assert [slot.title for slot in after] == ["1장", "2장", "3장"]
    assert result.synced == 3


async def test_sync_persists_non_authoritative_slug_variants_without_identity_changes(
    db,
):
    character, slots, payload = await _character_and_payload(db)
    before = [(slot.id, slot.chapter_uid) for slot in slots]
    variants = [
        ("missing", None, None),
        ("empty", "", ""),
        ("duplicate", "same-alias", "same-alias"),
        ("long", "character-" + "x" * 1000, "chapter-" + "x" * 1000),
        ("changed", "renamed-character", "renamed-chapter"),
    ]

    for mode, character_slug, chapter_slug in variants:
        if mode == "missing":
            payload.pop("characterSlug", None)
            for chapter in payload["chapters"]:
                chapter.pop("chapterSlug", None)
        else:
            payload["characterSlug"] = character_slug
            for chapter in payload["chapters"]:
                chapter["chapterSlug"] = chapter_slug

        synced = await sync_character_chapters(db, character, payload)
        await db.commit()
        for row in synced:
            await db.refresh(row)

        assert [(row.id, row.chapter_uid) for row in synced] == before
        assert [row.chapter_slug for row in synced] == [
            chapter_slug,
            chapter_slug,
            chapter_slug,
        ]
        assert is_chat_ready(synced) is True


@pytest.mark.parametrize("mismatch", ["character", "chapter"])
async def test_uid_mismatch_changes_no_chapter_content(db, mismatch):
    character, slots, payload = await _character_and_payload(db)
    if mismatch == "character":
        payload["characterUid"] = str(uuid4())
    else:
        payload["chapters"][1]["chapterUid"] = str(uuid4())

    with pytest.raises(ChapterSyncError) as error:
        await apply_chapters(
            db, character.id, str(character.character_uid), parse_chapters(payload)
        )

    assert error.value.code == "uid_mismatch"
    after = await list_chapters(db, character.id)
    assert [(slot.id, slot.chapter_uid) for slot in after] == [
        (slot.id, slot.chapter_uid) for slot in slots
    ]
    assert all(slot.title is None for slot in after)
