"""One emotion script line through the admin rules — the same refusals the old file lint made."""

import pytest

from app.api.errors import ApiError
from app.db.emotion_script_rules import (
    check_siblings,
    is_tagged,
    validate_emotion,
    validate_kind,
    validate_language,
    validate_position,
    validate_script_line,
)

PLAIN_OK = (
    "오늘 회의는 세 가지 안건을 순서대로 다룰 예정이야. "
    "먼저 지난주에 정리한 자료부터 같이 확인해 보자."
)
TAGGED_OK = "[sobbing]오빠, 안돼!! 왜 벌써 간거야. 나는 혼자 어떻게 살라고 오빠,"


def rejected(text: str, *, kind: str = "emotion") -> str:
    with pytest.raises(ApiError) as raised:
        validate_script_line(text, kind=kind)
    assert raised.value.status == 400
    return raised.value.message


def test_a_plain_line_needs_two_seconds_and_warns_under_the_marginal_band() -> None:
    long_enough = validate_script_line(PLAIN_OK, kind="emotion")
    assert (long_enough["tagged"], long_enough["warnings"]) == (False, [])
    # 19 characters: over the 17-character floor (2 s at 0.12 s/char), under the 20-character band.
    marginal = validate_script_line("하한은 넘지만 경고선 아래인 줄이다", kind="emotion")
    assert [w["rule"] for w in marginal["warnings"]] == ["line-length-marginal"]
    # A short fragment the old 5 s floor refused (21 characters) is a normal line now.
    fragment = validate_script_line("눈 감은 네 얼굴 보니 나도 조용해지네", kind="emotion")
    assert fragment["warnings"] == []
    too_short = rejected("짧은 줄.")
    assert too_short.startswith("line-too-short") and "2초=17자" in too_short


def test_a_tagged_line_keeps_its_tags_and_meets_the_same_minimum() -> None:
    # Tags are not counted; the remainder must still reach 17 characters like any other line.
    long_tagged = "[sobbing]" + PLAIN_OK
    checked = validate_script_line(f"  {long_tagged}  ", kind="emotion")
    assert checked == {"text": long_tagged, "tagged": True, "warnings": []}
    assert validate_script_line(TAGGED_OK, kind="emotion")["tagged"] is True
    assert rejected("[sobbing]짧아.").startswith("line-too-short")
    # A space between the tags and the text is fine: it is what annotate() itself produces.
    spaced = "[guilty][whispering] 문을 닫고… 네 컵은 그대로고… 나는 끝내 못 치웠다"
    assert validate_script_line(spaced, kind="emotion") == {
        "text": spaced,
        "tagged": True,
        "warnings": [],
    }
    # Only leading tags: one in the middle would go through annotate() and leak into the transcript.
    assert rejected(
        "[sad]앞은 되지만 [sobbing] 가운데 태그는 안 된다 안 된다 안 된다 안 된다"
    ).startswith("embedded-cue-in-line")
    assert rejected(
        "가운데 [sad] 태그가 있는 평문 줄도 마찬가지로 거절한다 거절한다 거절한다 거절한다"
    ).startswith("embedded-cue-in-line")


def test_tags_must_balance_and_be_lab_cues() -> None:
    assert rejected(
        "[sobbing 괄호가 안 닫힌 줄은 거절한다 거절한다 거절한다 거절한다 거절"
    ).startswith("unbalanced-bracket")
    assert rejected(
        "[yodeling]허용 목록 밖의 cue 는 거절한다 거절한다 거절한다 거절한다"
    ).startswith("unknown-cue-tag")
    # The cues the emotion-goldset scripts use, multi-word ones included.
    for tags in ("[nervous][in a hurry tone]", "[upset][screaming]", "[compassionate][calm]"):
        line = f"{tags} 이번 달 카드가 또 막혔대? 잠깐만, 진짜지… 나 지금 숨이 좀 가빠."
        assert validate_script_line(line, kind="emotion")["tagged"] is True


