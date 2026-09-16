"""app.ml.speaker_embed — numeric parity with voice-lab/py/speaker_embed.py, and lazy imports.

The tracked CLI is the oracle: its pure functions (``cosine``, ``dist_summary``) and its file-driven
modes (``centroid``, ``score``, ``calibrate``) are run here against the same inputs. No model is
downloaded except in the opt-in self-test at the bottom.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.config import DEFAULT_ML_CACHE_NAME, Settings
from app.ml.errors import MlError
from app.ml.speaker_embed import (
    CHECKPOINT_DIRNAME,
    EMBEDDING_MODEL,
    MIN_PAIRS_PER_LABEL,
    build_centroid,
    calibrate_threshold,
    checkpoint_dir,
    cosine,
    dist_summary,
    embeddings_from_rows,
    score_against_profile,
    selftest,
)
from tests.ml_support import BACKEND_ROOT, load_legacy, synthetic_embeddings, write_jsonl

legacy = load_legacy("speaker_embed")

SELFTEST_ENV = "VOICE_BACKOFFICE_ML_SELFTEST"


def emb_rows(embs: dict[str, list[float]]) -> list[dict[str, Any]]:
    return [{"id": key, "emb": value, "duration_s": 2.0} for key, value in embs.items()]


def run_legacy_mode(mode: str, tmp_path: Path, embs: dict[str, list[float]], **extra: Any) -> Any:
    """Drive one mode of the tracked CLI through its own jsonl contract and read the result."""

    infile = write_jsonl(tmp_path / f"{mode}.emb.jsonl", emb_rows(embs))
    out = tmp_path / f"{mode}.out.json"
    fields = {"infile": str(infile), "out": str(out), "profile": None, "pairs": None, **extra}
    args = SimpleNamespace(**fields)
    getattr(legacy, f"mode_{mode}")(args)
    return json.loads(out.read_text(encoding="utf-8"))


# ----- pure numerics against the oracle ----------------------------------------------------------


def test_cosine_matches_the_original() -> None:
    embs = synthetic_embeddings(4, dim=12)
    ids = list(embs)
    for i in range(len(ids)):
        for j in range(len(ids)):
            assert cosine(embs[ids[i]], embs[ids[j]]) == legacy.cosine(embs[ids[i]], embs[ids[j]])


@pytest.mark.parametrize(
    "values",
    [
        [],
        [0.5],
        [0.1, 0.2],
        [0.9, 0.1, 0.5, 0.5, 0.3],
        [-1.0, 0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0],
        [0.42] * 7,
    ],
)
def test_dist_summary_matches_the_original(values: list[float]) -> None:
    assert dist_summary(values) == legacy.dist_summary(values)


def test_dist_summary_uses_population_std_and_nearest_rank_percentiles() -> None:
    # Hand-computed: mean 3, population variance 2 over [1..5].
    summary = dist_summary([5.0, 1.0, 3.0, 2.0, 4.0])
    assert summary["count"] == 5
    assert summary["mean"] == 3.0
    assert summary["std"] == pytest.approx(2.0**0.5)
    assert (summary["min"], summary["max"]) == (1.0, 5.0)
    # round(0.10 * 4) == 0, round(0.50 * 4) == 2, round(0.90 * 4) == 4 (index into the sorted list).
    assert (summary["p10"], summary["p50"], summary["p90"]) == (1.0, 3.0, 5.0)


def test_dist_summary_of_a_single_value_reports_zero_std() -> None:
    assert dist_summary([2.5]) == {
        "count": 1,
        "mean": 2.5,
        "std": 0.0,
        "min": 2.5,
        "p10": 2.5,
        "p50": 2.5,
        "p90": 2.5,
        "max": 2.5,
    }


def test_centroid_matches_the_original(tmp_path: Path) -> None:
    embs = synthetic_embeddings(6, dim=10, seed=3)
    assert build_centroid(embs) == run_legacy_mode("centroid", tmp_path, embs)


def test_centroid_is_a_unit_vector_and_reports_its_members() -> None:
    embs = synthetic_embeddings(5, dim=16)
    artifact = build_centroid(embs)
    assert artifact["model"] == EMBEDDING_MODEL
    assert artifact["dim"] == 16
    assert artifact["member_count"] == 5
    assert artifact["member_ids"] == list(embs)
    assert sum(v * v for v in artifact["centroid"]) == pytest.approx(1.0)
    # C(5,2) within-pair cosines.
    assert artifact["within_pairs"]["count"] == 10
    assert set(artifact["to_centroid_by_id"]) == set(embs)


def test_centroid_needs_two_embeddings() -> None:
    with pytest.raises(MlError, match="centroid에는 임베딩 2개 이상이 필요합니다"):
        build_centroid(synthetic_embeddings(1))


def test_score_matches_the_original(tmp_path: Path) -> None:
    members = synthetic_embeddings(5, dim=10)
    profile = build_centroid(members)
    subjects = synthetic_embeddings(4, dim=10, seed=99)

    profile_path = tmp_path / "profile.json"
    profile_path.write_text(json.dumps(profile), encoding="utf-8")
    expected = run_legacy_mode("score", tmp_path, subjects, profile=str(profile_path))

    assert score_against_profile(subjects, profile) == expected


def test_calibrate_matches_the_original(tmp_path: Path) -> None:
    pytest.importorskip("numpy", reason="ml extra not installed")
    pytest.importorskip("sklearn", reason="ml extra not installed")

    embs = synthetic_embeddings(24, dim=32)
    ids = list(embs)
    pairs = [{"a": ids[i], "b": ids[i + 1], "label": "same"} for i in range(0, 22, 2)]
    pairs += [{"a": ids[i], "b": ids[23 - i], "label": "diff"} for i in range(11)]
    pairs.append({"a": "missing", "b": ids[0], "label": "same"})

    pairs_path = tmp_path / "pairs.json"
    pairs_path.write_text(json.dumps({"pairs": pairs}), encoding="utf-8")
    expected = run_legacy_mode("calibrate", tmp_path, embs, pairs=str(pairs_path))

    result = calibrate_threshold(embs, pairs)
    assert result == expected
    assert result["pair_counts"] == {"same": 11, "diff": 11, "skipped": 1}


def test_calibrate_refuses_too_few_pairs() -> None:
    embs = synthetic_embeddings(4)
    ids = list(embs)
    pairs = [{"a": ids[0], "b": ids[1], "label": "same"}]
    with pytest.raises(MlError, match="쌍이 부족합니다"):
        calibrate_threshold(embs, pairs)
    assert MIN_PAIRS_PER_LABEL == 10


def test_embeddings_from_rows_drops_everything_but_the_vector() -> None:
    embs = synthetic_embeddings(3)
    assert embeddings_from_rows(emb_rows(embs)) == embs


# ----- cache location ----------------------------------------------------------------------------


def test_checkpoint_dir_sits_under_the_configured_cache(tmp_path: Path) -> None:
    assert checkpoint_dir(tmp_path) == tmp_path / CHECKPOINT_DIRNAME


def test_default_cache_lives_under_the_work_root() -> None:
    settings = Settings()
    assert settings.ml_cache_dir == settings.work_root / DEFAULT_ML_CACHE_NAME
    assert settings.work_root.name == ".voice-work"


def test_an_explicit_work_root_moves_the_cache(tmp_path: Path) -> None:
    settings = Settings(voice_work_root=str(tmp_path))
    assert settings.work_root == tmp_path
    assert settings.ml_cache_dir == tmp_path / DEFAULT_ML_CACHE_NAME


def test_an_explicit_cache_dir_wins(tmp_path: Path) -> None:
    settings = Settings(voice_work_root=str(tmp_path), voice_ml_cache_dir=str(tmp_path / "hf"))
    assert settings.ml_cache_dir == tmp_path / "hf"


# ----- import laziness ---------------------------------------------------------------------------

HEAVY_MODULES = ("torch", "torchaudio", "speechbrain", "soundfile", "numpy", "sklearn")

LAZINESS_SCRIPT = f"""
import sys
import app.ml
import app.ml.speaker_embed
import app.ml.prosody
import app.media.ffmpeg
print(",".join(m for m in {HEAVY_MODULES!r} if m in sys.modules))
"""


def test_importing_app_ml_does_not_import_torch() -> None:
    result = subprocess.run(
        [sys.executable, "-c", LAZINESS_SCRIPT],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "", f"heavy imports leaked: {result.stdout.strip()}"


# The API image installs no `ml` extra. Blocking the optional packages proves the modules still
# import there, that the pure numerics still run, and that the heavy paths say what is missing.
WITHOUT_EXTRA_SCRIPT = f"""
import sys

