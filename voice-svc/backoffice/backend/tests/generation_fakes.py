"""Test doubles for the generation pipeline: Fish, ffmpeg, the speaker model, prosody, ledger.

Same spirit as ``tests/fakes.py`` and ``tests/route_fakes.py``: nothing here opens a socket,
starts a subprocess or imports torch. :func:`write_resources` lays down a tiny
``resources/voice`` tree so a whole run fits in a temp directory.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.domain.voice.emotion_map import EMOTION_IDS

CLIP_SECONDS = 12.0
DEFAULT_SCORE = 0.95
CENTROID = [1.0, 0.0, 0.0]

BASE_SCRIPT_LINES = [f"기본 대본 {index}번 문장입니다." for index in range(10)]
VALIDATION_LINES = [f"검증 문장 {index}번입니다." for index in range(4)]


def _calibration_script(language: str = "ja") -> dict[str, Any]:
    return {
        "language": language,
        "lines": [
            {"emotion": emotion, "text": f"{emotion} {language} 보정 문장 {index}.", "cues": []}
            for emotion in EMOTION_IDS
            for index in range(2)
        ],
    }


def pipeline_config(**overrides: Any) -> dict[str, Any]:
    """A valid config set for tests; ``overrides`` are merged one level deep."""

    config: dict[str, Any] = {
        "set_name": "test",
        "voice_actor_name": "테스트 성우",
        "output_file": "artifacts/emotion-voices.test.json",
        "fish": {
            "tts_endpoint": "https://api.fish.audio/v1/tts",
            "voice_design_endpoint": "https://api.fish.audio/v1/voice-design",
            "model": "s2.1-pro-free",
            "tts_defaults": {"temperature": 0.7, "top_p": 0.7, "format": "mp3"},
        },
        "calibration": {
            "language_by_voice_language": {"ko": "ja", "ja": "ja", "en": "en"},
            "sort_by": "task_count",
            "voice_count": 2,
            "lines_per_emotion": 1,
            "diff_pair_count": 20,
            "seed": 7,
            "margin": 0.05,
            "sigma_mult": 3,
        },
        "voice_design": {
            "instruction": "밝고 또렷한 목소리",
            "language": "ko",
            "n": 2,
            "rounds_cap": 1,
            "seed": 11,
        },
        "base": {
            "script_file": "assets/base-script.txt",
            "clip_count": 3,
            "lines_per_clip": 2,
            "centroid_line_count": 3,
            "reanchor_margin": 0.02,
        },
        "emotion_loop": {
            "target_clips": 2,
            "target_seconds": 20,
            "min_clip_seconds": 4,
            "per_emotion_tts_cap": 6,
            "final_gate_min_delta": 0.03,
            "clone_max_seconds": 60,
            "reclone_retries": 0,
            "acceptance_evidence": False,
            "auto_stress_reps": 0,
        },
        "embedding": {"min_clip_seconds_embed": 1.5},
        "budget": {"tts_calls": 1000, "voice_design_requests": 5, "model_creates": 50},
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(config.get(key), dict):
            config[key] = {**config[key], **value}
        else:
            config[key] = value
    return config


def write_resources(root: Path, *, sets: dict[str, dict[str, Any]] | None = None) -> Path:
    """Write ``<root>/{config,assets,artifacts,data}`` and return the resources root."""

    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "assets").mkdir(parents=True, exist_ok=True)
    (root / "artifacts").mkdir(parents=True, exist_ok=True)
    (root / "data" / "emotion-reference").mkdir(parents=True, exist_ok=True)

    for name, config in (sets or {"test": pipeline_config()}).items():
        (root / "config" / f"pipeline-config.{name}.json").write_text(
            json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    assets = root / "assets"
    assets.joinpath("base-script.txt").write_text(
        "\n".join(BASE_SCRIPT_LINES) + "\n", encoding="utf-8"
    )
    for language in ("ja", "en"):
        assets.joinpath(f"calibration-script-{language}.json").write_text(
            json.dumps(_calibration_script(language), ensure_ascii=False), encoding="utf-8"
        )
    assets.joinpath("acceptance-script-ko.json").write_text(
        json.dumps({"lines": ["인수 문장 하나.", "인수 문장 둘."]}, ensure_ascii=False),
        encoding="utf-8",
    )
    assets.joinpath("acceptance-emotional-script-ko.json").write_text(
        json.dumps(
            {"lines": {emotion: [f"{emotion} 감정 인수 문장."] for emotion in EMOTION_IDS}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assets.joinpath("prosody-stress-script-ko.json").write_text(
        json.dumps(
            {"lines": {emotion: [f"{emotion} 스트레스 문장."] for emotion in EMOTION_IDS}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    root.joinpath("data", "emotion-reference", "emotion-reference.ravdess.json").write_text(
        json.dumps({"corpus": {"id": "ravdess"}, "axes": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    return root


def calibration_artifact() -> dict[str, Any]:
    """An artifact :func:`validate_calibration_artifact` accepts for :func:`pipeline_config`."""

    return {
        "version": 1,
        "generated_at": "2026-01-01T00:00:00.000Z",
        "t_op": 0.55,
        "eer": 0.04,
        "auc": 0.99,
        "threshold_eer": 0.5,
        "same": {"mean": 0.8, "std": 0.05, "p10": 0.75},
        "diff": {"mean": 0.1, "std": 0.05, "p90": 0.2},
        "meta": {
            "embedding": "speechbrain/spkrec-ecapa-voxceleb",
            "search": {"language": "ja", "sort_by": "task_count"},
            "params": {"margin": 0.05, "sigma_mult": 3},
            "voices": [{"reference_id": "cal-voice-0", "title": "성우 0"}],
        },
    }


@dataclass
class FakeFish:
    """Writes plausible files, records every call, and never touches the network."""

    voices: list[dict[str, Any]] | None = None
    clone_ids: list[str] = field(default_factory=list)
    inline_error: BaseException | None = None
    delete_error: BaseException | None = None
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    _clone_count: int = 0

    async def search_trained_voices(
        self, *, language: Any, sort_by: Any, limit: int
    ) -> list[dict[str, Any]]:
        self.calls.append(("search", {"language": language, "sort_by": sort_by, "limit": limit}))
        if self.voices is not None:
            return self.voices[:limit]
        return [
            {
                "reference_id": f"cal-voice-{index}",
                "title": f"성우 {index}",
                "languages": [language],
                "task_count": 100 - index,
                "like_count": 10,
                "author_id": f"author-{index}",
            }
            for index in range(limit)
        ]

    async def request_audio(
        self, *, endpoint: Any, model: Any, request: Any, output_path: str
    ) -> dict[str, Any]:
        self.calls.append(("tts", {"request": request, "output": output_path}))
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"ID3fake-audio")
        return {"status": "passed", "output": output_path, "bytes": 13}

    async def request_voice_design(
        self,
        *,
        endpoint: Any,
        instruction: Any,
        reference_text: Any,
        language: Any,
        n: Any,
        seed: Any,
    ) -> list[dict[str, Any]]:
        self.calls.append(
            (
                "voice-design",
                {
                    "instruction": instruction,
                    "n": n,
                    "seed": seed,
                    "language": language,
                    "reference_text": reference_text,
                },
            )
        )
        audio = base64.b64encode(b"RIFFfake").decode("ascii")
        return [
            {
                "id": f"cand-{index}",
                "audio_base64": audio,
                "text": reference_text,
                "duration_ms": 4000,
            }
            for index in range(int(n))
        ]

    async def create_clone_model(
        self,
        *,
        title: Any,
        clips: Any,
        visibility: str = "private",
        cover_image_path: Any = None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "clone",
                {
                    "title": title,
                    "clips": [clip["path"] for clip in clips],
                    "visibility": visibility,
                    "cover": cover_image_path,
                },
            )
        )
        if self._clone_count < len(self.clone_ids):
            reference_id = self.clone_ids[self._clone_count]
        else:
            reference_id = f"clone-{self._clone_count}"
        self._clone_count += 1
        return {"reference_id": reference_id, "state": "trained", "title": title}

    async def delete_voice_model(self, *, reference_id: Any) -> None:
        self.calls.append(("delete", {"reference_id": reference_id}))
        if self.delete_error is not None:
            raise self.delete_error

    async def tts_inline_reference(
        self,
        *,
        endpoint: Any,
        model: Any,
        request: Any,
        reference_path: str,
        reference_text: Any,
        output_path: str,
    ) -> dict[str, Any]:
        self.calls.append(("inline", {"reference": reference_path, "output": output_path}))
        if self.inline_error is not None:
            raise self.inline_error
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"ID3inline")
        return {"status": "passed", "output": output_path, "bytes": 9}

    def named(self, name: str) -> list[dict[str, Any]]:
        return [payload for kind, payload in self.calls if kind == name]


@dataclass
class FakeFfmpeg:
    """Creates the files the real encoder would, with durations the test decides."""

    durations: dict[str, float] = field(default_factory=dict)
    default_duration: float = CLIP_SECONDS
    covers: list[str] = field(default_factory=list)

    def _duration(self, path: str) -> float:
        return self.durations.get(Path(path).stem, self.default_duration)

    def save_base64_audio(self, base64_text: Any, output_path: Any) -> dict[str, Any]:
        target = Path(str(output_path))
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = base64.b64decode(str(base64_text))
        target.write_bytes(raw)
        return {"path": str(output_path), "bytes": len(raw)}

    async def to_wav_16k_mono(self, input_path: str, output_path: str) -> str:
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"RIFFwav")
        return output_path

    async def make_cover_image(self, *, text: str, color: str, output_path: str) -> str:
        self.covers.append(output_path)
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x89PNG")
        return output_path

    async def duration_seconds(self, path: str) -> float | None:
        return self._duration(path)

    async def prepare_for_embedding(
        self, clips: Any, wav_dir: str, *, min_seconds: float = 1.5
    ) -> dict[str, list[dict[str, Any]]]:
        directory = Path(wav_dir)
        directory.mkdir(parents=True, exist_ok=True)
        prepared: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for clip in clips:
            wav = directory / f"{clip['id']}.wav"
            wav.write_bytes(b"RIFFwav")
            duration = self._duration(str(clip["source"]))
            if duration < min_seconds:
                skipped.append({"id": clip["id"], "reason": f"too_short ({duration}s)"})
                continue
            prepared.append(
                {
                    "id": clip["id"],
                    "source": clip["source"],
                    "wav": str(wav),
                    "duration_s": duration,
                }
            )
        return {"prepared": prepared, "skipped": skipped}


@dataclass
class FakeSpeaker:
    """Cosines the test dictates; no numpy, no torch, no checkpoint."""

    scores: dict[str, float] = field(default_factory=dict)
    prefix_scores: dict[str, float] = field(default_factory=dict)
    # Scores handed out in order to ids starting with ``queue_prefix`` (a re-clone scores the
    # same gate ids twice, so the second round has to be able to differ from the first).
    queue: list[float] = field(default_factory=list)
    queue_prefix: str = "gate-"
    default_score: float = DEFAULT_SCORE
    within_p10: float = 0.9
    within_mean: float = 0.95
    centroid: list[float] = field(default_factory=lambda: list(CENTROID))
    embedded: list[list[Any]] = field(default_factory=list)

    def score_for(self, clip_id: Any) -> float:
        text = str(clip_id)
        if text in self.scores:
            return self.scores[text]
        if self.queue and text.startswith(self.queue_prefix):
            return self.queue.pop(0)
        for prefix, value in self.prefix_scores.items():
            if text.startswith(prefix):
                return value
        return self.default_score

    async def embed(self, clips: Any) -> dict[Any, list[float]]:
        rows = list(clips)
        self.embedded.append([clip["id"] for clip in rows])
        return {clip["id"]: [1.0, 0.0, 0.0] for clip in rows}

    def build_centroid(self, embeddings: Any) -> dict[str, Any]:
        ids = list(embeddings)
        summary = {
            "n": len(ids),
            "mean": self.within_mean,
            "std": 0.01,
            "p10": self.within_p10,
            "min": 0.9,
        }
        return {
            "member_count": len(ids),
            "member_ids": ids,
            "centroid": list(self.centroid),
            "within_pairs": summary,
            "to_centroid": summary,
            "to_centroid_by_id": {clip_id: self.score_for(clip_id) for clip_id in ids},
        }

    def score_against_profile(self, embeddings: Any, profile: Any) -> dict[str, Any]:
        scores = {clip_id: self.score_for(clip_id) for clip_id in embeddings}
        return {
            "profile_members": profile.get("member_count"),
            "scores": scores,
            "summary": {"n": len(scores)},
        }

    def calibrate_threshold(self, embeddings: Any, pairs: Any) -> dict[str, Any]:
        return {
            "model": "speechbrain/spkrec-ecapa-voxceleb",
            "pair_counts": {"same": 20, "diff": 20, "skipped": 0},
            "auc": 0.99,
            "eer": 0.04,
            "threshold_eer": 0.5,
            "same": {"mean": 0.8, "std": 0.05, "p10": 0.75},
            "diff": {"mean": 0.1, "std": 0.05, "p90": 0.2},
        }


@dataclass
class FakeProsody:
    """Every clip measures fine and every gate passes unless the test says otherwise."""

    verdicts: dict[str, str] = field(default_factory=dict)
    contour: str = "flat"
    gate_failures: set[str] = field(default_factory=set)
    measured: list[list[Any]] = field(default_factory=list)

    async def measure_contours(self, clips: Any) -> dict[Any, dict[str, Any]]:
        rows = list(clips)
        self.measured.append([clip["id"] for clip in rows])
        return {
            clip["id"]: {
                "id": clip["id"],
                "ok": True,
                "contour": self.contour,
                "final_delta_st": 0.5,
                "f0_mean_st": 1.0,
                "f0_sd_st": 0.5,
                "voiced_rate_hz": 3.0,
                "rms_db": -20.0,
            }
            for clip in rows
        }

    async def prosody_gate(self, clip: Any) -> dict[str, Any]:
        if str(clip["id"]) in self.gate_failures:
            return {"passed": False, "expect": "statement", "verdict": "violation"}
        return {"passed": True, "expect": "statement", "verdict": "ok", "final_delta_st": 0.5}


NEUTRAL_POOL_LINES = [f"중립 풀 문장 {index}번은 일정 안내입니다." for index in range(40)]

# What a neutral take of the fake speaker measures; the pool wobbles around it so MAD is not 0.
NEUTRAL_FEATURES = {
    "f0_mean": 37.0,
    "f0_range": 6.0,
    "alpha_ratio": -21.0,
    "hammarberg": 37.0,
    "hnr": 22.0,
    "jitter": 1.5,
}


def write_neutral_pool(resources: Path, language: str = "ko") -> Path:
    """The literature gate's neutral sentences (``write_resources`` leaves them out on purpose)."""

    path = resources / "assets" / f"neutral-pool-{language}.json"
    path.write_text(
        json.dumps({"language": language, "lines": NEUTRAL_POOL_LINES}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


@dataclass
class FakeEmotionFeatures:
    """Literature-gate features by clip id: pool clips sit at neutral, an emotion
    take is pushed ``shift`` along its axis' signature unless the test lists it in ``flat``."""

    shift: float = 1.0
    flat: set[str] = field(default_factory=set)
    flat_prefixes: set[str] = field(default_factory=set)
    unmeasured: set[str] = field(default_factory=set)
    measured: list[tuple[str, list[Any]]] = field(default_factory=list)

    def _row(self, clip_id: str) -> dict[str, float] | None:
        from app.domain.voice.literature_gate import LITERATURE_DIRECTIONS

        if clip_id in self.unmeasured:
            return None
        wobble = ((sum(ord(char) for char in clip_id) % 7) - 3) * 0.1
        row = {key: value + wobble for key, value in NEUTRAL_FEATURES.items()}
        axis = clip_id.split("-s", 1)[0].split("-g", 1)[0]
        is_flat = clip_id in self.flat or any(clip_id.startswith(p) for p in self.flat_prefixes)
        if axis in LITERATURE_DIRECTIONS and not is_flat:
            # Along the axis' own signature, and away from what only the other axes name.
            for feature in NEUTRAL_FEATURES:
                sign = LITERATURE_DIRECTIONS[axis].get(feature)
                if sign is None:
                    pull = sum(d.get(feature, 0) for d in LITERATURE_DIRECTIONS.values())
                    sign = -1 if pull > 0 else 1 if pull < 0 else 0
                row[feature] = NEUTRAL_FEATURES[feature] + sign * self.shift
        return row

    async def measure(self, clips: Any, *, extractor: str) -> dict[Any, dict[str, float] | None]:
        rows = list(clips)
        self.measured.append((extractor, [clip["id"] for clip in rows]))
        return {clip["id"]: self._row(str(clip["id"])) for clip in rows}

@dataclass
class FakeQuality:
    """Every clip "says" its script (the ``text`` the stage passes along with the wav) and
    scores a steady MOS, unless the test overrides that clip in ``heard`` / ``scores``."""

    heard: dict[str, str | None] = field(default_factory=dict)
    scores: dict[str, float | None] = field(default_factory=dict)
    default_score: float = 3.6
    calls: list[tuple[str, list[Any]]] = field(default_factory=list)

    async def transcribe(self, clips: Any, *, language: str) -> dict[Any, str | None]:
        rows = list(clips)
        self.calls.append(("transcribe", [clip["id"] for clip in rows]))
        out: dict[Any, str | None] = {}
        for clip in rows:
            clip_id = str(clip["id"])
            out[clip["id"]] = self.heard[clip_id] if clip_id in self.heard else clip.get("text")
        return out

    async def mos(self, clips: Any) -> dict[Any, float | None]:
        rows = list(clips)
        self.calls.append(("mos", [clip["id"] for clip in rows]))
        out: dict[Any, float | None] = {}
        for clip in rows:
            clip_id = str(clip["id"])
            wobble = ((sum(ord(char) for char in clip_id) % 5) - 2) * 0.05
            out[clip["id"]] = self.scores.get(clip_id, self.default_score + wobble)
        return out


@dataclass
class FakeRegistry:
    """In-memory registry document standing in for the ledger-backed store."""

    document: dict[str, Any] = field(default_factory=lambda: {"version": 1, "emotions": {}})
    protected: set[Any] = field(default_factory=set)
    saves: int = 0

    async def load(self, config: Any) -> dict[str, Any]:
        return self.document

    async def save(self, registry: Any, config: Any) -> dict[str, Any]:
        self.saves += 1
        self.document = registry
        return {"registry": registry, "patched": []}

    async def protected_reference_ids(self) -> set[Any]:
        return set(self.protected)


def script_pools(language: str = "ko") -> dict[str, Any]:
    """The pools the old file fixtures produced: one tagged lead line + 4 plain lines per axis."""

    return {
        "emotions": {
            emotion: [
                f"[calm]{emotion} 대표 발화.",
                *[f"{emotion} {language} 감정 문장 {index}입니다." for index in range(4)],
            ]
            for emotion in EMOTION_IDS
        },
        "validation": list(VALIDATION_LINES),
    }


@dataclass
class FakeScripts:
    """:class:`~app.generation.ports.ScriptPort` over an in-memory dict of pools per language."""

    pools_by_language: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {"ko": script_pools("ko")}
    )
    calls: list[str] = field(default_factory=list)

    async def pools(self, language: str) -> dict[str, Any]:
        self.calls.append(language)
        pools = self.pools_by_language.get(language) or {"emotions": {}, "validation": []}
        return json.loads(json.dumps(pools))


def build_deps(**overrides: Any) -> Any:
    """A :class:`~app.generation.ports.PipelineDeps` made of the fakes above."""

    from app.generation.ports import PipelineDeps

    return PipelineDeps(
        fish=overrides.pop("fish", None) or FakeFish(),
        ffmpeg=overrides.pop("ffmpeg", None) or FakeFfmpeg(),
        speaker=overrides.pop("speaker", None) or FakeSpeaker(),
        prosody=overrides.pop("prosody", None) or FakeProsody(),
        registry=overrides.pop("registry", None) or FakeRegistry(),
        scripts=overrides.pop("scripts", None) or FakeScripts(),
        **overrides,
    )