def test_validation_lines_are_plain_only() -> None:
    assert rejected(TAGGED_OK, kind="validation").startswith("embedded-cue-in-line")
    assert validate_script_line(PLAIN_OK, kind="validation")["tagged"] is False


def test_design_presets_are_plain_and_fit_the_fish_reference_limit() -> None:
    assert rejected(TAGGED_OK, kind="design").startswith("embedded-cue-in-line")
    assert validate_script_line(PLAIN_OK, kind="design")["tagged"] is False
    assert "150" in rejected("가" * 151, kind="design")
    assert validate_emotion(None, "design") is None
    with pytest.raises(ApiError, match="design"):
        validate_emotion("sad", "design")


def test_empty_and_oversized_text_are_400() -> None:
    for bad in (None, "", "   ", 1):
        with pytest.raises(ApiError, match="text"):
            validate_script_line(bad, kind="emotion")  # type: ignore[arg-type]
    with pytest.raises(ApiError, match="at most"):
        validate_script_line("가" * 401, kind="emotion")


def test_siblings_refuse_duplicates_and_held_out_overlap_and_warn_on_near_duplicates() -> None:
    siblings = [{"id": "a", "text": PLAIN_OK}]
    with pytest.raises(ApiError, match="duplicate-line"):
        check_siblings(PLAIN_OK + "!!", siblings, kind="emotion")
    # The same row being edited is not its own duplicate.
    assert check_siblings(PLAIN_OK, siblings, kind="emotion", exclude_id="a") == []
    near = check_siblings(
        "오늘 회의는 세 가지 안건을 순서대로 다룰 예정이야. "
        "그리고 점심은 각자 알아서 해결하기로 했어.",
        siblings,
        kind="emotion",
    )
    assert [w["rule"] for w in near] == ["near-duplicate-same-axis"]
    with pytest.raises(ApiError, match="held-out-overlap"):
        check_siblings(PLAIN_OK, [], kind="emotion", held_out=[{"id": "v", "text": PLAIN_OK}])
    # Validation lines are not compared against the held-out set (they are the held-out set).
    assert check_siblings(PLAIN_OK, [], kind="validation", held_out=[{"text": PLAIN_OK}]) == []


def test_field_rules() -> None:
    assert validate_kind("emotion") == "emotion"
    with pytest.raises(ApiError, match="kind"):
        validate_kind("signature")
    assert validate_emotion("sad", "emotion") == "sad"
    assert validate_emotion(None, "validation") is None
    with pytest.raises(ApiError, match="emotion"):
        validate_emotion("joy", "emotion")
    with pytest.raises(ApiError, match="validation"):
        validate_emotion("sad", "validation")
    assert validate_language("en") == "en"
    with pytest.raises(ApiError, match="language"):
        validate_language(None)
    with pytest.raises(ApiError, match="language"):
        validate_language("Korean")
    assert validate_position(None) == 0 and validate_position(3) == 3
    with pytest.raises(ApiError, match="position"):
        validate_position(-1)
    with pytest.raises(ApiError, match="position"):
        validate_position(True)
    assert is_tagged("[calm]x") and not is_tagged(" [calm]x")


def test_the_length_floor_follows_the_speech_rate_of_the_language() -> None:
    # 13 characters: two seconds of Japanese (0.16 s/char), 1.6 s by the shared 0.12 estimate.
    line = "[moved][soft tone] そのまま、ここで寝てていい"
    with pytest.raises(ApiError) as raised:
        validate_script_line(line, kind="emotion")
    assert raised.value.message.startswith("line-too-short")
    checked = validate_script_line(line, kind="emotion", language="ja")
    assert [w["rule"] for w in checked["warnings"]] == ["line-length-marginal"]
    assert validate_script_line(line, kind="emotion", language="ja-JP")["text"] == line
    with pytest.raises(ApiError) as raised:
        validate_script_line("[moved] もう、鍵も返したんだよ…", kind="emotion", language="ja")
    assert "최소 13자" in raised.value.message
    # A language without a measured rate keeps the shared floor.
    with pytest.raises(ApiError):
        validate_script_line(line, kind="emotion", language="en")
