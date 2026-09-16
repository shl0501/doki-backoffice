"""``run_recorder`` — the batch-run-store port, straight onto the repositories."""

from pathlib import Path
from typing import Any

import pytest

from app.services.run_recorder import RunRecorder, RunRecordingError
from tests.evaluation_fakes import FakeRuns, audio_for

RUN_ID = "20260101-000000"


def _recorder(runs: FakeRuns, tmp_path: Path) -> RunRecorder:
    return RunRecorder(
        runs,
        run_id=RUN_ID,
        run_dir=tmp_path / RUN_ID,
        character_id="1-ai",
        voice_snapshot={"set": "1-ai", "sha256": "abc"},
        clock=lambda: "<NOW>",
    )


def _call(**overrides: Any) -> dict[str, Any]:
    return {
        "repetition": 1,
        "letter": "A",
        "condition": "baseline",
        "line_index": 0,
        "profile_id": "neutral",
        "status": "passed",
        **overrides,
    }


def _report(results: list[dict[str, Any]], status: str = "running") -> dict[str, Any]:
    return {"version": 2, "status": status, "results": results, "combined_outputs": []}


async def test_the_call_row_is_written_before_its_audio(tmp_path: Path) -> None:
    runs = FakeRuns()
    recorder = _recorder(runs, tmp_path)
    recorder.record_classification({"lines": [{"index": 0, "text": "줄."}]})
    target = recorder.segment_target("A", "01", "001")
    Path(target["path"]).write_bytes(audio_for("A"))

    await recorder.save_manifest(_report([_call(output=target["path"])]))

    assert runs.methods() == ["upsert_run", "upsert_call", "save_call_audio"]
    _name, args = runs.calls[2]
    assert args[:4] == (RUN_ID, 1, "A", 0)
    assert args[4] == len(audio_for("A"))


async def test_the_run_payload_carries_kind_character_and_the_voice_snapshot(
    tmp_path: Path,
) -> None:
    runs = FakeRuns()
    recorder = _recorder(runs, tmp_path)
    recorder.record_classification({"lines": [{"index": 0, "text": "줄."}]})

    await recorder.save_manifest(_report([], status="passed"))

    _name, (_run_id, payload) = runs.calls[0]
    assert payload["run"]["kind"] == "batch_ab"
    assert payload["run"]["character_id"] == "1-ai"
    assert payload["run"]["finished_at"] == "<NOW>"  # terminal status stamps it
    assert payload["lines"] == [{"index": 0, "text": "줄."}]
    assert payload["voice_snapshot"] == {"set": "1-ai", "sha256": "abc"}


async def test_a_running_manifest_leaves_finished_at_empty(tmp_path: Path) -> None:
    runs = FakeRuns()
    await _recorder(runs, tmp_path).save_manifest(_report([]))

    assert runs.calls[0][1][1]["run"]["finished_at"] is None


async def test_audio_is_uploaded_once_across_repeated_manifest_saves(tmp_path: Path) -> None:
    runs = FakeRuns()
    recorder = _recorder(runs, tmp_path)
    target = recorder.segment_target("A", "01", "001")
    Path(target["path"]).write_bytes(audio_for("A"))
    report = _report([_call(output=target["path"])])

    await recorder.save_manifest(report)
    await recorder.save_manifest(report)

    assert runs.methods().count("save_call_audio") == 1


async def test_a_failed_call_and_an_asset_backed_call_upload_nothing(tmp_path: Path) -> None:
    runs = FakeRuns()
    recorder = _recorder(runs, tmp_path)
    report = _report(
        [
            _call(status="failed", output="x.mp3", error={"message": "502"}),
            _call(letter="B", audio_asset_id="asset-1", output="y.mp3"),
        ]
    )

    await recorder.save_manifest(report)

    assert "save_call_audio" not in runs.methods()


async def test_an_upload_failure_names_the_run_and_the_call(tmp_path: Path) -> None:
    runs = FakeRuns()
    runs.audio_fails_with = RuntimeError("404 row missing")
    recorder = _recorder(runs, tmp_path)
    target = recorder.segment_target("A", "01", "001")
    Path(target["path"]).write_bytes(audio_for("A"))

    with pytest.raises(RunRecordingError) as error:
        await recorder.save_manifest(_report([_call(output=target["path"])]))
    assert str(error.value) == (
        f"call 오디오를 백오피스 API에 올리지 못했습니다 (run {RUN_ID}, 1/A/0): 404 row missing"
    )


async def test_evidence_joins_its_call_by_repetition_letter_line(tmp_path: Path) -> None:
    runs = FakeRuns()
    recorder = _recorder(runs, tmp_path)
    recorder.append_call_evidence({"repetition": 1, "letter": "A", "line_index": 0, "bytes": 10})

    await recorder.save_manifest(_report([_call(output=None), _call(letter="B")]))

    first = runs.calls[1][1][4]
    second = runs.calls[2][1][4]
    assert first["evidence"] == {"repetition": 1, "letter": "A", "line_index": 0, "bytes": 10}
    assert second["evidence"] == {}


async def test_the_blind_key_is_sealed_verbatim_per_repetition(tmp_path: Path) -> None:
    runs = FakeRuns()
    mappings = [
        {"repetition": 1, "A": "baseline", "B": "routed"},
        {"repetition": 2, "A": "routed", "B": "baseline"},
    ]

    await _recorder(runs, tmp_path).seal_blind(mappings)

    assert runs.calls == [("save_blind_mappings", (RUN_ID, mappings))]
    assert runs.blind == mappings


async def test_a_combined_file_becomes_a_run_output(tmp_path: Path) -> None:
    runs = FakeRuns()
    recorder = _recorder(runs, tmp_path)
    combined = tmp_path / "A-01.mp3"
    combined.write_bytes(audio_for("combined"))

    saved = await recorder.save_combined("A", "01", combined)

    assert saved == {"output": f"runs/{RUN_ID}/outputs/A-01.mp3"}
    assert runs.calls[-1] == (
        "save_output",
        (RUN_ID, "A-01.mp3", len(audio_for("combined")), "audio/mpeg"),
    )


def test_cleanup_removes_the_scratch_directory(tmp_path: Path) -> None:
    recorder = _recorder(FakeRuns(), tmp_path)
    recorder.segment_target("A", "01", "001")
    assert (tmp_path / RUN_ID).is_dir()

    recorder.cleanup_local()

    assert not (tmp_path / RUN_ID).exists()


def test_no_evaluation_csv_or_summary_is_written(tmp_path: Path) -> None:
    # The JS writers were no-ops; scores come from the Blind screen's POST /runs/:id/evaluation.
    recorder = _recorder(FakeRuns(), tmp_path)
    assert not hasattr(recorder, "write_evaluation_csv")
    assert not hasattr(recorder, "write_summary")
