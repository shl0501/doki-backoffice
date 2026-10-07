"""``accept-model`` and ``stress-test`` on top of ``app.generation.evidence``."""

import io
import json
import re
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from app.domain.voice.emotion_map import EMOTION_IDS
from app.evaluation.acceptance import (
    NEUTRAL_IS_THE_ANCHOR,
    EvidenceDeps,
    accept_model,
    count_misses,
    latest_active,
    select_emotion_ids,
    stress_test,
)
from app.generation.run_state import WorkRoot
from app.resources import VOICE_ASSET_DIR
from tests.evaluation_fakes import FakeLedger
from tests.generation_fakes import FakeRegistry, build_deps, pipeline_config, write_resources


def _registry() -> FakeRegistry:
    return FakeRegistry(
        document={
            "version": 1,
            "emotions": {
                "neutral": [
                    {"id": "m-n", "reference_id": "ref-neutral", "version": 2, "active": True}
                ],
                "sad": [
                    {"id": "m-s1", "reference_id": "ref-sad-1", "version": 1, "active": True},
                    {"id": "m-s2", "reference_id": "ref-sad-2", "version": 2, "active": True},
                ],
            },
        }
    )


def _deps(tmp_path: Path, registry: FakeRegistry, **overrides: Any) -> EvidenceDeps:
    resources = write_resources(tmp_path / "resources")
    return EvidenceDeps(
        config=pipeline_config(),
        pipeline=build_deps(registry=registry, **overrides),
        registry=registry,
        ledger=FakeLedger(),
        work=WorkRoot(tmp_path / "work"),
        resources_root=resources,
        out=io.StringIO(),
    )


# -- selection ---------------------------------------------------------------------------------


def test_the_axis_list_excludes_or_includes_neutral_by_command() -> None:
    assert "neutral" not in select_emotion_ids("all", include_neutral=False)
    assert select_emotion_ids(None, include_neutral=True) == EMOTION_IDS
    assert select_emotion_ids("sad,angry", include_neutral=False) == ["sad", "angry"]


def test_the_newest_active_model_wins_unless_a_version_is_named() -> None:
    registry = _registry().document

    assert latest_active(registry, "sad")["version"] == 2
    assert latest_active(registry, "sad", 1)["version"] == 1
    with pytest.raises(ValueError):
        latest_active(registry, "sad", 9)
    with pytest.raises(ValueError):
        latest_active(registry, "happy")


def test_only_missing_clips_are_counted_as_planned_calls(tmp_path: Path) -> None:
    present = tmp_path / "a.mp3"
    present.write_bytes(b"x")

    assert count_misses([{"mp3": str(present)}, {"mp3": str(tmp_path / "b.mp3")}]) == 1


# -- accept-model ------------------------------------------------------------------------------


async def test_the_dry_run_plan_counts_cached_and_missing_clips(tmp_path: Path) -> None:
    deps = _deps(tmp_path, _registry())

    plan = await accept_model(deps=deps, emotion="sad", dry_run=True)

    assert plan["tool"] == "accept-emotion-model"
    assert plan["verdict_by"] == "human"
    assert plan["our_voices_used_as_standard"] is False
    assert plan["anchor"] == {"emotion": "neutral", "version": 2, "reference_id": "ref-neutral"}
    target = plan["targets"][0]
    assert target["emotion"] == "sad"
    assert target["version"] == 2
    assert target["target"]["cached"] == 0
    assert target["target"]["to_generate"] == 3  # 2 neutral lines + 1 emotional line
    assert plan["planned_fish_calls"] == 6
    assert plan["planned_llm_calls"] == 0
    # the cache directory is under the work root, not inside the repository
    assert str(tmp_path / "work") in plan["writes"][0]


async def test_a_dry_run_makes_no_call_and_writes_nothing(tmp_path: Path) -> None:
    registry = _registry()
    deps = _deps(tmp_path, registry)

    await accept_model(deps=deps, emotion="sad", dry_run=True)

    assert deps.pipeline.fish.calls == []
    assert registry.saves == 0


async def test_neutral_is_the_anchor_and_never_a_target(tmp_path: Path) -> None:
    deps = _deps(tmp_path, _registry())

    with pytest.raises(ValueError) as error:
        await accept_model(deps=deps, emotion="neutral", dry_run=True)
    assert str(error.value) == NEUTRAL_IS_THE_ANCHOR


