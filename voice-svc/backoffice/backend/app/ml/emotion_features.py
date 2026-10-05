"""The six literature-gate features, measured with Praat to the eGeMAPS v02 definitions.

``prosody.extra_features`` measures look-alikes with other definitions (whole-utterance spectrum,
p5-p95 range, F0 median); on the emotion-goldset clips those rank clips differently from eGeMAPS
(Spearman 0.65-0.78 for F0 range, alpha ratio and Hammarberg). Here everything is taken over
**voiced frames only**, as the arithmetic mean of per-frame values — that brings the first four
to 0.93-0.99. HNR (0.71) and jitter (0.57) stay apart: openSMILE has its own algorithms for both.

    f0_mean      F0 in semitones from 27.5 Hz, mean
    f0_range     F0 semitone 20th-80th percentile range
    alpha_ratio  per-frame 10·log10(E[1-5 kHz] / E[50-1000 Hz]), mean
    hammarberg   per-frame (0-2 kHz peak dB − 2-5 kHz peak dB), mean
    hnr          per-frame harmonics-to-noise ratio (dB), mean
    jitter       local jitter (Praat, whole utterance), percent

Input is the 16 kHz mono PCM wav ``ffmpeg.to_wav_16k_mono`` writes.
"""

import asyncio
import math
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .errors import MlDependencyError

EXTRACTOR = "praat"

PITCH_FLOOR = 75.0
PITCH_CEILING = 500.0
SEMITONE_REFERENCE_HZ = 27.5
TIME_STEP = 0.01
FRAME_SECONDS = 0.02
MIN_VOICED_FRAMES = 20
MIN_FRAMES = 5


def _imports() -> tuple[Any, Any]:
    try:
        import numpy as np  # noqa: PLC0415 - optional extra `ml`
        import parselmouth  # noqa: PLC0415
    except ImportError as cause:
        raise MlDependencyError("numpy·praat-parselmouth", "감정 게이트 특성 측정") from cause
    return np, parselmouth


def analyze(path: Path | str) -> dict[str, float] | None:
    """One file's features, or ``None`` when there is too little voiced speech to measure."""

    np, parselmouth = _imports()

    snd = parselmouth.Sound(str(path))
    rate = round(snd.sampling_frequency)
    samples = np.asarray(snd.values[0], dtype=np.float64)
    pitch = snd.to_pitch(
        time_step=TIME_STEP, pitch_floor=PITCH_FLOOR, pitch_ceiling=PITCH_CEILING
    )
    f0 = pitch.selected_array["frequency"]
    times = pitch.xs()
    voiced = f0 > 0
    if int(voiced.sum()) < MIN_VOICED_FRAMES:
        return None

    semitones = 12 * np.log2(f0[voiced] / SEMITONE_REFERENCE_HZ)
    low_st, high_st = np.percentile(semitones, [20, 80])
    out: dict[str, float] = {
        "f0_mean": float(semitones.mean()),
        "f0_range": float(high_st - low_st),
    }

    # Short-time spectrum of each voiced frame.
    size = round(FRAME_SECONDS * rate)
    window = np.hamming(size)
    freqs = np.fft.rfftfreq(size, 1.0 / rate)
    low_band = (freqs >= 50) & (freqs < 1000)
    high_band = (freqs >= 1000) & (freqs <= 5000)
    lower_peak_band = freqs <= 2000
    upper_peak_band = (freqs > 2000) & (freqs <= 5000)
    alphas, hammarbergs = [], []
    for time in times[voiced]:
        start = round(time * rate) - size // 2
        if start < 0 or start + size > samples.size:
            continue
        power = np.abs(np.fft.rfft(samples[start : start + size] * window)) ** 2
        low_energy, high_energy = power[low_band].sum(), power[high_band].sum()
        if low_energy > 0 and high_energy > 0:
            alphas.append(10 * math.log10(high_energy / low_energy))
        lower_peak, upper_peak = power[lower_peak_band].max(), power[upper_peak_band].max()
        if lower_peak > 0 and upper_peak > 0:
            hammarbergs.append(10 * math.log10(lower_peak / upper_peak))
    if len(alphas) >= MIN_FRAMES:
        out["alpha_ratio"] = float(np.mean(alphas))
    if len(hammarbergs) >= MIN_FRAMES:
        out["hammarberg"] = float(np.mean(hammarbergs))

    try:
        harmonicity = snd.to_harmonicity_cc(time_step=TIME_STEP, minimum_pitch=PITCH_FLOOR)
        hnr = np.asarray(harmonicity.values).ravel()
        on_voiced = np.interp(harmonicity.xs(), times, voiced.astype(float)) > 0.5
        hnr = hnr[on_voiced & np.isfinite(hnr) & (hnr > -100.0)]  # silent frames hold -200
        if hnr.size >= MIN_FRAMES:
            out["hnr"] = float(hnr.mean())
    except Exception:  # noqa: BLE001 - one missing feature must not lose the others
        pass
    try:
        points = parselmouth.praat.call(
            snd, "To PointProcess (periodic, cc)", PITCH_FLOOR, PITCH_CEILING
        )
        jitter = parselmouth.praat.call(points, "Get jitter (local)", 0, 0, 0.0001, 0.02, 1.3)
        if math.isfinite(jitter):
            out["jitter"] = float(jitter) * 100.0
    except Exception:  # noqa: BLE001
        pass
    return out


def measure(clips: Iterable[Mapping[str, Any]]) -> dict[Any, dict[str, float] | None]:
    """``[{id, wav}]`` -> ``{id: features | None}``; an unreadable file measures ``None``."""

    out: dict[Any, dict[str, float] | None] = {}
    for clip in list(clips):
        try:
            out[clip["id"]] = analyze(clip["wav"])
        except MlDependencyError:
            raise
        except Exception:  # noqa: BLE001 - one bad file must not stop the batch
            out[clip["id"]] = None
    return out


async def measure_async(clips: Iterable[Mapping[str, Any]]) -> dict[Any, dict[str, float] | None]:
    rows = list(clips)
    return await asyncio.to_thread(measure, rows)
