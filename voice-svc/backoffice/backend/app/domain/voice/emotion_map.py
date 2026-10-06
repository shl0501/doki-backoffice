"""Six emotion axes <-> Fish S2 cue ladders and the per-slot retry ladder.

Source: voice-lab/lib/emotion-map.mjs.

2026-10-06: the seventh axis, wistful(아쉬움), is retired — sad(슬픔) covers it. Neither
listeners nor acoustics separated the two (emotion-goldset D-019), so a separate clone only
split one kind of line across two voices. The product retires the axis in voice-svc migration
0015.
"""

from collections.abc import Sequence
from typing import Any

from ._js import js_str
from .errors import VoiceDomainError

EMOTIONS: list[dict[str, Any]] = [
    {
        "id": "neutral",
        "label_ko": "중립",
        "title_ko": "중립",
        "cover_color": "0x8A93A6",
        "cue_ladder": [["calm"], [], ["relaxed"], ["soft tone"]],
    },
    {
        "id": "sad",
        "label_ko": "슬픔",
        "title_ko": "슬픔",
        "cover_color": "0x4A6FA5",
        "cue_ladder": [["sad"], ["lonely"], ["regretful"], ["sad", "sighing"]],
    },
    {
        "id": "happy",
        "label_ko": "기쁨",
        "title_ko": "기쁨",
        "cover_color": "0xF2B84B",
        "cue_ladder": [["happy"], ["delighted"], ["excited"], ["laughing"]],
    },
    {
        "id": "angry",
        "label_ko": "화남",
        "title_ko": "화남",
        "cover_color": "0xC94F4F",
        "cue_ladder": [["angry"], ["frustrated"], ["angry", "shouting"]],
    },
    {
        "id": "anxious",
        "label_ko": "걱정/불안",
        "title_ko": "걱정불안",
        "cover_color": "0x7E6BC4",
        "cue_ladder": [["nervous"], ["worried"], ["scared"], ["anxious"]],
    },
    {
        "id": "affectionate",
        "label_ko": "애정/친밀",
        "title_ko": "애정",
        "cover_color": "0xE0759A",
        "cue_ladder": [["empathetic"], ["soft tone"], ["empathetic", "soft tone"], ["moved"]],
    },
]

EMOTION_IDS = [emotion["id"] for emotion in EMOTIONS]

# 감정 대본 줄에 쓸 수 있는 cue 태그. 2026-10: emotion-goldset 골든 대본(ko)이 쓰는 13개를 더했다 —
# bored, compassionate, confused, depressed, disgusted, embarrassed, emphasis, guilty,
# in a hurry tone, resigned, screaming, sympathetic, whispering.
# 전부 Fish 가 받는 태그다(docs/product-reference/fish-emotion-tags.md).
LAB_CUES = [
    "angry", "anxious", "bored", "calm", "compassionate", "confused", "delighted", "depressed",
    "disappointed", "disgusted", "embarrassed", "empathetic", "emphasis", "excited", "frustrated",
    "guilty", "happy", "in a hurry tone", "laughing", "lonely", "moved", "nervous", "regretful",
    "relaxed", "resigned", "sad", "scared", "screaming", "shouting", "sighing", "sobbing",
    "soft tone", "sympathetic", "upset", "whispering", "worried",
]  # fmt: skip

RETRY_LADDER = [
    {"cue_rung": 0, "temperature": 0.7, "top_p": 0.7, "next_line": False},
    {"cue_rung": 0, "temperature": 0.5, "top_p": 0.6, "next_line": False},
    {"cue_rung": 1, "temperature": 0.7, "top_p": 0.7, "next_line": False},
    {"cue_rung": 2, "temperature": 0.5, "top_p": 0.6, "next_line": True},
]


def emotion_by_id(emotion_id: str) -> dict[str, Any]:
    for emotion in EMOTIONS:
        if emotion["id"] == emotion_id:
            return emotion
    raise VoiceDomainError(f"알 수 없는 감정 id: {js_str(emotion_id)}")


def _step(attempt_index: int) -> dict[str, Any]:
    if attempt_index < 0:
        raise VoiceDomainError(f"attempt index must be >= 0: {attempt_index}")
    return RETRY_LADDER[min(attempt_index, len(RETRY_LADDER) - 1)]


def cues_for_attempt(emotion_id: str, attempt_index: int) -> list[str]:
    ladder = emotion_by_id(emotion_id)["cue_ladder"]
    step = _step(attempt_index)
    return ladder[min(step["cue_rung"], len(ladder) - 1)]


def sampling_for_attempt(attempt_index: int) -> dict[str, Any]:
    step = _step(attempt_index)
    return {
        "temperature": step["temperature"],
        "top_p": step["top_p"],
        "next_line": step["next_line"],
    }


def annotate(text: Any, cues: Sequence[str]) -> str:
    """Prefix ``[cue]`` tags; without cues the text is returned unchanged."""

    if len(cues):
        return "".join(f"[{cue}]" for cue in cues) + f" {js_str(text)}"
    return text