async def test_the_acceptance_stage_reports_and_never_decides(tmp_path: Path) -> None:
    registry = _registry()
    deps = _deps(tmp_path, registry)

    result = await accept_model(deps=deps, emotion="sad", update_registry=True)

    report = result["reports"][0]
    assert report["decision"] == ""  # a human decides in blind listening
    assert report["our_voices_used_as_standard"] is False
    assert "passed" not in report
    note = registry.document["emotions"]["sad"][1]["acceptance"]
    assert note["verdict_by"] == "human"
    assert note["human_verdict"] is None
    assert registry.saves == 1
    printed = deps.out.getvalue()
    assert "합불은 청취에서" in printed
    assert "reference_id 대조" in printed


async def test_without_update_registry_the_ledger_is_untouched(tmp_path: Path) -> None:
    registry = _registry()
    deps = _deps(tmp_path, registry)

    await accept_model(deps=deps, emotion="sad")

    assert registry.saves == 0
    assert "acceptance" not in registry.document["emotions"]["sad"][1]


async def test_the_report_lands_in_the_work_root(tmp_path: Path) -> None:
    deps = _deps(tmp_path, _registry())

    await accept_model(deps=deps, emotion="sad")

    reports = list((tmp_path / "work" / "runs").rglob("acceptance-report.json"))
    assert len(reports) == 1
    assert json.loads(reports[0].read_text(encoding="utf-8"))["emotion"] == "sad"


# -- stress-test -------------------------------------------------------------------------------


async def test_the_stress_test_records_its_result_on_the_registry(tmp_path: Path) -> None:
    registry = _registry()
    deps = _deps(tmp_path, registry)

    results = await stress_test(deps=deps, emotion="sad", reps=2)

    assert len(results) == 1
    assert results[0]["emotion"] == "sad"
    assert results[0]["measured"] == 2
    assert registry.document["emotions"]["sad"][1]["stress"]["measured"] == 2
    assert registry.saves == 1
    assert "=== 요약 ===" in deps.out.getvalue()


async def test_the_stress_cache_lives_under_the_work_root(tmp_path: Path) -> None:
    deps = _deps(tmp_path, _registry())

    await stress_test(deps=deps, emotion="sad", reps=1)

    assert list((tmp_path / "work" / "runs").glob("stress-*"))


@pytest.fixture
def hindi_evidence(monkeypatch, tmp_path):
    from app.config import Settings
    from app.evaluation import components
    from app.generation import ports
    from app.generation.registry_store import LedgerRegistryStore
    from tests.generation_fakes import FakeFfmpeg, FakeFish, FakeProsody, FakeSpeaker
    from tests.test_generation_registry_store import VOICE_ID, a_ledger, a_model

    ledger = a_ledger(
        language="hi",
        emotion_models=[
            a_model(id="hi-neutral", emotion="neutral", provider_reference_id="hi-neutral"),
            a_model(id="hi-sad", emotion="sad", provider_reference_id="hi-sad"),
        ],
    )
    fish = FakeFish()

    @asynccontextmanager
    async def ledger_resources(_settings, *, voice_id=None):
        yield ledger, LedgerRegistryStore(ledger, voice_id=voice_id)

    monkeypatch.setattr(components, "ledger_resources", ledger_resources)
    monkeypatch.setattr(components, "build_ffmpeg_client", lambda _: FakeFfmpeg())
    monkeypatch.setattr(ports, "FishGateway", lambda **_: fish)
    monkeypatch.setattr(ports, "SpeakerGateway", lambda **_: FakeSpeaker())
    monkeypatch.setattr(ports, "ProsodyGateway", FakeProsody)
    resources = write_resources(tmp_path / "resources")
    for name in (
        "acceptance-script-hi.json",
        "acceptance-emotional-script-hi.json",
        "prosody-stress-script-hi.json",
    ):
        shutil.copyfile(VOICE_ASSET_DIR / name, resources / "assets" / name)
    config = pipeline_config(emotion_loop={"evidence_language_by_voice_language": {"hi": "hi"}})
    settings = Settings(_env_file=None, voice_work_root=str(tmp_path / "work"))

    @asynccontextmanager
    async def opened(*, by_id=True):
        async with components.evidence_resources(
            settings, config=config, voice_id=VOICE_ID if by_id else None, out=io.StringIO()
        ) as deps:
            deps.resources_root = resources
            yield deps

    return opened, ledger, fish, resources


