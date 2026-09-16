"""``score-speaker`` and ``score-prosody`` over a restored run, with fake ML."""

import json
from pathlib import Path

import pytest

from app.evaluation.ab_batch import run_ab_batch
from app.evaluation.scoring import (
    NO_RUNS,
    PROFILE_REQUIRED,
    ScoringDeps,
    resolve_profile_path,
    score_prosody,
    score_speaker,
)
from tests.evaluation_fakes import (
    FakeMedia,
    FakeObjects,
    FakeProsody,
    FakeRuns,
    FakeSpeaker,
)
from tests.test_evaluation_ab_batch import argv, make_deps

CENTROID = {"model": "ecapa", "dim": 2, "member_count": 4, "centroid": [1.0, 0.0]}


def _profile(tmp_path: Path) -> Path:
    path = tmp_path / "base-centroid.json"
    path.write_text(json.dumps(CENTROID), encoding="utf-8")
    return path


async def _recorded_run(tmp_path: Path) -> tuple[str, FakeRuns]:
    deps, runs, _fish, _svc, _media, _out = make_deps(tmp_path)
    outcome = await run_ab_batch(argv(), deps=deps)
    return outcome["run_id"], runs


def _scoring(tmp_path: Path, runs: FakeRuns, **overrides: object) -> ScoringDeps:
    defaults: dict[str, object] = {
        "media": FakeMedia(),
        "speaker": FakeSpeaker({"A-r1-l000": 0.8}),
        "prosody": FakeProsody(),
    }
    defaults.update(overrides)
    return ScoringDeps(
        runs=runs, objects=FakeObjects(runs), work_root=tmp_path, **defaults
    )


# -- the profile source ------------------------------------------------------------------------


def test_a_profile_source_is_required(tmp_path: Path) -> None:
    # The JS defaulted to voice-lab/runs/eval-20260807-014918/…, a path that never existed.
    with pytest.raises(ValueError) as error:
        resolve_profile_path(work_root=tmp_path)
    assert str(error.value) == PROFILE_REQUIRED


def test_a_pipeline_run_id_resolves_to_its_base_centroid(tmp_path: Path) -> None:
    resolved = resolve_profile_path(profile_run="eval-1", work_root=tmp_path)

    assert resolved == (tmp_path / "runs" / "eval-1" / "base-centroid" / "base-centroid.json")


# -- score-speaker -----------------------------------------------------------------------------


async def test_speaker_scores_are_grouped_and_written_to_the_run(tmp_path: Path) -> None:
    run_id, runs = await _recorded_run(tmp_path)
    deps = _scoring(tmp_path, runs)

    report = await score_speaker(run_id, deps=deps, profile=_profile(tmp_path))

    assert sorted(report["scores"]) == ["A-r1-l000", "A-r1-l001", "B-r1-l000", "B-r1-l001"]
    assert report["summary"]["condition:baseline"]["count"] == 2
    assert report["summary"]["condition:baseline"]["min"] == 0.8
    # line 0 was classified neutral and line 1 sad, so only one clip is routed to "sad"
    assert report["summary"]["profile:sad"]["count"] == 1
    assert report["summary"]["profile:neutral"]["count"] == 3
    assert "both:routed/sad" in report["summary"]
    assert runs.speaker_scores == [(run_id, report["scores"], str(_profile(tmp_path)))]


async def test_the_speaker_report_files_land_in_the_run_directory(tmp_path: Path) -> None:
    run_id, runs = await _recorded_run(tmp_path)

    await score_speaker(run_id, deps=_scoring(tmp_path, runs), profile=_profile(tmp_path))

    work = tmp_path / "results" / run_id / "speaker-scores"
    assert (work / "speaker-score-report.json").is_file()
    assert "| 그룹 | n | mean | min |" in (work / "speaker-score-report.md").read_text(
        encoding="utf-8"
    )


async def test_a_run_without_passed_segments_is_refused(tmp_path: Path) -> None:
    run_id, runs = await _recorded_run(tmp_path)
    for row in runs.call_rows:
        row["status"] = "failed"
    # drop the cached manifest so the restore rebuilds it from the (now failed) rows
    (tmp_path / "results" / run_id / "manifest.json").unlink(missing_ok=True)

    with pytest.raises(ValueError) as error:
        await score_speaker(run_id, deps=_scoring(tmp_path, runs), profile=_profile(tmp_path))
    assert "통과한 세그먼트가 없습니다" in str(error.value)


# -- score-prosody -----------------------------------------------------------------------------


async def test_prosody_verdicts_are_judged_and_saved(tmp_path: Path) -> None:
    run_id, runs = await _recorded_run(tmp_path)
    rows = {
        f"{run_id}/A-r1-l000": {"ok": True, "contour": "rise", "final_delta_st": 5.0},
        f"{run_id}/B-r1-l000": {"ok": True, "contour": "fall", "final_delta_st": -2.0},
        f"{run_id}/A-r1-l001": {"ok": False, "reason": "너무 짧음"},
        f"{run_id}/B-r1-l001": {"ok": True, "contour": "fall", "final_delta_st": -2.0},
    }
    deps = _scoring(tmp_path, runs, prosody=FakeProsody(rows))

    report = await score_prosody([run_id], deps=deps)

    assert report["segment_count"] == 4
    saved_run, saved_rows = runs.prosody_segments[0]
    assert saved_run == run_id
    by_id = {row["id"]: row for row in saved_rows}
    # the lines end with "." -> statement; a rise past the hard threshold is the violation
    assert by_id["A-r1-l000"]["verdict"] == "violation"
    assert by_id["B-r1-l000"]["verdict"] == "ok"
    assert by_id["A-r1-l001"]["verdict"] == "unmeasured"
    assert by_id["A-r1-l001"]["contour"] is None
    assert report["rule_based"]["baseline(중립)"]["violation"] == 1
    # only line 0 has both sides measured; its routed profile is "neutral"
    assert report["paired"]["neutral"]["n"] == 1
    assert "sad" not in report["paired"]


async def test_the_prosody_report_reuses_the_speaker_wav_when_it_exists(tmp_path: Path) -> None:
    run_id, runs = await _recorded_run(tmp_path)
    speaker_deps = _scoring(tmp_path, runs)
    await score_speaker(run_id, deps=speaker_deps, profile=_profile(tmp_path))
    media = FakeMedia()
    deps = _scoring(tmp_path, runs, media=media)

    await score_prosody([run_id], deps=deps, out_dir=tmp_path / "prosody")

    assert media.conversions == []  # every wav came from the speaker-scores directory
    assert (tmp_path / "prosody" / "prosody-report.json").is_file()
    assert (tmp_path / "prosody" / "prosody-report.md").is_file()


async def test_an_empty_run_list_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as error:
        await score_prosody([" "], deps=_scoring(tmp_path, FakeRuns()))
    assert str(error.value) == NO_RUNS
