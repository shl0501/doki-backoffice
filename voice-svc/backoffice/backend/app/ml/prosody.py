"""Sentence-final intonation measurement (Praat via parselmouth), in process.

Merges two legacy pieces:

- ``voice-lab/py/prosody_check.py`` — the F0 contour and the auxiliary emotion features. Ported
  line for line (same window sizes, same rounding, same "leave it None and carry on" behaviour),
  so the numbers match the CLI that produced the recorded runs.
- ``voice-lab/lib/prosody-client.mjs`` — the orchestration only. The jsonl round-trip and the venv
  subprocess are gone. The **rules** (``expectationForText``, ``judgeContour``,
  ``JUDGED_EXPECTATIONS``, ``HARD_RISE_ST``) are not duplicated here: they live in
  :mod:`app.domain.voice.prosody_rules` and are called from there.

Field names are contract: the emotion gate reads ``contour`` and ``final_delta_st`` by name.

numpy and parselmouth are imported inside :func:`analyze`, so importing this module is free.
"""

import asyncio
import math
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from app.domain.voice.prosody_rules import (
    JUDGED_EXPECTATIONS,
    expectation_for_text,
    judge_contour,
)
from app.ml.errors import MlDependencyError

# Pitch tracking window (prosody_check.analyze).
TIME_STEP = 0.01
PITCH_FLOOR = 75.0
PITCH_CEILING = 500.0
# Sentence-final comparison windows: the last 0.18 s against the 0.30 s before it.
TAIL_SECONDS = 0.18
PREV_SECONDS = 0.48
# Linear-fit window for the slope, and the rise/fall decision boundary in semitones.
SLOPE_SECONDS = 0.4
CONTOUR_ST = 1.0
# Semitones are measured against this reference pitch.
SEMITONE_REFERENCE_HZ = 100.0

MIN_VOICED_FRAMES = 10
MIN_REGION_FRAMES = 3
MIN_SLOPE_FRAMES = 4

EXTRA_FEATURE_KEYS = (
    "f0_std_st",
    "f0_range_st",
    "intensity_mean_db",
    "intensity_std_db",
    "intensity_range_db",
    "hnr_mean_db",
    "voiced_rate_hz",
    "jitter_local_pct",
    "shimmer_local_pct",
    "alpha_ratio_db",
    "hammarberg_db",
)


def _imports() -> tuple[Any, Any]:
    try:
        import numpy as np  # noqa: PLC0415 - optional extra `ml`
        import parselmouth  # noqa: PLC0415
    except ImportError as cause:
        raise MlDependencyError("numpy·praat-parselmouth", "문미 억양 측정") from cause
    return np, parselmouth


def analyze(path: Path | str) -> dict[str, Any]:
    """Measure one file. ``{ok: True, …}`` or ``{ok: False, reason}`` — never a partial record."""

    np, parselmouth = _imports()

    snd = parselmouth.Sound(str(path))
    pitch = snd.to_pitch(
        time_step=TIME_STEP, pitch_floor=PITCH_FLOOR, pitch_ceiling=PITCH_CEILING
    )
    f0 = pitch.selected_array["frequency"]
    times = pitch.xs()
    voiced = f0 > 0
    if voiced.sum() < MIN_VOICED_FRAMES:
        return {"ok": False, "reason": f"voiced frames < {MIN_VOICED_FRAMES}"}

    v_times = times[voiced]
    v_f0 = f0[voiced]
    st = 12 * np.log2(v_f0 / SEMITONE_REFERENCE_HZ)

    t_end = v_times[-1]
    tail_mask = v_times >= t_end - TAIL_SECONDS
    prev_mask = (v_times >= t_end - PREV_SECONDS) & (v_times < t_end - TAIL_SECONDS)
    if tail_mask.sum() < MIN_REGION_FRAMES or prev_mask.sum() < MIN_REGION_FRAMES:
        return {"ok": False, "reason": "final region too short"}

    final_delta = float(np.median(st[tail_mask]) - np.median(st[prev_mask]))

    reg_mask = v_times >= t_end - SLOPE_SECONDS
    slope = 0.0
    if reg_mask.sum() >= MIN_SLOPE_FRAMES:
        coeffs = np.polyfit(v_times[reg_mask], st[reg_mask], 1)
        slope = float(coeffs[0])

    contour = (
        "rise"
        if final_delta >= CONTOUR_ST
        else "fall"
        if final_delta <= -CONTOUR_ST
        else "flat"
    )
    result = {
        "ok": True,
        "f0_median_hz": float(np.median(v_f0)),
        "final_delta_st": round(final_delta, 3),
        "final_slope_st_s": round(slope, 3),
        "voiced_ratio": round(float(voiced.mean()), 3),
        "contour": contour,
    }
    result.update(extra_features(snd, st, voiced, times))
    return result


