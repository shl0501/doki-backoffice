"""Predicted naturalness for the MOS gate: UTMOS (``utmos22_strong``) through ``torch.hub``.

The score is not about emotion — it is "does this sound like a person speaking". It can mark a
whisper or a shout down; the pass mark is the speaker's own neutral pool (5th percentile), not an
absolute number.

``torch.hub`` fetches the model code from GitHub and the checkpoint on first use, into
``<ml cache>/torch`` (``torch.hub.set_dir``) so it survives a container rebuild. The repository is
pinned to a tag; ``trust_repo=True`` runs that code in the worker process.
"""

import asyncio
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .errors import MlDependencyError

HUB_REPO = "tarepan/SpeechMOS:v1.2.0"
HUB_MODEL = "utmos22_strong"
SAMPLE_RATE = 16000

_MODELS: dict[str, Any] = {}


def load_model(cache_dir: Path | str) -> Any:
    key = str(cache_dir)
    if key not in _MODELS:
        try:
            import torch  # noqa: PLC0415 - optional extra `ml`
        except ImportError as cause:
            raise MlDependencyError("torch", "자연스러움 게이트(UTMOS)") from cause
        torch.hub.set_dir(str(Path(cache_dir) / "torch"))
        _MODELS[key] = torch.hub.load(HUB_REPO, HUB_MODEL, trust_repo=True).to("cpu").eval()
    return _MODELS[key]


def score(clips: Iterable[Mapping[str, Any]], *, cache_dir: Path | str) -> dict[Any, float | None]:
    """``[{id, wav}]`` (16 kHz mono) -> ``{id: MOS | None}``."""

    model = load_model(cache_dir)
    import soundfile  # noqa: PLC0415
    import torch  # noqa: PLC0415

    out: dict[Any, float | None] = {}
    for clip in list(clips):
        try:
            signal, rate = soundfile.read(str(clip["wav"]), dtype="float32", always_2d=True)
            wave = torch.from_numpy(signal.mean(axis=1)).unsqueeze(0)
            with torch.no_grad():
                out[clip["id"]] = float(model(wave, rate).squeeze().item())
        except Exception:  # noqa: BLE001 - one bad file must not stop the batch
            out[clip["id"]] = None
    return out


async def score_async(
    clips: Iterable[Mapping[str, Any]], *, cache_dir: Path | str
) -> dict[Any, float | None]:
    rows = list(clips)
    return await asyncio.to_thread(score, rows, cache_dir=cache_dir)
