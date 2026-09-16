"""Helpers for the app.ml tests: importing the legacy oracles and synthesizing wav files.

The Node-era CLIs are the numeric oracle. Task 7 deleted ``voice-svc/voice-lab/``, so byte-identical
copies live in ``tests/legacy_oracles/`` (provenance and hashes: its README). They are never
modified — only loaded by path.
"""

import importlib.util
import math
import struct
import sys
import wave
from pathlib import Path
from types import ModuleType
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
LEGACY_PY_DIR = Path(__file__).resolve().parent / "legacy_oracles"

SAMPLE_RATE = 16000


def load_legacy(name: str) -> ModuleType:
    """Load ``legacy_oracles/<name>.py`` under a private module name, without running ``main``."""

    path = LEGACY_PY_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_legacy_{name}", path)
    if spec is None or spec.loader is None:  # pragma: no cover - only if the tree moves
        raise RuntimeError(f"원본 스크립트를 불러오지 못했습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    # 보관 사본에 __pycache__ 를 남기지 않는다 — 읽기만 한다.
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def unit_vector(values: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values]


def synthetic_embeddings(count: int, dim: int = 8, *, seed: int = 1) -> dict[str, list[float]]:
    """Deterministic unit vectors — no model, no randomness beyond a linear congruential state."""

    state = seed
    out: dict[str, list[float]] = {}
    for index in range(count):
        values: list[float] = []
        for _ in range(dim):
            state = (1103515245 * state + 12345) % 2147483648
            values.append(state / 2147483648 - 0.5)
        out[f"clip-{index:02d}"] = unit_vector(values)
    return out


def write_tone_wav(
    path: Path,
    *,
    start_hz: float = 180.0,
    end_hz: float = 180.0,
    seconds: float = 1.6,
    sample_rate: int = SAMPLE_RATE,
) -> Path:
    """A 16-bit mono wav holding a harmonic tone whose pitch glides from ``start_hz`` to ``end_hz``.

    Written with the stdlib ``wave`` module so the fixture needs no optional dependency.
    """

    total = int(sample_rate * seconds)
    frames = bytearray()
    phase = 0.0
    for index in range(total):
        position = index / total
        f0 = start_hz + (end_hz - start_hz) * position
        phase += 2 * math.pi * f0 / sample_rate
        sample = 0.0
        for harmonic, gain in ((1, 1.0), (2, 0.45), (3, 0.2), (4, 0.1)):
            sample += gain * math.sin(harmonic * phase)
        # A gentle fade keeps Praat from tracking the edges as pitch jumps.
        envelope = min(1.0, position / 0.05, (1.0 - position) / 0.05)
        frames += struct.pack("<h", int(max(-1.0, min(1.0, sample / 1.75)) * envelope * 30000))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(sample_rate)
        out.writeframes(bytes(frames))
    return path


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> Path:
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8"
    )
    return path
