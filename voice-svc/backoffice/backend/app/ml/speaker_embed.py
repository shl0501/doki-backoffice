"""Speaker embedding (ECAPA-TDNN, ``speechbrain/spkrec-ecapa-voxceleb``) as in-process functions.

Merges two legacy pieces:

- ``voice-lab/py/speaker_embed.py`` — the numeric oracle. ``cosine``, ``dist_summary``, the
  centroid, the scoring and the EER calibration are ported line for line, so a value computed here
  equals the value the CLI wrote.
- ``voice-lab/lib/embedding-client.mjs`` — the orchestration. The jsonl round-trip, the
  ``Scripts\\python.exe`` venv path and ``VOICE_PIPELINE_VENV`` are gone; callers pass and receive
  Python objects.

Kept from the original: ``LocalStrategy.COPY`` for the checkpoint (and the fallback for
speechbrain builds whose ``from_hparams`` does not take that argument), ``soundfile`` for wav
reading, a resample only when the sample rate is not 16 kHz, and a model cache directory that is
configurable (``VOICE_ML_CACHE_DIR``, default ``<VOICE_WORK_ROOT>/hf-cache``).

Every heavy import is inside a function: importing this module pulls in nothing but the stdlib.
"""

import asyncio
import math
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from app.ml.errors import MlDependencyError, MlError

EMBEDDING_MODEL = "speechbrain/spkrec-ecapa-voxceleb"
EMBEDDING_DIM = 192
SAMPLE_RATE = 16000
# ``mode_calibrate`` refused to report a threshold below this many pairs on either side.
MIN_PAIRS_PER_LABEL = 10
# Sub-directory of the cache root that holds the fetched checkpoint (legacy: py/.cache/<name>).
CHECKPOINT_DIRNAME = "spkrec-ecapa-voxceleb"

# Keyed by (source, savedir): loading ECAPA costs seconds, and a batch run embeds many clips.
_MODELS: dict[tuple[str, str], Any] = {}


