from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services.character import availability


def _chapter(number: int, **overrides):
    free_chat = number >= 4
    values = {
        "character_id": 1,
        "stage_uid": uuid4(),
        "stage_no": number,
        "mode": "FREE_CHAT" if free_chat else "MISSION",
        "entry_relationship_stage": (
            "DATING"
            if free_chat
            else {1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}[number]
        ),
        "stage_slug": None,
        "title": "영상통화" if free_chat else f"{number}장",
        "goal": "자유롭게 통화한다" if free_chat else f"{number}장의 목표",
        "turn_limit": None if free_chat else 15,
        "chat_content_revision": f"chapter-{number}-v1",
        "synced_at": object(),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _catalog(character_uid, chapters):
    return {
        "characterUid": str(character_uid),
        "chapters": [
            {
                "chapterUid": str(chapter.stage_uid),
                "chapterSlug": chapter.stage_slug,
                "number": chapter.stage_no,
                "title": chapter.title,
                "goal": chapter.goal,
                "turnLimit": chapter.turn_limit,
                "entryStage": chapter.entry_relationship_stage,
                "chapterRevision": chapter.chat_content_revision,
                "mode": "CHAPTER" if chapter.mode == "MISSION" else chapter.mode,
            }
            for chapter in chapters
        ],
    }


def test_chat_ready_uses_synced_catalog_content_not_a_fixed_layout():
    three_authored_chapters = [
        _chapter(3, entry_relationship_stage="DATING"),
        _chapter(1),
        _chapter(2, entry_relationship_stage="STRANGER"),
    ]
    five_authored_chapters = [_chapter(number) for number in range(1, 6)]

    assert availability.is_chat_ready(three_authored_chapters) is True
    assert availability.is_chat_ready(five_authored_chapters) is True


def test_chat_ready_rejects_an_empty_catalog_copy():
    assert availability.is_chat_ready([]) is False


@pytest.mark.parametrize(
    "field",
    ["title", "goal", "chat_content_revision", "synced_at"],
)
def test_chat_ready_requires_every_synced_content_field(field):
    chapters = [_chapter(1), _chapter(2), _chapter(3), _chapter(4, **{field: None})]

    assert availability.is_chat_ready(chapters) is False


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("title", ""),
        ("title", "   "),
        ("goal", ""),
        ("goal", "   "),
        ("chat_content_revision", ""),
        ("chat_content_revision", "   "),
    ],
)
def test_chat_ready_rejects_blank_synced_text(field, value):
    chapters = [_chapter(1), _chapter(2), _chapter(3), _chapter(4, **{field: value})]

    assert availability.is_chat_ready(chapters) is False


def test_chat_ready_ignores_missing_duplicate_and_changed_slug_aliases():
    missing = [_chapter(1), _chapter(2), _chapter(3), _chapter(4)]
    duplicate = [
        _chapter(1, stage_slug="same"),
        _chapter(2, stage_slug="same"),
        _chapter(3, stage_slug="same"),
        _chapter(4, stage_slug="same"),
    ]
    changed = [
        _chapter(1, stage_slug="new-1"),
        _chapter(2, stage_slug=""),
        _chapter(3, stage_slug="x" * 1000),
        _chapter(4, stage_slug="new-4"),
    ]

    assert availability.is_chat_ready(missing) is True
    assert availability.is_chat_ready(duplicate) is True
    assert availability.is_chat_ready(changed) is True


def test_chat_ready_accepts_multiple_consecutive_free_chats():
    chapters = [_chapter(number) for number in range(1, 6)]

    assert availability.is_chat_ready(chapters) is True


@pytest.mark.parametrize(
    "mismatch", ["character_uid", "stage_uid", "layout", "revision", "content"]
)
def test_current_catalog_readiness_requires_matching_identity_layout_and_revision(
    mismatch,
):
    character_uid = uuid4()
    chapters = [_chapter(number) for number in range(1, 5)]
    catalog = deepcopy(_catalog(character_uid, chapters))
    if mismatch == "character_uid":
        catalog["characterUid"] = str(uuid4())
    elif mismatch == "stage_uid":
        catalog["chapters"][0]["chapterUid"] = str(uuid4())
    elif mismatch == "layout":
        catalog["chapters"].pop()
    elif mismatch == "revision":
        catalog["chapters"][0]["chapterRevision"] = "chapter-1-v2"
    else:
        catalog["chapters"][0]["title"] = "같은 리비전의 다른 내용"

    assert (
        availability.is_current_catalog_ready(character_uid, chapters, catalog)
        is False
    )


def test_current_catalog_readiness_accepts_matching_variable_layout():
    character_uid = uuid4()
    chapters = [
        _chapter(1),
        _chapter(2, entry_relationship_stage="DATING"),
        _chapter(3, mode="FREE_CHAT", entry_relationship_stage="DATING", turn_limit=None),
    ]

    assert availability.is_current_catalog_ready(
        character_uid, chapters, _catalog(character_uid, chapters)
    ) is True


async def test_chat_allowed_reads_the_explicit_platform_flag(db):
    from app.services.character import ledger

    character = await ledger.create_character(
        db, name="채팅 플래그", handle="chat-allowed-flag"
    )

    assert await availability.chat_allowed(db, character.id) is False
    character.chat_enabled = True
    await db.flush()
    assert await availability.chat_allowed(db, character.id) is True
    assert await availability.chat_allowed(db, character.id + 9999) is False
