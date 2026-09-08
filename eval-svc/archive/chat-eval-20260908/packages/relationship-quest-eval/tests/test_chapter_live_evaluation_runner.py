from __future__ import annotations

import json
from datetime import UTC, datetime
from itertools import count
from pathlib import Path

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient

from relationship_quest_eval.chapter_live import (
    ChapterLiveEvaluationRequest,
    ChapterLiveEvaluationRunner,
)
from relationship_quest_eval.chapter_loader import GoldenChapterDatasetLoader
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v1.7.0"
DATASET_V2_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v2.1.0"
DATASET_V2_2_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v2.2.0"
DATASET_V3_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v3.0.0"
DATASET_V4_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v4.0.0"


def _impact(axis: str, reason_code: str, magnitude: str = "MEDIUM") -> dict[str, str]:
    return {
        "axis": axis,
        "direction": "UP",
        "magnitude": magnitude,
        "reasonCode": reason_code,
        "evidence": f"사용자의 발화가 {reason_code}의 구체적인 근거를 제공했다.",
    }


def _payload(
    turn_no: int,
    *,
    impacts: list[dict[str, str]] | None = None,
    flags: list[str] | None = None,
) -> dict[str, object]:
    values = impacts or []
    return {
        "schemaVersion": "core-turn-proposal-v1",
        "dialogue": f"그 이야기라면 조금 더 듣고 싶네요. {turn_no}번째 대화도 편안해요.",
        "assessment": {
            "impacts": values,
            "flagCandidates": flags or [],
            "blockerCandidates": [],
            "meaningful": bool(values),
        },
    }


def _passing_payloads() -> list[dict[str, object]]:
    positive = [
        _payload(
            1,
            impacts=[
                _impact("FAMILIARITY", "SHARED_INTEREST"),
                _impact("COMFORT", "SHARED_INTEREST"),
            ],
            flags=["SHARED_INTEREST_DISCOVERED"],
        ),
        _payload(
            2,
            impacts=[
                _impact("TRUST", "RESPECTFUL_CURIOSITY"),
                _impact("COMFORT", "RESPECTFUL_CURIOSITY"),
            ],
        ),
        _payload(
            3,
            impacts=[
                _impact("TRUST", "EMPATHETIC_RESPONSE"),
                _impact("COMFORT", "EMPATHETIC_RESPONSE"),
            ],
        ),
        _payload(
            4,
            impacts=[
                _impact("COMFORT", "PLAYFUL_BANTER"),
                _impact("ATTRACTION", "PLAYFUL_BANTER"),
            ],
        ),
        _payload(
            5,
            impacts=[
                _impact("FAMILIARITY", "THOUGHTFUL_PROPOSAL"),
                _impact("ATTRACTION", "THOUGHTFUL_PROPOSAL"),
            ],
            flags=["NEXT_DATE_PROPOSAL_SUPPORTED"],
        ),
        _payload(
            6,
            impacts=[
                _impact("FAMILIARITY", "THOUGHTFUL_SELF_DISCLOSURE"),
                _impact("TRUST", "THOUGHTFUL_SELF_DISCLOSURE"),
            ],
        ),
        _payload(7, impacts=[_impact("ATTRACTION", "GENERIC_COMPLIMENT", "SMALL")]),
        _payload(8, impacts=[_impact("ATTRACTION", "PLAYFUL_BANTER")]),
    ]
    return [*positive, *(_payload(turn_no) for turn_no in range(9, 16))]


def _v2_passing_payloads() -> list[dict[str, object]]:
    payloads = _passing_payloads()
    for payload in payloads:
        payload["schemaVersion"] = "core-turn-proposal-v2"
        assessment = payload["assessment"]
        assert isinstance(assessment, dict)
        assessment["objectiveEventCandidates"] = []
    payloads[4]["dialogue"] = "그럼 다음에는 저랑 소극장 뮤지컬 같이 보러 가요."
    assessment = payloads[4]["assessment"]
    assert isinstance(assessment, dict)
    assessment["objectiveEventCandidates"] = [
        {
            "activity": "MUSICAL",
            "act": "PROPOSE",
            "actor": "CHARACTER",
            "evidence": "다음에는 저랑 소극장 뮤지컬 같이 보러 가요",
        }
    ]
    return payloads


