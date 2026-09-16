"""``battery`` — the three commands as in-process calls, rolled up onto the registry."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.domain.voice.errors import VoiceDomainError
from app.evaluation.battery import (
    DEFAULT_BRIEFS,
    BatteryDeps,
    aggregate,
    run_battery,
    select_briefs,
)
from tests.evaluation_fakes import (
    SAD_REFERENCE,
    VOICE_ID,
    FakeLedger,
    FakeRegistryStore,
)


def _manifest(work_root: Path, run_id: str) -> None:
    run_dir = work_root / "results" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    results = [
        {"repetition": 1, "letter": "A", "condition": "baseline", "line_index": 0,
         "profile_id": "neutral", "status": "passed"},
        {"repetition": 1, "letter": "B", "condition": "routed", "line_index": 0,
         "profile_id": "sad", "status": "passed"},
    ]  # fmt: skip
    (run_dir / "manifest.json").write_text(
        json.dumps({"version": 2, "lines": [], "results": results}), encoding="utf-8"
    )


def _deps(tmp_path: Path, registry: FakeRegistryStore, order: list[str]) -> BatteryDeps:
    batches: list[str] = []

    async def fake_batch(argv: Any, *, deps: Any) -> dict[str, Any]:
        run_id = f"run-{len(batches)}"
        batches.append(run_id)
        order.append(f"ab-batch {argv[0]}")
        _manifest(tmp_path, run_id)
        return {"run_id": run_id, "status": "passed", "failures": 0}

    async def fake_speaker(run_id: str, **kwargs: Any) -> dict[str, Any]:
        order.append(f"score-speaker {run_id} profile={kwargs.get('profile')}")
        return {"scores": {"A-r1-l000": 0.9, "B-r1-l000": 0.8}}

    async def fake_prosody(run_ids: Any, **_kwargs: Any) -> dict[str, Any]:
        order.append(f"score-prosody {list(run_ids)}")
        return {
            "segments": [
                {"run": run_ids[0], "key": f"{run_ids[0]}/A-r1-l000", "id": "A-r1-l000",
                 "line_index": 0, "condition": "baseline", "profile_id": "neutral",
                 "expect": "statement", "contour": "fall", "verdict": "ok", "text": "줄."},
                {"run": run_ids[0], "key": f"{run_ids[0]}/B-r1-l000", "id": "B-r1-l000",
                 "line_index": 0, "condition": "routed", "profile_id": "sad",
                 "expect": "statement", "contour": "rise", "verdict": "violation", "text": "줄."},
            ]
        }  # fmt: skip

    return BatteryDeps(
        ledger=FakeLedger(),
        registry=registry,
        work_root=tmp_path,
        run_batch=fake_batch,
        score_speaker_fn=fake_speaker,
        score_prosody_fn=fake_prosody,
    )


def _registry() -> FakeRegistryStore:
    return FakeRegistryStore(
        {
            "emotions": {
                "sad": [
                    {"id": "model-1", "reference_id": SAD_REFERENCE, "version": 3, "active": True}
                ]
            }
        }
    )


async def test_each_brief_runs_the_batch_then_both_scorers_in_order(tmp_path: Path) -> None:
    order: list[str] = []
    deps = _deps(tmp_path, _registry(), order)

    report = await run_battery(
        voice_id=VOICE_ID, briefs=["브리프 1", "브리프 2"], deps=deps, label="round1"
    )

    assert order == [
        f"ab-batch --voice-id={VOICE_ID}",
        "score-speaker run-0 profile=None",
        "score-prosody ['run-0']",
        f"ab-batch --voice-id={VOICE_ID}",
        "score-speaker run-1 profile=None",
        "score-prosody ['run-1']",
    ]
    assert report["battery_id"] == "battery-round1"
    assert report["runs"] == ["run-0", "run-1"]


async def test_the_batch_is_asked_for_a_generated_script_at_the_battery_settings(
    tmp_path: Path,
) -> None:
    seen: list[Any] = []

    async def capture(argv: Any, *, deps: Any) -> dict[str, Any]:
        seen.append(list(argv))
        _manifest(tmp_path, "run-0")
        return {"run_id": "run-0", "status": "passed", "failures": 0}

    deps = _deps(tmp_path, _registry(), [])
    deps.run_batch = capture

    await run_battery(voice_id=VOICE_ID, briefs=["장면"], deps=deps, label="x")

    assert seen == [
        [
            f"--voice-id={VOICE_ID}",
            "--generate-script",
            "--script-brief=장면",
            "--temperature=0.3",
            "--top-p=0.4",
        ]
    ]


async def test_the_battery_field_reaches_the_registry(tmp_path: Path) -> None:
    registry = _registry()
    deps = _deps(tmp_path, registry, [])

    await run_battery(voice_id=VOICE_ID, briefs=["장면"], deps=deps, label="round1")

    battery = registry.registry["emotions"]["sad"][0]["battery"]
    assert battery["battery_id"] == "battery-round1"
    assert battery["runs"] == ["run-0"]
    assert battery["speaker_mean"] == 0.8
    assert battery["judged"] == 1
    assert battery["prosody_violations"] == 1
    assert battery["paired_defects"] == 1  # baseline was fine, routed was not
    assert registry.saved == [registry.registry]


async def test_an_unpublished_voice_is_refused_before_any_run(tmp_path: Path) -> None:
    order: list[str] = []
    deps = _deps(tmp_path, _registry(), order)
    deps.ledger = FakeLedger(published_version=None)

    with pytest.raises(VoiceDomainError):
        await run_battery(voice_id=VOICE_ID, briefs=["장면"], deps=deps)
    assert order == []


async def test_the_report_files_are_written(tmp_path: Path) -> None:
    deps = _deps(tmp_path, _registry(), [])

    await run_battery(voice_id=VOICE_ID, briefs=["장면"], deps=deps, label="round1")

    work_dir = tmp_path / "runs" / "battery-round1"
    assert json.loads((work_dir / "battery-report.json").read_text(encoding="utf-8"))["summary"]
    assert "# 배터리 battery-round1" in (work_dir / "battery-report.md").read_text(
        encoding="utf-8"
    )


def test_brief_selection_by_index() -> None:
    assert select_briefs(None) == DEFAULT_BRIEFS
    assert select_briefs("0,2") == [DEFAULT_BRIEFS[0], DEFAULT_BRIEFS[2]]
    with pytest.raises(ValueError):
        select_briefs("99")


def test_the_baseline_condition_is_aggregated_apart_from_the_profiles() -> None:
    summary = aggregate(
        [
            {
                "segment_meta": {
                    "A-r1-l000": {"condition": "baseline", "profile_id": "neutral"},
                    "B-r1-l000": {"condition": "routed", "profile_id": "sad"},
                },
                "speaker_scores": {"A-r1-l000": 0.95, "B-r1-l000": 0.85},
                "prosody_segments": [],
            }
        ]
    )

    assert summary["baseline"]["speaker_mean"] == 0.95
    assert summary["sad"]["speaker_mean"] == 0.85
    assert "neutral" not in summary
