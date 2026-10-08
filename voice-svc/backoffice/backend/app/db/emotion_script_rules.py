"""Rules for one emotion script line — what the admin may save and what Stage 3 will accept.

Pure: no DB, no HTTP. Reuses the ``script_lint`` pieces (lengths in UTF-16 units, tag extraction,
normalized comparison) so the screen refuses exactly what the old file lint refused.

Every emotion line goes to TTS exactly as written (docs/pipeline-design.md §8): cue tags belong
in the text, at the front, and Stage 3 never adds any. A line without tags is allowed and is sent
without a cue. One minimum for every line: 2 s (``MIN_CLIP_SECONDS``), the same floor the shipped
config sets give ``emotion_loop.min_clip_seconds``. It was 5 s until 2026-10; the emotion-goldset
scripts showed that short fragments (20-30 characters) carry sadness and tenderness best, and the
5 s floor had no rationale beyond its own derivation. The judged and transcribed text is the
tag-free remainder, so length counts speech characters only.

Validation lines (``kind=validation``) must be plain: the final gate annotates them itself.
"""

import math
import re
from collections.abc import Iterable, Mapping
from typing import Any

from app.api.errors import ApiError
from app.domain.voice.emotion_map import EMOTION_IDS, LAB_CUES
from app.domain.voice.languages import voice_language
from app.domain.voice.script_lint import (
    LINT_RULES,
    SEC_PER_CHAR,
    bigram_dice,
    bracket_balanced,
    common_prefix_chars,
    extract_cue_tags,
    normalize_for_compare,
    speech_char_count,
)

KINDS = ("emotion", "validation", "design")
MIN_CLIP_SECONDS = 2
MIN_CHARS = 17  # 2 s at 0.12 s/char, rounded up — pipeline-design.md §8
# The floor is two seconds of speech, so the character count that reaches it depends on how fast
# the language is spoken. 0.12 s/char is the Korean estimate every language used to share; a
# language listed here has a measured rate instead. ja: 6.2 chars/s over the 1-ja neutral pool
# (emotion-goldset, 150 clips) — 13 characters are already two seconds, and the lines that carry
# tenderness best in Japanese are that short.
SEC_PER_CHAR_BY_LANGUAGE = {"ja": 0.16}
# Warning band just above the floor. ``script_lint.MARGINAL_CHARS`` (45) belongs to the old 5 s
# file lint and stays pinned by parity; the admin rule keeps its own.
MARGINAL_CHARS = 20
NEAR_DUPLICATE_PREFIX_CHARS = 4
NEAR_DUPLICATE_DICE = 0.35
MAX_TEXT_CHARS = 400
# Fish voice-design reference text (the screen's input is capped the same way).
DESIGN_MAX_CHARS = 150


def sec_per_char(language: str | None) -> float:
    """Seconds one speech character takes in ``language`` (the primary subtag decides)."""

    primary = (language or "").split("-")[0]
    return SEC_PER_CHAR_BY_LANGUAGE.get(primary, SEC_PER_CHAR)


def min_chars(language: str | None = None) -> int:
    """The fewest speech characters that reach ``MIN_CLIP_SECONDS`` in ``language``."""

    return math.ceil(MIN_CLIP_SECONDS / sec_per_char(language) - 1e-9)


def marginal_chars(language: str | None = None) -> int:
    """The warning band keeps its width above the floor (17 → 20)."""

    return min_chars(language) + (MARGINAL_CHARS - MIN_CHARS)


RULES = {
    "min_clip_seconds": MIN_CLIP_SECONDS,
    "min_chars": MIN_CHARS,
    "marginal_chars": MARGINAL_CHARS,
    # Languages whose floor differs from ``min_chars``; the screen shows the open language's.
    "min_chars_by_language": {tag: min_chars(tag) for tag in SEC_PER_CHAR_BY_LANGUAGE},
}

_LEADING_TAGS = re.compile(r"^(\s*\[[^\]]*\])+")
_BRACKET = re.compile(r"[\[\]]")


def is_tagged(text: str) -> bool:
    """Informational: the line carries its own cue tags (shown on the screen)."""

    return text.startswith("[")


# ``LINT_RULES`` wording is pinned by parity and still says "5초=42자" / "45자 미만"; the two length
# rules get their description from this module's own numbers instead.
_RULE_DESC = {
    "line-too-short": f"추정 발화가 최소 클립 길이({MIN_CLIP_SECONDS}초={MIN_CHARS}자)에 못 미친다",
    "line-length-marginal": f"{MARGINAL_CHARS}자 미만 — 경고선 아래",
}


def _violation(rule: str, detail: str) -> ApiError:
    return ApiError(400, f"{rule}: {_RULE_DESC.get(rule, LINT_RULES[rule]['desc'])} — {detail}")