def extra_features(snd: Any, st: Any, voiced: Any, times: Any) -> dict[str, Any]:
    """Auxiliary emotion measurements. A failed item stays ``None``; nothing raises."""

    np, parselmouth = _imports()

    out: dict[str, Any] = dict.fromkeys(EXTRA_FEATURE_KEYS)

    # Pitch movement. `range` is the p5..p95 spread, not min..max.
    if st.size >= 10:
        out["f0_std_st"] = round(float(np.std(st)), 3)
        lo, hi = np.percentile(st, [5, 95])
        out["f0_range_st"] = round(float(hi - lo), 3)

    # Energy, over the frames within 30 dB of the loudest one.
    try:
        intensity = snd.to_intensity(minimum_pitch=PITCH_FLOOR, time_step=TIME_STEP)
        values = np.asarray(intensity.values).ravel()
        values = values[np.isfinite(values)]
        loud = values[values > (values.max() - 30.0)] if values.size else values
        if loud.size >= 5:
            out["intensity_mean_db"] = round(float(np.mean(loud)), 2)
            out["intensity_std_db"] = round(float(np.std(loud)), 2)
            lo, hi = np.percentile(loud, [5, 95])
            out["intensity_range_db"] = round(float(hi - lo), 2)
    except Exception:  # noqa: BLE001 - auxiliary measurements fail quietly, by design
        pass

    # Mean harmonics-to-noise ratio.
    try:
        harmonicity = snd.to_harmonicity_cc(time_step=TIME_STEP, minimum_pitch=PITCH_FLOOR)
        hnr = np.asarray(harmonicity.values).ravel()
        hnr = hnr[np.isfinite(hnr) & (hnr > -100.0)]  # silent frames are filled with -200
        if hnr.size >= 5:
            out["hnr_mean_db"] = round(float(np.mean(hnr)), 2)
    except Exception:  # noqa: BLE001
        pass

    # Jitter is period-to-period wobble in length, shimmer in amplitude (Praat defaults).
    try:
        point_process = parselmouth.praat.call(
            snd, "To PointProcess (periodic, cc)", PITCH_FLOOR, PITCH_CEILING
        )
        jitter = parselmouth.praat.call(
            point_process, "Get jitter (local)", 0, 0, 0.0001, 0.02, 1.3
        )
        shimmer = parselmouth.praat.call(
            [snd, point_process], "Get shimmer (local)", 0, 0, 0.0001, 0.02, 1.3, 1.6
        )
        if math.isfinite(jitter):
            out["jitter_local_pct"] = round(float(jitter) * 100.0, 3)
        if math.isfinite(shimmer):
            out["shimmer_local_pct"] = round(float(shimmer) * 100.0, 3)
    except Exception:  # noqa: BLE001
        pass

    # Timbre. Computed over the whole utterance, voiced frames included.
    try:
        spectrum = snd.to_spectrum()
        low_energy = spectrum.get_band_energy(50, 1000)
        high_energy = spectrum.get_band_energy(1000, 5000)
        if low_energy > 0 and high_energy > 0:
            out["alpha_ratio_db"] = round(10.0 * math.log10(high_energy / low_energy), 2)
        ltas = parselmouth.praat.call(snd, "To Ltas", 100)
        low_peak = parselmouth.praat.call(ltas, "Get maximum", 0, 2000, "None")
        high_peak = parselmouth.praat.call(ltas, "Get maximum", 2000, 5000, "None")
        if math.isfinite(low_peak) and math.isfinite(high_peak):
            out["hammarberg_db"] = round(float(low_peak - high_peak), 2)
    except Exception:  # noqa: BLE001
        pass

    # Speech-rate proxy: unvoiced->voiced transitions per second, not syllables.
    span = float(times[-1] - times[0]) if times.size >= 2 else 0.0
    if span > 0.2:
        onsets = int(np.count_nonzero(voiced[1:] & ~voiced[:-1]))
        out["voiced_rate_hz"] = round(onsets / span, 3)
    return out


def measure_contours(clips: Iterable[Mapping[str, Any]]) -> dict[Any, dict[str, Any]]:
    """``[{id, wav}]`` -> ``{id: row}``. A file that cannot be measured yields ``ok: False``.

    Replaces ``measureContours``: same rows, no jsonl and no work directory.
    """

    rows = list(clips)
    out: dict[Any, dict[str, Any]] = {}
    for row in rows:
        try:
            result = analyze(row["wav"])
        except MlDependencyError:
            raise
        except Exception as error:  # noqa: BLE001 - one bad file must not stop the batch
            result = {"ok": False, "reason": f"{type(error).__name__}: {error}"}
        result["id"] = row["id"]
        out[row["id"]] = result
    return out


async def measure_contours_async(
    clips: Iterable[Mapping[str, Any]],
) -> dict[Any, dict[str, Any]]:
    """``measure_contours`` on a worker thread."""

    rows = list(clips)
    return await asyncio.to_thread(measure_contours, rows)


def prosody_gate(
    clip: Mapping[str, Any], *, contours: Mapping[Any, Mapping[str, Any]] | None = None
) -> dict[str, Any]:
    """One clip's intonation gate: ``{passed, expect, contour, …}``.

    Only ``JUDGED_EXPECTATIONS`` are judged; anything else, and any clip whose measurement failed,
    passes with ``note: "unmeasured"``. Pass ``contours`` to judge an already measured batch.
    """

    expect = expectation_for_text(clip.get("text"))
    if expect not in JUDGED_EXPECTATIONS:
        return {"passed": True, "expect": expect, "contour": None}
    clip_id = clip["id"]
    if contours is None:
        contours = measure_contours([{"id": clip_id, "wav": clip["wav"]}])
    contour = contours.get(clip_id)
    if not (contour and contour.get("ok")):
        return {"passed": True, "expect": expect, "contour": None, "note": "unmeasured"}
    verdict = judge_contour(expect, contour.get("contour"), contour.get("final_delta_st"))
    return {
        "passed": verdict != "violation",
        "expect": expect,
        "contour": contour.get("contour"),
        "final_delta_st": contour.get("final_delta_st"),
        "verdict": verdict,
    }


async def prosody_gate_async(clip: Mapping[str, Any]) -> dict[str, Any]:
    """``prosody_gate`` with the measurement on a worker thread."""

    return await asyncio.to_thread(prosody_gate, dict(clip))
