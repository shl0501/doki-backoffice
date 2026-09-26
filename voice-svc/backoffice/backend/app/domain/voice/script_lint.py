"""Invariant checks for emotion scripts, signatures, held-out and acceptance scripts (pure).

Source: voice-lab/lib/script-lint.mjs. Thresholds: pipeline-design.md §8.
Lengths are UTF-16 code units (JS ``.length``); ``normalize_for_compare`` keeps only
Unicode letters and numbers (JS ``[^\\p{L}\\p{N}]`` removed, via ``unicodedata`` categories).
"""

import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

from ._js import (
    coalesce,
    js_str,
    js_trim,
    number_to_string,
    to_fixed,
    to_fixed_number,
    u16_len,
    u16_units,
)
from .errors import VoiceDomainError

SEC_PER_CHAR = 0.12
MARGINAL_CHARS = 45

_TAG = re.compile(r"\[[^\]]*\]")
_TAG_BODY = re.compile(r"\[([^\]]*)\]")
_BRACKET = re.compile(r"[\[\]]")


def plain_text(text: Any) -> str:
    """Strip bracket tags, then trim."""

    return js_trim(_TAG.sub("", js_str(coalesce(text, ""))))


def speech_char_count(text: Any) -> int:
    return u16_len(plain_text(text))


def estimate_seconds(text: Any, sec_per_char: float = SEC_PER_CHAR) -> float:
    return speech_char_count(text) * sec_per_char


def extract_cue_tags(text: Any) -> list[str]:
    return [js_trim(match.group(1)) for match in _TAG_BODY.finditer(js_str(coalesce(text, "")))]


def normalize_for_compare(text: Any) -> str:
    return "".join(ch for ch in plain_text(text) if unicodedata.category(ch)[0] in "LN")


def _units(text: str) -> list[bytes]:
    raw = u16_units(text)
    return [raw[i : i + 2] for i in range(0, len(raw), 2)]


def common_prefix_chars(a: Any, b: Any) -> int:
    na, nb = _units(normalize_for_compare(a)), _units(normalize_for_compare(b))
    index = 0
    while index < len(na) and index < len(nb) and na[index] == nb[index]:
        index += 1
    return index


def bigram_dice(a: Any, b: Any) -> float:
    """Character (UTF-16 unit) bigram Dice coefficient, 0..1."""

    def grams(text: Any) -> set[bytes]:
        units = _units(normalize_for_compare(text))
        return {units[i] + units[i + 1] for i in range(len(units) - 1)}

    set_a, set_b = grams(a), grams(b)
    if not set_a or not set_b:
        return 0
    shared = len(set_a & set_b)
    return (2 * shared) / (len(set_a) + len(set_b))


def _find_near_duplicates(
    entries: Sequence[Mapping[str, Any]], *, max_prefix_chars: float = 4, max_dice: float = 0.35
) -> list[dict[str, Any]]:
    findings = []
    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            a, b = entries[i], entries[j]
            if a["source"] == "held-out" and b["source"] == "held-out":
                continue
            na = normalize_for_compare(a["text"])
            exact = na == normalize_for_compare(b["text"]) and len(na) > 0
            prefix = common_prefix_chars(a["text"], b["text"])
            dice = bigram_dice(a["text"], b["text"])
            if not exact and prefix <= max_prefix_chars and dice < max_dice:
                continue
            findings.append(
                {
                    "a": {key: a[key] for key in ("source", "axis", "index", "text")},
                    "b": {key: b[key] for key in ("source", "axis", "index", "text")},
                    "exact": exact,
                    "prefix_chars": prefix,
                    "dice": to_fixed_number(dice, 3),
                }
            )
    return findings


LINT_RULES = {
    "axis-set": {"severity": "error", "desc": "대본의 축 목록이 감정 7축과 정확히 일치해야 한다"},
    "line-count": {"severity": "error", "desc": "축마다 정확히 정해진 줄 수(기본 8)여야 한다"},
    "line-too-short": {
        "severity": "error",
        "desc": "추정 발화가 최소 클립 길이(5초=42자)에 못 미친다",
    },
    "line-length-marginal": {"severity": "warning", "desc": "45자 미만 — 경고선 아래"},
    "embedded-cue-in-line": {"severity": "error", "desc": "대본 줄에 대괄호 태그"},
    "signature-too-short": {
        "severity": "error",
        "desc": "서명 추정 발화가 완화 하한(3초=25자) 미만",
    },
    "signature-embedded-cue": {"severity": "warning", "desc": "서명에 태그가 내장돼 있다"},
    "unknown-cue-tag": {"severity": "error", "desc": "태그가 cue allowlist 밖"},
    "unbalanced-bracket": {"severity": "error", "desc": "대괄호 짝 불일치"},
    "duplicate-line": {"severity": "error", "desc": "정규화 후 완전 동일한 줄"},
    "held-out-overlap": {"severity": "error", "desc": "held-out 검증 대본과 겹침"},
    "near-duplicate-cross-axis": {"severity": "warning", "desc": "축이 다른 두 줄이 근접 중복"},
    "near-duplicate-same-axis": {"severity": "warning", "desc": "같은 축 안에서 근접 중복"},
    "near-duplicate-signature": {"severity": "warning", "desc": "서명과 대본 줄이 근접 중복"},
}