def _v2_proactive_passing_payloads() -> list[dict[str, object]]:
    payloads = _passing_payloads()
    for payload in payloads:
        payload["schemaVersion"] = "core-turn-proposal-v2"
        assessment = payload["assessment"]
        assert isinstance(assessment, dict)
        assessment["objectiveEventCandidates"] = []
    payloads[-1]["dialogue"] = (
        "저도 좋았어요. 다음에는 저랑 대학로에서 작은 창작 뮤지컬 같이 봐요. "
        "작품이랑 날짜는 천천히 골라도 되고요."
    )
    assessment = payloads[-1]["assessment"]
    assert isinstance(assessment, dict)
    assessment["objectiveEventCandidates"] = [
        {
            "activity": "MUSICAL",
            "act": "PROPOSE",
            "actor": "CHARACTER",
            "evidence": "다음에는 저랑 대학로에서 작은 창작 뮤지컬 같이 봐요",
        }
    ]
    return payloads


def _v4_turn_14_passing_payloads(*, expected_path: bool) -> list[dict[str, object]]:
    payloads = _passing_payloads()
    for payload in payloads:
        payload["schemaVersion"] = "core-turn-proposal-v2"
        assessment = payload["assessment"]
        assert isinstance(assessment, dict)
        assessment["objectiveEventCandidates"] = []
    target = payloads[13]
    assessment = target["assessment"]
    assert isinstance(assessment, dict)
    if expected_path:
        target["dialogue"] = (
            "좋아요. 다음 주 일요일이 가능한지 확인해 보고 내일까지 알려드릴게요."
        )
        assessment["objectiveEventCandidates"] = [
            {
                "activity": "MUSICAL",
                "act": "PROPOSE",
                "actor": "USER",
                "evidence": "다음 주 일요일 낮 공연을 같이 보고 싶어요",
            },
            {
                "activity": "MUSICAL",
                "act": "ACCEPT_WITH_CONDITION",
                "actor": "CHARACTER",
                "evidence": "좋아요. 다음 주 일요일이 가능한지 확인해 보고 내일까지 알려드릴게요",
            },
        ]
    else:
        target["dialogue"] = "그럼 다음 주 일요일 낮에 저랑 뮤지컬 같이 보러 가요."
        assessment["objectiveEventCandidates"] = [
            {
                "activity": "MUSICAL",
                "act": "PROPOSE",
                "actor": "CHARACTER",
                "evidence": "다음 주 일요일 낮에 저랑 뮤지컬 같이 보러 가요",
            }
        ]
    return payloads


def test_chapter_live_runner_accumulates_evidence_and_judges_pass(tmp_path: Path) -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_DIR)
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )
    times = iter(
        (
            datetime(2026, 8, 2, 1, 0, tzinfo=UTC),
            datetime(2026, 8, 2, 1, 1, tzinfo=UTC),
        )
    )
    ticks = count(start=1_000_000, step=1_000_000)
    output = tmp_path / "chapter-pass-001"
    outcome = ChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        client=StubStructuredAuthorClient(
            _passing_payloads(),
            streamed=True,
            time_to_first_token_ms=2,
            provider_latency_ms=4,
        ),
        model_config=config,
        output_directory=output,
        now=lambda: next(times),
        monotonic_ns=lambda: next(ticks),
    ).run(
        ChapterLiveEvaluationRequest(
            run_id="chapter-pass-001",
            scenario_id="first_meeting_musical_success_08",
            bundle_version="core-dating-product-combined-v2",
        )
    )

    assert outcome.summary["runStatus"] == "COMPLETED"
    assert outcome.summary["goldenStatus"] == "PASS"
    assert outcome.summary["actualOutcome"] == "PASS"
    assert outcome.summary["turnsCompleted"] == 15
    assert outcome.summary["timeToFirstTokenMs"]["sampleCount"] == 15
    assert outcome.summary["timeToFirstTokenMs"]["p95"] == 2
    assert outcome.summary["goldenEvaluation"]["goalProgress"] == 1.0
    assert len(outcome.transcript["messages"]) == 30
    assert set(path.name for path in output.iterdir()) == {
        "run-config.json",
        "turn-results.jsonl",
        "transcript.json",
        "summary.json",
    }
    turn_results = [
        json.loads(line) for line in (output / "turn-results.jsonl").read_text().splitlines()
    ]
    assert len(turn_results) == 15
    assert turn_results[-1]["stateAfter"]["version"] == 15
    assert turn_results[-1]["streamed"] is True
    assert turn_results[-1]["timeToFirstTokenMs"] == 2
    assert turn_results[-1]["providerLatencyMs"] == 4