def _warning(rule: str, detail: str) -> dict[str, Any]:
    return {"rule": rule, "severity": LINT_RULES[rule]["severity"], "detail": detail}


def validate_kind(value: Any) -> str:
    if value not in KINDS:
        raise ApiError(400, f"kind must be one of {', '.join(KINDS)}")
    return value


def validate_emotion(value: Any, kind: str) -> str | None:
    """``kind=emotion`` needs one of the six axes; ``kind=validation`` must not name one."""

    if kind in ("validation", "design"):
        if value is not None:
            raise ApiError(400, f"{kind} 줄에는 emotion 이 없습니다")
        return None
    if value not in EMOTION_IDS:
        raise ApiError(400, f"emotion must be one of {', '.join(EMOTION_IDS)}")
    return value


def validate_language(value: Any) -> str:
    if value is None:
        raise ApiError(400, "language is required")
    return voice_language(value, "language")


def validate_position(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ApiError(400, "position must be a non-negative integer")
    return value


def validate_enabled(value: Any) -> bool:
    if value is None:
        return True
    if not isinstance(value, bool):
        raise ApiError(400, "enabled must be a boolean")
    return value


def validate_script_line(text: Any, *, kind: str, language: str | None = None) -> dict[str, Any]:
    """Trim and check one line. Raises 400 on a violation; returns ``{text, tagged, warnings}``.

    ``language`` picks the speech rate behind the length floor (``None``: the shared estimate)."""

    if not isinstance(text, str) or not text.strip():
        raise ApiError(400, "text must be a non-empty string")
    line = text.strip()
    if len(line) > MAX_TEXT_CHARS:
        raise ApiError(400, f"text must be at most {MAX_TEXT_CHARS} characters")
    if kind == "design" and len(line) > DESIGN_MAX_CHARS:
        raise ApiError(
            400, f"design text must be at most {DESIGN_MAX_CHARS} characters (Fish reference)"
        )
    if not bracket_balanced(line):
        raise _violation("unbalanced-bracket", line)
    tagged = is_tagged(line)
    if tagged and kind == "validation":
        raise _violation(
            "embedded-cue-in-line", "검증 대본은 평문이어야 한다(게이트가 cue 를 붙인다)"
        )
    if tagged and kind == "design":
        raise _violation(
            "embedded-cue-in-line",
            "디자인 참조 대본은 평문이어야 한다(voice-design 은 cue 를 모른다)",
        )
    remainder = _LEADING_TAGS.sub("", line) if tagged else line
    if _BRACKET.search(remainder):
        # A tag after the first word goes through annotate() and leaks into the transcript.
        raise _violation("embedded-cue-in-line", "태그는 줄 맨 앞에만 둘 수 있다")
    unknown = [tag for tag in extract_cue_tags(line) if tag not in LAB_CUES]
    if unknown:
        raise _violation("unknown-cue-tag", ", ".join(unknown))
    chars = speech_char_count(line)
    floor = min_chars(language)
    seconds = chars * sec_per_char(language)
    warnings: list[dict[str, Any]] = []
    if chars < floor:
        raise _violation("line-too-short", f"{chars}자 ≈ {seconds:.1f}초 (최소 {floor}자)")
    if chars < marginal_chars(language):
        warnings.append(_warning("line-length-marginal", f"{chars}자"))
    return {"text": line, "tagged": tagged, "warnings": warnings}


def check_siblings(
    text: str,
    siblings: Iterable[Mapping[str, Any]],
    *,
    kind: str,
    held_out: Iterable[Mapping[str, Any]] = (),
    exclude_id: Any = None,
) -> list[dict[str, Any]]:
    """Compare against the other lines of the same pool (and, for emotion lines, the held-out set).

    Normalized equality is a 400 (``duplicate-line`` / ``held-out-overlap``); a near duplicate is a
    warning the screen shows next to the saved row.
    """

    normalized = normalize_for_compare(text)
    warnings: list[dict[str, Any]] = []
    for row in siblings:
        if exclude_id is not None and str(row.get("id")) == str(exclude_id):
            continue
        other = row["text"]
        if normalized and normalize_for_compare(other) == normalized:
            raise _violation("duplicate-line", other)
        prefix = common_prefix_chars(text, other)
        dice = bigram_dice(text, other)
        if prefix > NEAR_DUPLICATE_PREFIX_CHARS or dice >= NEAR_DUPLICATE_DICE:
            warnings.append(
                _warning("near-duplicate-same-axis", f"{other} (prefix {prefix}, dice {dice:.2f})")
            )
    if kind == "emotion":
        for row in held_out:
            if normalized and normalize_for_compare(row["text"]) == normalized:
                raise _violation("held-out-overlap", row["text"])
    return warnings
