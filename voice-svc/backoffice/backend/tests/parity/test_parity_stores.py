"""The two golden store files, replayed against their in-process replacements.

``voice-lab/lib/batch-run-store.mjs`` and the ``createRunCatalogRegistryStore`` half of
``voice-lab/lib/registry.mjs`` spoke HTTP to the backoffice API. Task 6 replaced them with
:class:`app.services.run_recorder.RunRecorder` and
:class:`app.generation.registry_store.LedgerRegistryStore`, which call the repositories in this
process. The goldens' inputs are narrative (``steps: ["markInactive(sad, ref-1, …)"]``), so this
module performs each recorded step and compares the **emitted calls** with the golden, after
mapping the HTTP method names onto the repository method names.

That mapping is the whole of the port's contract:

======================  ===============================================
``saveRun``             ``RunsRepository.upsert_run``
``saveRunCall``         ``RunsRepository.upsert_call``
``uploadCallAudio``     ``RunsRepository.save_call_audio``
``saveBlindMappings``   ``RunsRepository.save_blind_mappings``
``listVoices``          ``VoiceLedgerRepository.list_voices``
``voice``               ``VoiceLedgerRepository.get_voice``
``updateEmotionModel``  ``VoiceLedgerRepository.update_model``
======================  ===============================================
"""

from pathlib import Path
from typing import Any

import pytest

from app.domain.voice.registry import add_model, mark_inactive, update_battery
from app.generation.registry_store import LedgerRegistryStore, RegistryUnavailable
from app.services.run_recorder import RunRecorder, RunRecordingError
from tests.parity.golden import decode, load

RUN_ID = "20260101-000000"
AUDIO = b"ID3"  # the golden's $bytes payload
NOW = "<NOW>"

def _case(file: str, function: str, index: int) -> dict[str, Any]:
    return load(file)["functions"][function]["cases"][index]


def _batch(function: str, index: int) -> dict[str, Any]:
    return _case("voice-lab-lib/batch-run-store.json", function, index)


def _registry_case(function: str, index: int) -> dict[str, Any]:
    return _case("voice-lab-lib/registry.json", function, index)


# ---------------------------------------------------------------------------------------------
# batch-run-store -> run_recorder
# ---------------------------------------------------------------------------------------------


