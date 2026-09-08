from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.domain.chapter.contract import first_date_contract
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    model_pipeline,
)

from relationship_quest_eval.first_date_chapter_live import (
    FIRST_DATE_PROMPT_VERSIONS,
    FirstDateChapterLiveEvaluationRunner,
    first_date_provider_call_budget,
)
from relationship_quest_eval.first_date_golden_loader import (
    load_first_date_golden,
)
from relationship_quest_eval.legacy.split_compiler import (
    FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    compiler_for_bundle_legacy,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.split_chapter_live import (
    SplitChapterLiveEvaluationRequest,
)

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"

_SNAPSHOT = load_first_date_golden(DATASET_DIR)


def _dialogue(text: str) -> dict[str, object]:
    return {"schemaVersion": "character-dialogue-v1", "dialogue": text}


def _assessment(
    impacts: list[dict[str, object]] | None = None,
    topic_events: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": impacts or [],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": topic_events or [],
        "meaningful": bool(impacts),
    }


def _impact(axis: str, magnitude: str, reason: str, evidence: str) -> dict[str, object]:
    return {
        "axis": axis,
        "direction": "UP",
        "magnitude": magnitude,
        "reasonCode": reason,
        "evidence": evidence,
    }


def _pipeline(
    dialogues: list[dict[str, object]],
    assessments: list[dict[str, object]],
    finals: list[dict[str, object]],
) -> ChapterModelPipeline:
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    # The Golden dataset (`core-first-date-golden-v0.2.0`) pins
    # `personaRevision: han-seoyun-musical-r4` (flat `PersonaSpec`), so the runner needs
    # the eval `LegacySplitPromptCompiler` — serving `SplitPromptCompiler` is r5-only.
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, contract.chapter_key)
    return model_pipeline(
        dialogue_client=StubStructuredAuthorClient(dialogues),
        assessor_client=StubStructuredAuthorClient(assessments),
        final_dialogue_client=StubStructuredAuthorClient(finals),
        contract=contract,
        assets=load_chapter_assets(contract.chapter_key),
        prompt_compiler=compiler_for_bundle_legacy(
            content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
        ),
    )


def test_first_date_call_budget_counts_every_dialogue_as_a_normal_turn() -> None:
    scenarios = _SNAPSHOT.scenario_map()

    early = first_date_provider_call_budget(scenarios["first_date_before_show_fail_07"])
    assert early.as_dict() == {
        "normalDialogue": 3,
        "assessment": 3,
        "finalDialogue": 1,
        "baseProviderCalls": 7,
        "maximumProviderCallsWithRepair": 14,
    }

    timeout = first_date_provider_call_budget(scenarios["first_date_no_proposal_fail_09"])
    assert timeout.as_dict() == {
        "normalDialogue": 15,
        "assessment": 15,
        "finalDialogue": 0,
        "baseProviderCalls": 30,
        "maximumProviderCallsWithRepair": 60,
    }


def test_first_date_runner_settles_early_confirmation_without_a_phase_gate(
    tmp_path: Path,
) -> None:
    pipeline = _pipeline(
        dialogues=[
            _dialogue("반가워요. 오늘 이 시간을 저도 기다렸어요."),
            _dialogue("저도 이 극장 분위기를 좋아해요."),
            _dialogue("그렇게 말해 주니 저도 기분이 좋네요."),
        ],
        assessments=[_assessment(), _assessment(), _assessment()],
        finals=[
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DECLINE",
                "dialogue": "마음은 고맙지만 그 제안은 받아줄 수 없어요. 미안해요.",
            }
        ],
    )
    runner = FirstDateChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=_SNAPSHOT,
        pipeline=pipeline,
        output_directory=tmp_path / "run",
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="first-date-hold07-test",
            scenario_id="first_date_before_show_fail_07",
        )
    )

    summary = outcome.summary
    assert summary["actualOutcome"] == "FAIL"
    assert summary["requiredCharacterAct"] == "DECLINE"
    assert summary["settlement"]["reasonCodes"] == ["FAIL_AFFECTION_NOT_DISCLOSED"]
    assert summary["goldenStatus"] == "PASS"
    assert summary["providerCalls"] == {
        "normalDialogue": 3,
        "assessment": 3,
        "finalDialogue": 1,
        "totalAttempts": 7,
    }
    assert (
        json.loads((tmp_path / "run" / "summary.json").read_text(encoding="utf-8"))["scenarioId"]
        == "first_date_before_show_fail_07"
    )
    # Req 3 invariance pin: omitting `resolved_assessor_prompt_version` (the
    # pre-fix zero-argument shape) must keep reporting the ch2 static ASSESSOR pin,
    # byte-identical to before the provenance fix existed.
    assert outcome.run_config["prompts"]["versions"] == dict(FIRST_DATE_PROMPT_VERSIONS)


