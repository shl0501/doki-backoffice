"""The six literature-gate features from openSMILE's eGeMAPS v02 functionals.

This is the extractor the emotion-goldset scripts were selected with. It is **not** a declared
dependency and not in the worker image: install it by hand where you want it
(``uv pip install opensmile``; 2.6.0 resolves against this lock). openSMILE's licence covers
research and non-commercial use; a commercial deployment needs that settled before it becomes
an extra.

openSMILE's native reader does not take non-ASCII paths on Windows, so the signal is read with
soundfile and handed over as an array.
"""

import asyncio
from collections.abc import Iterable, Mapping
from typing import Any

from .errors import MlDependencyError

EXTRACTOR = "opensmile"

FUNCTIONAL_NAMES = {
    "f0_mean": "F0semitoneFrom27.5Hz_sma3nz_amean",
    "f0_range": "F0semitoneFrom27.5Hz_sma3nz_pctlrange0-2",
    "alpha_ratio": "alphaRatioV_sma3nz_amean",
    "hammarberg": "hammarbergIndexV_sma3nz_amean",
    "hnr": "HNRdBACF_sma3nz_amean",
    "jitter": "jitterLocal_sma3nz_amean",
}

_SMILE: Any = None


def _smile() -> Any:
    global _SMILE  # noqa: PLW0603 - one extractor per process, like the speaker model
    if _SMILE is None:
        try:
            import opensmile  # noqa: PLC0415 - installed by hand, see the module docstring
        except ImportError as cause:
            raise MlDependencyError("opensmile", "감정 게이트 특성 측정(eGeMAPS)") from cause
        _SMILE = opensmile.Smile(
            feature_set=opensmile.FeatureSet.eGeMAPSv02,
            feature_level=opensmile.FeatureLevel.Functionals,
        )
    return _SMILE


def analyze(path: Any) -> dict[str, float] | None:
    smile = _smile()
    try:
        import soundfile  # noqa: PLC0415
    except ImportError as cause:
        raise MlDependencyError("soundfile", "감정 게이트 특성 측정(eGeMAPS)") from cause

    signal, rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    row = smile.process_signal(signal.mean(axis=1), rate).iloc[0]
    out = {key: float(row[name]) for key, name in FUNCTIONAL_NAMES.items()}
    # openSMILE reports 0 for every F0 functional when it found no voiced frame.
    return out if out["f0_mean"] > 0 else None


def measure(clips: Iterable[Mapping[str, Any]]) -> dict[Any, dict[str, float] | None]:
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