class RecordingRuns:
    """Records the repository calls in the golden's HTTP vocabulary."""

    def __init__(self, *, audio_error: BaseException | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.audio_error = audio_error

    async def upsert_run(self, run_id: str, payload: Any) -> dict[str, Any]:
        self.calls.append({"method": "saveRun", "args": [run_id, payload]})
        return {"run_id": run_id}

    async def upsert_call(
        self, run_id: str, repetition: int, letter: str, line_index: int, body: Any
    ) -> dict[str, Any]:
        self.calls.append(
            {"method": "saveRunCall", "args": [run_id, body["call"], body["evidence"]]}
        )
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
        slot = {"repetition": repetition, "letter": letter, "lineIndex": line_index}
        self.calls.append(
            {"method": "uploadCallAudio", "args": [run_id, slot, audio, content_type]}
        )
        if self.audio_error is not None:
            raise self.audio_error
        return {"object_key": "k", "bytes": len(audio)}

    async def save_blind_mappings(self, run_id: str, mappings: Any) -> dict[str, Any]:
        self.calls.append({"method": "saveBlindMappings", "args": [run_id, list(mappings)]})
        return {"saved": len(list(mappings))}


def _report_of(save_run_call: dict[str, Any]) -> dict[str, Any]:
    run = dict(save_run_call["args"][1]["run"])
    for key in ("kind", "character_id", "finished_at"):
        run.pop(key)
    return run


def _recorder(runs: RecordingRuns, tmp_path: Path, snapshot: Any) -> RunRecorder:
    """The golden's ``output`` values are placeholder paths (``<SCRATCH>/…``), so the file read
    is injected instead of touching the disk."""

    return RunRecorder(
        runs,
        run_id=RUN_ID,
        run_dir=tmp_path / RUN_ID,
        character_id="1-ai",
        voice_snapshot=snapshot,
        clock=lambda: NOW,
        read_file=lambda _path: AUDIO,
    )


async def test_running_manifest_saves_run_then_calls_and_skips_uploads(tmp_path: Path) -> None:
    golden = _batch("saveManifest", 0)
    expected = golden["output"]["calls"]
    runs = RecordingRuns()
    recorder = _recorder(runs, tmp_path, golden["input"]["voiceSnapshot"])
    recorder.record_classification({"lines": expected[0]["args"][1]["lines"]})
    recorder.append_call_evidence(expected[1]["args"][2])

    await recorder.save_manifest(_report_of(expected[0]))

    assert runs.calls == decode(expected)


@pytest.mark.parametrize("index", [1, 2, 3, 4])
async def test_finished_at_only_for_terminal_statuses(index: int, tmp_path: Path) -> None:
    golden = _batch("saveManifest", index)
    expected = golden["output"]["run_payload"]
    runs = RecordingRuns()
    recorder = _recorder(runs, tmp_path, golden["input"]["voiceSnapshot"])

    await recorder.save_manifest(
        {
            key: value
            for key, value in expected["run"].items()
            if key not in ("kind", "character_id", "finished_at")
        }
    )

    assert runs.calls[0]["args"][1] == expected


async def test_local_audio_is_uploaded_once_across_two_manifest_saves(tmp_path: Path) -> None:
    golden = _batch("saveManifest", 5)
    expected = golden["output"]["calls"]
    runs = RecordingRuns()
    recorder = _recorder(runs, tmp_path, golden["input"]["voiceSnapshot"])
    recorder.append_call_evidence(expected[1]["args"][2])
    await recorder.save_manifest(_report_of(expected[0]))
    await recorder.save_manifest(_report_of(expected[3]))

    assert runs.calls == decode(expected)


async def test_an_upload_failure_names_the_run_and_the_call(tmp_path: Path) -> None:
    golden = _batch("saveManifest", 6)
    expected = golden["output"]["calls"]
    runs = RecordingRuns(audio_error=RuntimeError("404 row missing"))
    recorder = _recorder(runs, tmp_path, golden["input"]["voiceSnapshot"])
    with pytest.raises(RunRecordingError) as error:
        await recorder.save_manifest(_report_of(expected[0]))

    assert runs.calls == decode(expected)
    assert str(error.value) == golden["output"]["outcome"]["error"]["message"]


async def test_blind_mappings_are_sealed_verbatim(tmp_path: Path) -> None:
    golden = _batch("sealBlind", 0)
    runs = RecordingRuns()

    await _recorder(runs, tmp_path, None).seal_blind(golden["input"]["mappings"])

    assert runs.calls == golden["output"]["calls"]


def test_the_store_engine_is_the_repository_not_http(tmp_path: Path) -> None:
    """Superseded: the JS store reported ``engine: "http"``; the recorder writes to Postgres+S3."""

    golden = _batch("createBatchRunStore", 0)
    runs = RecordingRuns()

    recorder = _recorder(runs, tmp_path, golden["input"]["voiceSnapshot"])

    assert recorder.run_id == golden["output"]["runId"]
    assert runs.calls == golden["output"]["calls"] == []
    assert golden["output"]["engine"] == "http"
    assert recorder.engine == "pg"
    # the two no-op writers are not ported at all
    assert not hasattr(recorder, "write_evaluation_csv")
    assert not hasattr(recorder, "write_summary")


# ---------------------------------------------------------------------------------------------
# registry store -> LedgerRegistryStore
# ---------------------------------------------------------------------------------------------


class RecordingLedger:
    """A ledger whose calls come out in the golden's HTTP vocabulary."""

    def __init__(self, *, voices: Any = None, voice: Any = None) -> None:
        self._voices = voices
        self._voice = voice
        self.calls: list[dict[str, Any]] = []

    async def list_voices(self) -> list[dict[str, Any]]:
        self.calls.append({"method": "listVoices", "args": []})
        return list((self._voices or {}).get("voices") or [])

    async def get_voice(self, voice_id: Any) -> Any:
        self.calls.append({"method": "voice", "args": [voice_id]})
        return self._voice

    async def update_model(self, model_id: Any, patch: Any) -> dict[str, Any]:
        self.calls.append({"method": "updateEmotionModel", "args": [model_id, dict(patch)]})
        return {"id": model_id}


def _clock() -> str:
    return NOW


async def test_load_mutate_save_patches_only_changed_models_with_an_id() -> None:
    golden = _registry_case("createRunCatalogRegistryStore", 0)
    api = golden["input"]["api"]
    ledger = RecordingLedger(voices=api["listVoices"], voice=api["voice"])
    store = LedgerRegistryStore(ledger)
    config = {"voice_actor_name": "1-ai"}

    registry = await store.load(config)
    assert registry == golden["output"]["loaded"]

    mark_inactive(registry, "sad", "ref-1", "상한 초과", clock=_clock)
    update_battery(
        registry,
        "sad",
        "ref-2",
        {"speaker_mean": 0.8, "judged": 10, "prosody_violations": 1},
        clock=_clock,
    )
    add_model(
        registry,
        "sad",
        {"version": 3, "reference_id": "ref-new", "title": "t3", "gate": {"mean": 0.99}},
        clock=_clock,
    )
    saved = await store.save(registry, config)
    assert saved["patched"] == golden["output"]["saved_patched"]

    again = await store.save(registry, config)
    assert again["patched"] == golden["output"]["again_patched"]
    assert await store.load(config) is registry  # the cached document, no second read

    expected = _without_deleted_at(ledger.calls)
    assert expected == golden["output"]["calls"]


def _without_deleted_at(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``mark_inactive`` also stamps ``deleted_at``; the JS patch carried only these keys."""

    cleaned = []
    for call in calls:
        if call["method"] != "updateEmotionModel":
            cleaned.append(call)
            continue
        patch = {key: value for key, value in call["args"][1].items() if key != "deleted_at"}
        cleaned.append({"method": call["method"], "args": [call["args"][0], patch]})
    return cleaned


async def test_a_uuid_key_reads_the_voice_without_listing() -> None:
    golden = _registry_case("createRunCatalogRegistryStore", 1)
    ledger = RecordingLedger(voice=golden["input"]["api"]["voice"])
    store = LedgerRegistryStore(ledger, voice_id=golden["input"]["key"])

    registry = await store.load({})

    assert registry == golden["output"]["registry"]
    assert ledger.calls == golden["output"]["calls"]


async def test_an_unknown_voice_name_is_an_error() -> None:
    golden = _registry_case("createRunCatalogRegistryStore", 2)
    ledger = RecordingLedger(voices=golden["input"]["api"]["listVoices"])
    store = LedgerRegistryStore(ledger)

    with pytest.raises(RegistryUnavailable) as error:
        await store.load({"voice_actor_name": golden["input"]["key"]})

    assert str(error.value) == golden["output"]["outcome"]["error"]["message"]
    assert ledger.calls == golden["output"]["calls"]


async def test_reactivation_patches_active_true_without_a_reason() -> None:
    golden = _registry_case("createRunCatalogRegistryStore", 3)
    voice = {
        "emotion_models": [
            {
                "id": "m-1",
                "emotion": "sad",
                "version": 1,
                "provider_reference_id": "ref-1",
                "active": False,
            },
            {
                "id": "m-2",
                "emotion": "sad",
                "version": 2,
                "provider_reference_id": "ref-2",
                "active": True,
                "notes": "new",
            },
        ]
    }
    ledger = RecordingLedger(voices={"voices": [{"id": "v", "name": "1-ai"}]}, voice=voice)
    store = LedgerRegistryStore(ledger)
    config = {"voice_actor_name": "1-ai"}

    registry = await store.load(config)
    registry["emotions"]["sad"][0]["active"] = True
    mark_inactive(registry, "sad", "ref-2", "reason one", clock=_clock)
    await store.save(registry, config)

    assert _without_deleted_at(ledger.calls) == golden["output"]["calls"]


# The third case's capture recorded only the voice listing, not the per-voice documents its
# assertions describe ("missing reference skipped; duplicates collapse"). They are reconstructed
# here so the case still exercises exactly what its name claims.
_CASE_2_VOICES = {
    "b": {
        "published": {
            "emotions": [
                {"emotion": "sad", "provider_reference_id": "dup"},
                {"emotion": "happy", "provider_reference_id": None},
            ]
        }
    },
    "c": {
        "published": {
            "emotions": [
                {"emotion": "sad", "provider_reference_id": "dup"},
                {"emotion": "angry", "provider_reference_id": "c-only"},
            ]
        }
    },
}


@pytest.mark.parametrize("index", [0, 1, 2])
async def test_only_published_reference_ids_are_protected(index: int) -> None:
    golden = _registry_case("protectedReferenceIds", index)
    payload = golden["input"]
    listing = payload.get("listVoices") or {"voices": payload.get("voices") or []}
    voices = {str(row["id"]): payload.get(f"voice_{row['id']}") for row in listing["voices"]}
    if index == 2:
        voices = dict(_CASE_2_VOICES)

    class Ledger(RecordingLedger):
        async def get_voice(self, voice_id: Any) -> Any:
            self.calls.append({"method": "voice", "args": [voice_id]})
            return voices.get(str(voice_id))

    ledger = Ledger(voices=listing)
    store = LedgerRegistryStore(ledger)

    ids = await store.protected_reference_ids()

    assert ids == set(golden["output"]["ids"]["$set"])
    assert ledger.calls == golden["output"]["calls"]
