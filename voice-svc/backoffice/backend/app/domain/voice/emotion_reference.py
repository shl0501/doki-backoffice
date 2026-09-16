"""Reference numbers from an external emotional-speech corpus: filename parsing, pairing,
descriptive statistics and paired-difference summaries (measurement is the caller's job).

Source: voice-lab/lib/emotion-reference.mjs. Method: voice-lab/docs/emotion/reference.md.
"""

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ._js import (
    coalesce,
    is_finite,
    is_nullish,
    js_str,
    locale_sort_key,
    prop,
    to_fixed_number,
    to_number,
    truthy,
)

RAVDESS_EMOTIONS = {
    "01": "neutral", "02": "calm", "03": "happy", "04": "sad",
    "05": "angry", "06": "fearful", "07": "disgust", "08": "surprised",
}  # fmt: skip
RAVDESS_INTENSITY = {"01": "normal", "02": "strong"}


def parse_ravdess_filename(filename: Any) -> dict[str, Any] | None:
    """``03-01-06-01-02-01-12.wav`` -> metadata; names outside the scheme give ``None``."""

    base = re.sub(r"\.wav\Z", "", js_str(filename), count=1, flags=re.IGNORECASE)
    parts = base.split("-")
    if len(parts) != 7:
        return None
    modality, channel, emotion, intensity, statement, repetition, actor = parts
    if modality != "03" or channel != "01":
        return None
    if emotion not in RAVDESS_EMOTIONS or intensity not in RAVDESS_INTENSITY:
        return None
    number = to_number(actor)
    odd = is_finite(number) and math.fmod(number, 2) == 1
    return {
        "speaker": f"actor{actor}",
        "emotion": RAVDESS_EMOTIONS[emotion],
        "intensity": RAVDESS_INTENSITY[intensity],
        "text_id": f"s{statement}",
        "take": repetition,
        "gender": "M" if odd else "F",
    }


CORPUS_ADAPTERS = {
    "ravdess": {
        "id": "ravdess",
        "language": "en",
        "parse": parse_ravdess_filename,
        "neutral_label": "neutral",
        "license": "CC BY-NC-SA 4.0",
        "source": "https://zenodo.org/records/1188976",
        "note": "배우 24명이 고정된 두 문장을 8감정 2강도로 연기. 병렬 수록.",
    },
}

REFERENCE_FEATURES = [
    "f0_median_hz", "f0_std_st", "f0_range_st", "intensity_mean_db", "intensity_range_db",
    "hnr_mean_db", "voiced_rate_hz", "jitter_local_pct", "shimmer_local_pct",
    "alpha_ratio_db", "hammarberg_db",
]  # fmt: skip

AROUSAL_FEATURES = ["f0_median_hz", "intensity_mean_db", "voiced_rate_hz"]


def _key_of(entry: Mapping[str, Any], keys: Sequence[str]) -> str:
    return "|".join("" if is_nullish(prop(entry, k)) else js_str(prop(entry, k)) for k in keys)


def build_neutral_pairs(
    entries: Sequence[Mapping[str, Any]],
    *,
    neutral_label: str = "neutral",
    pair_keys: Sequence[str] = ("speaker", "text_id", "take"),
) -> dict[str, Any]:
    """Pair each emotional take with the neutral take of the same speaker/text/take."""

    neutrals: dict[str, Mapping[str, Any]] = {}
    for entry in entries:
        if entry.get("emotion") == neutral_label:
            neutrals[_key_of(entry, pair_keys)] = entry
    pairs, unpaired = [], []
    for entry in entries:
        if entry.get("emotion") == neutral_label:
            continue
        key = _key_of(entry, pair_keys)
        neutral = neutrals.get(key)
        if neutral is None:
            unpaired.append({"id": prop(entry, "id"), "key": key, "reason": "짝이 될 중립이 없다"})
            continue
        pairs.append(
            {
                "emotion": prop(entry, "emotion"),
                "intensity": coalesce(prop(entry, "intensity"), None),
                "key": key,
                "neutral_id": prop(neutral, "id"),
                "target_id": prop(entry, "id"),
            }
        )
    return {"pairs": pairs, "unpaired": unpaired, "neutral_count": len(neutrals)}


def build_repetition_pairs(
    entries: Sequence[Mapping[str, Any]],
    *,
    pair_keys: Sequence[str] = ("speaker", "emotion", "intensity", "text_id"),
) -> dict[str, Any]:
    """Group by ``pair_keys``, order takes with ``localeCompare`` and pair neighbours."""

    groups: dict[str, list[Mapping[str, Any]]] = {}
    for entry in entries:
        groups.setdefault(_key_of(entry, pair_keys), []).append(entry)
    pairs, unpaired = [], []
    for key, group in groups.items():
        if len(group) < 2:
            unpaired.append({"key": key, "ids": [prop(g, "id") for g in group]})
            continue
        ordered = sorted(group, key=lambda g: locale_sort_key(js_str(prop(g, "take"))))
        for index in range(0, len(ordered) - 1, 2):
            pairs.append(
                {
                    "emotion": prop(ordered[index], "emotion"),
                    "intensity": coalesce(prop(ordered[index], "intensity"), None),
                    "key": key,
                    "a_id": prop(ordered[index], "id"),
                    "b_id": prop(ordered[index + 1], "id"),
                }
            )
        if len(ordered) % 2 == 1:
            unpaired.append({"key": key, "ids": [prop(ordered[-1], "id")]})
    return {"pairs": pairs, "unpaired": unpaired}


