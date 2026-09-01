from types import SimpleNamespace

import pytest

from app.services.character import availability


def _chapter(number: int, **overrides):
    values = {
        "number": number,
        "chapter_slug": None,
        "title": f"{number}장",
        "goal": f"{number}장의 목표",
        "turn_limit": 15,
        "chat_chapter_revision": f"chapter-{number}-v1",
        "synced_at": object(),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_chat_ready_requires_exactly_three_complete_numbered_slots():
    chapters = [_chapter(3), _chapter(1), _chapter(2)]

    assert availability.is_chat_ready(chapters) is True


@pytest.mark.parametrize(
    "chapters",
    [
        [_chapter(1), _chapter(2)],
        [_chapter(1), _chapter(2), _chapter(2)],
        [_chapter(1), _chapter(2), _chapter(4)],
        [_chapter(1), _chapter(2), _chapter(3), _chapter(4)],
    ],
)
def test_chat_ready_rejects_missing_duplicate_or_extra_slots(chapters):
    assert availability.is_chat_ready(chapters) is False


@pytest.mark.parametrize(
    "field",
    ["title", "goal", "turn_limit", "chat_chapter_revision", "synced_at"],
)
def test_chat_ready_requires_every_synced_content_field(field):
    chapters = [_chapter(1), _chapter(2), _chapter(3, **{field: None})]

    assert availability.is_chat_ready(chapters) is False


def test_chat_ready_ignores_missing_duplicate_and_changed_slug_aliases():
    missing = [_chapter(1), _chapter(2), _chapter(3)]
    duplicate = [
        _chapter(1, chapter_slug="same"),
        _chapter(2, chapter_slug="same"),
        _chapter(3, chapter_slug="same"),
    ]
    changed = [
        _chapter(1, chapter_slug="new-1"),
        _chapter(2, chapter_slug=""),
        _chapter(3, chapter_slug="x" * 1000),
    ]

    assert availability.is_chat_ready(missing) is True
    assert availability.is_chat_ready(duplicate) is True
    assert availability.is_chat_ready(changed) is True
