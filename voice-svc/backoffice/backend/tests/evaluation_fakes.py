"""Test doubles for the Task 6 evaluation commands.

Same rules as ``tests/fakes.py``, ``tests/route_fakes.py`` and ``tests/generation_fakes.py``:
nothing here opens a socket, spawns a process or imports torch. Every fake records the calls it
received, in order, so a test can assert the recording contract (a call row before its audio,
the blind key sealed once) rather than just the end state.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

VOICE_ID = "61a12029-bc92-4753-97b5-1eb3c71b962c"
BASELINE_REFERENCE = "a8362ebb034a445eb0be66fe7e7d26fc"
SAD_REFERENCE = "b8362ebb034a445eb0be66fe7e7d26fd"
RECIPE = {
    "recipe_version": "2026-02-01",
    "endpoint": "https://api.fish.audio/v1/tts",
    "model": "s2.1-pro",
    "request": {"format": "mp3", "chunk_length": 200},
    "evaluation_defaults": {"temperature": 0.3, "top_p": 0.4},
}


def published_payload(**overrides: Any) -> dict[str, Any]:
    """A publish body exactly as ``voice_ledger_rules.build_payload`` writes it."""

    payload: dict[str, Any] = {
        "name": "1-ai",
        "baseline": {
            "id": "2928ef7b-4c8a-4746-a6a7-e69401731f1f",
            "version": 1,
            "provider": "fish",
            "provider_reference_id": BASELINE_REFERENCE,
        },
        "emotions": [
            {
                "emotion": "neutral",
                "display_name": "중립",
                "voice_description": "기준 음색.",
                "labels": ["neutral"],
                "best_for": ["일상 대화"],
                "avoid_for": ["비명"],
                "default_cues": ["calm"],
                "model": {
                    "id": "9396588a-2372-48a0-8d61-d33b7a369787",
                    "version": 1,
                    "provider": "fish",
                    "provider_reference_id": BASELINE_REFERENCE,
                },
            },
            {
                "emotion": "sad",
                "display_name": "슬픔",
                "voice_description": "낮은 에너지 연기.",
                "labels": ["sad"],
                "best_for": ["슬픔"],
                "avoid_for": ["환호"],
                "default_cues": ["sad"],
                "prosody": {"speed": 0.95},
                "model": {
                    "id": "40b7d37c-68ed-443e-835c-572b2c1d9a80",
                    "version": 3,
                    "provider": "fish",
                    "provider_reference_id": SAD_REFERENCE,
                },
            },
        ],
        "source": {"publication_id": "pub-1", "draft_id": "draft-1", "draft_revision": 4},
    }
    payload.update(overrides)
    return payload


class FakeLedger:
    """``get_voice``/``published_snapshot``/``list_voices``/``update_model``."""

    def __init__(
        self,
        payload: Any = None,
        *,
        published_version: int | None = 1,
        voice_exists: bool = True,
    ) -> None:
        self.payload = published_payload() if payload is None else payload
        self.voice_exists = voice_exists
        self.published_version = published_version
        self.calls: list[tuple[str, Any]] = []
        self.patches: list[tuple[Any, dict[str, Any]]] = []
        self.emotion_models: list[dict[str, Any]] = []

    async def get_voice(self, voice_id: Any) -> dict[str, Any] | None:
        self.calls.append(("get_voice", voice_id))
        if not self.voice_exists:
            return None
        published = (
            None
            if self.published_version is None
            else {
                "publication_id": "pub-1",
                "version": self.published_version,
                "voice_version_id": "vv-1",
                "emotions": [],
            }
        )
        return {
            "id": voice_id,
            "name": self.payload.get("name"),
            "published_version": self.published_version,
            "published": published,
            "emotion_models": self.emotion_models,
        }

    async def published_snapshot(self, voice_id: Any) -> Any:
        self.calls.append(("published_snapshot", voice_id))
        return None if self.published_version is None else self.payload

    async def list_voices(self) -> list[dict[str, Any]]:
        self.calls.append(("list_voices", None))
        return [{"id": VOICE_ID, "name": "1-ai", "published_version": self.published_version}]

    async def update_model(self, model_id: Any, patch: Any) -> dict[str, Any]:
        self.patches.append((model_id, dict(patch)))
        return {"id": model_id, **dict(patch)}


class FakeRuns:
    """The slice of ``RunsRepository`` the evaluation commands use, recording every call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.objects: dict[str, bytes] = {}
        self.run: dict[str, Any] | None = None
        self.lines: list[dict[str, Any]] = []
        self.call_rows: list[dict[str, Any]] = []
        self.outputs: list[dict[str, Any]] = []
        self.blind: list[dict[str, Any]] = []
        self.speaker_scores: list[tuple[str, dict[str, Any], Any]] = []
        self.prosody_segments: list[tuple[str, list[dict[str, Any]]]] = []
        self.audio_fails_with: BaseException | None = None

    # -- writes ----------------------------------------------------------------------------

    async def upsert_run(self, run_id: str, body: Any) -> dict[str, Any]:
        self.calls.append(("upsert_run", (run_id, body)))
        self.run = {"id": run_id, **dict(body.get("run") or {})}
        self.lines = list(body.get("lines") or [])
        return {"run_id": run_id, "lines": len(self.lines)}

    async def upsert_call(
        self, run_id: str, repetition: int, letter: str, line_index: int, body: Any
    ) -> dict[str, Any]:
        self.calls.append(("upsert_call", (run_id, repetition, letter, line_index, body)))
        row = {
            "run_id": run_id,
            "repetition": repetition,
            "letter": letter,
            "line_index": line_index,
            **dict(body.get("call") or {}),
        }
        slot = (repetition, letter, line_index)
        for index, existing in enumerate(self.call_rows):
            if (existing["repetition"], existing["letter"], existing["line_index"]) == slot:
                # the real table has a unique key on the slot: a repeated save updates the row
                self.call_rows[index] = {**existing, **row}
                return {"saved": True}
        self.call_rows.append(row)
        return {"saved": True}

    async def save_call_audio(
        self,
        run_id: str,
        repetition: int,
        letter: str,
        line_index: int,
        audio: bytes,
        content_type: str | None,
    ) -> dict[str, Any]:
        self.calls.append(
            ("save_call_audio", (run_id, repetition, letter, line_index, len(audio), content_type))
        )
        if self.audio_fails_with is not None:
            raise self.audio_fails_with
        key = f"runs/{run_id}/calls/{repetition}-{letter}-{line_index}.mp3"
        self.objects[key] = audio
        for row in self.call_rows:
            if (row["repetition"], row["letter"], row["line_index"]) == (
                repetition,
                letter,
                line_index,
            ):
                row["object_key"] = key
        return {"object_key": key, "bytes": len(audio)}

    async def save_output(
        self, run_id: str, name: str, audio: bytes, content_type: str | None
    ) -> dict[str, Any]:
        self.calls.append(("save_output", (run_id, name, len(audio), content_type)))
        key = f"runs/{run_id}/outputs/{name}"
        self.objects[key] = audio
        self.outputs.append({"run_id": run_id, "name": name, "object_key": key})
        return {"object_key": key, "bytes": len(audio)}

    async def save_blind_mappings(self, run_id: str, mappings: Any) -> dict[str, Any]:
        self.calls.append(("save_blind_mappings", (run_id, list(mappings))))
        self.blind = [dict(row) for row in mappings]
        return {"saved": len(self.blind)}

    async def save_speaker_scores(self, run_id: str, scores: Any, profile_ref: Any) -> dict:
        self.calls.append(("save_speaker_scores", (run_id, dict(scores), profile_ref)))
        self.speaker_scores.append((run_id, dict(scores), profile_ref))
        return {"saved": len(scores)}

    async def save_prosody_segments(self, run_id: str, segments: Any) -> dict[str, Any]:
        rows = [dict(row) for row in segments]
        self.calls.append(("save_prosody_segments", (run_id, rows)))
        self.prosody_segments.append((run_id, rows))
        return {"saved": len(rows)}

    # -- reads -----------------------------------------------------------------------------

    async def get_run(self, run_id: str) -> Any:
        self.calls.append(("get_run", run_id))
        return self.run

    async def get_lines(self, run_id: str) -> list[dict[str, Any]]:
        self.calls.append(("get_lines", run_id))
        return [{"line_index": line.get("index"), **line} for line in self.lines]

    async def get_calls(self, run_id: str) -> list[dict[str, Any]]:
        self.calls.append(("get_calls", run_id))
        return list(self.call_rows)

    async def get_outputs(self, run_id: str) -> list[dict[str, Any]]:
        self.calls.append(("get_outputs", run_id))
        return list(self.outputs)

    def methods(self) -> list[str]:
        return [name for name, _ in self.calls]


