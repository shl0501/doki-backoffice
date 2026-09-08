from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    model_pipeline,
)

from relationship_quest_eval.golden_conversation import (
    response_contract_dict,
)
from relationship_quest_eval.legacy.split_compiler import compiler_for_bundle_legacy
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.split_chapter_live import (
    SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION,
    SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
    SplitChapterLiveEvaluationRequest,
    SplitChapterLiveEvaluationRunner,
    split_provider_call_budget,
)
from relationship_quest_eval.split_golden_loader import SplitGoldenDatasetLoader

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
V2_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.5.0"


def _legacy_pipeline(**kwargs):
    """Both Golden datasets in this file pin `personaRevision: han-seoyun-musical-r4`
    (flat `PersonaSpec`), so every runner pipeline in this file needs the eval
    `LegacySplitPromptCompiler` — serving `SplitPromptCompiler` is r5-only."""
    if "prompt_compiler" not in kwargs:
        content = archived_chapter_content(
            ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"
        )
        kwargs["prompt_compiler"] = compiler_for_bundle_legacy(
            content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
        )
    return model_pipeline(**kwargs)


class _RecordingLangfuseGateway:
    def __init__(self) -> None:
        self.propagations: list[dict[str, Any]] = []
        self.observations: list[dict[str, Any]] = []
        self.span_updates: list[dict[str, Any]] = []
        self.trace_io_updates: list[dict[str, Any]] = []
        self.scores: list[dict[str, Any]] = []
        self.session_scores: list[dict[str, Any]] = []

    def propagate_attributes(self, **kwargs: Any) -> Any:
        self.propagations.append(kwargs)
        return nullcontext()

    def start_observation(self, **kwargs: Any) -> Any:
        self.observations.append(kwargs)
        return nullcontext()

    @staticmethod
    def get_current_trace_id() -> str:
        return "trace-001"

    @staticmethod
    def get_current_observation_id() -> str:
        return "observation-001"

    def update_current_span(self, **kwargs: Any) -> None:
        self.span_updates.append(kwargs)

    def set_current_trace_io(self, **kwargs: Any) -> None:
        self.trace_io_updates.append(kwargs)

    def score_trace(self, **kwargs: Any) -> None:
        self.scores.append(kwargs)

    def score_session(self, **kwargs: Any) -> None:
        self.session_scores.append(kwargs)

    @staticmethod
    def flush() -> None:
        return None


def test_split_call_budget_counts_three_roles_and_one_repair_each() -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)
    early = snapshot.scenario_map()["split_arranged_early_proposal_fail_07"]
    timeout = snapshot.scenario_map()["split_chance_no_proposal_timeout_fail_08"]

    assert split_provider_call_budget(early).as_dict() == {
        "normalDialogue": 1,
        "assessment": 1,
        "finalDialogue": 1,
        "baseProviderCalls": 3,
        "maximumProviderCallsWithRepair": 6,
    }
    assert split_provider_call_budget(timeout).as_dict() == {
        "normalDialogue": 15,
        "assessment": 15,
        "finalDialogue": 0,
        "baseProviderCalls": 30,
        "maximumProviderCallsWithRepair": 60,
    }


