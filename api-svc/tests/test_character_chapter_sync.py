from uuid import uuid4

import pytest

from app.services.character import ledger
from app.services.character.chapter_sync import (
    ChapterSyncError,
    apply_chapters,
    list_chapters,
    parse_chapters,
    sync_character_chapters,
)


ENTRY_STAGES = {1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}


def _payload(character_uid: str, chapter_uids: list[str]) -> dict:
    chapters = []
    for number, chapter_uid in enumerate(chapter_uids, start=1):
        free_chat = number >= 4
        chapters.append(
            {
                "chapterUid": chapter_uid,
                "chapterSlug": f"chapter-{number}",
                "number": number,
                "title": "영상통화" if free_chat else f"{number}장",
                "goal": "자유롭게 통화한다" if free_chat else f"{number}장의 목표",
                "turnLimit": None if free_chat else 15,
                "entryStage": "DATING" if free_chat else ENTRY_STAGES[number],
                "chapterRevision": f"chapter-{number}-v1",
                "mode": "FREE_CHAT" if free_chat else "CHAPTER",
            }
        )
    return {
        "characterUid": character_uid,
        "chapters": chapters,
    }


async def _character_and_payload(db):
    character = await ledger.create_character(db, name="테스트", handle="catalog-test")
    slots = await list_chapters(db, character.id)
    payload = _payload(
        str(character.character_uid), [str(slot.chapter_uid) for slot in slots]
    )
    return character, slots, payload


def test_parse_accepts_any_authored_stage_chain():
    """번호와 진입 단계의 짝은 편집 내용이다 — 우리가 표로 강제하지 않는다.

    강제하면 편성을 바꿀 때마다 백오피스를 배포해야 하고, 그 표의 정본은 chat-svc 가
    발행한 콘텐츠지 이 검증기가 아니다.
    """

    character_uid = str(uuid4())
    chapter_uids = [str(uuid4()) for _ in range(4)]
    payload = _payload(character_uid, chapter_uids)
    payload["chapters"][1]["entryStage"] = "STRANGER"

    parsed = parse_chapters(payload)

    assert [chapter.entry_stage for chapter in parsed.chapters][:2] == [
        "STRANGER",
        "STRANGER",
    ]


def test_parse_rejects_an_unknown_entry_stage():
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(4)])
    payload["chapters"][0]["entryStage"] = "NOT_A_STAGE"

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "stage_mismatch"


def test_parse_rejects_duplicate_chapter_uids():
    duplicate_uid = str(uuid4())
    payload = _payload(
        str(uuid4()), [duplicate_uid, duplicate_uid, str(uuid4()), str(uuid4())]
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
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(4)])
    payload["chapters"][0][field] = value

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "stage_mismatch"


def test_parse_rejects_turn_limit_above_smallint_range():
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(4)])
    payload["chapters"][0]["turnLimit"] = 32768

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "stage_mismatch"


def test_parse_accepts_turn_limit_boundaries():
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(4)])
    payload["chapters"][0]["turnLimit"] = 1
    payload["chapters"][1]["turnLimit"] = 32767

    parsed = parse_chapters(payload)

    assert [chapter.turn_limit for chapter in parsed.chapters] == [1, 32767, 15, None]


@pytest.mark.parametrize("revision", [None, "", "   "])
def test_parse_rejects_null_or_blank_chapter_revision(revision):
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(4)])
    payload["chapters"][3]["chapterRevision"] = revision

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "stage_mismatch"


def test_parse_rejects_missing_chapter_revision():
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(4)])
    payload["chapters"][3].pop("chapterRevision")

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "stage_mismatch"


@pytest.mark.parametrize("count", [4, 5])
def test_parse_accepts_three_chapters_and_one_or_more_free_chats(count):
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(count)])

    parsed = parse_chapters(payload)

    assert [chapter.number for chapter in parsed.chapters] == list(range(1, count + 1))
    assert [chapter.mode for chapter in parsed.chapters] == [
        "CHAPTER",
        "CHAPTER",
        "CHAPTER",
        *(["FREE_CHAT"] * (count - 3)),
    ]


def test_parse_accepts_a_catalog_without_free_chat():
    """자유 통화가 있는지, 게이트 챕터가 몇 개인지는 캐릭터마다 다르다."""

    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(3)])

    parsed = parse_chapters(payload)

    assert [chapter.number for chapter in parsed.chapters] == [1, 2, 3]
    assert all(chapter.turn_limit is not None for chapter in parsed.chapters)


def test_parse_rejects_an_empty_catalog():
    payload = _payload(str(uuid4()), [])

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "uid_mismatch"


@pytest.mark.parametrize(
    ("case", "field", "value", "code"),
    [
        ("free_chat_wrong_mode", "mode", "CHAPTER", "stage_mismatch"),
        ("free_chat_turn_limit_present", "turnLimit", 10, "stage_mismatch"),
    ],
)
def test_parse_rejects_invalid_free_chat_contract(case, field, value, code):
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(4)])
    payload["chapters"][3][field] = value

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == code, case


def test_parse_rejects_free_chat_number_gap():
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(5)])
    payload["chapters"][4]["number"] = 6

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "uid_mismatch"


def test_parse_rejects_duplicate_uid_across_modes():
    payload = _payload(str(uuid4()), [str(uuid4()) for _ in range(4)])
    payload["chapters"][3]["chapterUid"] = payload["chapters"][0]["chapterUid"]

    with pytest.raises(ChapterSyncError) as error:
        parse_chapters(payload)

    assert error.value.code == "uid_mismatch"


async def test_apply_preserves_slot_identity_and_updates_only_content(db):
    character, slots, payload = await _character_and_payload(db)
    before = [(slot.id, slot.chapter_uid) for slot in slots]

    result = await apply_chapters(
        db, character.id, str(character.character_uid), parse_chapters(payload)
    )

    after = await list_chapters(db, character.id)
    assert [(slot.id, slot.chapter_uid) for slot in after] == before
    assert [slot.title for slot in after] == ["1장", "2장", "3장", "영상통화"]
    assert result.synced == 4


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
            chapter_slug,
        ]
        assert all(row.synced_at is not None for row in synced)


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