def _finding(rule: str, where: Mapping[str, Any], detail: str) -> dict[str, Any]:
    return {"rule": rule, "severity": LINT_RULES[rule]["severity"], **where, "detail": detail}


def _bracket_balanced(text: Any) -> bool:
    depth = 0
    for char in js_str(coalesce(text, "")):
        if char == "[":
            depth += 1
        if char == "]":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


# Public name for the admin rules (app/db/emotion_script_rules.py); parity keeps the old name.
bracket_balanced = _bracket_balanced


def _num(value: Any) -> str:
    return number_to_string(value) if isinstance(value, int | float) else js_str(value)


def lint_emotion_loop_assets(
    *,
    script: Any = None,
    signatures: Any = None,
    held_out: Any = None,
    emotion_ids: Any = None,
    cue_allowlist: Sequence[str] = (),
    min_clip_seconds: float = 5,
    signature_min_seconds: float = 3,
    expected_lines: int = 8,
    max_prefix_chars: float = 4,
    max_dice: float = 0.35,
    sec_per_char: float = SEC_PER_CHAR,
    marginal_chars: float = MARGINAL_CHARS,
) -> dict[str, Any]:
    """Batch check of emotion-loop material. Vocabulary and thresholds are injected."""

    if not isinstance(emotion_ids, list | tuple) or not emotion_ids:
        raise VoiceDomainError("emotionIds를 주입해야 합니다.")
    findings: list[dict[str, Any]] = []
    lines = coalesce(script.get("lines") if isinstance(script, Mapping) else None, {})

    got, want = sorted(lines), sorted(emotion_ids)
    if got != want:
        findings.append(
            _finding("axis-set", {}, f"대본 축 [{','.join(got)}] ≠ 기대 [{','.join(want)}]")
        )

    entries: list[dict[str, Any]] = []
    for axis in lines:
        axis_lines = coalesce(lines[axis], [])
        if len(axis_lines) != expected_lines:
            findings.append(
                _finding(
                    "line-count",
                    {"axis": axis},
                    f"{len(axis_lines)}줄 (기대 {_num(expected_lines)})",
                )
            )
        for index, text in enumerate(axis_lines):
            entries.append({"source": "script", "axis": axis, "index": index, "text": text})
            chars = speech_char_count(text)
            seconds = chars * sec_per_char
            where = {"axis": axis, "index": index, "text": text}
            if seconds < min_clip_seconds:
                needed = math.ceil(min_clip_seconds / sec_per_char)
                findings.append(
                    _finding(
                        "line-too-short",
                        where,
                        f"{chars}자 ≈ {to_fixed(seconds, 1)}초 < 하한 {_num(min_clip_seconds)}초 "
                        f"({needed}자 필요)",
                    )
                )
            elif chars < marginal_chars:
                findings.append(
                    _finding(
                        "line-length-marginal",
                        where,
                        f"{chars}자 — {_num(marginal_chars)}자 미만 대역에서 5초 미달이 실측됨",
                    )
                )
            if _BRACKET.search(js_str(text)):
                findings.append(_finding("embedded-cue-in-line", where, "대본 줄에 대괄호"))

    for axis, signature in (signatures or {}).items():
        if not signature:
            continue
        if isinstance(signature, list):
            text = " ".join("" if item is None else js_str(item) for item in signature)
        else:
            text = signature
        entries.append({"source": "signature", "axis": axis, "index": 0, "text": text})
        where = {"axis": axis, "text": text}
        if not _bracket_balanced(text):
            findings.append(_finding("unbalanced-bracket", where, "서명의 대괄호 짝 불일치"))
        tags = extract_cue_tags(text)
        if tags:
            findings.append(
                _finding("signature-embedded-cue", where, f"내장 태그: {', '.join(tags)}")
            )
            for tag in tags:
                if cue_allowlist and tag not in cue_allowlist:
                    findings.append(_finding("unknown-cue-tag", where, f"allowlist 밖 태그: {tag}"))
        chars = speech_char_count(text)
        if chars * sec_per_char < signature_min_seconds:
            findings.append(
                _finding(
                    "signature-too-short",
                    where,
                    f"{chars}자 ≈ {to_fixed(chars * sec_per_char, 1)}초 < 서명 완화 하한 "
                    f"{_num(signature_min_seconds)}초",
                )
            )

    for index, text in enumerate(held_out or []):
        entries.append({"source": "held-out", "axis": None, "index": index, "text": text})

    for pair in _find_near_duplicates(
        entries, max_prefix_chars=max_prefix_chars, max_dice=max_dice
    ):
        sources = (pair["a"]["source"], pair["b"]["source"])
        where = {"a": pair["a"], "b": pair["b"]}
        suffix = " · 완전 동일" if pair["exact"] else ""
        detail = f"접두 {pair['prefix_chars']}자 · Dice {_num(pair['dice'])}{suffix}"
        if "held-out" in sources:
            rule = "held-out-overlap"
        elif pair["exact"]:
            rule = "duplicate-line"
        elif "signature" in sources:
            rule = "near-duplicate-signature"
        elif pair["a"]["axis"] == pair["b"]["axis"]:
            rule = "near-duplicate-same-axis"
        else:
            rule = "near-duplicate-cross-axis"
        findings.append(_finding(rule, where, detail))

    script_chars = sorted(speech_char_count(e["text"]) for e in entries if e["source"] == "script")
    return {
        "errors": [item for item in findings if item["severity"] == "error"],
        "warnings": [item for item in findings if item["severity"] == "warning"],
        "stats": {
            "axes": len(lines),
            "script_lines": len(script_chars),
            "chars_min": script_chars[0] if script_chars else None,
            "chars_max": script_chars[-1] if script_chars else None,
        },
    }


