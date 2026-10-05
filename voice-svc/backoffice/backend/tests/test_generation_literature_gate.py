"""Stage 3 with the literature emotion gate: the per-speaker reference and the blocking loop."""

from pathlib import Path
from typing import Any

import pytest

from app.domain.voice.errors import VoiceDomainError
from app.domain.voice.literature_gate import GATED_AXES
from app.domain.voice.pipeline_config import emotion_gate_settings, validate_pipeline_config
from app.generation.pipeline import dry_run_lines
from app.generation.stages.emotion_reference import (
    CONTROL_LINES,
    control_cue_sets,
    leading_cues,
)
from tests.generation_fakes import (
    NEUTRAL_POOL_LINES,
    FakeEmotionFeatures,
    FakeQuality,
    build_deps,
    pipeline_config,
    script_pools,
    write_neutral_pool,
)
from tests.test_generation_pipeline import RUN_ID, Harness, harness

LITERATURE = {"enabled": True, "kind": "literature", "extractor": "praat", "mode": "enforce"}
REFERENCE_TTS = len(NEUTRAL_POOL_LINES) + CONTROL_LINES * len(GATED_AXES)


class GateHarness(Harness):
    features: FakeEmotionFeatures
    quality: FakeQuality

    @property
    def deps(self) -> Any:
        return build_deps(
            fish=self.fish,
            ffmpeg=self.ffmpeg,
            speaker=self.speaker,
            prosody=self.prosody,
            registry=self.registry,
            scripts=self.scripts,
            emotion_features=self.features,
            quality=self.quality,
        )


def gate_harness(tmp_path: Path, *, pool: bool = True, **overrides: Any) -> GateHarness:
    loop = {"emotion_gate": dict(LITERATURE), **overrides.pop("emotion_loop", {})}
    base = harness(tmp_path, emotion_loop=loop, **overrides)
    if pool:
        write_neutral_pool(base.resources)
    house = GateHarness(resources=base.resources, work=base.work)
    house.features = FakeEmotionFeatures()
    house.quality = FakeQuality()
    return house


def is_reference(output: str) -> bool:
    parts = Path(output).parts
    return "emotion-gate" in parts and "reference" in parts


def reference_calls(house: Harness) -> list[str]:
    return [out for out in house.tts_outputs() if is_reference(out)]


async def test_the_reference_is_built_once_and_every_gated_axis_is_judged(tmp_path: Path) -> None:
    house = gate_harness(tmp_path)

    state = await house.run("--auto-select")

    assert state["status"] == "done"
    built = state["emotion_gate"]
    assert (built["kind"], built["extractor"], built["language"]) == ("literature", "praat", "ko")
    assert built["base_reference_id"] == state["design"]["base_reference_id"]
    assert (built["n_pool"], built["n_control"]) == (40, CONTROL_LINES * len(GATED_AXES))
    assert set(built["thresholds"]) == set(GATED_AXES)
    assert set(built["stats"]) == {"f0_mean", "f0_range", "alpha_ratio", "hammarberg", "hnr",
                                   "jitter"}  # fmt: skip
    # Bought exactly once, with [calm] on the pool and the axis' own script cues on the controls.
    calls = reference_calls(house)
    assert len(calls) == REFERENCE_TTS
    texts = [
        call["request"]["text"]
        for call in house.fish.named("tts")
        if is_reference(call["output"])
    ]
    assert texts[0] == f"[calm] {NEUTRAL_POOL_LINES[0]}"
    assert texts[len(NEUTRAL_POOL_LINES)].startswith("[calm] ")  # the fake pools tag with [calm]
    for axis in GATED_AXES:
        attempts = state["emotions"][axis]["attempts"]
        assert [a["emotion"] for a in attempts] == ["ok", "ok"]
        assert attempts[0]["emotion_gate"]["kind"] == "literature"
        assert attempts[0]["emotion_delta"] == attempts[0]["emotion_gate"]["projection"]
        assert state["emotions"][axis]["passed_clips"][0]["emotion_gate"]["reason"] is None
    # Axes without a literature signature stay on the arousal gate and are never blocked.
    assert state["emotions"]["wistful"]["attempts"][0]["emotion_gate"] is None
    assert state["emotions"]["neutral"]["attempts"][0]["emotion"] == "skipped"
    assert "문헌 감정 게이트 켜짐" in house.printed