BLOCKED = set({HEAVY_MODULES!r}) | {{"torch", "parselmouth"}}

class Block:
    def find_module(self, name, path=None):
        return self.find_spec(name, path)

    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError(f"blocked: {{name}}")
        return None

sys.meta_path.insert(0, Block())
for name in list(sys.modules):
    if name.split(".")[0] in BLOCKED:
        del sys.modules[name]

import app.main  # the API image imports this without the extra
import app.media.ffmpeg
import app.ml
from app.ml import prosody, speaker_embed
from app.ml.errors import MlDependencyError

assert speaker_embed.dist_summary([1.0, 2.0, 3.0])["mean"] == 2.0
assert speaker_embed.cosine([1.0, 0.0], [1.0, 0.0]) == 1.0
assert speaker_embed.build_centroid({{"a": [1.0, 0.0], "b": [0.0, 1.0]}})["dim"] == 2
assert prosody.prosody_gate({{"id": "c", "wav": "c.wav", "text": "하늘."}},
                            contours={{"c": {{"ok": True, "contour": "rise",
                                             "final_delta_st": 9.0}}}})["passed"] is False

for call in (
    lambda: speaker_embed.load_model("cache"),
    lambda: speaker_embed.load_wav_16k_mono("x.wav"),
    lambda: prosody.analyze("x.wav"),
):
    try:
        call()
    except MlDependencyError as error:
        assert "uv sync --extra ml" in str(error), error
    else:
        raise AssertionError("optional dependency error expected")
print("ok")
"""


def test_the_modules_work_with_the_extra_uninstalled() -> None:
    result = subprocess.run(
        [sys.executable, "-c", WITHOUT_EXTRA_SCRIPT],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("ok")


# ----- opt-in real model -------------------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get(SELFTEST_ENV) != "1",
    reason=f"set {SELFTEST_ENV}=1 to download ECAPA and run the real self-test",
)
def test_ecapa_selftest(tmp_path: Path) -> None:
    result = selftest(cache_dir=os.environ.get("VOICE_ML_CACHE_DIR") or tmp_path)
    assert result["checks"] == {
        "dim_192": True,
        "deterministic": True,
        "distinct_signals_not_identical": True,
    }
    assert result["ok"] is True