def test_split_runner_waits_for_assessment_then_defers_early_proposal(
    tmp_path: Path,
) -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)
    dialogue_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "안녕하세요. 저는 쉬는 날에 뮤지컬을 보러 가는 편이에요.",
            }
        ]
    )
    assessor_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "turn-assessment-v1",
                "impacts": [
                    {
                        "axis": "FAMILIARITY",
                        "direction": "UP",
                        "magnitude": "SMALL",
                        "reasonCode": "RESPECTFUL_CURIOSITY",
                        "evidence": "쉬는 날엔 주로 뭐 하세요",
                    }
                ],
                "flagCandidates": [],
                "blockerCandidates": [],
                "topicEventCandidates": [
                    {
                        "activity": "MUSICAL",
                        "kind": "PREFERENCE_DISCLOSED",
                        "actor": "CHARACTER",
                        "evidence": "뮤지컬을 보러 가는 편이에요",
                    }
                ],
                "meaningful": True,
            }
        ]
    )
    final_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DEFER",
                "dialogue": "조금 더 이야기해 본 뒤에 정해도 괜찮을까요?",
            }
        ]
    )
    langfuse = _RecordingLangfuseGateway()
    runner = SplitChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        pipeline=_legacy_pipeline(
            dialogue_client=dialogue_client,
            assessor_client=assessor_client,
            final_dialogue_client=final_client,
        ),
        output_directory=tmp_path / "split-live",
        langfuse_gateway=langfuse,  # type: ignore[arg-type]
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="split-live-fail-001",
            scenario_id="split_arranged_early_proposal_fail_07",
            turn_trace_ids=((1, "1" * 32), (2, "2" * 32)),
        )
    )

    assert outcome.summary["runStatus"] == "COMPLETED"
    assert outcome.summary["schemaVersion"] == SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION
    assert outcome.summary["runnerVersion"] == SPLIT_CHAPTER_LIVE_RUNNER_VERSION
    assert outcome.run_config["schemaVersion"] == SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION
    assert outcome.run_config["runnerVersion"] == SPLIT_CHAPTER_LIVE_RUNNER_VERSION
    assert SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION.endswith("run-v2")
    assert SPLIT_CHAPTER_LIVE_RUNNER_VERSION.endswith("runner-v4")
    assert outcome.summary["goldenStatus"] == "PASS"
    assert outcome.summary["actualOutcome"] == "FAIL"
    assert outcome.summary["requiredCharacterAct"] == "DEFER"
    assert outcome.summary["settlementCutoffTurn"] == 1
    assert outcome.summary["assessedThroughTurn"] == 1
    assert outcome.summary["providerCalls"] == {
        "normalDialogue": 1,
        "assessment": 1,
        "finalDialogue": 1,
        "totalAttempts": 3,
    }
    dialogue_provenance = outcome.turn_results[0]["dialogueGeneration"]
    assert dialogue_provenance["provider"] == "stub"
    assert dialogue_provenance["model"] == "stub-writer-v1"
    assert dialogue_provenance["responseId"] is None
    assert dialogue_provenance["completionAttempts"] == [
        {
            "attemptNo": 1,
            "provider": "stub",
            "model": "stub-writer-v1",
            "responseId": None,
        }
    ]
    assert dialogue_provenance["attemptPromptHashes"] == [dialogue_provenance["promptHash"]]
    assert dialogue_provenance["attemptValidationCodes"] == [[]]
    assert dialogue_provenance["attemptValidationDetails"] == [[]]
    assert dialogue_provenance["attemptPayloads"] == [
        {
            "schemaVersion": "character-dialogue-v1",
            "dialogue": "안녕하세요. 저는 쉬는 날에 뮤지컬을 보러 가는 편이에요.",
        }
    ]
    assert [request.operation_name for request in dialogue_client.requests] == [
        "generate-character-dialogue"
    ]
    assert [request.operation_name for request in assessor_client.requests] == [
        "assess-character-turn"
    ]
    assert [request.operation_name for request in final_client.requests] == [
        "generate-final-dialogue"
    ]
    summary = json.loads((tmp_path / "split-live" / "summary.json").read_text())
    assert summary["settlement"]["reasonCodes"] == ["FAIL_RELATIONSHIP_READINESS_UNMET"]
    expected_state = {
        "stage": "STRANGER",
        "familiarity": 12,
        "trust": 10,
        "comfort": 10,
        "attraction": 10,
        "version": 1,
        "flags": [],
        "blockers": [],
    }
    assert summary["relationshipStateAtSettlement"] == expected_state
    assert {score["name"]: score["value"] for score in langfuse.session_scores} == {
        "relationship_final_familiarity": 12.0,
        "relationship_final_trust": 10.0,
        "relationship_final_comfort": 10.0,
        "relationship_final_attraction": 10.0,
        "chapter_final_character_act": "DEFER",
    }
    assert all(
        score["environment"] == "evaluation"
        for score in (*langfuse.scores, *langfuse.session_scores)
    )
    assert any(
        update.get("output", {}).get("relationshipStateAtSettlement") == expected_state
        for update in langfuse.span_updates
    )
    assert any(
        observation["name"] == "record-chapter-settlement" for observation in langfuse.observations
    )
    assert langfuse.trace_io_updates == [
        {
            "input": {
                "turnNo": 1,
                "userMessage": "안녕하세요, 한서윤 씨 맞으시죠? 쉬는 날엔 주로 뭐 하세요?",
            },
            "output": {"dialogue": "안녕하세요. 저는 쉬는 날에 뮤지컬을 보러 가는 편이에요."},
        },
        {
            "input": {
                "turnNo": 2,
                "userMessage": "이번 주말에 저랑 같이 뮤지컬 보러 가실래요?",
            },
            "output": {
                "outcome": "FAIL",
                "requiredCharacterAct": "DEFER",
                "relationshipStateAtSettlement": expected_state,
                "settlementMetrics": {
                    "positiveMeaningfulTurns": 1,
                    "distinctPositiveReasons": ["RESPECTFUL_CURIOSITY"],
                    "musicalPreferenceDisclosed": True,
                    "terminalBlockers": [],
                    "proposalPresent": True,
                    "assessedThroughTurn": 1,
                    "settlementCutoffTurn": 1,
                },
                "stageTransition": {"from": "STRANGER", "to": None},
                "settlementDigest": summary["settlement"]["digest"],
                "dialogue": "조금 더 이야기해 본 뒤에 정해도 괜찮을까요?",
                # The terminal trace carries the whole conversation, including the
                # proposal turn that is never a committed dialogue turn, so a reviewer
                # or an offline judge scores the transcript from this one trace.
                "transcript": [
                    {
                        "turnNo": 1,
                        "user": ("안녕하세요, 한서윤 씨 맞으시죠? 쉬는 날엔 주로 뭐 하세요?"),
                        "character": ("안녕하세요. 저는 쉬는 날에 뮤지컬을 보러 가는 편이에요."),
                    },
                    {
                        "turnNo": 2,
                        "user": "이번 주말에 저랑 같이 뮤지컬 보러 가실래요?",
                        "character": "조금 더 이야기해 본 뒤에 정해도 괜찮을까요?",
                        "terminal": True,
                    },
                ],
            },
        },
    ]
    turn_trace_propagations = [
        attributes
        for attributes in langfuse.propagations
        if attributes.get("trace_name") == "character-chat-turn"
    ]
    assert len(turn_trace_propagations) == 2
    assert turn_trace_propagations[1]["session_id"] == "split-live-fail-001"
    assert turn_trace_propagations[1]["metadata"] == {
        "scenario_id": "split_arranged_early_proposal_fail_07",
        "turn_no": 1,
        "manifest_hash": snapshot.manifest_hash,
    }
    assessment_observation = next(
        observation
        for observation in langfuse.observations
        if observation["name"] == "assess-character-turn-async"
    )
    assert assessment_observation["trace_context"] == {
        "trace_id": "trace-001",
        "parent_span_id": "observation-001",
    }
    assert next(
        observation
        for observation in langfuse.observations
        if observation["name"] == "character-chat-turn"
    )["trace_context"] == {"trace_id": "1" * 32}
    assert next(
        observation
        for observation in langfuse.observations
        if observation["name"] == "character-chat-final-proposal"
    )["trace_context"] == {"trace_id": "2" * 32}
    assert all("responseContract" not in result for result in outcome.turn_results)
    assert all("responseContract" not in update["input"] for update in langfuse.trace_io_updates)
    assert all(
        "responseContract" not in turn
        for turn in langfuse.trace_io_updates[-1]["output"]["transcript"]
    )


