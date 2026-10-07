"""Pipeline stages driven end to end with fakes: no network, no encoder, no torch, no DB.

Each test drives the real :func:`app.generation.pipeline.run_pipeline` over a temp resources tree
and a temp work root, so the flags, the state file and the stage order are exercised as the
worker will run them.
"""

import io
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from app.domain.voice.emotion_map import EMOTION_IDS, EMOTIONS
from app.domain.voice.run_state import BudgetExceededError
from app.generation.context import RunContext
from app.generation.evidence import collect_acceptance_evidence, stress_test_emotion
from app.generation.pipeline import PipelineError, load_config, run_pipeline
from app.generation.run_state import WorkRoot
from app.generation.stages.design_base import StageError
from app.resources import EMOTION_SCRIPT_SEED_DIR, VOICE_ASSET_DIR
from tests.generation_fakes import (
    FakeFfmpeg,
    FakeFish,
    FakeProsody,
    FakeRegistry,
    FakeScripts,
    FakeSpeaker,
    build_deps,
    calibration_artifact,
    pipeline_config,
    script_pools,
    write_resources,
)

NOW = "2026-01-01T00:00:00.000Z"
RUN_ID = "20260101-000000"
API_KEY = "fake-fish-key-0001"


@dataclass
class Harness:
    resources: Path
    work: WorkRoot
    fish: FakeFish = field(default_factory=FakeFish)
    ffmpeg: FakeFfmpeg = field(default_factory=FakeFfmpeg)
    speaker: FakeSpeaker = field(default_factory=FakeSpeaker)
    prosody: FakeProsody = field(default_factory=FakeProsody)
    registry: FakeRegistry = field(default_factory=FakeRegistry)
    scripts: FakeScripts = field(default_factory=FakeScripts)
    out: io.StringIO = field(default_factory=io.StringIO)

    @property
    def deps(self) -> Any:
        return build_deps(
            fish=self.fish,
            ffmpeg=self.ffmpeg,
            speaker=self.speaker,
            prosody=self.prosody,
            registry=self.registry,
            scripts=self.scripts,
        )

    async def run(self, *args: str) -> Any:
        return await run_pipeline(
            list(args),
            work=self.work,
            deps=self.deps,
            api_key=API_KEY,
            out=self.out,
            clock=lambda: NOW,
            resources_root=self.resources,
            default_set="test",
            make_run_id=lambda: RUN_ID,
        )

    @property
    def printed(self) -> str:
        return self.out.getvalue()

    def tts_outputs(self) -> list[str]:
        return [call["output"] for call in self.fish.named("tts")]


def _decisions_file(
    path: Path, state: Any, overrides: dict[str, tuple[list[str], list[str]]] | None = None
) -> Path:
    """``{axis: {approved, rejected}}`` approving every undecided clip unless overridden."""

    chosen = overrides or {}
    decisions = {}
    for emotion_id in state["review"]["pending"]:
        approved, rejected = chosen.get(
            emotion_id,
            ([clip["id"] for clip in state["emotions"][emotion_id]["passed_clips"]], []),
        )
        decisions[emotion_id] = {"approved": approved, "rejected": rejected}
    path.write_text(json.dumps({"decisions": decisions}, ensure_ascii=False), encoding="utf-8")
    return path


def harness(tmp_path: Path, **config_overrides: Any) -> Harness:
    resources = write_resources(
        tmp_path / "resources", sets={"test": pipeline_config(**config_overrides)}
    )
    return Harness(resources=resources, work=WorkRoot(tmp_path / "work"))


# -- stage 1: calibration ---------------------------------------------------------------------


async def test_calibration_loads_the_artifact_without_any_tts(tmp_path: Path) -> None:
    house = harness(tmp_path, calibration={"artifact": "data/speaker-calibration.json"})
    (house.resources / "data" / "speaker-calibration.json").write_text(
        json.dumps(calibration_artifact()), encoding="utf-8"
    )

    state = await house.run("--stage=calibration")

    assert state["calibration"]["t_op"] == 0.55
    assert state["calibration"]["artifact"]["path"] == "data/speaker-calibration.json"
    assert state["stage"] == "design-base"
    assert house.fish.calls == []
    assert state["budget"]["tts_calls"] == 0


