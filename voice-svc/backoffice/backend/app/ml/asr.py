"""Transcripts for the content gate: faster-whisper, in process, on the CPU.

The gate compares the transcript with the script (``app.domain.voice.quality_gate``); this module
only produces the transcript. The language is forced — auto-detection on a three-second clip is
its own source of errors — and VAD is off so a clip that is mostly breath still transcribes to
whatever the model hears.

The model (``large-v3``, about 3 GB) downloads on first use into ``<ml cache>/whisper`` and stays
there: the cache lives on the work volume, not in the image.
"""

import asyncio
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .errors import MlDependencyError

MODEL_SIZE = "large-v3"
COMPUTE_TYPE = "int8"
BEAM_SIZE = 5
SAMPLE_RATE = 16000

_MODELS: dict[str, Any] = {}


def load_model(cache_dir: Path | str) -> Any:
    """One model per process, like the speaker model."""

    key = str(cache_dir)
    if key not in _MODELS:
        try:
            from faster_whisper import WhisperModel  # noqa: PLC0415 - optional extra `ml`
        except ImportError as cause:
            raise MlDependencyError("faster-whisper", "전사 게이트(ASR)") from cause
        _MODELS[key] = WhisperModel(
            MODEL_SIZE,
            device="cpu",
            compute_type=COMPUTE_TYPE,
            download_root=str(Path(cache_dir) / "whisper"),
        )
    return _MODELS[key]


def transcribe(
    clips: Iterable[Mapping[str, Any]], *, language: str, cache_dir: Path | str
) -> dict[Any, str | None]:
    """``[{id, wav}]`` -> ``{id: transcript | None}``; a clip that fails transcribes to ``None``."""

    model = load_model(cache_dir)
    try:
        import soundfile  # noqa: PLC0415
    except ImportError as cause:
        raise MlDependencyError("soundfile", "전사 게이트(ASR)") from cause

    out: dict[Any, str | None] = {}
    for clip in list(clips):
        try:
            # The 16 kHz mono wav goes in as an array: handing faster-whisper a path makes it
            # decode through PyAV, and 1.2.1 does not work with the av the lock resolves.
            signal, rate = soundfile.read(str(clip["wav"]), dtype="float32", always_2d=True)
            if rate != SAMPLE_RATE:
                raise ValueError(f"expected {SAMPLE_RATE} Hz, got {rate}")
            segments, _info = model.transcribe(
                signal.mean(axis=1), language=language, beam_size=BEAM_SIZE, vad_filter=False
            )
            out[clip["id"]] = " ".join(segment.text.strip() for segment in segments).strip()
        except Exception:  # noqa: BLE001 - one bad file must not stop the batch
            out[clip["id"]] = None
    return out


async def transcribe_async(
    clips: Iterable[Mapping[str, Any]], *, language: str, cache_dir: Path | str
) -> dict[Any, str | None]:
    rows = list(clips)
    return await asyncio.to_thread(transcribe, rows, language=language, cache_dir=cache_dir)