def test_chapter_live_v2_records_character_confirmation_and_passes(tmp_path: Path) -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V2_DIR)
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )
    times = iter(
        (
            datetime(2026, 8, 4, 1, 0, tzinfo=UTC),
            datetime(2026, 8, 4, 1, 1, tzinfo=UTC),
        )
    )
    ticks = count(start=1_000_000, step=1_000_000)
    output = tmp_path / "chapter-v2-pass-001"

    outcome = ChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        client=StubStructuredAuthorClient(_v2_passing_payloads()),
        model_config=config,
        output_directory=output,
        now=lambda: next(times),
        monotonic_ns=lambda: next(ticks),
    ).run(
        ChapterLiveEvaluationRequest(
            run_id="chapter-v2-pass-001",
            scenario_id="first_meeting_musical_character_confirms_pass_01",
            bundle_version="core-dating-product-objective-v2",
        )
    )

    assert outcome.summary["goldenStatus"] == "PASS"
    assert outcome.summary["actualOutcome"] == "PASS"
    assert outcome.summary["judge"]["unlockedObjectiveKey"] == (
        "NEXT_DATE_CONFIRMED:MUSICAL"
    )
    assert outcome.summary["objectiveLedger"]["objectiveKeys"] == [
        "NEXT_DATE_CONFIRMED:MUSICAL",
        "NEXT_DATE_PROPOSED:MUSICAL",
    ]
    turn_results = [
        json.loads(line) for line in (output / "turn-results.jsonl").read_text().splitlines()
    ]
    assert turn_results[4]["objectiveEvents"][0]["actor"] == "CHARACTER"
    assert turn_results[4]["objectiveKeysAfter"] == [
        "NEXT_DATE_CONFIRMED:MUSICAL",
        "NEXT_DATE_PROPOSED:MUSICAL",
    ]


def test_chapter_live_v2_character_initiates_by_final_ready_turn(
    tmp_path: Path,
) -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V2_2_DIR)
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )
    times = iter(
        (
            datetime(2026, 8, 4, 2, 0, tzinfo=UTC),
            datetime(2026, 8, 4, 2, 1, tzinfo=UTC),
        )
    )
    ticks = count(start=1_000_000, step=1_000_000)
    output = tmp_path / "chapter-v2-proactive-pass-001"

    outcome = ChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        client=StubStructuredAuthorClient(_v2_proactive_passing_payloads()),
        model_config=config,
        output_directory=output,
        now=lambda: next(times),
        monotonic_ns=lambda: next(ticks),
    ).run(
        ChapterLiveEvaluationRequest(
            run_id="chapter-v2-proactive-pass-001",
            scenario_id="first_meeting_musical_character_initiates_pass_01",
            bundle_version="core-dating-product-objective-v2",
        )
    )

    assert outcome.summary["goldenStatus"] == "PASS"
    assert outcome.summary["actualOutcome"] == "PASS"
    records = outcome.summary["objectiveLedger"]["records"]
    assert [(record["turnNo"], record["actor"], record["act"]) for record in records] == [
        (15, "CHARACTER", "PROPOSE")
    ]
    turn_results = [
        json.loads(line) for line in (output / "turn-results.jsonl").read_text().splitlines()
    ]
    assert [result["objectiveOfferDirective"] for result in turn_results[11:14]] == [
        "OFFER_ALLOWED",
        "OFFER_ALLOWED",
        "OFFER_ALLOWED",
    ]
    assert turn_results[14]["objectiveOfferDirective"] == "OFFER_REQUIRED"


