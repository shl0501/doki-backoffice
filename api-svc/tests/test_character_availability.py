from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services.character import availability


def _chapter(number: int, **overrides):
    free_chat = number >= 4
    values = {
        "character_id": 1,
        "chapter_uid": uuid4(),
        "number": number,
        "mode": "FREE_CHAT" if free_chat else "CHAPTER",
        "entry_stage": (
            "DATING"
            if free_chat
            else {1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}[number]
        ),
        "chapter_slug": None,
        "title": "영상통화" if free_chat else f"{number}장",
        "goal": "자유롭게 통화한다" if free_chat else f"{number}장의 목표",
        "turn_limit": None if free_chat else 15,
        "chat_chapter_revision": f"chapter-{number}-v1",
        "synced_at": object(),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_chat_ready_requires_three_chapters_and_free_chat():
    chapters = [_chapter(4), _chapter(3), _chapter(1), _chapter(2)]

    assert availability.is_chat_ready(chapters) is True


@pytest.mark.parametrize(
    "chapters",
    [
        [_chapter(1), _chapter(2), _chapter(3)],
        [_chapter(1), _chapter(2), _chapter(2)],
        [_chapter(1), _chapter(2), _chapter(4)],
        [_chapter(1), _chapter(2), _chapter(3), _chapter(5)],
        [_chapter(1), _chapter(2, turn_limit=None), _chapter(3), _chapter(4)],
        [_chapter(1), _chapter(2), _chapter(3), _chapter(4, mode="CHAPTER")],
        [_chapter(1), _chapter(2), _chapter(3), _chapter(4, entry_stage="FLIRTING")],
        [_chapter(1), _chapter(2), _chapter(3), _chapter(4, turn_limit=10)],
    ],
)
def test_chat_ready_rejects_missing_duplicate_or_extra_slots(chapters):
    assert availability.is_chat_ready(chapters) is False


@pytest.mark.parametrize(
    "field",
    ["title", "goal", "chat_chapter_revision", "synced_at"],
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
        ("chat_chapter_revision", ""),
        ("chat_chapter_revision", "   "),
    ],
)
def test_chat_ready_rejects_blank_synced_text(field, value):
    chapters = [_chapter(1), _chapter(2), _chapter(3), _chapter(4, **{field: value})]

    assert availability.is_chat_ready(chapters) is False


@pytest.mark.parametrize("turn_limit", [0, -1, True])
def test_chat_ready_requires_positive_integer_chapter_turn_limit(turn_limit):
    chapters = [
        _chapter(1),
        _chapter(2, turn_limit=turn_limit),
        _chapter(3),
        _chapter(4),
    ]

    assert availability.is_chat_ready(chapters) is False


def test_chat_ready_ignores_missing_duplicate_and_changed_slug_aliases():
    missing = [_chapter(1), _chapter(2), _chapter(3), _chapter(4)]
    duplicate = [
        _chapter(1, chapter_slug="same"),
        _chapter(2, chapter_slug="same"),
        _chapter(3, chapter_slug="same"),
        _chapter(4, chapter_slug="same"),
    ]
    changed = [
        _chapter(1, chapter_slug="new-1"),
        _chapter(2, chapter_slug=""),
        _chapter(3, chapter_slug="x" * 1000),
        _chapter(4, chapter_slug="new-4"),
    ]

    assert availability.is_chat_ready(missing) is True
    assert availability.is_chat_ready(duplicate) is True
    assert availability.is_chat_ready(changed) is True


def test_chat_ready_accepts_multiple_consecutive_free_chats():
    chapters = [_chapter(number) for number in range(1, 6)]

    assert availability.is_chat_ready(chapters) is True