# -------------------------------------------------------------------------------------------
# Pure numerics (no optional dependency): the oracle in voice-lab/py/speaker_embed.py
# -------------------------------------------------------------------------------------------


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Dot product — both inputs are already unit vectors."""

    return float(sum(x * y for x, y in zip(a, b, strict=False)))


def dist_summary(values: Sequence[float]) -> dict[str, Any]:
    """count/mean/std/min/p10/p50/p90/max over a sorted copy (population std, nearest-rank pct)."""

    if not values:
        return {"count": 0}
    vals = sorted(values)
    n = len(vals)
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / n if n > 1 else 0.0

    def pct(p: float) -> float:
        idx = min(n - 1, max(0, int(round(p * (n - 1)))))
        return vals[idx]

    return {
        "count": n,
        "mean": mean,
        "std": math.sqrt(var),
        "min": vals[0],
        "p10": pct(0.10),
        "p50": pct(0.50),
        "p90": pct(0.90),
        "max": vals[-1],
    }


def embeddings_from_rows(rows: Iterable[Mapping[str, Any]]) -> dict[Any, list[float]]:
    """``[{id, emb}]`` -> ``{id: emb}`` (``load_embeddings``; a repeated id keeps the last)."""

    return {row["id"]: row["emb"] for row in rows}


def build_centroid(embeddings: Mapping[Any, Sequence[float]]) -> dict[str, Any]:
    """Normalized mean vector plus the within-pair and to-centroid distributions.

    Port of ``mode_centroid``. The sum is normalized, not averaged, which is the same direction.
    """

    embs = dict(embeddings)
    if len(embs) < 2:
        raise MlError("centroid에는 임베딩 2개 이상이 필요합니다")
    dim = len(next(iter(embs.values())))
    centroid = [0.0] * dim
    for vec in embs.values():
        for i, v in enumerate(vec):
            centroid[i] += v
    norm = math.sqrt(sum(v * v for v in centroid))
    centroid = [v / norm for v in centroid]
    ids = list(embs)
    within = [
        cosine(embs[ids[i]], embs[ids[j]])
        for i in range(len(ids))
        for j in range(i + 1, len(ids))
    ]
    to_centroid = {i: cosine(v, centroid) for i, v in embs.items()}
    return {
        "model": EMBEDDING_MODEL,
        "dim": dim,
        "member_count": len(ids),
        "member_ids": ids,
        "centroid": centroid,
        "within_pairs": dist_summary(within),
        "to_centroid": dist_summary(list(to_centroid.values())),
        "to_centroid_by_id": to_centroid,
    }


def score_against_profile(
    embeddings: Mapping[Any, Sequence[float]], profile: Mapping[str, Any]
) -> dict[str, Any]:
    """Cosine of every embedding against the profile centroid, plus the summary (``mode_score``)."""

    centroid = profile["centroid"]
    scores = {i: cosine(v, centroid) for i, v in embeddings.items()}
    return {
        "profile_members": profile.get("member_count"),
        "scores": scores,
        "summary": dist_summary(list(scores.values())),
    }


def calibrate_threshold(
    embeddings: Mapping[Any, Sequence[float]], pairs: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """EER threshold and AUC over labelled pairs (``mode_calibrate``).

    Needs numpy and scikit-learn; a pair naming an id with no embedding is skipped, as before.
    """

    same: list[float] = []
    diff: list[float] = []
    skipped = 0
    for pair in pairs:
        a, b = embeddings.get(pair["a"]), embeddings.get(pair["b"])
        if a is None or b is None:
            skipped += 1
            continue
        (same if pair["label"] == "same" else diff).append(cosine(a, b))
    if len(same) < MIN_PAIRS_PER_LABEL or len(diff) < MIN_PAIRS_PER_LABEL:
        raise MlError(
            f"쌍이 부족합니다 (same={len(same)}, diff={len(diff)}, skipped={skipped})"
        )

    try:
        import numpy as np  # noqa: PLC0415 - optional extra `ml`
        from sklearn.metrics import roc_auc_score, roc_curve  # noqa: PLC0415
    except ImportError as cause:  # pragma: no cover - exercised only without the extra
        raise MlDependencyError("numpy·scikit-learn", "화자 임계값 보정") from cause

    labels = np.concatenate([np.ones(len(same)), np.zeros(len(diff))])
    scores = np.array(same + diff)
    auc = float(roc_auc_score(labels, scores))
    fpr, tpr, thresholds = roc_curve(labels, scores)
    fnr = 1 - tpr
    idx = int(np.nanargmin(np.abs(fnr - fpr)))
    eer = float((fpr[idx] + fnr[idx]) / 2)
    threshold_eer = float(thresholds[idx])

    return {
        "model": EMBEDDING_MODEL,
        "pair_counts": {"same": len(same), "diff": len(diff), "skipped": skipped},
        "auc": auc,
        "eer": eer,
        "threshold_eer": threshold_eer,
        "same": dist_summary(same),
        "diff": dist_summary(diff),
    }


# -------------------------------------------------------------------------------------------
# Model and audio (torch / speechbrain / soundfile)
# -------------------------------------------------------------------------------------------


def checkpoint_dir(cache_dir: Path | str) -> Path:
    return Path(cache_dir) / CHECKPOINT_DIRNAME


def load_model(cache_dir: Path | str, *, source: str = EMBEDDING_MODEL) -> Any:
    """Load (and memoize) the ECAPA encoder on CPU, copying the checkpoint into ``cache_dir``.

    ``HF_HOME`` is pointed at ``cache_dir`` the way the JS pointed the child process at
    ``py/.cache``, unless the environment already sets it.
    """

    savedir = checkpoint_dir(cache_dir)
    key = (source, str(savedir))
    cached = _MODELS.get(key)
    if cached is not None:
        return cached

    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(Path(cache_dir)))
    try:
        import torch  # noqa: F401, PLC0415 - speechbrain needs it loaded first
    except ImportError as cause:
        raise MlDependencyError("torch", "화자 임베딩") from cause
    try:
        try:
            from speechbrain.inference.speaker import EncoderClassifier  # noqa: PLC0415
        except ImportError:  # speechbrain < 1.0
            from speechbrain.pretrained import EncoderClassifier  # noqa: PLC0415
    except ImportError as cause:
        raise MlDependencyError("speechbrain", "화자 임베딩") from cause

    kwargs = {
        "source": source,
        "savedir": str(savedir),
        "run_opts": {"device": "cpu"},
    }
    try:
        # The checkpoint is copied, not symlinked (Windows needs developer mode for links).
        from speechbrain.utils.fetching import LocalStrategy  # noqa: PLC0415

        model = EncoderClassifier.from_hparams(**kwargs, local_strategy=LocalStrategy.COPY)
    except (ImportError, TypeError):
        # speechbrain builds without the local_strategy argument fall back to their default.
        model = EncoderClassifier.from_hparams(**kwargs)
    model.eval()
    _MODELS[key] = model
    return model


def load_wav_16k_mono(path: Path | str) -> tuple[Any, float]:
    """Read a wav as ``(tensor(1, samples), seconds)``: mean-downmix, resample only if needed."""

    try:
        import soundfile  # noqa: PLC0415 - optional extra `ml`
        import torch  # noqa: PLC0415
    except ImportError as cause:
        raise MlDependencyError("soundfile·torch", "wav 읽기") from cause

    data, sr = soundfile.read(str(path), dtype="float32", always_2d=True)
    wav = torch.from_numpy(data.T)  # (channels, samples)
    if wav.size(0) > 1:
        wav = wav.mean(dim=0, keepdim=True)
    if sr != SAMPLE_RATE:
        import torchaudio  # noqa: PLC0415 - only a non-16k input pays this import

        wav = torchaudio.functional.resample(wav, sr, SAMPLE_RATE)
    return wav.to(torch.float32), wav.size(-1) / float(SAMPLE_RATE)


def embed_tensor(model: Any, wav: Any) -> list[float]:
    """Encode one waveform and L2-normalize. A zero or non-finite norm is an error, not a NaN."""

    import torch  # noqa: PLC0415 - reached only after load_model succeeded

    with torch.no_grad():
        emb = model.encode_batch(wav)
    vec = emb.squeeze().to(torch.float32)
    norm = vec.norm().item()
    if not math.isfinite(norm) or norm == 0:
        raise MlError("임베딩 norm이 0 또는 비유한값")
    return (vec / norm).tolist()


def embed_clips(
    clips: Iterable[Mapping[str, Any]],
    *,
    cache_dir: Path | str,
    model: Any = None,
    on_progress: Callable[[int, int, Any, float], None] | None = None,
) -> list[dict[str, Any]]:
    """``[{id, wav}]`` -> ``[{id, emb, duration_s}]`` (``mode_embed`` without the jsonl files)."""

    rows = list(clips)
    if not rows:
        raise MlError("입력 클립이 비어 있습니다")
    encoder = model if model is not None else load_model(cache_dir)
    out: list[dict[str, Any]] = []
    for index, row in enumerate(rows, 1):
        wav, duration = load_wav_16k_mono(row["wav"])
        out.append(
            {
                "id": row["id"],
                "emb": embed_tensor(encoder, wav),
                "duration_s": round(duration, 3),
            }
        )
        if on_progress is not None:
            on_progress(index, len(rows), row["id"], duration)
    return out


async def embed_clips_async(
    clips: Iterable[Mapping[str, Any]], *, cache_dir: Path | str, model: Any = None
) -> list[dict[str, Any]]:
    """``embed_clips`` on a worker thread, so an async caller never blocks its loop."""

    rows = list(clips)
    return await asyncio.to_thread(embed_clips, rows, cache_dir=cache_dir, model=model)


# -------------------------------------------------------------------------------------------
# Self-test (mode_selftest): synthetic tones, no corpus, but it does fetch the checkpoint
# -------------------------------------------------------------------------------------------


def selftest(*, cache_dir: Path | str, model: Any = None) -> dict[str, Any]:
    """Embed two synthetic harmonic tones and check dimension, determinism and separation."""

    try:
        import torch  # noqa: PLC0415 - optional extra `ml`
    except ImportError as cause:
        raise MlDependencyError("torch", "화자 임베딩 자체 점검") from cause

    encoder = model if model is not None else load_model(cache_dir)
    torch.manual_seed(7)

    def synth(f0: float, seed: int) -> Any:
        g = torch.Generator().manual_seed(seed)
        t = torch.arange(SAMPLE_RATE * 3, dtype=torch.float32) / SAMPLE_RATE
        sig = torch.zeros_like(t)
        for k, gain in ((1, 1.0), (2, 0.5), (3, 0.25), (5, 0.15)):
            sig += gain * torch.sin(2 * math.pi * f0 * k * t)
        sig += 0.05 * torch.randn(t.shape, generator=g)
        return (sig / sig.abs().max()).unsqueeze(0)

    low = synth(120, 1)
    high = synth(310, 2)
    emb_low_1 = embed_tensor(encoder, low)
    emb_low_2 = embed_tensor(encoder, low)
    emb_high = embed_tensor(encoder, high)

    checks = {
        "dim_192": len(emb_low_1) == EMBEDDING_DIM,
        "deterministic": cosine(emb_low_1, emb_low_2) > 0.999,
        "distinct_signals_not_identical": cosine(emb_low_1, emb_high) < 0.999,
    }
    return {
        "ok": all(checks.values()),
        "checks": checks,
        "self_cosine": cosine(emb_low_1, emb_low_2),
        "cross_cosine": cosine(emb_low_1, emb_high),
    }