class FakeObjects:
    """``ObjectStore.get_bytes`` over the fake repository's in-memory bucket."""

    def __init__(self, runs: FakeRuns) -> None:
        self._runs = runs
        self.reads: list[str] = []

    async def get_bytes(self, key: str) -> bytes:
        self.reads.append(key)
        return self._runs.objects[key]


class FakeVoiceSvc:
    """The 8787 client surface the evaluation commands touch."""

    base = "http://127.0.0.1:8787"
    classify_endpoint = "http://127.0.0.1:8787/api/v1/classify"

    def __init__(
        self,
        *,
        recipe: Any = RECIPE,
        classification: Any = None,
        voices: Any = None,
        capabilities: Any = None,
        assets: dict[str, bytes] | None = None,
    ) -> None:
        self._recipe = recipe
        self._classification = classification
        self._voices = voices
        self._capabilities = capabilities
        self._assets = assets or {}
        self.calls: list[str] = []
        self.classify_bodies: list[Any] = []
        self.classify_error: BaseException | None = None

    async def recipe(self) -> Any:
        self.calls.append("recipe")
        return self._recipe

    async def classify(self, body: Any) -> Any:
        self.calls.append("classify")
        self.classify_bodies.append(body)
        if self.classify_error is not None:
            raise self.classify_error
        return self._classification

    async def voices(self) -> Any:
        self.calls.append("voices")
        if self._voices is None:
            raise RuntimeError("GET /voices 없음")
        return self._voices

    async def voice_capabilities(self) -> Any:
        self.calls.append("voice_capabilities")
        if self._capabilities is None:
            raise RuntimeError("GET /voice-capabilities 없음")
        return self._capabilities

    async def audio_asset(self, asset_id: Any) -> bytes:
        self.calls.append("audio_asset")
        return self._assets[str(asset_id)]


