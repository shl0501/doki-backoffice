from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.domain.chapter.contract import some_date_contract
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    model_pipeline,
)

from relationship_quest_eval.legacy.split_compiler import compiler_for_bundle_legacy
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.some_date_chapter_live import (
    SomeDateChapterLiveEvaluationRunner,
    some_date_provider_call_budget,
)
from relationship_quest_eval.some_date_golden_loader import (
    load_some_date_golden,
)
from relationship_quest_eval.split_chapter_live import (
    SplitChapterLiveEvaluationRequest,
)

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"
_SNAPSHOT = load_some_date_golden(DATASET_DIR)


def _dialogue(text: str) -> dict[str, object]:
    return {"schemaVersion": "character-dialogue-v1", "dialogue": text}


def _assessment() -> dict[str, object]:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": [],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [],
        "meaningful": False,
    }


def test_some_date_runner_reuses_shared_loop_and_settles_missing_vulnerability_fail(
    tmp_path: Path,
) -> None:
    scenario = _SNAPSHOT.scenario_map()["yajang_no_vulnerability_fail_12"]
    budget = some_date_provider_call_budget(scenario)
    assert budget.as_dict()["normalDialogue"] == 6
    contract = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))
    # `core-some-date-golden-v0.2.0` pins `personaRevision: han-seoyun-musical-r4`
    # (flat `PersonaSpec`) — serving `SplitPromptCompiler` is r5-only.
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, contract.chapter_key)
    legacy_compiler = compiler_for_bundle_legacy(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )
    runner = SomeDateChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=_SNAPSHOT,
        pipeline=model_pipeline(
            dialogue_client=StubStructuredAuthorClient(
                [_dialogue(f"야장 대화 {index}에 대한 응답이에요.") for index in range(1, 7)]
            ),
            assessor_client=StubStructuredAuthorClient([_assessment() for _ in range(6)]),
            final_dialogue_client=StubStructuredAuthorClient(
                [
                    {
                        "schemaVersion": "final-chapter-dialogue-v1",
                        "requiredCharacterAct": "DECLINE",
                        "dialogue": (
                            "고백해 주신 건 감사하지만, 연인이 되자는 제안은 "
                            "받아들이기 어려울 것 같아요."
                        ),
                    }
                ]
            ),
            contract=contract,
            assets=load_chapter_assets(contract.chapter_key),
            prompt_compiler=legacy_compiler,
        ),
        output_directory=tmp_path / "run",
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="some-date-missing-vulnerability-test",
            scenario_id=scenario.scenario_id,
        )
    )

    assert outcome.summary["actualOutcome"] == "FAIL"
    assert outcome.summary["requiredCharacterAct"] == "DECLINE"
    assert outcome.summary["settlement"]["reasonCodes"] == ["FAIL_VULNERABILITY_NOT_DISCLOSED"]
    assert outcome.summary["goldenStatus"] == "PASS"
    assert outcome.terminal_snapshot.settlement is not None
