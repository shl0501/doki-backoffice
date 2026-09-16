"""Restoring a recorded run from the repositories into the scoring layout."""

import json
from pathlib import Path

import pytest

from app.evaluation.ab_batch import run_ab_batch
from app.evaluation.run_restore import NO_PRODUCT_CLIENT, RunNotFound, materialize_run_dir
from tests.evaluation_fakes import FakeObjects, FakeRuns, FakeVoiceSvc
from tests.test_evaluation_ab_batch import argv, make_deps

RUN_ID = "20260101-000000"


def _seed(runs: FakeRuns) -> None:
    runs.run = {
        "id": RUN_ID,
        "schema_version": 2,
        "started_at": "2026-01-01T00:00:00.000Z",
        "status": "passed",
        "profile_file": None,
        "voice_snapshot": {"set": "1-ai"},
        "model": "s2.1-pro",
        "temperature": 0.3,
        "top_p": 0.4,
        "repetitions": 1,
        "baseline_profile_id": "neutral",
        "planned_fish_calls": 2,
    }
    runs.lines = [
        {
            "index": 0,
            "line_index": 0,
            "text": "줄.",
            "annotated_text": "(슬프게) 줄.",
            "selected_profile_id": "sad",
            "primary_emotion": "sad",
            "intensity": "medium",
            "cues": ["슬프게"],
            "reason": "이유",
        }
    ]
    runs.objects["runs/x/A.mp3"] = b"AAA"
    runs.call_rows = [
        {
            "repetition": 1,
            "letter": "A",
            "condition": "baseline",
            "line_index": 0,
            "profile_id": "neutral",
            "status": "passed",
            "object_key": "runs/x/A.mp3",
        },
        {
            "repetition": 1,
            "letter": "B",
            "condition": "routed",
            "line_index": 0,
            "profile_id": "sad",
            "status": "failed",
            "object_key": None,
        },
    ]


async def test_the_v2_manifest_and_the_audio_are_rebuilt(tmp_path: Path) -> None:
    runs = FakeRuns()
    _seed(runs)

    source = await materialize_run_dir(
        RUN_ID, runs=runs, objects=FakeObjects(runs), work_root=tmp_path
    )

    run_dir = Path(source["run_dir"])
    assert source["engine"] == "pg"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == 2
    assert manifest["restored_from"] == "run-catalog-repository"
    assert manifest["baseline_profile_id"] == "neutral"
    assert manifest["lines"] == [
        {
            "index": 0,
            "text": "줄.",
            "annotated_text": "(슬프게) 줄.",
            "selected_profile_id": "sad",
            "primary_emotion": "sad",
            "intensity": "medium",
            "cues": ["슬프게"],
            "reason": "이유",
        }
    ]
    segment = run_dir / "segments" / "A" / "01" / "line-001.mp3"
    assert segment.read_bytes() == b"AAA"
    assert manifest["results"][0]["output"] == str(segment)
    assert "output" not in manifest["results"][1]  # the failed call has no audio


async def test_an_existing_manifest_is_reused_without_touching_the_database(
    tmp_path: Path,
) -> None:
    runs = FakeRuns()
    _seed(runs)
    await materialize_run_dir(RUN_ID, runs=runs, objects=FakeObjects(runs), work_root=tmp_path)
    runs.calls.clear()

    await materialize_run_dir(RUN_ID, runs=runs, objects=FakeObjects(runs), work_root=tmp_path)

    assert runs.calls == []


async def test_a_product_era_asset_is_fetched_through_the_8787_client(tmp_path: Path) -> None:
    runs = FakeRuns()
    _seed(runs)
    runs.call_rows[0] = {**runs.call_rows[0], "object_key": None, "audio_asset_id": "asset-1"}
    voice_svc = FakeVoiceSvc(assets={"asset-1": b"PRODUCT"})

    source = await materialize_run_dir(
        RUN_ID,
        runs=runs,
        objects=FakeObjects(runs),
        work_root=tmp_path,
        voice_svc=voice_svc,
    )

    segment = Path(source["run_dir"]) / "segments" / "A" / "01" / "line-001.mp3"
    assert segment.read_bytes() == b"PRODUCT"
    assert voice_svc.calls == ["audio_asset"]


async def test_an_asset_backed_run_without_a_client_says_so(tmp_path: Path) -> None:
    runs = FakeRuns()
    _seed(runs)
    runs.call_rows[0] = {**runs.call_rows[0], "object_key": None, "audio_asset_id": "asset-1"}

    with pytest.raises(RuntimeError) as error:
        await materialize_run_dir(
            RUN_ID, runs=runs, objects=FakeObjects(runs), work_root=tmp_path
        )
    assert str(error.value) == NO_PRODUCT_CLIENT


async def test_an_unknown_run_and_a_bad_id_are_refused(tmp_path: Path) -> None:
    runs = FakeRuns()

    with pytest.raises(RunNotFound):
        await materialize_run_dir(
            RUN_ID, runs=runs, objects=FakeObjects(runs), work_root=tmp_path
        )
    with pytest.raises(ValueError):
        await materialize_run_dir(
            "../escape", runs=runs, objects=FakeObjects(runs), work_root=tmp_path
        )


async def test_a_batch_survives_the_round_trip_through_the_repositories(tmp_path: Path) -> None:
    deps, runs, _fish, _svc, _media, _out = make_deps(tmp_path)
    outcome = await run_ab_batch(argv(), deps=deps)
    assert not (tmp_path / "results" / outcome["run_id"]).exists()

    source = await materialize_run_dir(
        outcome["run_id"], runs=runs, objects=FakeObjects(runs), work_root=tmp_path
    )

    manifest = json.loads((Path(source["run_dir"]) / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["results"]) == 4
    assert all(entry["status"] == "passed" for entry in manifest["results"])
    assert all(Path(entry["output"]).is_file() for entry in manifest["results"])
    assert [line["index"] for line in manifest["lines"]] == [0, 1]
    assert manifest["baseline_profile_id"] == "neutral"