async def test_calibration_without_an_artifact_synthesizes_and_calibrates(tmp_path: Path) -> None:
    house = harness(tmp_path)

    state = await house.run("--stage=calibration")

    # voice_count(2) x 7 axes x lines_per_emotion(1)
    assert len(house.fish.named("tts")) == 14
    assert len(house.fish.named("search")) == 1
    assert state["budget"]["tts_calls"] == 14
    assert state["calibration"]["t_op"] == 0.55
    assert state["calibration"]["eer"] == 0.04
    assert state["stage"] == "design-base"
    # A Korean Voice (the default) calibrates on Japanese popular voices with the ja script.
    assert house.fish.named("search")[0]["language"] == "ja"
    assert state["calibration"]["language"] == "ja"
    assert "ja 보정 문장" in house.fish.named("tts")[0]["request"]["text"]


async def test_calibration_language_follows_the_voice_language_mapping(tmp_path: Path) -> None:
    house = harness(tmp_path)

    state = await house.run("--language=en", "--stage=calibration")

    # An English Voice calibrates on English popular voices reading the English script.
    assert house.fish.named("search")[0]["language"] == "en"
    assert state["calibration"]["language"] == "en"
    assert all("en 보정 문장" in call["request"]["text"] for call in house.fish.named("tts"))


async def test_hindi_calibration_uses_hindi_catalogue_and_committed_text(tmp_path: Path) -> None:
    mapping = load_config("standard")["calibration"]["language_by_voice_language"]
    house = harness(tmp_path, calibration={"language_by_voice_language": mapping})
    shutil.copy(VOICE_ASSET_DIR / "calibration-script-hi.json", house.resources / "assets")
    state = await house.run("--language=hi", "--stage=calibration")
    assert house.fish.named("search")[0]["language"] == "hi"
    assert state["calibration"]["language"] == "hi"
    for call in house.fish.named("tts"):
        assert any("\u0900" <= char <= "\u097f" for char in call["request"]["text"])


async def test_a_voice_language_outside_the_mapping_fails_before_any_search(
    tmp_path: Path,
) -> None:
    house = harness(tmp_path)

    with pytest.raises(Exception, match="보정 언어 매핑에 Voice 언어 fr"):
        await house.run("--language=fr", "--stage=calibration")
    assert house.fish.calls == []


