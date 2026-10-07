"""Per-language default emotion definitions: complete, in the Voice's language, Fish tags only."""

import pytest

from app.domain.voice.emotion_defaults import (
    DEFINITION_LANGUAGES,
    FISH_TAGS,
    default_emotion_definition,
    default_emotion_definitions,
)
from app.domain.voice.emotion_map import EMOTION_IDS, LAB_CUES

FIELDS = ("display_name", "voice_description", "labels", "best_for", "avoid_for", "default_cues")


def test_the_table_covers_ko_en_ja_hi() -> None:
    assert DEFINITION_LANGUAGES == ("ko", "en", "ja", "hi")


def test_hindi_definitions_use_devanagari_and_keep_shared_fish_tags() -> None:
    for emotion, definition in default_emotion_definitions("hi").items():
        english = default_emotion_definition("en", emotion)
        assert english is not None
        for field in ("display_name", "voice_description", "best_for", "avoid_for"):
            texts = (
                definition[field] if isinstance(definition[field], list) else [definition[field]]
            )
            assert all(any("\u0900" <= char <= "\u097f" for char in text) for text in texts)
        assert definition["labels"] == english["labels"]
        assert definition["default_cues"] == english["default_cues"]


@pytest.mark.parametrize("language", DEFINITION_LANGUAGES)
def test_every_emotion_has_a_complete_definition(language: str) -> None:
    definitions = default_emotion_definitions(language)
    assert list(definitions) == EMOTION_IDS
    for emotion, definition in definitions.items():
        assert tuple(definition) == FIELDS, emotion
        for field in FIELDS:
            assert definition[field], (language, emotion, field)


@pytest.mark.parametrize("language", DEFINITION_LANGUAGES)
def test_labels_and_cues_are_fish_tags_and_cues_are_lab_cues(language: str) -> None:
    for emotion, definition in default_emotion_definitions(language).items():
        # "neutral" is the lab's axis name, not a Fish tag — every other label must be one.
        assert set(definition["labels"]) - {"neutral"} <= FISH_TAGS, emotion
        assert set(definition["default_cues"]) <= FISH_TAGS and set(
            definition["default_cues"]
        ) <= set(LAB_CUES), emotion


def test_texts_differ_per_language_while_tags_are_shared() -> None:
    ko, en, ja = (default_emotion_definition(tag, "happy") for tag in ("ko", "en", "ja"))
    assert ko is not None and en is not None and ja is not None
    assert (ko["display_name"], en["display_name"], ja["display_name"]) == ("기쁨", "Happy", "喜び")
    assert ko["labels"] == en["labels"] == ja["labels"]
    assert ko["default_cues"] == en["default_cues"] == ja["default_cues"]


def test_other_languages_fall_back_to_english_and_unknown_emotions_to_none() -> None:
    assert default_emotion_definition("fr", "sad") == default_emotion_definition("en", "sad")
    assert default_emotion_definition(None, "sad") == default_emotion_definition("en", "sad")
    assert default_emotion_definition("en", "grumpy") is None
