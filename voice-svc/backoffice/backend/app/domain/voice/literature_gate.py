"""Literature emotion gate: does a clip carry its axis' acoustic signature strongly enough.

Ported from emotion-goldset, gate_spec v15 (`goldset/features.py`,
`goldset/gates/literature.py`).

Directions are fixed by the literature (Juslin & Laukka 2003) and never tuned on measurements or
human labels. Sizes cannot be carried over from the literature, so every feature is read as a
robust z-score against a pool of the same speaker's neutral takes, and the two pass marks per
axis are read off that same pool: a clip has to sit further toward the axis than nine out of ten
calmly read neutral takes do. A clip that misses is a script problem (cue + text), not a reason
to move the gate.

    projection  = mean signed z over the axis' features          >= T[axis]   (how strong)
    contrast    = weakest discriminating evidence vs other axes  >= D[axis]   (how clean)

Only the projection blocks. The contrast is measured and stored (``clean``, ``nearest``) for the
review screen but no longer fails a clip (2026-10-07): on 268 blind-rated goldset clips the ones
it rejected were heard as the target axis as often as the ones it kept (83/103 vs 68/86), and a
listener picked the axis it named as the neighbour once in 103. A weak projection does matter
(36/79). It was also what folded happy and anxious — happy differs from angry on HNR alone, so
the rule asked a happy clip to be clearer than the speaker's neutral.

Pure: no numpy, no I/O. Feature extraction lives behind ``EmotionFeaturePort``.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ._js import is_finite

GATE_KIND = "literature"

# The six canonical features every extractor reports (eGeMAPS definitions, voiced frames only).
FEATURES = ("f0_mean", "f0_range", "alpha_ratio", "hammarberg", "hnr", "jitter")

# Axis -> {feature: sign}. Loudness is absent on purpose (Fish normalizes it), tempo too.
# The two low-arousal axes share F0/energy and split on micro-structure: irregular (sad, jitter
# up) versus regular (affectionate, jitter down).
LITERATURE_DIRECTIONS: dict[str, dict[str, int]] = {
    "angry": {"f0_mean": 1, "f0_range": 1, "alpha_ratio": 1, "hnr": -1},
    "happy": {"f0_mean": 1, "f0_range": 1, "alpha_ratio": 1},
    "anxious": {"f0_mean": 1, "hnr": -1, "jitter": 1},
    "sad": {"f0_mean": -1, "f0_range": -1, "alpha_ratio": -1, "hammarberg": 1, "jitter": 1},
    "affectionate": {
        "f0_mean": -1,
        "f0_range": -1,
        "alpha_ratio": -1,
        "hammarberg": 1,
        "jitter": -1,
    },
}

GATED_AXES = tuple(LITERATURE_DIRECTIONS)

NEUTRAL_PASS_RATE = 0.1  # share of neutral takes allowed past each of the two marks
MAD_SCALE = 1.4826
MIN_POOL_CLIPS = 30
MIN_CONTROL_CLIPS = 20


def _finite(values: Iterable[Any]) -> list[float]:
    return [float(v) for v in values if v is not None and is_finite(v)]


def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile (numpy's default), ``q`` in 0..100."""

    ordered = sorted(values)
    if not ordered:
        raise ValueError("percentile of an empty sequence")
    rank = (len(ordered) - 1) * q / 100.0
    low = math.floor(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def pool_stats(rows: Iterable[Mapping[str, Any] | None]) -> dict[str, dict[str, float]]:
    """Per-feature ``{median, mad, n}`` over the neutral pool (unmeasured features are absent)."""

    measured = [row for row in rows if row]
    stats: dict[str, dict[str, float]] = {}
    for feature in FEATURES:
        values = _finite(row.get(feature) for row in measured)
        if not values:
            continue
        median = percentile(values, 50)
        mad = percentile([abs(value - median) for value in values], 50)
        stats[feature] = {"median": median, "mad": mad, "n": len(values)}
    return stats


def z_scores(
    features: Mapping[str, Any] | None, stats: Mapping[str, Mapping[str, float]]
) -> dict[str, float]:
    out: dict[str, float] = {}
    for feature in FEATURES:
        value = (features or {}).get(feature)
        stat = stats.get(feature)
        if value is None or not is_finite(value) or not stat:
            continue
        scale = MAD_SCALE * (stat.get("mad") or 0.0)
        if scale and math.isfinite(scale):
            out[feature] = (float(value) - stat["median"]) / scale
    return out


def projection(z: Mapping[str, float], axis: str) -> float | None:
    """Mean signed z over the axis' features that were measured."""

    signed = [sign * z[f] for f, sign in LITERATURE_DIRECTIONS.get(axis, {}).items() if f in z]
    return sum(signed) / len(signed) if signed else None


def discriminating_evidence(z: Mapping[str, float], axis: str, other: str) -> float | None:
    """Evidence for ``axis`` over ``other``, on the features where their directions differ.

    A feature both axes share with the same sign cannot tell them apart and is left out; a
    feature only one of them names counts as 0 on the other side. Subtracting projections instead
    would make a subset pair (happy inside angry) lose structurally.
    """

    mine, theirs = LITERATURE_DIRECTIONS[axis], LITERATURE_DIRECTIONS[other]
    values = []
    for feature in set(mine) | set(theirs):
        a, b = mine.get(feature, 0), theirs.get(feature, 0)
        if a == b or feature not in z:
            continue
        values.append((a - b) / 2.0 * z[feature])
    return sum(values) / len(values) if values else None


def measure(axis: str, features: Mapping[str, Any] | None, stats: Mapping[str, Any]) -> Any:
    """``{projection, contrast, nearest, z}`` for one clip on one axis, or ``None``."""

    z = z_scores(features, stats)
    strength = projection(z, axis)
    if strength is None:
        return None
    others = {
        other: evidence
        for other in LITERATURE_DIRECTIONS
        if other != axis and (evidence := discriminating_evidence(z, axis, other)) is not None
    }
    nearest = min(others, key=lambda key: others[key]) if others else None
    contrast = others[nearest] if nearest else strength
    return {"projection": strength, "contrast": contrast, "nearest": nearest, "z": z}


def control_thresholds(
    control: Iterable[tuple[str | None, Mapping[str, Any] | None]],
    stats: Mapping[str, Any],
    *,
    fpr: float = NEUTRAL_PASS_RATE,
) -> dict[str, dict[str, Any]]:
    """Per-axis pass marks from a control set: the ``1 - fpr`` quantile of each measure.

    The emotion-goldset way (gate_spec v15). The pipeline uses :func:`pool_thresholds` instead:
    on the goldset clips the two give the same verdict for 97% of takes, because a neutral
    sentence under another axis' cue scores like a calmly read one — synthesizing a control set
    per speaker bought nothing.

    ``control`` is ``(cue_axis, features)`` per clip — ``cue_axis`` is the axis whose cue the
    neutral sentence carried (``None`` for a ``[calm]`` pool clip). A clip is not a control for
    its own cue's axis. An axis left with too few controls gets no entry (and is not gated).
    """

    rows = [(cue_axis, features) for cue_axis, features in control if features]
    out: dict[str, dict[str, Any]] = {}
    for axis in LITERATURE_DIRECTIONS:
        strengths, contrasts = [], []
        for cue_axis, features in rows:
            if cue_axis == axis:
                continue
            measured = measure(axis, features, stats)
            if measured is None:
                continue
            strengths.append(measured["projection"])
            contrasts.append(measured["contrast"])
        if len(strengths) < MIN_CONTROL_CLIPS:
            continue
        quantile = 100.0 * (1.0 - fpr)
        out[axis] = {
            "projection": round(percentile(strengths, quantile), 4),
            "contrast": round(percentile(contrasts, quantile), 4),
            "n_control": len(strengths),
        }
    return out


def pool_thresholds(
    pool: Iterable[Mapping[str, Any] | None],
    stats: Mapping[str, Any],
    *,
    fpr: float = NEUTRAL_PASS_RATE,
) -> dict[str, dict[str, Any]]:
    """Per-axis pass marks from the neutral pool itself: the ``1 - fpr`` quantile of how far its
    own takes happen to sit toward each axis.

    The pool sets both the centre (``pool_stats``) and the marks, so by construction about ``fpr``
    of neutral takes clear each mark; a clip must clear both.
    """

    marks = control_thresholds(((None, row) for row in pool), stats, fpr=fpr)
    return {
        axis: {
            "projection": mark["projection"],
            "contrast": mark["contrast"],
            "n_pool": mark["n_control"],
        }
        for axis, mark in marks.items()
    }


def judge(
    axis: str,
    features: Mapping[str, Any] | None,
    stats: Mapping[str, Any] | None,
    thresholds: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """One clip's verdict.

    The verdict vocabulary is the arousal gate's (``ok | flat | unmeasured | no-rule``): re-clone
    and the review screen key on ``flat``. A clip fails on strength alone: ``reason`` is ``weak``
    (projection under T) or ``None``. ``clean`` says whether it also cleared the contrast mark —
    recorded for the reviewer, never a reason to fail.
    """

    if axis not in LITERATURE_DIRECTIONS:
        return {
            "kind": GATE_KIND,
            "passed": True,
            "verdict": "no-rule",
            "note": f"{axis}는 문헌 게이트 대상이 아니다",
        }
    marks = (thresholds or {}).get(axis)
    if not stats or not marks:
        return {
            "kind": GATE_KIND,
            "passed": True,
            "verdict": "unmeasured",
            "note": "기준(중립 풀)이 없다",
        }
    measured = measure(axis, features, stats)
    if measured is None:
        return {"kind": GATE_KIND, "passed": True, "verdict": "unmeasured", "note": "측정값이 없다"}

    z = measured["z"]
    cues = [
        {"metric": feature, "delta": round(sign * z[feature], 4), "agreed": sign * z[feature] > 0}
        for feature, sign in LITERATURE_DIRECTIONS[axis].items()
        if feature in z
    ]
    strong = measured["projection"] >= marks["projection"]
    clean = measured["contrast"] >= marks["contrast"]
    return {
        "kind": GATE_KIND,
        "passed": strong,
        "verdict": "ok" if strong else "flat",
        "reason": None if strong else "weak",
        "clean": clean,
        "projection": round(measured["projection"], 4),
        "contrast": round(measured["contrast"], 4),
        "nearest": measured["nearest"],
        "t_projection": marks["projection"],
        "t_contrast": marks["contrast"],
        "agreed": sum(1 for cue in cues if cue["agreed"]),
        "need": len(cues),
        "cues": cues,
    }


def gate_record(verdict: Mapping[str, Any]) -> dict[str, Any] | None:
    """The part of a verdict stored per attempt (``attempts[].emotion_gate``)."""

    if verdict.get("kind") != GATE_KIND or "projection" not in verdict:
        return None
    keys = ("kind", "reason", "clean", "projection", "contrast", "nearest")
    return {key: verdict.get(key) for key in (*keys, "t_projection", "t_contrast")}