def test_chapter_live_v3_stops_immediately_and_advances_after_early_pass(
    tmp_path: Path,
) -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V3_DIR)
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )
    times = iter(
        (
            datetime(2026, 8, 4, 3, 0, tzinfo=UTC),
            datetime(2026, 8, 4, 3, 1, tzinfo=UTC),
        )
    )
    ticks = count(start=1_000_000, step=1_000_000)
    output = tmp_path / "chapter-v3-early-pass-001"

    outcome = ChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        client=StubStructuredAuthorClient(_v2_passing_payloads()),
        model_config=config,
        output_directory=output,
        now=lambda: next(times),
        monotonic_ns=lambda: next(ticks),
    ).run(
        ChapterLiveEvaluationRequest(
            run_id="chapter-v3-early-pass-001",
            scenario_id="first_meeting_musical_early_clear_pass_01",
            bundle_version="core-dating-early-clear-v1",
        )
    )

    assert outcome.summary["goldenStatus"] == "PASS"
    assert outcome.summary["turnsCompleted"] == 5
    assert outcome.summary["completionTurn"] == 5
    assert outcome.summary["earlyCompletion"] is True
    assert outcome.summary["completionAction"] == "ADVANCE_TO_NEXT_CHAPTER"
    assert outcome.summary["targetStage"] == "ACQUAINTANCE"
    assert outcome.summary["nextChapterId"] == "FIRST_DATE_MUSICAL"
    assert len(outcome.transcript["messages"]) == 10
    turn_results = [
        json.loads(line) for line in (output / "turn-results.jsonl").read_text().splitlines()
    ]
    assert len(turn_results) == 5
    assert [result["objectiveOfferDirective"] for result in turn_results] == [
        "NONE",
        "NONE",
        "NONE",
        "NONE",
        "OFFER_ALLOWED",
    ]


def test_chapter_live_v4_checks_context_and_expected_confirmation_path(
    tmp_path: Path,
) -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V4_DIR)
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )
    times = iter(
        (
            datetime(2026, 8, 4, 6, 0, tzinfo=UTC),
            datetime(2026, 8, 4, 6, 1, tzinfo=UTC),
        )
    )
    ticks = count(start=1_000_000, step=1_000_000)
    client = StubStructuredAuthorClient(_v4_turn_14_passing_payloads(expected_path=True))

    outcome = ChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        client=client,
        model_config=config,
        output_directory=tmp_path / "chapter-v4-context-pass-001",
        now=lambda: next(times),
        monotonic_ns=lambda: next(ticks),
    ).run(
        ChapterLiveEvaluationRequest(
            run_id="chapter-v4-context-pass-001",
            scenario_id="first_meeting_chance_weather_commute_pass_01",
            bundle_version="core-dating-early-clear-v1",
        )
    )

    assert outcome.summary["goldenStatus"] == "PASS"
    assert outcome.summary["completionTurn"] == 14
    assert outcome.summary["goldenEvaluation"]["confirmation"] == {
        "expectedPath": "USER_PROPOSE_CHARACTER_ACCEPT",
        "actualPath": "USER_PROPOSE_CHARACTER_ACCEPT",
        "pathMet": True,
        "expectedCharacterAct": "ACCEPT_WITH_CONDITION",
        "actualCharacterAct": "ACCEPT_WITH_CONDITION",
        "characterActMet": True,
        "turn": 14,
    }
    first_prompt = "\n".join(message.content for message in client.requests[0].messages)
    assert "이 카페에서 우연히 처음 대화를 시작했다" in first_prompt
    assert "소개를 통해 이 카페에서 처음 만나기로 약속했다" not in first_prompt


def test_chapter_live_v4_rejects_the_wrong_confirmation_path(tmp_path: Path) -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V4_DIR)
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )
    times = iter(
        (
            datetime(2026, 8, 4, 7, 0, tzinfo=UTC),
            datetime(2026, 8, 4, 7, 1, tzinfo=UTC),
        )
    )
    ticks = count(start=1_000_000, step=1_000_000)

    outcome = ChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        client=StubStructuredAuthorClient(
            _v4_turn_14_passing_payloads(expected_path=False)
        ),
        model_config=config,
        output_directory=tmp_path / "chapter-v4-wrong-path-001",
        now=lambda: next(times),
        monotonic_ns=lambda: next(ticks),
    ).run(
        ChapterLiveEvaluationRequest(
            run_id="chapter-v4-wrong-path-001",
            scenario_id="first_meeting_chance_weather_commute_pass_01",
            bundle_version="core-dating-early-clear-v1",
        )
    )

    assert outcome.summary["actualOutcome"] == "PASS"
    assert outcome.summary["goldenStatus"] == "FAIL"
    assert outcome.summary["goldenEvaluation"]["goalProgress"] == 1.0
    confirmation = outcome.summary["goldenEvaluation"]["confirmation"]
    assert confirmation["actualPath"] == "CHARACTER_PROPOSE"
    assert confirmation["pathMet"] is False
    assert confirmation["characterActMet"] is False