@pytest.mark.parametrize("by_id", [True, False])
@pytest.mark.parametrize("command", ["accept", "dry-run", "stress"])
async def test_standalone_evidence_uses_the_ledger_hindi_language(hindi_evidence, command, by_id):
    opened, ledger, fish, _ = hindi_evidence
    async with opened(by_id=by_id) as deps:
        if command == "stress":
            result = await stress_test(deps=deps, emotion="sad", reps=1)
            assert result[0]["measured"] == 12
        else:
            result = await accept_model(deps=deps, emotion="sad", dry_run=command == "dry-run")
            if command == "dry-run":
                assert result["lines"]["neutral"] == 12
                assert (
                    "acceptance-emotional-script-hi.json" in result["lines"]["emotional_per_axis"]
                )
                assert result["planned_fish_calls"] == 36
                assert not any(path.is_file() for path in deps.work.root.rglob("*"))
                assert ledger.patches == []
            else:
                assert result["reports"][0]["evidence"]["pairs"] == 12
                assert result["planned_fish_calls"] == 36
    calls = [call for call in fish.calls if call[0] == "tts"]
    if command == "dry-run":
        assert calls == []
    else:
        assert calls and all(
            re.search(r"[\u0900-\u097f]", call[1]["request"]["text"]) for call in calls
        )


@pytest.mark.parametrize("command", ["accept", "dry-run", "stress"])
async def test_standalone_hindi_evidence_refuses_a_missing_native_script(hindi_evidence, command):
    opened, ledger, fish, resources = hindi_evidence
    name = "prosody-stress-script-hi.json" if command == "stress" else "acceptance-script-hi.json"
    (resources / "assets" / name).unlink()
    async with opened() as deps:
        with pytest.raises(FileNotFoundError, match=name):
            if command == "stress":
                await stress_test(deps=deps, emotion="sad", reps=1)
            else:
                await accept_model(deps=deps, emotion="sad", dry_run=command == "dry-run")
    assert fish.calls == [] and ledger.patches == []


@pytest.mark.parametrize("language", [None, "", "hi/invalid"])
async def test_standalone_evidence_refuses_missing_or_invalid_ledger_language(
    hindi_evidence, language
):
    opened, ledger, fish, _ = hindi_evidence
    voice = next(iter(ledger.detail.values()))
    voice["language"] = language
    with pytest.raises((ValueError, RuntimeError), match="language|언어"):
        async with opened():
            pass
    assert fish.calls == [] and ledger.patches == []


@pytest.mark.parametrize("command", ["accept", "dry-run", "stress"])
async def test_hindi_evidence_does_not_reuse_the_legacy_korean_cache(hindi_evidence, command):
    opened, _, fish, _ = hindi_evidence
    async with opened() as deps:
        if command == "stress":
            legacy = deps.work.root / "runs" / "stress-test-sad-v1" / "mp3" / "l00-r00.mp3"
        else:
            legacy = deps.work.root / "runs" / "acceptance-test" / "sad-v1" / "mp3" / "l00.mp3"
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(b"old-korean-audio")
        if command == "stress":
            await stress_test(deps=deps, emotion="sad", reps=1)
            assert len(fish.calls) == 12
        else:
            result = await accept_model(deps=deps, emotion="sad", dry_run=command == "dry-run")
            assert result["planned_fish_calls"] == 36
        assert legacy.read_bytes() == b"old-korean-audio"


@pytest.mark.parametrize("language", ["en", "ja"])
@pytest.mark.parametrize("command", ["accept", "dry-run", "stress"])
async def test_korean_fallback_evidence_reuses_its_existing_cache(
    hindi_evidence, language, command
):
    opened, ledger, fish, resources = hindi_evidence
    voice = next(iter(ledger.detail.values()))
    voice["language"] = "ko"
    for name in (
        "acceptance-script-ko.json",
        "acceptance-emotional-script-ko.json",
        "prosody-stress-script-ko.json",
    ):
        shutil.copyfile(VOICE_ASSET_DIR / name, resources / "assets" / name)
    async with opened() as deps:
        if command == "stress":
            await stress_test(deps=deps, emotion="sad", reps=1)
        else:
            await accept_model(deps=deps, emotion="sad")
    cached_calls = len(fish.calls)
    assert cached_calls == (12 if command == "stress" else 36)

    voice["language"] = language
    async with opened() as deps:
        if command == "stress":
            await stress_test(deps=deps, emotion="sad", reps=1)
        else:
            report = await accept_model(deps=deps, emotion="sad", dry_run=command == "dry-run")
            assert report["planned_fish_calls"] == 0
    assert len(fish.calls) == cached_calls
