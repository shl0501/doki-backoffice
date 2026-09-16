"""``ab-batch`` end to end with fakes: no 8787, no Fish, no ffmpeg, no database."""

import io
import json
from pathlib import Path
from typing import Any

import pytest

from app.clients.errors import ClientError
from app.domain.voice.errors import VoiceDomainError
from app.evaluation.ab_batch import (
    NO_CUE_VOCABULARY,
    VOICE_ID_REQUIRED,
    AbBatchDeps,
    dry_run_plan,
    parse_ab_batch_argv,
    run_ab_batch,
)
from tests.evaluation_fakes import (
    RECIPE,
    SAD_REFERENCE,
    VOICE_ID,
    FakeLedger,
    FakeMedia,
    FakeRuns,
    FakeVoiceSvc,
)

LINES = "첫째 줄입니다.\n둘째 줄입니다."


async def _no_sleep(_seconds: float) -> None:
    """The A/B caller waits a second between Fish retries; tests do not."""


def classification(count: int = 2) -> dict[str, Any]:
    return {
        "model": "gpt-5-mini",
        "usage": {"total_tokens": 120},
        "lines": [
            {
                "index": index,
                "emotion": "sad" if index else "neutral",
                "annotated_text": f"(슬프게) 줄 {index}",
                "primary_emotion": "sad",
                "intensity": "medium",
                "cues": ["슬프게"],
                "reason": "이유",
            }
            for index in range(count)
        ],
    }


class FakeFish:
    """``request_audio``: writes the file and returns the measured record the goldens pin."""

    def __init__(self, *, fail_from: int | None = None) -> None:
        self.requests: list[dict[str, Any]] = []
        self.fail_from = fail_from

    async def __call__(self, **kwargs: Any) -> dict[str, Any]:
        self.requests.append(kwargs)
        # A 5xx is retryable, so the caller tries the same line once more: keep failing.
        if self.fail_from is not None and len(self.requests) >= self.fail_from:
            raise ClientError("Fish Audio API 오류 (500)", status=500)
        path = Path(str(kwargs["output_path"]))
        path.parent.mkdir(parents=True, exist_ok=True)
        audio = f"audio:{len(self.requests)}".encode()
        path.write_bytes(audio)
        return {
            "status": "passed",
            "started_at": "<NOW>",
            "output": str(path),
            "request": kwargs["request"],
            "bytes": len(audio),
            "sha256": "deadbeef",
            "content_type": "audio/mpeg",
            "headers_ms": 1.0,
            "first_audio_ms": 2.0,
            "total_ms": 3.0,
            "chunk_count": 1,
            "probe": {"available": True},
        }


def make_deps(
    tmp_path: Path,
    *,
    voice_svc: FakeVoiceSvc | None = None,
    fish: FakeFish | None = None,
    runs: FakeRuns | None = None,
    media: FakeMedia | None = None,
) -> tuple[AbBatchDeps, FakeRuns, FakeFish, FakeVoiceSvc, FakeMedia, io.StringIO]:
    runs = runs or FakeRuns()
    fish = fish or FakeFish()
    voice_svc = voice_svc or FakeVoiceSvc(classification=classification())
    media = media or FakeMedia()
    out = io.StringIO()
    deps = AbBatchDeps(
        runs=runs,
        ledger=FakeLedger(),
        voice_svc=voice_svc,
        media=media,
        fish_api_key="fish-key",
        work_root=tmp_path,
        request_audio_impl=fish,
        sleep=_no_sleep,
        clock=lambda: "<NOW>",
        random=lambda: 0,  # A = baseline, B = routed
        out=out,
    )
    return deps, runs, fish, voice_svc, media, out


def argv(*extra: str) -> list[str]:
    return [f"--voice-id={VOICE_ID}", f"--text={LINES}", *extra]


# -- the happy path ----------------------------------------------------------------------------


async def test_a_batch_classifies_generates_records_and_seals(tmp_path: Path) -> None:
    deps, runs, fish, voice_svc, media, _out = make_deps(tmp_path)

    outcome = await run_ab_batch(argv(), deps=deps)

    assert outcome["status"] == "passed"
    assert voice_svc.classify_bodies == [{"voice_id": VOICE_ID, "text": LINES}]
    # 2 lines x 1 repetition x {A, B}
    assert len(fish.requests) == 4
    methods = runs.methods()
    assert methods.count("save_call_audio") == 4
    assert methods.count("save_output") == 2  # A-01.mp3 and B-01.mp3
    # the answer key is sealed once, after the last concatenation and before the closing save
    assert methods.count("save_blind_mappings") == 1
    seal = methods.index("save_blind_mappings")
    assert methods[seal - 1] == "save_output"
    assert "upsert_run" in methods[seal:]
    assert runs.blind == [{"repetition": 1, "A": "baseline", "B": "routed"}]
    assert [output["name"] for output in runs.outputs] == ["A-01.mp3", "B-01.mp3"]
    assert runs.run["status"] == "passed"
    assert not (tmp_path / "results" / outcome["run_id"]).exists()  # scratch removed on success