class FakeMedia:
    """ffmpeg without ffmpeg: real files, fake contents."""

    def __init__(self) -> None:
        self.concats: list[tuple[list[str], str]] = []
        self.conversions: list[tuple[str, str]] = []
        self.fail_concat = False

    async def concat_segments(self, audio_paths: Any, output_path: str) -> str:
        paths = [str(path) for path in audio_paths]
        self.concats.append((paths, output_path))
        if self.fail_concat:
            raise RuntimeError("오디오 결합 실패")
        joined = b"".join(Path(path).read_bytes() for path in paths)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(joined)
        return output_path

    async def to_wav_16k_mono(self, input_path: str, output_path: str) -> str:
        self.conversions.append((str(input_path), str(output_path)))
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"RIFF" + Path(input_path).read_bytes())
        return output_path

    async def prepare_for_embedding(
        self, clips: Any, wav_dir: str, *, min_seconds: float = 1.5
    ) -> dict[str, list[dict[str, Any]]]:
        prepared = []
        for clip in clips:
            wav = str(Path(wav_dir) / f"{clip['id']}.wav")
            await self.to_wav_16k_mono(clip["source"], wav)
            prepared.append(
                {"id": clip["id"], "source": clip["source"], "wav": wav, "duration_s": 3.0}
            )
        return {"prepared": prepared, "skipped": []}

    async def probe_audio(self, path: str) -> dict[str, Any]:
        return {"available": True, "duration_seconds": 3.0, "path": str(path)}


class FakeSpeaker:
    """Deterministic cosine scores keyed by clip id."""

    def __init__(self, scores: dict[str, float] | None = None, default: float = 0.9) -> None:
        self._scores = scores or {}
        self._default = default
        self.embedded: list[list[str]] = []

    async def embed(self, clips: Any) -> dict[str, list[float]]:
        ids = [clip["id"] for clip in clips]
        self.embedded.append(ids)
        return {clip_id: [1.0, 0.0] for clip_id in ids}

    def score_against_profile(self, embeddings: Any, profile: Any) -> dict[str, Any]:
        return {
            "profile_members": profile.get("member_count"),
            "scores": {
                clip_id: self._scores.get(clip_id, self._default) for clip_id in embeddings
            },
            "summary": {},
        }


class FakeProsody:
    """``measure_contours`` returning a canned contour per clip key."""

    def __init__(self, rows: dict[str, dict[str, Any]] | None = None) -> None:
        self._rows = rows or {}
        self.measured: list[list[str]] = []

    async def measure_contours(self, clips: Any) -> dict[str, dict[str, Any]]:
        keys = [clip["id"] for clip in clips]
        self.measured.append(keys)
        return {
            key: self._rows.get(key, {"ok": True, "contour": "fall", "final_delta_st": -2.0})
            for key in keys
        }


class FakeRegistryStore:
    """``load``/``save``/``protected_reference_ids`` without a database."""

    def __init__(self, registry: Any = None, protected: Any = ()) -> None:
        self.registry = registry if registry is not None else {"emotions": {}}
        self.protected = set(protected)
        self.saved: list[Any] = []
        self.loads = 0

    async def load(self, _config: Any) -> Any:
        self.loads += 1
        return self.registry

    async def save(self, registry: Any, _config: Any) -> dict[str, Any]:
        self.saved.append(registry)
        return {"registry": registry, "patched": []}

    async def protected_reference_ids(self) -> set[Any]:
        return set(self.protected)


def audio_for(text: str) -> bytes:
    """Stable fake mp3 bytes so a test can assert what was uploaded."""

    return b"ID3" + hashlib.sha256(text.encode("utf-8")).digest()[:8]