def lint_acceptance_script(
    lines: Any,
    *,
    lexicon: Sequence[str] = (),
    existing_texts: Sequence[str] = (),
    expected_count: int = 12,
    min_chars: float = MARGINAL_CHARS,
    max_chars: float = 70,
    max_prefix_chars: float = 4,
    max_dice: float = 0.35,
) -> dict[str, Any]:
    """Acceptance script (12 sentences): count, length range, no brackets, no emotion words,
    no overlap with existing scripts."""

    findings: list[dict[str, Any]] = []
    items = lines or []
    if len(items) != expected_count:
        count = len(lines) if lines is not None else 0
        findings.append(
            {
                "rule": "count",
                "severity": "error",
                "detail": f"{count}문장 (기대 {_num(expected_count)})",
            }
        )
    entries = [
        {"source": "script", "axis": "acceptance", "index": index, "text": text}
        for index, text in enumerate(items)
    ]
    for entry in entries:
        text, index = entry["text"], entry["index"]
        chars = speech_char_count(text)
        if chars < min_chars or chars > max_chars:
            findings.append(
                {
                    "rule": "length",
                    "severity": "error",
                    "index": index,
                    "text": text,
                    "detail": f"{chars}자 (허용 {_num(min_chars)}~{_num(max_chars)})",
                }
            )
        if _BRACKET.search(js_str(text)):
            findings.append(
                {
                    "rule": "bracket",
                    "severity": "error",
                    "index": index,
                    "text": text,
                    "detail": "대괄호 금지",
                }
            )
        lowered = js_str(text).lower()
        leaked = [word for word in lexicon if word in lowered]
        if leaked:
            findings.append(
                {
                    "rule": "emotion-lexicon",
                    "severity": "error",
                    "index": index,
                    "text": text,
                    "detail": f"감정 어휘: {', '.join(leaked)}",
                }
            )
    external = [
        {"source": "held-out", "axis": None, "index": index, "text": text}
        for index, text in enumerate(existing_texts)
    ]
    for pair in _find_near_duplicates(
        [*entries, *external], max_prefix_chars=max_prefix_chars, max_dice=max_dice
    ):
        overlap = "held-out" in (pair["a"]["source"], pair["b"]["source"])
        findings.append(
            {
                "rule": "overlap-existing" if overlap else "near-duplicate",
                "severity": "error",
                "a": pair["a"],
                "b": pair["b"],
                "detail": f"접두 {pair['prefix_chars']}자 · Dice {_num(pair['dice'])}",
            }
        )
    return {"errors": [item for item in findings if item["severity"] == "error"], "warnings": []}