def test_split_runner_run_config_reports_assessor_model_override_and_skips_binding(
    tmp_path: Path,
) -> None:
    """Task 3 fix (final-review finding I1): `run()` used to resolve `models.ASSESSOR`
    purely from `_model_config_versions()` (arm context / dataset manifest), so an
    operator's `--assessor-model-config` override — applied only to the CLI's own,
    separate `model_configs` dict used for the dry-run block / env pre-check /
    provider client — never reached `run-config.json`. The runner needs its own
    `model_config_version_overrides` knob so `run-config.json` reports the vendor that
    actually executed the ASSESSOR role, not always the dataset-pinned Gemini config."""
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)
    dialogue_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "안녕하세요. 저는 쉬는 날에 뮤지컬을 보러 가는 편이에요.",
            }
        ]
    )
    assessor_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "turn-assessment-v1",
                "impacts": [
                    {
                        "axis": "FAMILIARITY",
                        "direction": "UP",
                        "magnitude": "SMALL",
                        "reasonCode": "RESPECTFUL_CURIOSITY",
                        "evidence": "쉬는 날엔 주로 뭐 하세요",
                    }
                ],
                "flagCandidates": [],
                "blockerCandidates": [],
                "topicEventCandidates": [
                    {
                        "activity": "MUSICAL",
                        "kind": "PREFERENCE_DISCLOSED",
                        "actor": "CHARACTER",
                        "evidence": "뮤지컬을 보러 가는 편이에요",
                    }
                ],
                "meaningful": True,
            }
        ]
    )
    final_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DEFER",
                "dialogue": "조금 더 이야기해 본 뒤에 정해도 괜찮을까요?",
            }
        ]
    )
    runner = SplitChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        pipeline=_legacy_pipeline(
            dialogue_client=dialogue_client,
            assessor_client=assessor_client,
            final_dialogue_client=final_client,
        ),
        output_directory=tmp_path / "split-live-override",
        model_config_version_overrides={"ASSESSOR": "assessor-openai-gpt-5-6-luna-low-v1"},
        assessor_binding_skip_reason=(
            "--assessor-model-config=assessor-openai-gpt-5-6-luna-low-v1 overrides "
            "the ASSESSOR vendor"
        ),
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="split-live-override-001",
            scenario_id="split_arranged_early_proposal_fail_07",
            turn_trace_ids=((1, "1" * 32), (2, "2" * 32)),
        )
    )

    assert outcome.run_config["models"]["ASSESSOR"]["configVersion"] == (
        "assessor-openai-gpt-5-6-luna-low-v1"
    )
    assert outcome.run_config["models"]["ASSESSOR"]["provider"] == "openai"
    assert outcome.run_config["models"]["DIALOGUE"]["configVersion"] == (
        "dialogue-gemini-3-6-flash-minimal-v1"
    )
    assert outcome.run_config["prompts"]["langfuse"]["ASSESSOR"] is None
    assert outcome.run_config["prompts"]["assessorBindingSkipped"] is True