async def test_calibration_resume_skips_clips_already_on_disk(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run("--stage=calibration")
    assert len(house.fish.named("tts")) == 14

    # Drop only the derived threshold: the mp3s stay, so the stage must reuse them.
    state = house.work.load_state(RUN_ID)
    del state["calibration"]["t_op"]
    house.work.save_state(state, now=NOW)

    resumed = await house.run(f"--resume={RUN_ID}", "--stage=calibration")

    assert len(house.fish.named("tts")) == 14
    assert resumed["budget"]["tts_calls"] == 14


async def test_seed_calibration_from_copies_another_runs_result(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run("--stage=calibration")

    state = await house.run(
        "--run-id=seeded", f"--seed-calibration-from={RUN_ID}", "--stage=calibration"
    )

    assert state["run_id"] == "seeded"
    assert state["calibration"]["t_op"] == 0.55
    assert state["stage"] == "design-base"
    assert "보정 재사용" in house.printed


async def test_seed_calibration_from_refuses_another_calibration_language(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run("--stage=calibration")  # ko Voice → ja popular voices

    with pytest.raises(PipelineError, match="ja 인기 성우 기준인데"):
        await house.run(
            "--run-id=seeded",
            "--language=en",
            f"--seed-calibration-from={RUN_ID}",
            "--stage=calibration",
        )


# -- stage 2: design-base ---------------------------------------------------------------------


async def test_candidate_selection_pauses_for_a_human(tmp_path: Path) -> None:
    house = harness(tmp_path)

    state = await house.run()

    assert state["status"] == "awaiting_user"
    assert state["stage"] == "design-base"
    assert [candidate["index"] for candidate in state["design"]["candidates"]] == [0, 1]
    assert state["design"]["selected"] is None
    assert "--select-candidate=<번호>" in state["note"]
    assert "사용자 입력 대기 상태로 저장했습니다" in house.printed


async def test_resume_with_select_candidate_continues_past_the_pause(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run()

    state = await house.run(f"--resume={RUN_ID}", "--select-candidate=1", "--stage=design-base")

    assert state["design"]["selected"] == 1
    assert state["design"]["base_reference_id"] == "clone-0"
    assert state["design"]["t_op_final"] == 0.55
    assert state["status"] == "running"
    # The chosen candidate went out as an inline reference, not as a bootstrap clone.
    assert len(house.fish.named("inline")) == 3
    assert [call["title"] for call in house.fish.named("clone")] == [f"vp-base-{RUN_ID}"]


async def test_auto_select_picks_the_most_central_candidate(tmp_path: Path) -> None:
    house = harness(tmp_path)
    house.speaker.scores.update({"cand-0": 0.4, "cand-1": 0.91})

    state = await house.run("--auto-select")

    assert state["design"]["selected"] == 1
    assert "후보 1 선택됨 (자동" in house.printed


async def test_inline_reference_failure_falls_back_to_a_bootstrap_clone(tmp_path: Path) -> None:
    house = harness(tmp_path)
    house.fish.inline_error = RuntimeError("inline refused")

    state = await house.run("--auto-select")

    assert state["design"]["inline_reference_ok"] is False
    assert state["design"]["bootstrap_reference_id"] == "clone-0"
    titles = [call["title"] for call in house.fish.named("clone")]
    assert titles[:2] == [f"vp-bootstrap-{RUN_ID}", f"vp-base-{RUN_ID}"]
    assert "2-pass 부트스트랩으로 전환" in house.printed


async def test_an_existing_base_skips_voice_design_entirely(tmp_path: Path) -> None:
    house = harness(tmp_path, base={"reference_id": "existing-base-1"})

    state = await house.run()

    assert state["design"]["skipped_design"] is True
    assert state["design"]["base_reference_id"] == "existing-base-1"
    assert state["stage"] == "done"
    assert house.fish.named("voice-design") == []
    # Only the seven emotion clones: no voice design, no base clone.
    assert len(house.fish.named("clone")) == len(EMOTION_IDS)


async def test_reanchoring_failure_fails_the_run_and_writes_diagnostics(tmp_path: Path) -> None:
    house = harness(tmp_path, base={"reference_id": "existing-base-1"})
    # p10 under T_op forces the ratio fix, and the low within-mean drags it under the floor.
    house.speaker.within_p10 = 0.05
    house.speaker.within_mean = 0.1

    with pytest.raises(StageError, match="재앵커링 실패"):
        await house.run()

    state = house.work.load_state(RUN_ID)
    assert state["status"] == "failed"
    diagnostics = house.work.run_dir(RUN_ID) / "design" / "reanchor-diagnostics.json"
    assert diagnostics.is_file()


# -- stage 3 and 4: the whole run --------------------------------------------------------------


async def test_a_full_run_reaches_done_and_writes_every_artifact(tmp_path: Path) -> None:
    house = harness(tmp_path)

    state = await house.run("--auto-select")

    assert state["stage"] == "done"
    assert state["status"] == "done"
    for emotion_id in EMOTION_IDS:
        record = state["emotions"][emotion_id]
        assert record["final_gate"]["passed"] is True
        assert len(record["passed_clips"]) == 2
        assert record["clone_clips"] == [f"{emotion_id}-s0-a0", f"{emotion_id}-s1-a0"]
    artifact = json.loads(
        (house.work.run_dir(RUN_ID) / "emotion-voices.test.json").read_text(encoding="utf-8")
    )
    assert artifact["version"] == 1
    assert [profile["emotion"] for profile in artifact["profiles"]] == EMOTION_IDS
    assert artifact["run_id"] == RUN_ID
    run_dir = house.work.run_dir(RUN_ID)
    assert (run_dir / "report.json").is_file()
    assert (run_dir / "similarity-report.md").is_file()
    # Seven gate-passing clones registered on the registry document, each at version 1.
    assert sorted(house.registry.document["emotions"]) == sorted(EMOTION_IDS)
    assert house.registry.saves == len(EMOTION_IDS)
    # Every stage removed its own scratch subtree once it succeeded (the JS kept the parent).
    assert list((run_dir / ".work").iterdir()) == []


async def test_needs_attention_when_an_axis_runs_out_of_usable_clips(tmp_path: Path) -> None:
    house = harness(tmp_path)
    house.speaker.prefix_scores["sad-"] = 0.1  # under T_op: every take of this axis fails

    state = await house.run("--auto-select")

    assert state["status"] == "needs_attention"
    assert state["emotions"]["sad"]["abandoned"]["at"] == NOW
    assert "접힌 축: sad" in state["note"]
    assert state["emotions"]["sad"]["tts_used"] == 6  # per_emotion_tts_cap
    assert state["stage"] == "emotion-loop"


async def test_the_budget_cap_aborts_the_run(tmp_path: Path) -> None:
    house = harness(tmp_path, budget={"tts_calls": 5})

    with pytest.raises(BudgetExceededError) as error:
        await house.run("--auto-select")

    assert error.value.kind == "tts_calls"
    assert "예산 초과" in str(error.value)
    assert house.work.load_state(RUN_ID)["budget"]["tts_calls"] == 5


async def test_neutral_promotion_swaps_the_base_and_reanchors(tmp_path: Path) -> None:
    house = harness(tmp_path, base={"promotion": "neutral_clone"})

    state = await house.run("--auto-select")

    promotion = state["design"]["promotion"]
    assert promotion == {
        "done": True,
        "source": "clone-0",
        "promoted_to": state["emotions"]["neutral"]["reference_id"],
        "at": NOW,
    }
    assert state["design"]["base_reference_id"] == state["emotions"]["neutral"]["reference_id"]
    assert state["design"]["pre_promotion"]["base_reference_id"] == "clone-0"
    assert state["design"]["centroid_path"].endswith("centroid-promoted/base-centroid.json")
    assert "base 승격" in house.printed


# -- clip review ------------------------------------------------------------------------------


async def test_clip_review_pauses_and_a_decisions_file_resumes(tmp_path: Path) -> None:
    house = harness(tmp_path, emotion_loop={"human_review": True})

    paused = await house.run("--auto-select")

    assert paused["status"] == "awaiting_user"
    assert paused["review"] == {
        "stage": "clips",
        "pending": EMOTION_IDS,
        "requested_at": NOW,
    }
    assert "--clip-decisions=<decisions.json>" in paused["note"]

    decisions = {
        "decisions": {
            emotion_id: {
                "approved": [clip["id"] for clip in paused["emotions"][emotion_id]["passed_clips"]],
                "rejected": [],
            }
            for emotion_id in EMOTION_IDS
        }
    }
    decisions_file = tmp_path / "clip-decisions.json"
    decisions_file.write_text(json.dumps(decisions, ensure_ascii=False), encoding="utf-8")

    resumed = await house.run(f"--resume={RUN_ID}", f"--clip-decisions={decisions_file}")

    assert "review" not in resumed
    assert resumed["stage"] == "done"
    assert resumed["emotions"]["sad"]["review"]["decided_at"] == NOW
    assert f"클립 결정 적용: {', '.join(EMOTION_IDS)}" in house.printed


async def test_a_rejected_clip_sends_the_axis_back_to_collecting(tmp_path: Path) -> None:
    house = harness(tmp_path, emotion_loop={"human_review": True})
    paused = await house.run("--auto-select")
    clips = [clip["id"] for clip in paused["emotions"]["happy"]["passed_clips"]]
    rejected, kept = clips[0], clips[1]

    first = _decisions_file(tmp_path / "first.json", paused, {"happy": ([kept], [rejected])})
    resumed = await house.run(f"--resume={RUN_ID}", f"--clip-decisions={first}")

    # Rejecting drops the axis under target_clips, so it collects one more take and pauses again.
    assert resumed["status"] == "awaiting_user"
    assert resumed["review"]["pending"] == ["happy"]
    assert resumed["emotions"]["happy"]["review"]["rejected"] == [rejected]
    assert "clone_clips" not in resumed["emotions"]["happy"]
    assert resumed["emotions"]["sad"]["final_gate"]["passed"] is True
    replacement = [
        clip["id"]
        for clip in resumed["emotions"]["happy"]["passed_clips"]
        if clip["id"] not in clips
    ]
    assert replacement == ["happy-s2-a0"]

    second = _decisions_file(
        tmp_path / "second.json", resumed, {"happy": ([kept, *replacement], [rejected])}
    )
    done = await house.run(f"--resume={RUN_ID}", f"--clip-decisions={second}")

    assert done["stage"] == "done"
    assert done["emotions"]["happy"]["clone_clips"] == [kept, *replacement]
    assert rejected not in done["emotions"]["happy"]["clone_clips"]


# -- flag guards ------------------------------------------------------------------------------


async def test_base_reference_id_is_rejected_with_resume(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run("--stage=calibration")

    with pytest.raises(PipelineError, match="--base-reference-id는 재개와 함께 쓸 수 없습니다"):
        await house.run(f"--resume={RUN_ID}", "--base-reference-id=abcd1234")


async def test_voice_actor_name_needs_a_base_reference_id(tmp_path: Path) -> None:
    house = harness(tmp_path)

    with pytest.raises(PipelineError, match="--voice-actor-name은"):
        await house.run("--voice-actor-name=새-성우")


async def test_a_base_override_suffixes_the_set_and_the_output_file(tmp_path: Path) -> None:
    house = harness(tmp_path)

    state = await house.run("--base-reference-id=abcd1234ef", "--voice-actor-name=새-성우")

    assert state["base_override"] == {
        "reference_id": "abcd1234ef",
        "voice_actor_name": "새-성우",
    }
    assert state["design"]["base_reference_id"] == "abcd1234ef"
    assert "set test-babcd1234" in house.printed


async def test_an_unknown_stage_and_a_bare_argument_are_refused(tmp_path: Path) -> None:
    house = harness(tmp_path)

    with pytest.raises(PipelineError, match="알 수 없는 스테이지"):
        await house.run("--stage=nope")
    with pytest.raises(PipelineError, match="알 수 없는 인자: oops"):
        await house.run("oops")


async def test_an_unknown_config_set_never_becomes_a_path(tmp_path: Path) -> None:
    house = harness(tmp_path)

    with pytest.raises(ValueError, match="설정 세트 이름 형식이 잘못되었습니다"):
        await house.run("--config=../../etc/passwd")
    with pytest.raises(ValueError, match="설정 세트가 없습니다: nope"):
        await house.run("--config=nope")


# -- state file portability ---------------------------------------------------------------------


async def test_state_paths_are_relative_and_resolve_under_another_work_root(
    tmp_path: Path,
) -> None:
    house = harness(tmp_path)
    state = await house.run("--auto-select")

    raw = house.work.state_path(RUN_ID).read_text(encoding="utf-8")
    assert str(house.work.root) not in raw
    assert ":\\" not in raw
    assert state["design"]["centroid_path"].startswith(f"runs/{RUN_ID}/")
    assert state["emotions"]["sad"]["passed_clips"][0]["path"].startswith(f"runs/{RUN_ID}/")
    assert state["config_path"] == "config/pipeline-config.test.json"

    moved = tmp_path / "elsewhere"
    shutil.copytree(house.work.root, moved)
    other = WorkRoot(moved)

    reloaded = other.load_state(RUN_ID)
    clip = reloaded["emotions"]["sad"]["passed_clips"][0]["path"]
    assert Path(other.abs(clip)).is_file()
    assert Path(other.abs(clip)).is_relative_to(moved)


async def test_resume_reads_the_config_set_out_of_the_state_file(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run("--stage=calibration")

    await house.run(f"--resume={RUN_ID}", "--stage=calibration")

    assert "설정: config/pipeline-config.test.json (런 state에서)" in house.printed


async def test_the_state_file_is_written_atomically(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run("--stage=calibration")

    state_dir = house.work.state_dir(RUN_ID)
    assert [path.name for path in state_dir.iterdir()] == ["state.json"]
    assert json.loads((state_dir / "state.json").read_text(encoding="utf-8"))["run_id"] == RUN_ID


# -- re-clone, rebuild and the evidence pass -----------------------------------------------------


async def test_a_failed_final_gate_deletes_the_clone_and_recreates_it(tmp_path: Path) -> None:
    house = harness(tmp_path, emotion_loop={"target_clips": 3, "reclone_retries": 1})
    # The first clone's four gate takes score under T_op; the second clone's score normally.
    house.speaker.queue = [0.1, 0.1, 0.1, 0.1]
    house.speaker.scores["neutral-s1-a0"] = 0.6  # the weakest clip, so it is the one dropped

    state = await house.run("--auto-select")

    neutral = state["emotions"]["neutral"]
    assert house.fish.named("delete") == [{"reference_id": "clone-1"}]
    assert neutral["excluded"] == ["neutral-s1-a0"]
    assert neutral["reclone_left"] == 0
    assert neutral["reference_id"] == "clone-2"
    assert neutral["final_gate"]["passed"] is True
    assert "neutral-s1-a0" not in neutral["clone_clips"]
    assert state["stage"] == "done"


async def test_a_failed_gate_without_retries_left_abandons_the_axis(tmp_path: Path) -> None:
    house = harness(tmp_path)
    house.speaker.queue = [0.1, 0.1, 0.1, 0.1]

    state = await house.run("--auto-select")

    assert state["status"] == "needs_attention"
    assert "최종 게이트 실패" in state["emotions"]["neutral"]["abandoned"]["reason"]
    # reclone_retries is 0, so the failed clone stays on the Fish account, as documented.
    assert house.fish.named("delete") == []


async def test_rebuild_axis_archives_the_record_and_recollects(tmp_path: Path) -> None:
    house = harness(tmp_path)
    first = await house.run("--auto-select")
    previous = first["emotions"]["sad"]["reference_id"]

    state = await house.run(f"--resume={RUN_ID}", "--rebuild-axis=sad")

    assert [entry["generation"] for entry in state["emotions_history"]["sad"]] == [1]
    archived = state["emotions_history"]["sad"][0]
    assert archived["archive_reason"] == "사람 재생성 지시 (--rebuild-axis)"
    assert state["emotions"]["sad"]["generation"] == 2
    assert state["emotions"]["sad"]["reference_id"] != previous
    assert [clip["id"] for clip in state["emotions"]["sad"]["passed_clips"]] == [
        "sad-g2-s0-a0",
        "sad-g2-s1-a0",
    ]
    assert state["stage"] == "done"


async def test_rebuild_dry_run_prints_a_plan_without_touching_anything(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run("--auto-select")
    before = house.work.state_path(RUN_ID).read_text(encoding="utf-8")
    house.out = io.StringIO()

    result = await house.run(f"--resume={RUN_ID}", "--rebuild-axis=sad,happy", "--dry-run")

    assert result is None
    printed = house.printed
    plan = json.loads(printed[printed.index("{") :])
    assert plan["tool"] == "run-pipeline --rebuild-axis"
    assert plan["run_id"] == RUN_ID
    assert [entry["axis"] for entry in plan["plan"]] == ["sad", "happy"]
    assert plan["plan"][0]["next_generation"] == 2
    assert plan["plan"][0]["worst_case"] == {"tts": 10, "model_creates": 1}
    assert house.work.state_path(RUN_ID).read_text(encoding="utf-8") == before


async def test_rebuild_axis_refuses_unknown_axes_and_modes(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run("--auto-select")

    with pytest.raises(PipelineError, match="알 수 없는 축: nope"):
        await house.run(f"--resume={RUN_ID}", "--rebuild-axis=nope")
    with pytest.raises(PipelineError, match="--rebuild-mode는 recollect|reclone"):
        await house.run(f"--resume={RUN_ID}", "--rebuild-axis=sad", "--rebuild-mode=bogus")
    with pytest.raises(PipelineError, match="재생성은 기존 런에서만"):
        await house.run("--rebuild-axis=sad")


async def test_finalize_collects_acceptance_evidence_and_the_stress_test(tmp_path: Path) -> None:
    house = harness(tmp_path, emotion_loop={"acceptance_evidence": True, "auto_stress_reps": 1})

    state = await house.run("--auto-select")

    assert state["stage"] == "done"
    assert state["emotions"]["neutral"].get("acceptance_evidence") is None  # the anchor axis
    sad = state["emotions"]["sad"]
    assert sad["acceptance_evidence"]["verdict_by"] == "human"
    assert sad["stress"]["passed"] is True
    assert sad["stress"]["violations"] == 0
    report = house.work.root / "runs" / "acceptance-test" / "sad-v1" / "acceptance-report.json"
    assert json.loads(report.read_text(encoding="utf-8"))["reference_corpus"] == "ravdess"
    stress = house.work.root / "runs" / "stress-test-sad-v1" / "stress-report.json"
    assert stress.is_file()
    # The evidence pass is charged to the run budget.
    assert state["budget"]["tts_calls"] > 0


# -- emotion scripts from the DB (snapshotted per run/axis) ------------------------------------


async def test_stage_three_snapshots_the_pools_into_the_state(tmp_path: Path) -> None:
    house = harness(tmp_path)

    state = await house.run("--auto-select")

    assert state["language"] == "ko"
    assert house.scripts.calls == ["ko"], "one fetch per run, not one per axis"
    assert state["scripts"] == {
        "language": "ko",
        "validation": script_pools("ko")["validation"],
        "taken_at": NOW,
    }
    for emotion_id in EMOTION_IDS:
        snapshot = state["emotions"][emotion_id]["script_pool"]
        assert snapshot["language"] == "ko" and snapshot["taken_at"] == NOW
        assert snapshot["lines"] == script_pools("ko")["emotions"][emotion_id]
    # Every line is sent verbatim: the tagged lead line keeps its tag, a plain line gets none.
    texts = [call["request"]["text"] for call in house.fish.named("tts")]
    assert "[calm]sad 대표 발화." in texts
    assert "sad ko 감정 문장 0입니다." in texts
    # (the final gate still annotates the held-out validation lines itself — that is not the pool)
    assert not any(text.startswith("[") and text.endswith("감정 문장 0입니다.") for text in texts)


async def test_a_resumed_run_reads_its_snapshot_not_the_live_pool(tmp_path: Path) -> None:
    house = harness(tmp_path, emotion_loop={"human_review": True})
    paused = await house.run("--auto-select")
    assert paused["status"] == "awaiting_user"
    before = paused["emotions"]["sad"]["script_pool"]["lines"]

    # The admin rewrites the pool while the run waits for clip review.
    house.scripts.pools_by_language["ko"]["emotions"]["sad"] = ["[sad]완전히 다른 줄이다."]
    house.scripts.pools_by_language["ko"]["validation"] = ["다른 검증 문장."]
    decisions = tmp_path / "decisions.json"
    decisions.write_text(json.dumps({"decisions": {}}), encoding="utf-8")
    _decisions_file(decisions, paused)

    resumed = await house.run(f"--resume={RUN_ID}", f"--clip-decisions={decisions}")

    assert resumed["stage"] == "done"
    assert resumed["emotions"]["sad"]["script_pool"]["lines"] == before
    assert resumed["scripts"]["validation"] == script_pools("ko")["validation"]
    assert house.scripts.calls == ["ko"], "the resume never re-fetched the pools"


async def test_an_axis_without_lines_fails_the_run_naming_axis_and_language(tmp_path: Path) -> None:
    house = harness(tmp_path)
    del house.scripts.pools_by_language["ko"]["emotions"]["sad"]

    with pytest.raises(StageError, match=r"sad .*language=ko"):
        await house.run("--auto-select")


async def test_missing_validation_lines_fail_before_any_axis(tmp_path: Path) -> None:
    house = harness(tmp_path)
    house.scripts.pools_by_language["ko"]["validation"] = []

    with pytest.raises(StageError, match="검증 대본이 없습니다"):
        await house.run("--auto-select")


async def test_language_flag_picks_the_pool_and_is_kept_in_the_state(tmp_path: Path) -> None:
    house = harness(tmp_path)
    house.scripts.pools_by_language["en"] = script_pools("en")

    state = await house.run("--language=en", "--auto-select")

    assert state["language"] == "en" and house.scripts.calls == ["en"]
    assert state["emotions"]["sad"]["script_pool"]["lines"][1] == "sad en 감정 문장 0입니다."


async def test_hindi_generation_snapshots_real_seed_and_waits_for_human_review(
    tmp_path: Path,
) -> None:
    mapping = load_config("standard")["calibration"]["language_by_voice_language"]
    house = harness(
        tmp_path,
        calibration={"language_by_voice_language": mapping},
        emotion_loop={"human_review": True},
        base={
            "script_file_by_voice_language": load_config("standard")["base"].get(
                "script_file_by_voice_language", {}
            )
        },
    )
    shutil.copy(VOICE_ASSET_DIR / "calibration-script-hi.json", house.resources / "assets")
    base_script = VOICE_ASSET_DIR / "emotion-coverage-script-hi.txt"
    if base_script.is_file():
        shutil.copy(base_script, house.resources / "assets")
    seed = json.loads((EMOTION_SCRIPT_SEED_DIR / "hi.json").read_text(encoding="utf-8"))
    house.scripts.pools_by_language["hi"] = seed
    state = await house.run("--language=hi", "--base-reference-id=test-hindi-reference")
    assert state["language"] == "hi" and house.scripts.calls == ["hi"]
    assert state["scripts"]["validation"] == seed["validation"]
    assert state["emotions"]["sad"]["script_pool"]["lines"] == seed["emotions"]["sad"]
    assert state["status"] == "awaiting_user"
    assert state["review"]["stage"] == "clips" and state["review"]["pending"]
    assert house.fish.named("voice-design") == []
    assert all(
        any("\u0900" <= char <= "\u097f" for char in call["request"]["text"])
        for call in house.fish.named("tts")
    )


async def test_language_is_rejected_with_resume_and_a_bad_tag_is_refused(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run("--stage=calibration")

    with pytest.raises(PipelineError, match="--language는 재개와 함께 쓸 수 없습니다"):
        await house.run(f"--resume={RUN_ID}", "--language=en")
    with pytest.raises(PipelineError, match="--language 형식"):
        await house.run("--language=Korean", "--run-id=other")


async def test_an_old_state_without_a_language_resumes_as_korean(tmp_path: Path) -> None:
    house = harness(tmp_path)
    await house.run("--stage=calibration")
    path = house.work.state_path(RUN_ID)
    old = json.loads(path.read_text(encoding="utf-8"))
    del old["language"]
    path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")

    state = await house.run(f"--resume={RUN_ID}", "--auto-select")

    assert state["stage"] == "done"
    assert state["scripts"]["language"] == "ko" and house.scripts.calls == ["ko"]


async def test_hindi_finalization_uses_hindi_acceptance_and_stress_scripts(tmp_path: Path) -> None:
    standard = load_config("standard")
    house = harness(
        tmp_path,
        calibration={
            "language_by_voice_language": standard["calibration"]["language_by_voice_language"]
        },
        base={"script_file_by_voice_language": standard["base"]["script_file_by_voice_language"]},
        voice_design={
            "language_by_voice_language": standard["voice_design"]["language_by_voice_language"]
        },
        emotion_loop={
            "human_review": True,
            "acceptance_evidence": True,
            "auto_stress_reps": 1,
            "evidence_language_by_voice_language": standard["emotion_loop"].get(
                "evidence_language_by_voice_language", {}
            ),
        },
    )
    for filename in (
        "calibration-script-hi.json",
        "emotion-coverage-script-hi.txt",
        "acceptance-script-hi.json",
        "acceptance-emotional-script-hi.json",
        "prosody-stress-script-hi.json",
    ):
        source = VOICE_ASSET_DIR / filename
        if source.is_file():
            shutil.copy(source, house.resources / "assets")
    seed = json.loads((EMOTION_SCRIPT_SEED_DIR / "hi.json").read_text(encoding="utf-8"))
    house.scripts.pools_by_language["hi"] = seed
    paused = await house.run("--language=hi", "--auto-select")
    assert house.fish.named("voice-design")[0]["language"] == "hi"
    assert paused["status"] == "awaiting_user" and paused["review"]["stage"] == "clips"
    decisions = _decisions_file(tmp_path / "review.json", paused)
    state = await house.run(f"--resume={RUN_ID}", f"--clip-decisions={decisions}")
    assert state["stage"] == "done"
    assert state["emotions"]["sad"]["acceptance_evidence"]["verdict_by"] == "human"
    assert state["emotions"]["sad"]["stress"]["passed"] is True
    assert all(
        any("\u0900" <= char <= "\u097f" for char in call["request"]["text"])
        for call in house.fish.named("tts")
    )


@pytest.mark.parametrize("action", ["acceptance", "stress"])
async def test_missing_hindi_evidence_script_fails_before_tts_without_korean_fallback(
    tmp_path: Path, action: str
) -> None:
    house = harness(tmp_path)
    # Korean fixture scripts exist, while the requested Hindi scripts are deliberately absent.
    ctx = RunContext(
        config=load_config("standard"),
        state={"run_id": RUN_ID, "language": "hi", "stage": "finalize"},
        work=house.work, deps=house.deps, resources_root=house.resources, out=house.out,
    )
    with pytest.raises(FileNotFoundError, match="script-hi.json"):
        if action == "acceptance":
            await collect_acceptance_evidence(ctx, emotion=EMOTIONS[1], model={}, anchor={})
        else:
            await stress_test_emotion(ctx, registry={}, emotion=EMOTIONS[1], model={}, reps=1)
    assert house.fish.named("tts") == []