def test_first_date_runner_records_the_resolved_baseline_v3_assessor_version(
    tmp_path: Path,
) -> None:
    """Req 3, ch2: baseline+v3 provenance must name the assessor body that actually
    compiled (`first-date-turn-assessor-v3`), not `FIRST_DATE_PROMPT_VERSIONS`'
    unconditional v2 pin."""

    pipeline = _pipeline(
        dialogues=[
            _dialogue("반가워요. 오늘 이 시간을 저도 기다렸어요."),
            _dialogue("저도 이 극장 분위기를 좋아해요."),
            _dialogue("그렇게 말해 주니 저도 기분이 좋네요."),
        ],
        assessments=[_assessment(), _assessment(), _assessment()],
        finals=[
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DECLINE",
                "dialogue": "마음은 고맙지만 그 제안은 받아줄 수 없어요. 미안해요.",
            }
        ],
    )
    runner = FirstDateChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=_SNAPSHOT,
        pipeline=pipeline,
        output_directory=tmp_path / "run-provenance-v3",
        resolved_assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="first-date-hold07-provenance-v3-test",
            scenario_id="first_date_before_show_fail_07",
        )
    )

    assert outcome.run_config["prompts"]["versions"]["ASSESSOR"] == (
        FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3
    )
    # DIALOGUE/FINAL_DIALOGUE are untouched — only ASSESSOR moves with the resolved
    # baseline vocabulary plan.
    assert (
        outcome.run_config["prompts"]["versions"]["DIALOGUE"]
        == FIRST_DATE_PROMPT_VERSIONS["DIALOGUE"]
    )