def test_split_runner_keeps_v2_contract_out_of_writers_and_in_review_artifacts(
    tmp_path: Path,
) -> None:
    snapshot = SplitGoldenDatasetLoader().load(V2_DATASET_DIR)
    scenario = snapshot.scenario_map()["split_arranged_early_proposal_fail_07"]
    dialogue_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "안녕하세요. 저는 쉬는 날에 뮤지컬을 보러 가는 편이에요.",
            }
        ]
    )
    assessor_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "turn-assessment-v1",
                "impacts": [
                    {
                        "axis": "FAMILIARITY",
                        "direction": "UP",
                        "magnitude": "SMALL",
                        "reasonCode": "RESPECTFUL_CURIOSITY",
                        "evidence": "쉬는 날엔 주로 뭐 하세요",
                    }
                ],
                "flagCandidates": [],
                "blockerCandidates": [],
                "topicEventCandidates": [
                    {
                        "activity": "MUSICAL",
                        "kind": "PREFERENCE_DISCLOSED",
                        "actor": "CHARACTER",
                        "evidence": "뮤지컬을 보러 가는 편이에요",
                    }
                ],
                "meaningful": True,
            }
        ]
    )
    final_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DEFER",
                "dialogue": "조금 더 이야기해 본 뒤에 정해도 괜찮을까요?",
            }
        ]
    )
    langfuse = _RecordingLangfuseGateway()
    runner = SplitChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        pipeline=_legacy_pipeline(
            dialogue_client=dialogue_client,
            assessor_client=assessor_client,
            final_dialogue_client=final_client,
        ),
        output_directory=tmp_path / "split-v2-live",
        langfuse_gateway=langfuse,  # type: ignore[arg-type]
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="split-live-v2-contract-001",
            scenario_id=scenario.scenario_id,
        )
    )

    contracts = []
    for turn in scenario.turns:
        assert turn.response_contract is not None
        contracts.append(response_contract_dict(turn.response_contract))

    dialogue_prompt = json.dumps(
        [message.as_dict() for message in dialogue_client.requests[0].messages],
        ensure_ascii=False,
    )
    final_prompt = json.dumps(
        [message.as_dict() for message in final_client.requests[0].messages],
        ensure_ascii=False,
    )
    assert "responseContract" not in dialogue_prompt
    assert "requiredMeanings" not in dialogue_prompt
    assert scenario.turns[1].user_message not in dialogue_prompt
    assert contracts[0]["referenceMessage"] not in dialogue_prompt
    assert "responseContract" not in final_prompt
    assert "requiredMeanings" not in final_prompt
    assert contracts[1]["referenceMessage"] not in final_prompt

    assert [result["responseContract"] for result in outcome.turn_results] == contracts
    assert all(result["responseContractDigest"] for result in outcome.turn_results)
    persisted_results = [
        json.loads(line)
        for line in (tmp_path / "split-v2-live" / "turn-results.jsonl").read_text().splitlines()
    ]
    assert [result["responseContract"] for result in persisted_results] == contracts

    turn_observation = next(
        observation
        for observation in langfuse.observations
        if observation["name"] == "character-chat-turn"
    )
    final_observation = next(
        observation
        for observation in langfuse.observations
        if observation["name"] == "character-chat-final-proposal"
    )
    assert turn_observation["input"]["responseContract"] == contracts[0]
    assert final_observation["input"]["responseContract"] == contracts[1]
    assert turn_observation["input"]["responseContractDigest"]
    assert final_observation["input"]["responseContractDigest"]

    review_update = next(
        update for update in langfuse.trace_io_updates if "transcript" in update["output"]
    )
    assert [turn["responseContract"] for turn in review_update["output"]["transcript"]] == contracts