async def test_enforce_blocks_a_flat_take_and_the_slot_is_retried(tmp_path: Path) -> None:
    house = gate_harness(tmp_path)
    house.features.flat = {"sad-s0-a0"}

    state = await house.run("--auto-select")

    attempts = state["emotions"]["sad"]["attempts"]
    first = attempts[0]
    assert (first["clip"], first["emotion"], first["passed"]) == ("sad-s0-a0", "flat", False)
    assert first["emotion_gate"]["reason"] == "weak"
    assert first["emotion_gate"]["projection"] < first["emotion_gate"]["t_projection"]
    assert [clip["id"] for clip in state["emotions"]["sad"]["passed_clips"]] == [
        "sad-s0-a1",
        "sad-s1-a0",
    ]
    assert state["emotions"]["sad"]["tts_used"] == 3


async def test_observe_records_the_verdict_without_blocking(tmp_path: Path) -> None:
    house = gate_harness(tmp_path, emotion_loop={"emotion_gate": {**LITERATURE, "mode": "observe"}})
    house.features.flat = {"sad-s0-a0"}

    state = await house.run("--auto-select")

    first = state["emotions"]["sad"]["attempts"][0]
    assert (first["emotion"], first["passed"]) == ("flat", True)
    assert state["emotions"]["sad"]["passed_clips"][0]["emotion"] == "flat"


async def test_an_axis_whose_script_never_reads_as_the_emotion_is_abandoned(
    tmp_path: Path,
) -> None:
    house = gate_harness(tmp_path, emotion_loop={"per_emotion_tts_cap": 40})
    house.features.flat_prefixes = {"happy-"}

    state = await house.run("--auto-select")

    assert state["status"] == "needs_attention"
    happy = state["emotions"]["happy"]
    assert "대본(cue·텍스트)이 감정을 끌어내지 못한다" in happy["abandoned"]["reason"]
    assert happy["tts_used"] == 12  # should_abandon_axis: 12 judged takes, all flat
    assert state["emotions"]["sad"]["final_gate"]["passed"] is True


async def test_an_unmeasurable_take_is_not_blocked(tmp_path: Path) -> None:
    house = gate_harness(tmp_path)
    house.features.unmeasured = {"angry-s0-a0"}

    state = await house.run("--auto-select")

    first = state["emotions"]["angry"]["attempts"][0]
    assert (first["emotion"], first["passed"], first["emotion_gate"]) == ("unmeasured", True, None)


async def test_without_neutral_sentences_the_gate_is_switched_off_out_loud(tmp_path: Path) -> None:
    house = gate_harness(tmp_path, pool=False)

    state = await house.run("--auto-select")

    assert state["status"] == "done"
    assert "neutral-pool-ko.json" in state["emotion_gate"]["disabled"]
    assert "문헌 감정 게이트를 이 런에서 끈다" in house.printed
    assert reference_calls(house) == []
    # The gated axes fall back to the arousal gate, which only observes.
    assert state["emotions"]["sad"]["attempts"][0]["emotion_gate"] is None
    assert "sad 감정 게이트(각성) 모드: observe" in house.printed


async def test_the_reference_belongs_to_the_promoted_base(tmp_path: Path) -> None:
    house = gate_harness(tmp_path, base={"promotion": "neutral_clone"})

    state = await house.run("--auto-select")

    promoted = state["emotions"]["neutral"]["reference_id"]
    assert state["design"]["base_reference_id"] == promoted
    assert state["emotion_gate"]["base_reference_id"] == promoted
    reference_ids = {
        call["request"]["reference_id"]
        for call in house.fish.named("tts")
        if is_reference(call["output"])
    }
    assert reference_ids == {promoted}
    assert len(reference_calls(house)) == REFERENCE_TTS