def test_first_date_runner_treats_selection_as_an_ordinary_topic_and_passes(
    tmp_path: Path,
) -> None:
    """OPTION_SELECTED remains useful topic state without forcing a later turn."""
    scenario = _SNAPSHOT.scenario_map()["first_date_select_and_confirm_pass_01"]
    dialogues = [
        _dialogue("저도 방금 왔어요. 고민한 얘기 궁금하네요."),
        _dialogue("저는 오늘은 조용한 이야기가 더 끌려요."),
        _dialogue("그럼 그렇게 봐요. 저도 그 작품 좋아해요."),
        _dialogue("그렇게 말해 주니 저도 기대가 더 커져요."),
        _dialogue("드디어 달빛 도서관이 시작되네요. 이제 들어가요."),
        _dialogue("마지막 장면은 저도 오래 남았어요."),
        _dialogue("아마 잊고 있던 마음을 돌려받는 느낌이라서요."),
        _dialogue("그런 기억을 나눠 줘서 고마워요."),
        _dialogue("저는 힘든 날엔 조용한 공연을 보러 가는 편이에요."),
        _dialogue("그건 저도 미리 각오할게요."),
        _dialogue("저도 오늘 옆에서 같이 웃는 시간이 정말 좋았어요."),
    ]
    assessments = [
        _assessment(),
        _assessment(),
        _assessment(
            topic_events=[
                {
                    "activity": "MUSICAL",
                    "kind": "OPTION_SELECTED",
                    "actor": "USER",
                    "evidence": "달빛 도서관으로 봐요",
                    "candidateId": "moonlight-library",
                }
            ]
        ),
        _assessment(),
        _assessment(),
        _assessment(
            impacts=[
                _impact(
                    "FAMILIARITY",
                    "MEDIUM",
                    "RESPECTFUL_CURIOSITY",
                    "서윤 씨는 어느 장면이 제일 남았어요?",
                )
            ]
        ),
        _assessment(
            impacts=[
                _impact(
                    "COMFORT",
                    "SMALL",
                    "RESPECTFUL_CURIOSITY",
                    "서윤 씨한테 닿는 데가 있었어요?",
                )
            ]
        ),
        _assessment(
            impacts=[
                _impact(
                    "TRUST",
                    "LARGE",
                    "THOUGHTFUL_SELF_DISCLOSURE",
                    "할머니가 저를 못 알아보셨던 때가 생각나서요",
                )
            ]
        ),
        _assessment(
            impacts=[
                _impact(
                    "TRUST",
                    "MEDIUM",
                    "RESPECTFUL_CURIOSITY",
                    "혼자 조용히 있는 편이에요?",
                )
            ]
        ),
        _assessment(),
        _assessment(
            topic_events=[
                {
                    "activity": "MUSICAL",
                    "kind": "AFFECTION_DISCLOSED",
                    "actor": "CHARACTER",
                    "evidence": "같이 웃는 시간이 정말 좋았어요",
                    "candidateId": None,
                }
            ]
        ),
    ]
    finals = [
        {
            "schemaVersion": "final-chapter-dialogue-v1",
            "requiredCharacterAct": "ACCEPT",
            "dialogue": "좋아요. 사실 저도 요즘 계속 같은 마음이었어요.",
        }
    ]
    runner = FirstDateChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=_SNAPSHOT,
        pipeline=_pipeline(dialogues, assessments, finals),
        output_directory=tmp_path / "run",
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="first-date-pass01-test",
            scenario_id=scenario.scenario_id,
        )
    )

    summary = outcome.summary
    assert summary["actualOutcome"] == "PASS"
    assert summary["requiredCharacterAct"] == "ACCEPT"
    assert summary["goldenStatus"] == "PASS"
    evaluation = summary["goldenEvaluation"]
    assert evaluation["affectionDisclosureMatch"] is True
    fifth_turn = next(result for result in outcome.turn_results if result["turnNo"] == 5)
    assert "beatVariant" not in fifth_turn
    assert "달빛 도서관" in fifth_turn["dialogue"]


def test_first_date_runner_does_not_pin_a_selection_to_response_five(
    tmp_path: Path,
) -> None:
    scenario = _SNAPSHOT.scenario_map()["first_date_no_proposal_fail_09"]
    dialogues = [
        _dialogue(
            "달빛 도서관이 시작되네요. 이제 들어가요."
            if turn.turn_no == 5
            else f"오늘 대화 {turn.turn_no}에 대한 응답이에요."
        )
        for turn in scenario.turns
    ]
    assessments = [_assessment() for _ in scenario.turns]
    assessments[3] = _assessment(
        topic_events=[
            {
                "activity": "MUSICAL",
                "kind": "OPTION_SELECTED",
                "actor": "USER",
                "evidence": "공연 보는 거",
                "candidateId": "moonlight-library",
            }
        ]
    )
    assessments[4] = _assessment(
        topic_events=[
            {
                "activity": "MUSICAL",
                "kind": "OPTION_SELECTED",
                "actor": "USER",
                "evidence": "화장실",
                "candidateId": "glass-city",
            }
        ]
    )
    runner = FirstDateChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=_SNAPSHOT,
        pipeline=_pipeline(dialogues, assessments, []),
        output_directory=tmp_path / "run",
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="first-date-t4-barrier-test",
            scenario_id=scenario.scenario_id,
        )
    )

    fifth_turn = next(result for result in outcome.turn_results if result["turnNo"] == 5)
    assert "beatVariant" not in fifth_turn
    assert fifth_turn["dialogue"] == "달빛 도서관이 시작되네요. 이제 들어가요."
