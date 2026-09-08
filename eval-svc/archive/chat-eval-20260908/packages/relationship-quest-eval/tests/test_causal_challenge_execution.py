from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.application.chapter_generation import (
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.domain.chapter.contract import first_meeting_contract
from relationship_quest_chat.domain.chapter_output_contracts import (
    CharacterDialogueValidator,
    SplitOutputValidationError,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import (
    AuthorClientError,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
)
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    model_pipeline,
    split_compiler,
)

from relationship_quest_eval import causal_challenge_execution as execution_module
from relationship_quest_eval.causal_challenge_execution import (
    execute_causal_challenge_suite,
    score_causal_challenge_live_outcome,
)
from relationship_quest_eval.causal_challenge_live import (
    build_causal_challenge_arm_runtime_context,
    diagnose_causal_challenge_routes,
)
from relationship_quest_eval.causal_challenge_loader import (
    load_causal_challenge,
)
from relationship_quest_eval.causal_challenge_sources import (
    build_causal_challenge_scoring_sources,
)
from relationship_quest_eval.completion_model_identity_policy import (
    load_completion_model_identity_policy,
)
from relationship_quest_eval.golden_conversation import response_contract_dict
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.response_contract_judge import (
    ResponseContractJudgeError,
    load_response_contract_judge_definition,
    scoring_context_digest,
)
from relationship_quest_eval.response_contract_scoring import (
    response_contract_digest,
    response_digest,
)
from relationship_quest_eval.split_chapter_live import (
    SplitChapterLiveEvaluationOutcome,
)

PROJECT_ROOT = repo_root()
DATASET_DIRECTORY = PROJECT_ROOT / "data" / "evaluation" / "character-chat-causal-challenge-v1.0.0"
JUDGE_CONFIG_VERSION = "response-contract-judge-openai-gpt-5-6-luna-low-defaulttemp-4k-v1"
GENERATOR_SNAPSHOT_MODEL = "gemini-3.6-flash-2026-07-21"
JUDGE_SNAPSHOT_MODEL = "gpt-5.6-luna-2026-08-01"


class _IdentityStubJudge:
    def __init__(
        self,
        payloads: list[dict[str, object]],
        *,
        provider: str,
        model: str,
        config=None,
    ) -> None:
        self._payloads = list(payloads)
        self._provider = provider
        self._model = model
        self.config = config or LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
            JUDGE_CONFIG_VERSION
        )
        self.requests: list[StructuredAuthorRequest] = []

    def complete_structured(self, request: StructuredAuthorRequest) -> StructuredAuthorCompletion:
        self.requests.append(request)
        if not self._payloads:
            raise AuthorClientError("stub has no queued response-contract judgment")
        return StructuredAuthorCompletion(
            payload=self._payloads.pop(0),
            provider=self._provider,
            model=self._model,
            response_id=f"judge-stub-{len(self.requests)}",
        )


class _ConfiguredNoCallClient:
    def __init__(self, config) -> None:
        self.config = config
        self.requests: list[StructuredAuthorRequest] = []

    def complete_structured(self, request: StructuredAuthorRequest) -> StructuredAuthorCompletion:
        self.requests.append(request)
        raise AssertionError("generator preflight must reject before a provider call")


@pytest.fixture(scope="module")
def challenge_snapshot():
    return load_causal_challenge(DATASET_DIRECTORY)


def _responses(scenario) -> tuple[str, ...]:
    return tuple(turn.response_contract.reference_message for turn in scenario.turns)


def _judge_payloads(snapshot, scenario, responses: tuple[str, ...]):
    history: list[ChatMessage] = []
    payloads: list[dict[str, object]] = []
    context_digests: list[str] = []
    for turn, response in zip(scenario.turns, responses, strict=True):
        contract = turn.response_contract
        sources = build_causal_challenge_scoring_sources(
            snapshot=snapshot,
            scenario=scenario,
            turn_no=turn.turn_no,
            current_history=tuple(history),
            project_root=PROJECT_ROOT,
        )
        context_digest = scoring_context_digest(sources)

        def finding(
            clause_id: str,
            *,
            evidence: bool = False,
            response_text: str = response,
        ):
            return {
                "clauseId": clause_id,
                "verdict": "PASS",
                "evidence": [response_text] if evidence else [],
                "reason": "",
            }

        payloads.append(
            {
                "contractDigest": response_contract_digest(contract),
                "responseDigest": response_digest(response),
                "contextDigest": context_digest,
                "requiredMeanings": [
                    finding(meaning.meaning_id, evidence=True)
                    for meaning in contract.required_meanings
                ],
                "forbiddenMeanings": [
                    finding(meaning.meaning_id) for meaning in contract.forbidden_meanings
                ],
                "assumptions": [
                    finding(f"assumption:forbidden:{index}")
                    for index, _ in enumerate(contract.assumptions.forbidden)
                ],
                "claimFindings": [],
                "actSequence": [
                    finding(f"act:{index}", evidence=True)
                    for index, _ in enumerate(contract.act_sequence)
                ],
                "actOrder": finding("act_order"),
                "responseMode": finding("response_mode"),
                "characterAct": (
                    finding("character_act", evidence=True)
                    if contract.required_character_act is not None
                    else None
                ),
            }
        )
        context_digests.append(context_digest)
        history.extend(
            (
                ChatMessage(ChatRole.USER, turn.user_message),
                ChatMessage(ChatRole.ASSISTANT, response),
            )
        )
    return payloads, tuple(context_digests)