async def test_a_resumed_run_reuses_the_reference_clips_on_disk(tmp_path: Path) -> None:
    house = gate_harness(tmp_path, emotion_loop={"human_review": True})
    paused = await house.run("--auto-select")
    assert paused["status"] == "awaiting_user"
    bought = len(reference_calls(house))

    state = house.work.load_state(RUN_ID)
    state.pop("emotion_gate")  # as if the run died between synthesis and the statistics
    house.work.save_state(state, now="2026-01-01T00:00:01.000Z")
    state["status"] = "running"
    house.work.save_state(state, now="2026-01-01T00:00:02.000Z")
    await house.run(f"--resume={RUN_ID}")

    assert len(reference_calls(house)) == bought
    assert house.work.load_state(RUN_ID)["emotion_gate"]["n_pool"] == 40


def test_control_cues_come_from_the_axis_script_lines() -> None:
    assert leading_cues("[guilty][whispering] 문을 닫고…") == ("guilty", "whispering")
    assert leading_cues("  [in a hurry tone] 빨리") == ("in a hurry tone",)
    assert leading_cues("태그 없는 줄 [sad] 가운데") == ()
    pools = script_pools()
    pools["emotions"]["sad"] = ["[guilty][whispering] 가", "[guilty] [whispering] 나", "[lonely]다"]
    pools["emotions"]["angry"] = ["태그 없는 줄"]
    cues = control_cue_sets(pools)
    assert cues["sad"] == [["guilty", "whispering"], ["lonely"]]
    assert cues["angry"] == [["angry"]]  # all plain: first rung of the cue ladder
    assert cues["happy"] == [["calm"]]


def test_the_config_block_takes_the_new_keys_and_still_refuses_unknown_ones() -> None:
    def config(gate: Any) -> dict[str, Any]:
        return pipeline_config(emotion_loop={"emotion_gate": gate})

    off = {"transcript": False, "mos": False}
    settings = emotion_gate_settings(validate_pipeline_config(config(dict(LITERATURE))))
    assert settings == {**LITERATURE, **off}
    assert emotion_gate_settings(config({"enabled": True})) == {
        "enabled": True,
        "kind": "arousal",
        "extractor": "praat",
        "mode": "enforce",
        **off,
    }
    assert emotion_gate_settings(pipeline_config())["enabled"] is False
    for key in ("kind", "extractor", "mode"):
        with pytest.raises(VoiceDomainError, match=f"emotion_gate.{key}는"):
            validate_pipeline_config(config({**LITERATURE, key: "nope"}))
    with pytest.raises(VoiceDomainError, match="모르는 키가 있습니다: extra"):
        validate_pipeline_config(config({**LITERATURE, "extra": 1}))


def test_the_dry_run_plan_quotes_the_reference() -> None:
    plan = "\n".join(dry_run_lines(pipeline_config(emotion_loop={"emotion_gate": LITERATURE})))
    assert "감정 게이트 중립본 ~20회" in plan  # only neutral·wistful still buy per-sentence refs
    assert "감정 게이트 기준(중립 풀·통제셋) ~300회" in plan
    old = pipeline_config(emotion_loop={"emotion_gate": {"enabled": True}})
    arousal = "\n".join(dry_run_lines(old))
    assert "감정 게이트 중립본 ~70회" in arousal and "기준(중립 풀" not in arousal

# -- content and naturalness gates -------------------------------------------------------------

WITH_QUALITY = {**LITERATURE, "transcript": {"enabled": True}, "mos": {"enabled": True}}


def quality_harness(tmp_path: Path, **gate: Any) -> GateHarness:
    return gate_harness(tmp_path, emotion_loop={"emotion_gate": {**WITH_QUALITY, **gate}})