async def test_the_routed_side_uses_the_classified_profile_and_the_cue_text(
    tmp_path: Path,
) -> None:
    deps, _runs, fish, _svc, _media, _out = make_deps(tmp_path)

    await run_ab_batch(argv(), deps=deps)

    routed = [r["request"] for r in fish.requests if r["request"]["reference_id"] == SAD_REFERENCE]
    assert routed and all(request["text"].startswith("(슬프게)") for request in routed)
    assert all(request["prosody"] == {"speed": 0.95} for request in routed)


async def test_temperature_and_top_p_fall_back_to_the_recipe_defaults(tmp_path: Path) -> None:
    deps, runs, fish, _svc, _media, _out = make_deps(tmp_path)

    await run_ab_batch(argv(), deps=deps)

    defaults = RECIPE["evaluation_defaults"]
    assert fish.requests[0]["request"]["temperature"] == defaults["temperature"]
    assert fish.requests[0]["request"]["top_p"] == defaults["top_p"]
    assert runs.run["temperature"] == 0.3
    assert runs.run["model"] == "s2.1-pro"  # the recipe's model, not a global /voices field


async def test_the_run_row_carries_the_published_snapshot(tmp_path: Path) -> None:
    deps, runs, _fish, _svc, _media, _out = make_deps(tmp_path)

    await run_ab_batch(argv(), deps=deps)

    _name, (_run_id, payload) = runs.calls[0]
    assert payload["voice_snapshot"]["set"] == "1-ai"
    assert payload["voice_snapshot"]["voice_id"] == VOICE_ID
    assert len(payload["voice_snapshot"]["sha256"]) == 64
    assert payload["run"]["baseline_profile_id"] == "neutral"


async def test_two_repetitions_get_independent_blind_assignments(tmp_path: Path) -> None:
    deps, runs, fish, _svc, _media, _out = make_deps(tmp_path)
    draws = iter([0, 1])
    deps.random = lambda: next(draws)

    await run_ab_batch(argv("--repeat=2"), deps=deps)

    assert runs.blind == [
        {"repetition": 1, "A": "baseline", "B": "routed"},
        {"repetition": 2, "A": "routed", "B": "baseline"},
    ]
    assert len(fish.requests) == 8


# -- failure paths -----------------------------------------------------------------------------


async def test_a_classification_failure_generates_nothing(tmp_path: Path) -> None:
    deps, runs, fish, voice_svc, _media, _out = make_deps(tmp_path)
    voice_svc.classify_error = ClientError("제품 API 502", status=502)

    with pytest.raises(ClientError):
        await run_ab_batch(argv(), deps=deps)

    assert fish.requests == []
    assert runs.calls == []


async def test_a_line_count_mismatch_stops_before_any_tts(tmp_path: Path) -> None:
    deps, _runs, fish, _svc, _media, _out = make_deps(
        tmp_path, voice_svc=FakeVoiceSvc(classification=classification(count=1))
    )

    with pytest.raises(VoiceDomainError) as error:
        await run_ab_batch(argv(), deps=deps)
    assert "분류 결과의 줄 수가 다릅니다: 1 vs 2" in str(error.value)
    assert fish.requests == []


async def test_a_failed_line_stops_the_batch_and_skips_concatenation(tmp_path: Path) -> None:
    deps, runs, fish, _svc, media, _out = make_deps(tmp_path, fish=FakeFish(fail_from=3))

    outcome = await run_ab_batch(argv(), deps=deps)

    assert outcome["status"] == "failed"
    assert outcome["failures"] == 1
    assert len(fish.requests) == 4  # the third line, retried once; the fourth never attempted
    assert media.concats == []
    assert runs.outputs == []
    assert "save_blind_mappings" in runs.methods()  # the key is still sealed
    assert (tmp_path / "results" / outcome["run_id"]).is_dir()  # scratch kept for a human


async def test_the_failed_call_is_recorded_with_its_request_and_error(tmp_path: Path) -> None:
    deps, runs, _fish, _svc, _media, _out = make_deps(tmp_path, fish=FakeFish(fail_from=1))

    await run_ab_batch(argv(), deps=deps)

    failed = [row for row in runs.call_rows if row["status"] == "failed"]
    assert len(failed) == 1
    body = next(
        args[4] for name, args in runs.calls if name == "upsert_call" and args[1:4] == (1, "A", 0)
    )
    assert body["call"]["error"]["message"]
    assert body["evidence"]["request"]["reference_id"]


async def test_a_missing_recipe_aborts_before_any_call(tmp_path: Path) -> None:
    deps, runs, fish, _svc, _media, _out = make_deps(
        tmp_path, voice_svc=FakeVoiceSvc(recipe=None, classification=classification())
    )

    with pytest.raises(VoiceDomainError) as error:
        await run_ab_batch(argv(), deps=deps)
    assert "레시피" in str(error.value)
    assert fish.requests == []
    assert runs.calls == []