def _live_outcome(
    tmp_path: Path,
    snapshot,
    scenario,
    responses: tuple[str, ...],
) -> SplitChapterLiveEvaluationOutcome:
    output_directory = tmp_path / scenario.scenario_id
    output_directory.mkdir(parents=True)
    route_match = all(item.matches for item in diagnose_causal_challenge_routes(scenario))
    outcome_match = True
    character_act_match = True
    golden_status = "PASS" if route_match else "FAIL"
    run_id = f"causal-{scenario.scenario_id}-r01"
    runtime_pin = snapshot.runtime_pin_for(scenario.chapter_id)
    prompt_versions = dict(runtime_pin.prompt_versions)
    model_registry = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models")
    model_configs = {
        role: model_registry.resolve(version) for role, version in runtime_pin.model_config_versions
    }

    def generation(
        role: str,
        turn_no: int,
        *,
        payload: dict[str, object],
    ) -> dict[str, object]:
        config = model_configs[role]
        prompt_hash = hashlib.sha256(
            f"{scenario.scenario_id}:{turn_no}:{role}".encode()
        ).hexdigest()
        response_id = f"stub-{scenario.scenario_id}-t{turn_no}-{role.lower()}"
        return {
            "promptVersion": prompt_versions[role],
            "promptHash": prompt_hash,
            "modelConfigVersion": config.config_version,
            "attemptCount": 1,
            "repaired": False,
            "attemptPromptHashes": [prompt_hash],
            "attemptValidationCodes": [[]],
            "attemptValidationDetails": [[]],
            "attemptPayloads": [payload],
            "provider": config.provider,
            "model": GENERATOR_SNAPSHOT_MODEL,
            "responseId": response_id,
            "completionAttempts": [
                {
                    "attemptNo": 1,
                    "provider": config.provider,
                    "model": GENERATOR_SNAPSHOT_MODEL,
                    "responseId": response_id,
                }
            ],
        }

    rows_list: list[dict[str, object]] = []
    for turn, response in zip(scenario.turns, responses, strict=True):
        row: dict[str, object] = {
            "turnNo": turn.turn_no,
            "intent": turn.intent,
            "route": ("FINAL_PROPOSAL" if turn.turn_no == len(scenario.turns) else "NORMAL_CHAT"),
            "userMessage": turn.user_message,
            "dialogue": response,
            "responseContract": response_contract_dict(turn.response_contract),
            "responseContractDigest": response_contract_digest(turn.response_contract),
        }
        if turn.turn_no == len(scenario.turns):
            row["finalDialogue"] = generation(
                "FINAL_DIALOGUE",
                turn.turn_no,
                payload={
                    "schemaVersion": "final-chapter-dialogue-v1",
                    "requiredCharacterAct": scenario.expectation.expected_character_act.value,
                    "dialogue": response,
                },
            )
        else:
            assessment = snapshot.reference_assessment_for(
                scenario,
                turn_no=turn.turn_no,
            )
            assessment_payload = execution_module._assessment_payload(assessment)
            row["dialogueGeneration"] = generation(
                "DIALOGUE",
                turn.turn_no,
                payload={
                    "schemaVersion": "character-dialogue-v1",
                    "dialogue": response,
                },
            )
            row["assessment"] = {
                **generation(
                    "ASSESSOR",
                    turn.turn_no,
                    payload=assessment_payload,
                ),
                "value": execution_module._assessment_value(assessment),
            }
        rows_list.append(row)
    rows = tuple(rows_list)
    messages = [
        message.as_dict()
        for turn, response in zip(scenario.turns, responses, strict=True)
        for message in (
            ChatMessage(ChatRole.USER, turn.user_message),
            ChatMessage(ChatRole.ASSISTANT, response),
        )
    ]
    settlement = SimpleNamespace(
        outcome=scenario.expectation.outcome,
        required_character_act=scenario.expectation.expected_character_act,
        reason_codes=scenario.expectation.expected_settlement_reason_codes,
    )
    settlement_payload = {
        "outcome": settlement.outcome.value,
        "requiredCharacterAct": settlement.required_character_act.value,
        "reasonCodes": list(settlement.reason_codes),
    }
    rows[-1]["settlement"] = deepcopy(settlement_payload)
    terminal_snapshot = SimpleNamespace(
        dialogue_turns=tuple(
            SimpleNamespace(
                turn_no=turn.turn_no,
                user_message=turn.user_message,
                character_dialogue=responses[index],
            )
            for index, turn in enumerate(scenario.turns[:-1])
        ),
        final_proposal=SimpleNamespace(
            turn_no=scenario.turns[-1].turn_no,
            user_message=scenario.turns[-1].user_message,
        ),
        final_character_dialogue=responses[-1],
        settlement=settlement,
    )
    evaluation = {
        "goldenStatus": golden_status,
        "terminalRouteMatch": route_match,
        "outcomeMatch": outcome_match,
        "characterActMatch": character_act_match,
        "expectedTerminalTurn": len(scenario.turns),
        "actualTerminalTurn": len(scenario.turns),
        "expectedOutcome": scenario.expectation.outcome.value,
        "actualOutcome": scenario.expectation.outcome.value,
        "expectedCharacterAct": scenario.expectation.expected_character_act.value,
        "actualCharacterAct": scenario.expectation.expected_character_act.value,
        "actualSettlementReasonCodes": list(scenario.expectation.expected_settlement_reason_codes),
    }
    outcome = SplitChapterLiveEvaluationOutcome(
        output_directory=output_directory,
        run_config={
            "runId": run_id,
            "dataset": {
                "id": snapshot.manifest.dataset_id,
                "version": snapshot.manifest.version,
                "manifestHash": snapshot.manifest_hash,
            },
            "scenario": {
                "id": scenario.scenario_id,
                "expectedOutcome": scenario.expectation.outcome.value,
                "terminalTurn": len(scenario.turns),
            },
            "persona": {"revision": scenario.persona_revision},
            "runtime": {
                "relationshipRuleSetVersion": snapshot.manifest.relationship_rule_set_version,
                "assessorVocabulary": snapshot.manifest.assessor_vocabulary,
            },
            "models": {
                role: {
                    "configVersion": config.config_version,
                    "configDigest": config.source_digest,
                    "provider": config.provider,
                    "model": config.model,
                    "reasoningEffort": config.reasoning_effort,
                    "maxOutputTokens": config.max_output_tokens,
                }
                for role, config in model_configs.items()
            },
            "prompts": {"versions": prompt_versions},
        },
        turn_results=rows,
        transcript={
            "runId": run_id,
            "scenarioId": scenario.scenario_id,
            "messages": messages,
        },
        summary={
            "runId": run_id,
            "runStatus": "COMPLETED",
            "goldenStatus": golden_status,
            "datasetId": snapshot.manifest.dataset_id,
            "datasetVersion": snapshot.manifest.version,
            "manifestHash": snapshot.manifest_hash,
            "scenarioId": scenario.scenario_id,
            "expectedOutcome": scenario.expectation.outcome.value,
            "actualOutcome": scenario.expectation.outcome.value,
            "requiredCharacterAct": scenario.expectation.expected_character_act.value,
            "goldenEvaluation": evaluation,
            "settlement": deepcopy(settlement_payload),
        },
        terminal_snapshot=terminal_snapshot,
    )
    canonical, _canonical_frame = execution_module._canonical_generator_prompt_hashes(
        snapshot=snapshot,
        scenario=scenario,
        outcome=outcome,
        project_root=PROJECT_ROOT,
        configs=model_configs,
    )
    for index, row in enumerate(outcome.turn_results):
        turn_no = scenario.turns[index].turn_no
        artifacts = (
            (("FINAL_DIALOGUE", row["finalDialogue"]),)
            if index == len(outcome.turn_results) - 1
            else (
                ("DIALOGUE", row["dialogueGeneration"]),
                ("ASSESSOR", row["assessment"]),
            )
        )
        for role, artifact in artifacts:
            prompt_hash = canonical[(turn_no, role)][0]
            artifact["promptHash"] = prompt_hash
            artifact["attemptPromptHashes"] = [prompt_hash]
    return outcome