def _round(value: Any, digits: int = 3) -> float | None:
    return to_fixed_number(value, digits) if is_finite(value) else None


def median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) >> 1
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def quantile(values: Sequence[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * p
    lo, hi = math.floor(pos), math.ceil(pos)
    return ordered[lo] if lo == hi else ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def mad(values: Sequence[float]) -> float | None:
    """Median absolute deviation."""

    center = median(values)
    if center is None:
        return None
    return median([abs(v - center) for v in values])


def sign_test_p(differences: Iterable[Any]) -> dict[str, Any]:
    """Two-sided exact sign test; zero differences are ignored."""

    nonzero = [d for d in differences if is_finite(d) and d != 0]
    n = len(nonzero)
    if not n:
        return {"p": 1, "n": 0, "positive": 0}
    positive = sum(1 for d in nonzero if d > 0)
    k = min(positive, n - positive)
    term = 0.5**n
    tail = term
    for i in range(1, k + 1):
        term = term * (n - i + 1) / i
        tail += term
    return {"p": min(1, 2 * tail), "n": n, "positive": positive}


def repetition_noise_floor(
    pairs: Iterable[Mapping[str, Any]],
    measurements: Mapping[str, Any],
    features: Sequence[str] = REFERENCE_FEATURES,
) -> dict[str, Any]:
    """|difference| distribution of repetition pairs per feature."""

    abs_diffs: dict[str, list[float]] = {}
    for pair in pairs:
        a = measurements.get(pair.get("a_id"))
        b = measurements.get(pair.get("b_id"))
        if not truthy(prop(a, "ok")) or not truthy(prop(b, "ok")):
            continue
        for feature in features:
            if not is_finite(prop(a, feature)) or not is_finite(prop(b, feature)):
                continue
            abs_diffs.setdefault(feature, []).append(abs(a[feature] - b[feature]))
    floor: dict[str, Any] = {}
    for feature in features:
        values = abs_diffs.get(feature, [])
        floor[feature] = (
            {
                "n": len(values),
                "median_abs": _round(median(values)),
                "p75_abs": _round(quantile(values, 0.75)),
                "mad": _round(mad(values)),
            }
            if values
            else {"n": 0}
        )
    return floor


def paired_differences(
    pairs: Iterable[Mapping[str, Any]],
    measurements: Mapping[str, Any],
    features: Sequence[str] = REFERENCE_FEATURES,
) -> dict[str, dict[str, Any]]:
    """(emotion - neutral) per feature, bucketed by ``"<emotion>|<intensity or ->"``."""

    buckets: dict[str, dict[str, Any]] = {}
    for pair in pairs:
        target = measurements.get(pair.get("target_id"))
        neutral = measurements.get(pair.get("neutral_id"))
        if not truthy(prop(target, "ok")) or not truthy(prop(neutral, "ok")):
            continue
        intensity = coalesce(prop(pair, "intensity"), None)
        bucket_key = (
            f"{js_str(prop(pair, 'emotion'))}|{'-' if intensity is None else js_str(intensity)}"
        )
        bucket = buckets.setdefault(
            bucket_key,
            {"emotion": prop(pair, "emotion"), "intensity": intensity, "diffs": {}, "pairs": 0},
        )
        bucket["pairs"] += 1
        for feature in features:
            a, b = prop(target, feature), prop(neutral, feature)
            if not is_finite(a) or not is_finite(b):
                continue
            bucket["diffs"].setdefault(feature, []).append(a - b)
    return buckets


def summarize_bucket(
    bucket: Mapping[str, Any], features: Sequence[str] = REFERENCE_FEATURES
) -> dict[str, Any]:
    """Per feature: n, median, q25, q75, MAD, sign agreement rate, sign direction, p."""

    per_feature: dict[str, Any] = {}
    for feature in features:
        diffs = bucket["diffs"].get(feature, [])
        if not diffs:
            per_feature[feature] = {"n": 0}
            continue
        test = sign_test_p(diffs)
        n, positive = test["n"], test["positive"]
        per_feature[feature] = {
            "n": len(diffs),
            "median": _round(median(diffs)),
            "q25": _round(quantile(diffs, 0.25)),
            "q75": _round(quantile(diffs, 0.75)),
            "mad": _round(mad(diffs)),
            "sign_rate": _round(max(positive, n - positive) / n if n else None, 3),
            "sign_direction": 1 if positive * 2 > n else -1 if positive * 2 < n else 0,
            "p_sign": _round(test["p"], 6),
        }
    return {
        "emotion": prop(bucket, "emotion"),
        "intensity": prop(bucket, "intensity"),
        "pairs": prop(bucket, "pairs"),
        "per_feature": per_feature,
    }


AXIS_TO_CORPUS_EMOTION = {
    "ravdess": {
        "neutral": "neutral",
        "happy": "happy",
        "sad": "sad",
        "angry": "angry",
        "anxious": "fearful",
        "affectionate": None,
        "wistful": None,
    },
}


def axes_without_reference(corpus_id: str) -> list[str]:
    mapping = AXIS_TO_CORPUS_EMOTION.get(corpus_id, {})
    return [axis for axis, value in mapping.items() if not value]
