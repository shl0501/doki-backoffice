"""Emotion gate: did a clip move in the axis' expected arousal direction versus neutral.

Source: voice-lab/lib/emotion-gate.mjs. Thresholds: voice-lab/docs/emotion/calibration.md.
"""

from collections.abc import Iterable, Mapping
from typing import Any

from ._js import is_finite, truthy

AROUSAL_CUES = [
    {"metric": "f0_median_hz", "min_delta": 5.24},
    {"metric": "intensity_mean_db", "min_delta": 0.85},
    {"metric": "voiced_rate_hz", "min_delta": 0.27},
]

THRESHOLDS_ARE_PROVISIONAL = True

REQUIRED_AGREEMENT = 2

# 2026-09-26: every axis is observe — the operator listens and decides, and the approved/rejected
# clips (with their per-metric deltas, recorded in state.emotions.<axis>.passed_clips[]
# .emotion_cues)
# become the sample from which the gate thresholds are re-derived. Until then the gate records
# verdicts but blocks nothing. The 2026-08-12 modes (angry/happy/anxious enforce) are in git and
# in the parity golden; the human-actor validation behind them still stands, but our base voices
# did not move under cues at all (all seven axes measured alike), so blocking was hiding that.
AXIS_GATE_MODE = {
    "angry": "observe",
    "happy": "observe",
    "anxious": "observe",
    "sad": "observe",
    "affectionate": "observe",
    "wistful": "observe",
    "neutral": "off",
}

AXIS_AROUSAL = {
    "angry": {"direction": 1, "family": "고활성 — 분노", "f0_range_hint": 1},
    "happy": {"direction": 1, "family": "고활성 — 기쁨", "f0_range_hint": 1},
    "anxious": {"direction": 1, "family": "고활성 — 공포/불안", "f0_range_hint": -1},
    "sad": {"direction": -1, "family": "저활성 — 슬픔", "f0_range_hint": -1},
    "wistful": {"direction": -1, "family": "저활성 — 아쉬움/회상", "f0_range_hint": -1},
    "affectionate": {"direction": -1, "family": "저활성 — 다정함", "f0_range_hint": -1},
}


def judge_emotion(axis: str, target: Any, neutral: Any) -> dict[str, Any]:
    """Per-metric deltas (target - neutral) in the expected direction; 2 of 3 must agree."""

    from ._js import to_fixed_number

    rule = AXIS_AROUSAL.get(axis)
    if rule is None:
        return {"passed": True, "verdict": "no-rule", "note": f"{axis}는 게이트 대상이 아니다"}
    if not truthy(target) or not truthy(neutral):
        return {"passed": True, "verdict": "unmeasured", "note": "기준 클립이 없다"}

    cues = []
    for cue in AROUSAL_CUES:
        a = target.get(cue["metric"])
        b = neutral.get(cue["metric"])
        if not is_finite(a) or not is_finite(b):
            continue
        delta = (a - b) * rule["direction"]
        cues.append(
            {
                "metric": cue["metric"],
                "delta": to_fixed_number(delta, 4),
                "agreed": delta >= cue["min_delta"],
            }
        )
    if not cues:
        return {"passed": True, "verdict": "unmeasured", "note": "측정값이 없다"}

    agreed = sum(1 for cue in cues if cue["agreed"])
    if len(cues) < REQUIRED_AGREEMENT:
        return {
            "passed": True,
            "verdict": "unmeasured",
            "agreed": agreed,
            "cues": cues,
            "note": "지표가 부족하다",
        }
    return {
        "passed": agreed >= REQUIRED_AGREEMENT,
        "verdict": "ok" if agreed >= REQUIRED_AGREEMENT else "flat",
        "agreed": agreed,
        "need": REQUIRED_AGREEMENT,
        "direction": rule["direction"],
        "cues": cues,
    }


def clip_passes(
    *,
    speaker_ok: Any = None,
    prosody_ok: Any = None,
    gate_mode: str | None = None,
    emotion_ok: Any = None,
) -> bool:
    """Speaker and prosody must pass; the emotion verdict only blocks on ``enforce`` axes."""

    if not truthy(speaker_ok) or not truthy(prosody_ok):
        return False
    return truthy(emotion_ok) if gate_mode == "enforce" else True


def should_abandon_axis(
    verdicts: Iterable[Mapping[str, Any]], *, min_attempts: int = 12, flat_ratio: float = 0.9
) -> bool:
    """True when at least ``min_attempts`` judged attempts exist and the flat share >= ratio."""

    judged = [v for v in verdicts if v.get("verdict") in ("ok", "flat")]
    if len(judged) < min_attempts:
        return False
    return sum(1 for v in judged if v.get("verdict") == "flat") / len(judged) >= flat_ratio