async def test_a_voice_id_is_required(tmp_path: Path) -> None:
    deps, _runs, _fish, _svc, _media, _out = make_deps(tmp_path)

    with pytest.raises(VoiceDomainError) as error:
        await run_ab_batch([f"--text={LINES}"], deps=deps)
    assert str(error.value) == VOICE_ID_REQUIRED


def test_the_removed_set_flag_points_at_voice_id() -> None:
    with pytest.raises(VoiceDomainError) as error:
        parse_ab_batch_argv(["--set=1-ai"])
    assert "--voice-id" in str(error.value)


# -- classify-only and the reviewed classification file -----------------------------------------


async def test_classify_only_records_the_run_without_a_single_tts_call(tmp_path: Path) -> None:
    deps, runs, fish, _svc, _media, _out = make_deps(tmp_path)

    outcome = await run_ab_batch(argv("--classify-only"), deps=deps)

    assert outcome["status"] == "classified_only"
    assert fish.requests == []
    assert runs.methods() == ["upsert_run"]
    assert runs.run["finished_at"] == "<NOW>"


def _reviewed(path: Path) -> Path:
    path.write_text(
        json.dumps(
            {
                "lines": [
                    {
                        "index": index,
                        "profile_id": "sad" if index else "neutral",
                        "primary_emotion": "sad",
                        "intensity": "medium",
                        "cues": ["슬프게"],
                        "reason": "검토됨",
                    }
                    for index in range(2)
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


async def test_a_reviewed_classification_file_is_accepted(tmp_path: Path) -> None:
    # The JS always failed here: validateProvidedClassification was called without the cue
    # allowlist, so it raised "허용 cue 어휘가 필요합니다".
    reviewed = _reviewed(tmp_path / "classification.json")
    voice_svc = FakeVoiceSvc(voices={"cue_vocabulary": ["슬프게", "calm"]})
    deps, runs, fish, _svc, _media, _out = make_deps(tmp_path, voice_svc=voice_svc)

    outcome = await run_ab_batch(argv(f"--classification-file={reviewed}"), deps=deps)

    assert outcome["status"] == "passed"
    assert "classify" not in voice_svc.calls  # no paid classifier call
    assert len(fish.requests) == 4
    assert runs.run["classifier"]["model"] == "provided-classification"
    assert runs.run["classifier"]["source_file"] == str(reviewed)


async def test_the_cue_vocabulary_falls_back_to_voice_capabilities(tmp_path: Path) -> None:
    reviewed = _reviewed(tmp_path / "classification.json")
    voice_svc = FakeVoiceSvc(voices=None, capabilities={"cues": [{"cue": "슬프게"}]})
    deps, _runs, _fish, _svc, _media, _out = make_deps(tmp_path, voice_svc=voice_svc)

    await run_ab_batch(argv(f"--classification-file={reviewed}"), deps=deps)

    assert voice_svc.calls.count("voice_capabilities") == 1


async def test_without_any_cue_vocabulary_the_file_path_is_refused(tmp_path: Path) -> None:
    reviewed = _reviewed(tmp_path / "classification.json")
    voice_svc = FakeVoiceSvc(voices=None, capabilities=None)
    deps, _runs, fish, _svc, _media, _out = make_deps(tmp_path, voice_svc=voice_svc)

    with pytest.raises(VoiceDomainError) as error:
        await run_ab_batch(argv(f"--classification-file={reviewed}"), deps=deps)
    assert str(error.value) == NO_CUE_VOCABULARY
    assert fish.requests == []


# -- dry run -----------------------------------------------------------------------------------


def test_the_dry_run_plan_touches_no_client() -> None:
    plan = dry_run_plan(parse_ab_batch_argv(argv("--repeat=3")))

    assert plan["voice_id"] == VOICE_ID
    assert plan["expected_line_count"] == 2
    assert plan["repetitions"] == 3
    assert plan["planned_fish_calls"] == 12
    assert plan["planned_classifier_calls"] == 1
    assert plan["planned_script_generation_calls"] == 0
    assert [line["text"] for line in plan["lines"]] == LINES.split("\n")


def test_the_dry_run_plan_counts_generated_scripts_and_a_reviewed_file(tmp_path: Path) -> None:
    reviewed = _reviewed(tmp_path / "classification.json")

    generated = dry_run_plan(
        parse_ab_batch_argv([f"--voice-id={VOICE_ID}", "--generate-script"])
    )
    provided = dry_run_plan(
        parse_ab_batch_argv(argv(f"--classification-file={reviewed}"))
    )

    assert generated["planned_script_generation_calls"] == 1
    assert generated["expected_line_count"] == 16
    assert generated["lines"] is None
    assert provided["planned_classifier_calls"] == 0


def test_a_dry_run_of_classify_only_plans_no_fish_call() -> None:
    plan = dry_run_plan(parse_ab_batch_argv(argv("--classify-only")))

    assert plan["planned_fish_calls"] == 0