async def test_quality_marks_come_from_the_same_pool(tmp_path: Path) -> None:
    house = quality_harness(tmp_path)

    state = await house.run("--auto-select")

    built = state["emotion_gate"]
    assert built["quality_wants"] == ["transcript", "mos"]
    assert built["quality"]["transcript"] == {"miss_max": 0.0, "ins_max": 0.0, "n_pool": 40}
    assert built["quality"]["mos"]["n_pool"] == 40
    # The pool was transcribed and scored once; control clips never are.
    pool_calls = [(kind, ids) for kind, ids in house.quality.calls if ids[0].startswith("pool-")]
    assert [(kind, len(ids)) for kind, ids in pool_calls] == [("transcribe", 40), ("mos", 40)]
    assert not any(i.startswith("control-") for _, ids in house.quality.calls for i in ids)
    # Every axis after the reference is checked — wistful too, neutral never.
    for axis in (*GATED_AXES, "wistful"):
        first = state["emotions"][axis]["attempts"][0]
        assert (first["transcript"]["verdict"], first["mos"]["verdict"]) == ("ok", "ok")
        assert state["emotions"][axis]["passed_clips"][0]["mos"]["passed"] is True
    assert state["emotions"]["neutral"]["attempts"][0]["transcript"] is None
    assert reference_calls(house) and len(reference_calls(house)) == REFERENCE_TTS


async def test_a_garbled_take_is_blocked_before_it_is_scored(tmp_path: Path) -> None:
    house = quality_harness(tmp_path)
    house.quality.heard["sad-s0-a0"] = "전혀 다른 소리가 났다"

    state = await house.run("--auto-select")

    first = state["emotions"]["sad"]["attempts"][0]
    assert (first["emotion"], first["passed"]) == ("ok", False)
    assert (first["transcript"]["verdict"], first["transcript"]["reason"]) == ("garbled", "miss")
    assert first["mos"] is None  # enforce: no MOS for a clip the transcript already failed
    assert "sad-s0-a0" not in [c["id"] for c in state["emotions"]["sad"]["passed_clips"]]
    assert "transcript=garbled" in house.printed


async def test_an_unnatural_take_is_blocked(tmp_path: Path) -> None:
    house = quality_harness(tmp_path)
    house.quality.scores["happy-s0-a0"] = 1.2

    state = await house.run("--auto-select")

    first = state["emotions"]["happy"]["attempts"][0]
    assert (first["transcript"]["verdict"], first["mos"]["verdict"]) == ("ok", "unnatural")
    assert first["passed"] is False
    assert state["emotions"]["happy"]["tts_used"] == 3


async def test_a_take_the_emotion_gate_failed_is_not_transcribed(tmp_path: Path) -> None:
    house = quality_harness(tmp_path)
    house.features.flat = {"angry-s0-a0"}

    state = await house.run("--auto-select")

    first = state["emotions"]["angry"]["attempts"][0]
    assert (first["emotion"], first["transcript"], first["mos"]) == ("flat", None, None)
    assert not any("angry-s0-a0" in ids for _, ids in house.quality.calls)


async def test_observe_records_quality_without_blocking(tmp_path: Path) -> None:
    house = quality_harness(tmp_path, mode="observe")
    house.quality.heard["sad-s0-a0"] = "전혀 다른 소리가 났다"
    house.quality.scores["sad-s0-a0"] = 1.2

    state = await house.run("--auto-select")

    first = state["emotions"]["sad"]["attempts"][0]
    assert first["passed"] is True
    assert (first["transcript"]["verdict"], first["mos"]["verdict"]) == ("garbled", "unnatural")


async def test_quality_gates_are_off_unless_asked_for(tmp_path: Path) -> None:
    house = gate_harness(tmp_path)

    state = await house.run("--auto-select")

    assert house.quality.calls == []
    assert state["emotion_gate"]["quality"] == {}
    assert state["emotions"]["sad"]["attempts"][0]["transcript"] is None


def test_the_quality_switches_are_validated() -> None:
    def config(gate: Any) -> dict[str, Any]:
        return pipeline_config(emotion_loop={"emotion_gate": gate})

    settings = emotion_gate_settings(validate_pipeline_config(config(dict(WITH_QUALITY))))
    assert (settings["transcript"], settings["mos"]) == (True, True)
    assert emotion_gate_settings(config(dict(LITERATURE)))["transcript"] is False
    for bad in (True, {"enabled": "yes"}, {"enabled": True, "model": "tiny"}, {}):
        with pytest.raises(VoiceDomainError, match="emotion_gate.transcript는"):
            validate_pipeline_config(config({**LITERATURE, "transcript": bad}))
