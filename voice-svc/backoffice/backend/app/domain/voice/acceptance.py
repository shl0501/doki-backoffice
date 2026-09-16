"""Acceptance evidence assembly (pure). No pass/fail field is produced: humans decide.

Source: voice-lab/lib/acceptance.mjs. Scale and 12-sentence count: calibration.md §7.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from ._js import UNDEFINED, coalesce, is_finite, js_str, prop, to_fixed_number, to_number, truthy
from .emotion_gate import AXIS_AROUSAL
from .emotion_reference import REFERENCE_FEATURES, mad, median, sign_test_p
from .errors import VoiceDomainError

EVIDENCE_SIGN_RATE_MARK = 0.75


def _round(value: Any, digits: int = 3) -> float | None:
    return to_fixed_number(value, digits) if is_finite(value) else None


def envelope_band(
    reference_emotions: Any, corpus_emotion: Any, feature: str
) -> dict[str, Any] | None:
    """Human actor band [min(q25), max(q75)] across intensities; ``None`` without reference."""

    rows = [row for row in (reference_emotions or []) if prop(row, "emotion") == corpus_emotion]
    cells = [
        prop(prop(row, "per_feature"), feature)
        for row in rows
        if truthy(prop(prop(prop(row, "per_feature"), feature), "n"))
    ]
    if not cells:
        return None
    by_intensity: dict[str, Any] = {}
    for row in rows:
        cell = prop(prop(row, "per_feature"), feature)
        if truthy(prop(cell, "n")):
            key = coalesce(prop(row, "intensity"), "-")
            by_intensity[js_str(key)] = {"q25": prop(cell, "q25"), "q75": prop(cell, "q75")}
    return {
        "lo": min(to_number(cell["q25"]) for cell in cells),
        "hi": max(to_number(cell["q75"]) for cell in cells),
        "by_intensity": by_intensity,
    }


def classify_against_band(value: Any, band: Any) -> str | None:
    if not truthy(band) or not is_finite(value):
        return None
    if value < band["lo"]:
        return "below"
    if value > band["hi"]:
        return "above"
    return "within"


def matching_intensity_bands(band: Any, value: Any) -> list[str]:
    by_intensity = prop(band, "by_intensity")
    if not truthy(by_intensity) or not is_finite(value):
        return []
    return [name for name, span in by_intensity.items() if span["q25"] <= value <= span["q75"]]


def build_acceptance_evidence(
    *, axis: str, paired_rows: Sequence[Mapping[str, Any]], reference: Any = None
) -> dict[str, Any]:
    """Delta(target voice - neutral voice) per feature with noise floor and actor-band placement."""

    rule = AXIS_AROUSAL.get(axis)
    if rule is None:
        raise VoiceDomainError(
            f"{js_str(axis)}는 증거 수집 대상이 아니다 — "
            "중립 성우는 비교 원점이고, 모르는 축은 등록부터"
        )
    direction = rule["direction"]
    corpus_emotion = coalesce(prop(prop(reference, "axis_mapping"), axis), None)
    noise_floors = coalesce(prop(prop(reference, "repetition_noise"), "neutral"), {})

    per_feature: dict[str, Any] = {}
    flags: list[str] = []
    for feature in REFERENCE_FEATURES:
        deltas = []
        for row in paired_rows:
            target, anchor = prop(row, "target"), prop(row, "anchor")
            if prop(target, "ok") is False or prop(anchor, "ok") is False:
                continue
            delta = to_number(prop(target, feature)) - to_number(prop(anchor, feature))
            if is_finite(delta):
                deltas.append(delta)
        if not deltas:
            per_feature[feature] = {"n": 0}
            continue

        med = median(deltas)
        test = sign_test_p(deltas)
        expected = sum(1 for d in deltas if d * direction > 0)
        nonzero = sum(1 for d in deltas if d != 0)
        floor = coalesce(prop(prop(noise_floors, feature), "median_abs"), None)
        band = envelope_band(prop(reference, "emotions"), corpus_emotion, feature)
        per_feature[feature] = {
            "n": len(deltas),
            "median": _round(med),
            "mad": _round(mad(deltas)),
            "sign_rate": _round(expected / nonzero if nonzero else 0, 3),
            "p_sign": _round(test["p"], 6),
            "noise_floor": floor,
            "above_noise": abs(med) >= floor if is_finite(floor) else None,
            "envelope": (
                {
                    "lo": _round(band["lo"]),
                    "hi": _round(band["hi"]),
                    "placement": classify_against_band(med, band),
                }
                if band
                else None
            ),
            "intensity_bands": matching_intensity_bands(band, med),
        }

        by_intensity = band["by_intensity"] if band else {}
        strong, normal = (
            by_intensity.get("strong", UNDEFINED),
            by_intensity.get("normal", UNDEFINED),
        )
        strong_is_further = (
            truthy(strong)
            and truthy(normal)
            and (strong["q75"] > normal["q75"] if direction > 0 else strong["q25"] < normal["q25"])
        )
        if strong_is_further and (med > strong["q75"] if direction > 0 else med < strong["q25"]):
            flags.append(f"{feature}: 사람 강한 연기 대역 초과 — 강도 과잉 의심, 청취에서 확인")

    measured = [cell for cell in per_feature.values() if cell["n"] > 0]
    if measured and all(cell["above_noise"] is False for cell in measured):
        flags.append(
            "모든 지표에서 전담·중립 성우 차이가 사람 반복 잡음 아래 — 전담 성우가 태그 소화에서 "
            "중립과 구분되지 않을 가능성. 청취 필수"
        )
    if len(measured) < 2:
        flags.append("측정 가능한 지표가 2개 미만 — 증거가 부족하다. 측정 실패 원인부터 확인")

    return {
        "axis": axis,
        "corpus_emotion": corpus_emotion,
        "direction": direction,
        "pairs": len(paired_rows),
        "per_feature": per_feature,
        "flags": flags,
        "verdict_by": "human",
    }