def _judge_config():
    return LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(JUDGE_CONFIG_VERSION)


def test_live_score_binds_identity_turns_responses_context_and_judgments(
    tmp_path: Path,
    challenge_snapshot,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    responses = _responses(scenario)
    payloads, expected_context_digests = _judge_payloads(challenge_snapshot, scenario, responses)
    config = _judge_config()
    client = _IdentityStubJudge(
        payloads,
        provider=config.provider,
        model=JUDGE_SNAPSHOT_MODEL,
    )
    outcome = _live_outcome(tmp_path, challenge_snapshot, scenario, responses)

    scored = score_causal_challenge_live_outcome(
        snapshot=challenge_snapshot,
        scenario=scenario,
        repetition=1,
        outcome=outcome,
        judge_client=client,
        judge_model_config_version=config.config_version,
        project_root=PROJECT_ROOT,
    )

    assert scored.result.turn_responses == tuple(
        (turn.turn_no, response) for turn, response in zip(scenario.turns, responses, strict=True)
    )
    assert scored.result.turn_context_digests == tuple(
        (turn.turn_no, digest)
        for turn, digest in zip(scenario.turns, expected_context_digests, strict=True)
    )
    assert tuple(run.judgment.response_digest for run in scored.judge_runs) == tuple(
        response_digest(response) for response in responses
    )
    assert tuple(run.judgment.context_digest for run in scored.judge_runs) == (
        expected_context_digests
    )
    assert all(
        dict(request.metadata)["contextDigest"] == expected_context_digests[index]
        for index, request in enumerate(client.requests)
    )
    third_input = json.loads(client.requests[2].messages[1].content)
    current_history = next(
        source
        for source in third_input["canonicalSources"]
        if source["sourceId"] == "current-session-history:through-t2"
    )
    assert responses[0] in current_history["text"]
    assert responses[1] in current_history["text"]

    artifact = json.loads((outcome.output_directory / "response-contract-scores.json").read_text())
    assert artifact["schemaVersion"] == "causal-challenge-atomic-scores-v2"
    assert artifact["judgeAttempts"][0]["responseDigest"] == response_digest(responses[0])
    assert "unsupportedClaims" not in artifact["contractScore"]["turns"][0]["judgment"]
    assert artifact["judgeAttempts"][0]["contextDigest"] == expected_context_digests[0]
    assert artifact["judgeAttempts"][0]["completions"][0]["responseId"] == "judge-stub-1"
    assert artifact["judgeAttempts"][0]["completions"][0]["structuredPayload"] == payloads[0]


def test_live_score_accepts_only_explicitly_allowlisted_provider_snapshots(
    tmp_path: Path,
    challenge_snapshot,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    responses = _responses(scenario)
    payloads, _ = _judge_payloads(challenge_snapshot, scenario, responses)
    config = _judge_config()
    outcome = _live_outcome(tmp_path, challenge_snapshot, scenario, responses)
    for row in outcome.turn_results:
        artifacts = (
            (row.get("finalDialogue"),)
            if row.get("finalDialogue") is not None
            else (row.get("dialogueGeneration"), row.get("assessment"))
        )
        for artifact in artifacts:
            artifact["model"] = "gemini-3.6-flash-2026-07-21"
            for attempt in artifact["completionAttempts"]:
                attempt["model"] = "gemini-3.6-flash-2026-07-21"
    client = _IdentityStubJudge(
        payloads,
        provider=config.provider,
        model=JUDGE_SNAPSHOT_MODEL,
    )

    scored = score_causal_challenge_live_outcome(
        snapshot=challenge_snapshot,
        scenario=scenario,
        repetition=1,
        outcome=outcome,
        judge_client=client,
        judge_model_config_version=config.config_version,
        project_root=PROJECT_ROOT,
    )

    assert scored.result.contract_score is not None
    assert all(
        completion.model == JUDGE_SNAPSHOT_MODEL
        for run in scored.judge_runs
        for completion in run.completions
    )


def test_live_score_rejects_mutable_provider_aliases_even_when_policy_lists_them(
    tmp_path: Path,
    challenge_snapshot,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    responses = _responses(scenario)
    payloads, _ = _judge_payloads(challenge_snapshot, scenario, responses)
    config = _judge_config()
    outcome = _live_outcome(tmp_path, challenge_snapshot, scenario, responses)
    client = _IdentityStubJudge(
        payloads,
        provider=config.provider,
        model=config.model,
    )

    with pytest.raises(ValueError, match="immutable resolved model snapshot"):
        score_causal_challenge_live_outcome(
            snapshot=challenge_snapshot,
            scenario=scenario,
            repetition=1,
            outcome=outcome,
            judge_client=client,
            judge_model_config_version=config.config_version,
            project_root=PROJECT_ROOT,
        )

    assert len(client.requests) == 1
    assert not (outcome.output_directory / "response-contract-scores.json").exists()


def test_live_score_rejects_generator_mutable_alias_before_judging(
    tmp_path: Path,
    challenge_snapshot,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    responses = _responses(scenario)
    outcome = _live_outcome(tmp_path, challenge_snapshot, scenario, responses)
    artifact = outcome.turn_results[0]["dialogueGeneration"]
    configured_model = outcome.run_config["models"]["DIALOGUE"]["model"]
    artifact["model"] = configured_model
    artifact["completionAttempts"][0]["model"] = configured_model
    client = _IdentityStubJudge([], provider="stub", model="stub")

    with pytest.raises(ResponseContractJudgeError, match="immutable resolved model snapshot"):
        score_causal_challenge_live_outcome(
            snapshot=challenge_snapshot,
            scenario=scenario,
            repetition=1,
            outcome=outcome,
            judge_client=client,
            judge_model_config_version=JUDGE_CONFIG_VERSION,
            project_root=PROJECT_ROOT,
        )

    assert client.requests == []


def test_live_score_rejects_judge_client_with_different_runtime_config(
    tmp_path: Path,
    challenge_snapshot,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    responses = _responses(scenario)
    config = _judge_config()
    client = _IdentityStubJudge(
        [],
        provider=config.provider,
        model=JUDGE_SNAPSHOT_MODEL,
        config=replace(config, temperature=1),
    )
    outcome = _live_outcome(tmp_path, challenge_snapshot, scenario, responses)

    with pytest.raises(ValueError, match="judge client config differs"):
        score_causal_challenge_live_outcome(
            snapshot=challenge_snapshot,
            scenario=scenario,
            repetition=1,
            outcome=outcome,
            judge_client=client,
            judge_model_config_version=config.config_version,
            project_root=PROJECT_ROOT,
        )

    assert client.requests == []


def test_live_score_rejects_unlisted_judge_snapshot_before_atomic_artifact(
    tmp_path: Path,
    challenge_snapshot,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    responses = _responses(scenario)
    payloads, _ = _judge_payloads(challenge_snapshot, scenario, responses)
    config = _judge_config()
    outcome = _live_outcome(tmp_path, challenge_snapshot, scenario, responses)
    client = _IdentityStubJudge(
        payloads,
        provider=config.provider,
        model="gpt-5.6-luna-2099-01-01",
    )

    with pytest.raises(ValueError, match="outside identity policy"):
        score_causal_challenge_live_outcome(
            snapshot=challenge_snapshot,
            scenario=scenario,
            repetition=1,
            outcome=outcome,
            judge_client=client,
            judge_model_config_version=config.config_version,
            project_root=PROJECT_ROOT,
        )

    assert not (outcome.output_directory / "response-contract-scores.json").exists()


@pytest.mark.parametrize(
    ("tamper", "match"),
    [
        ("summary_identity", "identity differs"),
        ("run_prompt", "prompt pins differ"),
        ("compiled_prompt", "compiled prompt differs"),
        ("compiled_prompt_hash", "compiled prompt hash differs"),
        ("compiled_model_config", "compiled prompt differs"),
        ("completion_provider", "completion provider differs"),
        ("completion_model", "outside the identity allowlist"),
        ("turn_coverage", "turn coverage differs"),
        ("authored_user", "user message differs"),
        ("response_contract", "response contract differs"),
        ("transcript_response", "transcript differs"),
        ("terminal_response", "terminal snapshot differs"),
    ],
)
def test_live_score_rejects_unbound_live_evidence_before_judging(
    tmp_path: Path,
    challenge_snapshot,
    tamper: str,
    match: str,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    responses = _responses(scenario)
    outcome = _live_outcome(tmp_path / tamper, challenge_snapshot, scenario, responses)
    if tamper == "summary_identity":
        outcome.summary["manifestHash"] = "0" * 64
    elif tamper == "run_prompt":
        outcome.run_config["prompts"]["versions"]["DIALOGUE"] = "wrong-prompt-v1"
    elif tamper == "compiled_prompt":
        outcome.turn_results[0]["dialogueGeneration"]["promptVersion"] = "wrong-prompt-v1"
    elif tamper == "compiled_prompt_hash":
        outcome.turn_results[0]["dialogueGeneration"]["promptHash"] = "0" * 64
        outcome.turn_results[0]["dialogueGeneration"]["attemptPromptHashes"][0] = "0" * 64
    elif tamper == "compiled_model_config":
        outcome.turn_results[0]["dialogueGeneration"]["modelConfigVersion"] = (
            "wrong-model-config-v1"
        )
    elif tamper == "completion_provider":
        outcome.turn_results[0]["dialogueGeneration"]["completionAttempts"][0]["provider"] = (
            "wrong-provider"
        )
    elif tamper == "completion_model":
        outcome.turn_results[0]["dialogueGeneration"]["completionAttempts"][0]["model"] = (
            "wrong-model-snapshot"
        )
    elif tamper == "turn_coverage":
        outcome = replace(outcome, turn_results=outcome.turn_results[:-1])
    elif tamper == "authored_user":
        outcome.turn_results[0]["userMessage"] = "바뀐 사용자 발화"
    elif tamper == "response_contract":
        outcome.turn_results[0]["responseContractDigest"] = "0" * 64
    elif tamper == "transcript_response":
        outcome.transcript["messages"][1]["content"] = "바뀐 transcript 응답"
    elif tamper == "terminal_response":
        outcome.terminal_snapshot.dialogue_turns[0].character_dialogue = "바뀐 snapshot 응답"
    client = _IdentityStubJudge([], provider="stub", model="stub")

    with pytest.raises(ResponseContractJudgeError, match=match):
        score_causal_challenge_live_outcome(
            snapshot=challenge_snapshot,
            scenario=scenario,
            repetition=1,
            outcome=outcome,
            judge_client=client,
            judge_model_config_version=JUDGE_CONFIG_VERSION,
            project_root=PROJECT_ROOT,
        )

    assert client.requests == []


def test_live_score_rejects_successful_generator_payload_that_differs_from_row(
    tmp_path: Path,
    challenge_snapshot,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    outcome = _live_outcome(
        tmp_path,
        challenge_snapshot,
        scenario,
        _responses(scenario),
    )
    outcome.turn_results[0]["dialogueGeneration"]["attemptPayloads"][-1]["dialogue"] = (
        "그 이야기도 흥미롭네요."
    )
    client = _IdentityStubJudge([], provider="stub", model="stub")

    with pytest.raises(ResponseContractJudgeError, match="successful payload"):
        score_causal_challenge_live_outcome(
            snapshot=challenge_snapshot,
            scenario=scenario,
            repetition=1,
            outcome=outcome,
            judge_client=client,
            judge_model_config_version=JUDGE_CONFIG_VERSION,
            project_root=PROJECT_ROOT,
        )

    assert client.requests == []


def test_live_score_rejects_fabricated_terminal_settlement_after_payload_replay(
    tmp_path: Path,
    challenge_snapshot,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    outcome = _live_outcome(
        tmp_path,
        challenge_snapshot,
        scenario,
        _responses(scenario),
    )
    outcome.terminal_snapshot.settlement.reason_codes = ("FABRICATED_REASON",)
    outcome.turn_results[-1]["settlement"]["reasonCodes"] = ["FABRICATED_REASON"]
    outcome.summary["settlement"]["reasonCodes"] = ["FABRICATED_REASON"]
    outcome.summary["goldenEvaluation"]["actualSettlementReasonCodes"] = ["FABRICATED_REASON"]
    client = _IdentityStubJudge([], provider="stub", model="stub")

    with pytest.raises(ResponseContractJudgeError, match="exact reason codes"):
        score_causal_challenge_live_outcome(
            snapshot=challenge_snapshot,
            scenario=scenario,
            repetition=1,
            outcome=outcome,
            judge_client=client,
            judge_model_config_version=JUDGE_CONFIG_VERSION,
            project_root=PROJECT_ROOT,
        )

    assert client.requests == []


def test_live_score_rejects_tampered_repair_prompt_hash(
    tmp_path: Path,
    challenge_snapshot,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    outcome = _live_outcome(
        tmp_path,
        challenge_snapshot,
        scenario,
        _responses(scenario),
    )
    artifact = outcome.turn_results[0]["dialogueGeneration"]
    valid_payload = deepcopy(artifact["attemptPayloads"][0])
    invalid_payload = {**valid_payload, "dialogue": ""}
    with pytest.raises(SplitOutputValidationError) as invalid:
        CharacterDialogueValidator(RelationshipRuleSet.bootstrap()).validate(
            invalid_payload,
            forbid_final_proposal=True,
        )
    details = [
        {"code": issue.code, "path": issue.path, "message": issue.message}
        for issue in invalid.value.issues
    ]
    successful_attempt = deepcopy(artifact["completionAttempts"][0])
    successful_attempt["attemptNo"] = 2
    artifact.update(
        {
            "attemptCount": 2,
            "repaired": True,
            "attemptPromptHashes": [artifact["promptHash"], "0" * 64],
            "attemptValidationCodes": [[item["code"] for item in details], []],
            "attemptValidationDetails": [details, []],
            "attemptPayloads": [invalid_payload, valid_payload],
            "completionAttempts": [
                {
                    **artifact["completionAttempts"][0],
                    "attemptNo": 1,
                    "responseId": "invalid-attempt",
                },
                successful_attempt,
            ],
        }
    )
    client = _IdentityStubJudge([], provider="stub", model="stub")

    with pytest.raises(ResponseContractJudgeError, match="repair prompt differs"):
        score_causal_challenge_live_outcome(
            snapshot=challenge_snapshot,
            scenario=scenario,
            repetition=1,
            outcome=outcome,
            judge_client=client,
            judge_model_config_version=JUDGE_CONFIG_VERSION,
            project_root=PROJECT_ROOT,
        )

    assert client.requests == []


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        ("r5_context", "exact arm generation context"),
        ("contract", "contract differs"),
        ("assets", "assets differ"),
        ("client_config", "DIALOGUE client config differs"),
    ],
)
def test_generator_pipeline_preflight_rejects_wrong_pipeline_before_provider_call(
    challenge_snapshot,
    mutation: str,
    match: str,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    arm = build_causal_challenge_arm_runtime_context(
        snapshot=challenge_snapshot,
        scenario=scenario,
        project_root=PROJECT_ROOT,
    )
    assets = load_chapter_assets(
        scenario.chapter_id,
        directory=PROJECT_ROOT / "data" / "chapters",
    )
    contract = first_meeting_contract(assets=assets)
    configs = execution_module._resolve_generator_model_configs(
        snapshot=challenge_snapshot,
        chapter_id=scenario.chapter_id,
        project_root=PROJECT_ROOT,
    )
    clients = {role: _ConfiguredNoCallClient(config) for role, config in configs.items()}
    pipeline_contract = (
        replace(contract, metric_catalog_version="wrong-metric-catalog")
        if mutation == "contract"
        else contract
    )
    pipeline_assets = (
        replace(assets, scene_facts=(*assets.scene_facts, "unpinned fact"))
        if mutation == "assets"
        else assets
    )
    if mutation == "client_config":
        clients["DIALOGUE"] = _ConfiguredNoCallClient(
            replace(configs["DIALOGUE"], model="wrong-generator-model")
        )
    pipeline = model_pipeline(
        dialogue_client=clients["DIALOGUE"],
        assessor_client=clients["ASSESSOR"],
        final_dialogue_client=clients["FINAL_DIALOGUE"],
        contract=pipeline_contract,
        assets=pipeline_assets,
        r5_context=(
            replace(arm.r5_generation_context)
            if mutation == "r5_context"
            else arm.r5_generation_context
        ),
        # Pin to the dataset's own frozen vocabulary rather than whatever the live
        # content pointer currently serves as its default — "the exact pinned
        # pipeline" means pinned to `challenge_snapshot.manifest`, not to whichever
        # revision happens to be ACTIVE right now. The real CLI factory
        # (`evaluation/cli.py` `_run_causal_challenge` pipeline_factory) does not pin
        # the vocabulary yet — see
        # `docs/evaluations/assessor-vocab-13-promotion-20260816.md` §5 (re-pin 사이클);
        # this fixture pins to the manifest so the preflight guard itself stays covered.
        prompt_compiler=split_compiler(
            ARCHIVED_HAN_QUEST_REVISION,
            scenario.chapter_id,
            assessor_vocabulary=challenge_snapshot.manifest.assessor_vocabulary,
        ),
    )

    with pytest.raises(ValueError, match=match):
        execution_module._validate_generator_pipeline(
            snapshot=challenge_snapshot,
            scenario=scenario,
            arm_context=arm,
            pipeline=pipeline,
            model_configs=configs,
            project_root=PROJECT_ROOT,
        )

    assert all(client.requests == [] for client in clients.values())


def test_generator_pipeline_preflight_accepts_the_exact_pinned_pipeline(
    challenge_snapshot,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    arm = build_causal_challenge_arm_runtime_context(
        snapshot=challenge_snapshot,
        scenario=scenario,
        project_root=PROJECT_ROOT,
    )
    assets = load_chapter_assets(
        scenario.chapter_id,
        directory=PROJECT_ROOT / "data" / "chapters",
    )
    configs = execution_module._resolve_generator_model_configs(
        snapshot=challenge_snapshot,
        chapter_id=scenario.chapter_id,
        project_root=PROJECT_ROOT,
    )
    clients = {role: _ConfiguredNoCallClient(config) for role, config in configs.items()}
    pipeline = model_pipeline(
        dialogue_client=clients["DIALOGUE"],
        assessor_client=clients["ASSESSOR"],
        final_dialogue_client=clients["FINAL_DIALOGUE"],
        contract=first_meeting_contract(assets=assets),
        assets=assets,
        r5_context=arm.r5_generation_context,
        # Pin to the dataset's own frozen vocabulary rather than whatever the live
        # content pointer currently serves as its default — "the exact pinned
        # pipeline" means pinned to `challenge_snapshot.manifest`, not to whichever
        # revision happens to be ACTIVE right now. The real CLI factory
        # (`evaluation/cli.py` `_run_causal_challenge` pipeline_factory) does not pin
        # the vocabulary yet — see
        # `docs/evaluations/assessor-vocab-13-promotion-20260816.md` §5 (re-pin 사이클);
        # this fixture pins to the manifest so the preflight guard itself stays covered.
        prompt_compiler=split_compiler(
            ARCHIVED_HAN_QUEST_REVISION,
            scenario.chapter_id,
            assessor_vocabulary=challenge_snapshot.manifest.assessor_vocabulary,
        ),
    )

    execution_module._validate_generator_pipeline(
        snapshot=challenge_snapshot,
        scenario=scenario,
        arm_context=arm,
        pipeline=pipeline,
        model_configs=configs,
        project_root=PROJECT_ROOT,
    )

    assert all(client.requests == [] for client in clients.values())


@pytest.mark.parametrize("digest_field", ["responseDigest", "contextDigest"])
def test_live_score_rejects_judgment_for_another_response_or_context(
    tmp_path: Path,
    challenge_snapshot,
    digest_field: str,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    responses = _responses(scenario)
    payloads, _ = _judge_payloads(challenge_snapshot, scenario, responses)
    invalid = deepcopy(payloads[0])
    invalid[digest_field] = "0" * 64
    config = _judge_config()
    client = _IdentityStubJudge(
        [invalid, invalid],
        provider=config.provider,
        model=JUDGE_SNAPSHOT_MODEL,
    )
    outcome = _live_outcome(tmp_path, challenge_snapshot, scenario, responses)

    with pytest.raises(ResponseContractJudgeError, match="remained invalid"):
        score_causal_challenge_live_outcome(
            snapshot=challenge_snapshot,
            scenario=scenario,
            repetition=1,
            outcome=outcome,
            judge_client=client,
            judge_model_config_version=config.config_version,
            project_root=PROJECT_ROOT,
        )

    assert len(client.requests) == 2
    assert not (outcome.output_directory / "response-contract-scores.json").exists()


@pytest.mark.parametrize(
    ("tamper", "match"),
    [
        ("prompt_version", "compiled prompt differs"),
        ("model_config", "compiled prompt differs"),
        ("provider", "completion provider differs"),
        ("model", "outside the identity allowlist"),
    ],
)
def test_execution_classifies_generator_identity_drift_as_infrastructure_incomplete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    challenge_snapshot,
    tamper: str,
    match: str,
) -> None:
    scenario = challenge_snapshot.scenario_map()["cc_ch1_route_surface_01a"]
    responses = _responses(scenario)
    outcome = _live_outcome(tmp_path / tamper, challenge_snapshot, scenario, responses)
    artifact = outcome.turn_results[0]["dialogueGeneration"]
    if tamper == "prompt_version":
        artifact["promptVersion"] = "wrong-prompt-v1"
    elif tamper == "model_config":
        artifact["modelConfigVersion"] = "wrong-model-config-v1"
    else:
        artifact["completionAttempts"][0][tamper] = f"wrong-{tamper}"

    class SuccessfulRunner:
        def __init__(self, **_: object) -> None:
            pass

        def run(self, _request):
            return outcome

    monkeypatch.setattr(
        execution_module,
        "CAUSAL_CHALLENGE_RUNNERS",
        {scenario.chapter_id: SuccessfulRunner},
    )
    monkeypatch.setattr(
        execution_module,
        "_validate_generator_pipeline",
        lambda **_: None,
    )
    config = _judge_config()

    execution = execute_causal_challenge_suite(
        snapshot=challenge_snapshot,
        project_root=PROJECT_ROOT,
        output_directory=tmp_path / f"execution-{tamper}",
        pipeline_factory=lambda _scenario, arm: SimpleNamespace(
            r5_context=arm.r5_generation_context
        ),
        judge_client=_IdentityStubJudge([], provider=config.provider, model=JUDGE_SNAPSHOT_MODEL),
        judge_model_config_version=config.config_version,
        judge_model_config_digest=config.source_digest,
        scenario_ids=tuple(
            item.scenario_id for item in challenge_snapshot.family_map()["ch1_route_surface_01"]
        ),
    )

    matching = next(
        result for result in execution.results if result.scenario_id == scenario.scenario_id
    )
    assert matching.infrastructure_error is not None
    assert match in matching.infrastructure_error
    assert execution.report.status.value == "INCOMPLETE"


def _install_fake_runner(monkeypatch: pytest.MonkeyPatch, failure: Exception) -> None:
    class FailingRunner:
        def __init__(self, **_: object) -> None:
            pass

        def run(self, _request):
            raise failure

    monkeypatch.setattr(
        execution_module,
        "CAUSAL_CHALLENGE_RUNNERS",
        {
            "FIRST_MEETING_CAFE": FailingRunner,
            "FIRST_DATE_MUSICAL": FailingRunner,
            "SOME_DATE_YAJANG": FailingRunner,
        },
    )
    monkeypatch.setattr(
        execution_module,
        "_validate_generator_pipeline",
        lambda **_: None,
    )


def _install_successful_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    class SuccessfulRunner:
        def __init__(self, *, snapshot, output_directory, **_: object) -> None:
            self._snapshot = snapshot
            self._output_directory = output_directory

        def run(self, request):
            scenario = self._snapshot.scenario_map()[request.scenario_id]
            return _live_outcome(
                self._output_directory.parent,
                self._snapshot,
                scenario,
                _responses(scenario),
            )

    monkeypatch.setattr(
        execution_module,
        "CAUSAL_CHALLENGE_RUNNERS",
        {
            "FIRST_MEETING_CAFE": SuccessfulRunner,
            "FIRST_DATE_MUSICAL": SuccessfulRunner,
            "SOME_DATE_YAJANG": SuccessfulRunner,
        },
    )
    monkeypatch.setattr(
        execution_module,
        "_validate_generator_pipeline",
        lambda **_: None,
    )


def test_completed_subset_manifest_records_pinned_and_observed_judge_identity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    challenge_snapshot,
) -> None:
    family = challenge_snapshot.family_map()["ch1_route_surface_01"]
    scenarios = tuple(sorted(family, key=lambda item: item.scenario_id))
    payloads = [
        payload
        for scenario in scenarios
        for payload in _judge_payloads(
            challenge_snapshot,
            scenario,
            _responses(scenario),
        )[0]
    ]
    config = _judge_config()
    client = _IdentityStubJudge(
        payloads,
        provider=config.provider,
        model=JUDGE_SNAPSHOT_MODEL,
    )
    _install_successful_runner(monkeypatch)

    execution = execute_causal_challenge_suite(
        snapshot=challenge_snapshot,
        project_root=PROJECT_ROOT,
        output_directory=tmp_path / "completed-subset",
        pipeline_factory=lambda _scenario, arm: SimpleNamespace(
            r5_context=arm.r5_generation_context
        ),
        judge_client=client,
        judge_model_config_version=config.config_version,
        judge_model_config_digest=config.source_digest,
        scenario_ids=tuple(scenario.scenario_id for scenario in scenarios),
    )

    manifest = json.loads((execution.output_directory / "execution-manifest.json").read_text())
    definition = load_response_contract_judge_definition()
    identity_policy = load_completion_model_identity_policy()
    judge_binding = identity_policy.binding_for(config)
    assert manifest["isFullSuite"] is False
    assert manifest["releaseEligible"] is False
    assert manifest["judge"] == {
        "evaluatorName": definition.name,
        "evaluatorDigest": definition.source_digest,
        "modelConfigVersion": config.config_version,
        "modelConfigDigest": config.source_digest,
        "configuredProvider": config.provider,
        "configuredModel": config.model,
        "configuredTemperature": None,
        "mutableConfiguredModelAliasAllowed": False,
        "judgmentSchemaVersion": definition.output_schema_version,
        "maximumAttempts": definition.maximum_attempts,
        "allowedCompletionIdentities": [
            {"provider": provider, "model": model}
            for provider, model in judge_binding.allowed_completion_identities
            if model != judge_binding.configured_model
        ],
        "observedCompletionIdentities": [
            {"provider": config.provider, "model": JUDGE_SNAPSHOT_MODEL}
        ],
        "completedAtomicJudgmentCount": sum(len(scenario.turns) for scenario in scenarios),
    }
    policy_manifest = manifest["completionModelIdentityPolicy"]
    assert policy_manifest["schemaVersion"] == identity_policy.schema_version
    assert policy_manifest["policyName"] == identity_policy.name
    assert policy_manifest["policyDigest"] == identity_policy.source_digest
    assert {binding["modelConfigVersion"] for binding in policy_manifest["bindings"]} == {
        "dialogue-gemini-3-6-flash-minimal-v1",
        "assessor-gemini-3-6-flash-low-v1",
        "final-dialogue-gemini-3-6-flash-minimal-v1",
        config.config_version,
    }
    assert execution.judge_evaluator_digest == definition.source_digest
    assert execution.completion_model_policy_digest == identity_policy.source_digest
    assert len(execution.completed_runs) == 3
    assert len(client.requests) == sum(len(scenario.turns) for scenario in scenarios)
    assert all(request.model_config_version == config.config_version for request in client.requests)


def test_completed_execution_rejects_a_judge_provider_outside_the_pinned_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    challenge_snapshot,
) -> None:
    family = challenge_snapshot.family_map()["ch1_route_surface_01"]
    scenarios = tuple(sorted(family, key=lambda item: item.scenario_id))
    payloads = [
        payload
        for scenario in scenarios
        for payload in _judge_payloads(
            challenge_snapshot,
            scenario,
            _responses(scenario),
        )[0]
    ]
    config = _judge_config()
    client = _IdentityStubJudge(
        payloads,
        provider="unconfigured-provider",
        model=JUDGE_SNAPSHOT_MODEL,
    )
    _install_successful_runner(monkeypatch)
    output = tmp_path / "provider-mismatch"

    with pytest.raises(ValueError, match="outside identity policy"):
        execute_causal_challenge_suite(
            snapshot=challenge_snapshot,
            project_root=PROJECT_ROOT,
            output_directory=output,
            pipeline_factory=lambda _scenario, arm: SimpleNamespace(
                r5_context=arm.r5_generation_context
            ),
            judge_client=client,
            judge_model_config_version=config.config_version,
            judge_model_config_digest=config.source_digest,
            scenario_ids=tuple(scenario.scenario_id for scenario in scenarios),
        )

    assert not (output / "execution-manifest.json").exists()


def test_completed_execution_rejects_a_judge_model_outside_the_pinned_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    challenge_snapshot,
) -> None:
    family = challenge_snapshot.family_map()["ch1_route_surface_01"]
    scenarios = tuple(sorted(family, key=lambda item: item.scenario_id))
    payloads = [
        payload
        for scenario in scenarios
        for payload in _judge_payloads(
            challenge_snapshot,
            scenario,
            _responses(scenario),
        )[0]
    ]
    config = _judge_config()
    client = _IdentityStubJudge(
        payloads,
        provider=config.provider,
        model=f"{config.model}-unexpected-snapshot",
    )
    _install_successful_runner(monkeypatch)
    output = tmp_path / "judge-model-mismatch"

    with pytest.raises(ValueError, match="outside identity policy"):
        execute_causal_challenge_suite(
            snapshot=challenge_snapshot,
            project_root=PROJECT_ROOT,
            output_directory=output,
            pipeline_factory=lambda _scenario, arm: SimpleNamespace(
                r5_context=arm.r5_generation_context
            ),
            judge_client=client,
            judge_model_config_version=config.config_version,
            judge_model_config_digest=config.source_digest,
            scenario_ids=tuple(scenario.scenario_id for scenario in scenarios),
        )

    assert not (output / "execution-manifest.json").exists()


@pytest.mark.parametrize(
    ("failure", "expected_status", "expected_coverage", "failure_field"),
    [
        (
            SplitOutputInvalidAfterRepair(
                operation_name="generate-dialogue",
                first_codes=("BAD_SCHEMA",),
                second_codes=("BAD_SCHEMA",),
            ),
            "FAIL",
            1.0,
            "quality_failure",
        ),
        (AuthorClientError("provider timeout"), "INCOMPLETE", 0.0, "infrastructure_error"),
    ],
)
def test_subset_execution_keeps_quality_and_infrastructure_failure_semantics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    challenge_snapshot,
    failure: Exception,
    expected_status: str,
    expected_coverage: float,
    failure_field: str,
) -> None:
    family = challenge_snapshot.family_map()["ch1_route_surface_01"]
    scenario_ids = tuple(scenario.scenario_id for scenario in family)
    _install_fake_runner(monkeypatch, failure)
    config = _judge_config()

    execution = execute_causal_challenge_suite(
        snapshot=challenge_snapshot,
        project_root=PROJECT_ROOT,
        output_directory=tmp_path / failure_field,
        pipeline_factory=lambda _scenario, arm: SimpleNamespace(
            r5_context=arm.r5_generation_context
        ),
        judge_client=_IdentityStubJudge([], provider=config.provider, model=JUDGE_SNAPSHOT_MODEL),
        judge_model_config_version=config.config_version,
        judge_model_config_digest=config.source_digest,
        scenario_ids=scenario_ids,
    )

    assert execution.report.is_full_suite is False
    assert execution.report.status.value == expected_status
    assert execution.report.evaluation_coverage == expected_coverage
    assert all(getattr(result, failure_field) for result in execution.results)
    other_field = (
        "infrastructure_error" if failure_field == "quality_failure" else "quality_failure"
    )
    assert all(getattr(result, other_field) is None for result in execution.results)

    manifest = json.loads((execution.output_directory / "execution-manifest.json").read_text())
    definition = load_response_contract_judge_definition()
    judge_binding = load_completion_model_identity_policy().binding_for(config)
    assert manifest["isFullSuite"] is False
    assert manifest["releaseEligible"] is False
    assert manifest["judge"] == {
        "evaluatorName": definition.name,
        "evaluatorDigest": definition.source_digest,
        "modelConfigVersion": config.config_version,
        "modelConfigDigest": config.source_digest,
        "configuredProvider": config.provider,
        "configuredModel": config.model,
        "configuredTemperature": None,
        "mutableConfiguredModelAliasAllowed": False,
        "judgmentSchemaVersion": definition.output_schema_version,
        "maximumAttempts": definition.maximum_attempts,
        "allowedCompletionIdentities": [
            {"provider": provider, "model": model}
            for provider, model in judge_binding.allowed_completion_identities
            if model != judge_binding.configured_model
        ],
        "observedCompletionIdentities": [],
        "completedAtomicJudgmentCount": 0,
    }


def test_execution_rejects_an_unpinned_declared_judge_digest_before_writing(
    tmp_path: Path,
    challenge_snapshot,
) -> None:
    output = tmp_path / "must-not-exist"

    with pytest.raises(ValueError, match="differs from the pinned local model config"):
        execute_causal_challenge_suite(
            snapshot=challenge_snapshot,
            project_root=PROJECT_ROOT,
            output_directory=output,
            pipeline_factory=lambda _scenario, _arm: pytest.fail("must not execute"),
            judge_client=_IdentityStubJudge([], provider="stub", model="stub"),
            judge_model_config_version=JUDGE_CONFIG_VERSION,
            judge_model_config_digest="0" * 64,
            scenario_ids=tuple(
                scenario.scenario_id
                for scenario in challenge_snapshot.family_map()["ch1_route_surface_01"]
            ),
        )

    assert not output.exists()


def test_execution_requires_default_temperature_from_the_judge_model_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    challenge_snapshot,
) -> None:
    config = _judge_config()
    assert config.temperature is None

    class NonDeterministicRegistry:
        def __init__(self, _directory: Path) -> None:
            pass

        def resolve(self, _version: str):
            return replace(config, temperature=0)

    monkeypatch.setattr(
        execution_module,
        "LocalModelConfigRegistry",
        NonDeterministicRegistry,
    )
    output = tmp_path / "must-not-exist"

    with pytest.raises(ValueError, match="temperature differs from the evaluator model policy"):
        execute_causal_challenge_suite(
            snapshot=challenge_snapshot,
            project_root=PROJECT_ROOT,
            output_directory=output,
            pipeline_factory=lambda _scenario, _arm: pytest.fail("must not execute"),
            judge_client=_IdentityStubJudge([], provider="stub", model="stub"),
            judge_model_config_version=config.config_version,
            judge_model_config_digest=config.source_digest,
            scenario_ids=tuple(
                scenario.scenario_id
                for scenario in challenge_snapshot.family_map()["ch1_route_surface_01"]
            ),
        )

    assert not output.exists()