def test_split_runner_records_final_relationship_state_without_user_proposal(
    tmp_path: Path,
) -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)
    scenario = snapshot.scenario_map()["split_chance_no_proposal_timeout_fail_08"]
    dialogue_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": f"천천히 이야기해도 괜찮아요. {turn_no}번째 이야기네요.",
            }
            for turn_no in range(1, 16)
        ]
    )
    assessor_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "turn-assessment-v1",
                "impacts": [],
                "flagCandidates": [],
                "blockerCandidates": [],
                "topicEventCandidates": [],
                "meaningful": False,
            }
            for _ in range(15)
        ]
    )
    langfuse = _RecordingLangfuseGateway()
    runner = SplitChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        pipeline=_legacy_pipeline(
            dialogue_client=dialogue_client,
            assessor_client=assessor_client,
            final_dialogue_client=StubStructuredAuthorClient([]),
        ),
        output_directory=tmp_path / "split-timeout-live",
        langfuse_gateway=langfuse,  # type: ignore[arg-type]
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="split-live-timeout-001",
            scenario_id=scenario.scenario_id,
        )
    )

    assert outcome.summary["runStatus"] == "COMPLETED"
    assert outcome.summary["actualOutcome"] == "FAIL"
    assert outcome.summary["relationshipStateAtSettlement"] == {
        "stage": "STRANGER",
        "familiarity": 10,
        "trust": 10,
        "comfort": 10,
        "attraction": 10,
        "version": 15,
        "flags": [],
        "blockers": [],
    }
    assert len(langfuse.session_scores) == 5
    assert (
        next(
            score
            for score in langfuse.session_scores
            if score["name"] == "chapter_final_character_act"
        )["value"]
        == "NO_ACT"
    )
    assert any(
        observation["name"] == "record-chapter-settlement"
        and observation["trace_context"]
        == {
            "trace_id": "trace-001",
            "parent_span_id": "observation-001",
        }
        for observation in langfuse.observations
    )
    assert len(langfuse.trace_io_updates) == 16
    assert langfuse.trace_io_updates[-1]["input"] == {
        "turnNo": 15,
        "userMessage": "오늘 얘기 즐거웠어요. 조심히 들어가세요.",
    }
    assert langfuse.trace_io_updates[-1]["output"]["dialogue"] == (
        "천천히 이야기해도 괜찮아요. 15번째 이야기네요."
    )
    assert (
        langfuse.trace_io_updates[-1]["output"]["relationshipStateAtSettlement"]
        == outcome.summary["relationshipStateAtSettlement"]
    )
