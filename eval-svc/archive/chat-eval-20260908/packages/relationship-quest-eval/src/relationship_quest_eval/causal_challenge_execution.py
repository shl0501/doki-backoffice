from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import carryover_policy_for
from relationship_quest_chat.domain.chapter_output_contracts import (
    CharacterDialogueValidator,
    FinalChapterDialogueValidator,
    SplitOutputValidationError,
    TurnAssessmentValidator,
)
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.frame import PromptFrame
from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitPromptCompiler,
    split_repair_messages,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import AuthorClientError, StructuredAuthorClient

from relationship_quest_eval.causal_challenge_live import (
    CAUSAL_CHALLENGE_RUNNERS,
    build_causal_challenge_arm_runtime_context,
)
from relationship_quest_eval.causal_challenge_models import (
    CausalChallengeAssetType,
    CausalChallengeDatasetSnapshot,
    CausalChallengeScenario,
)
from relationship_quest_eval.causal_challenge_report import (
    CausalChallengeReport,
    CausalChallengeRunResult,
    build_causal_challenge_report,
)
from relationship_quest_eval.causal_challenge_sources import (
    build_causal_challenge_scoring_sources,
)
from relationship_quest_eval.completion_model_identity_policy import (
    CompletionModelIdentityBinding,
    CompletionModelIdentityPolicy,
    CompletionModelIdentityPolicyError,
    load_completion_model_identity_policy,
)
from relationship_quest_eval.donor_quest import donor_chapter
from relationship_quest_eval.golden_conversation import response_contract_dict
from relationship_quest_eval.response_contract_judge import (
    ResponseContractJudgeError,
    load_response_contract_judge_definition,
    scoring_context_digest,
)
from relationship_quest_eval.response_contract_scoring import (
    ContractScoringError,
    aggregate_response_contract_scores,
    parse_contract_judgment,
    response_contract_digest,
    response_digest,
    score_response_contract,
)
from relationship_quest_eval.response_contract_worker import (
    ResponseContractJudgeRun,
    judge_response_contract,
)
from relationship_quest_eval.split_chapter_live import (
    EvaluationArmRuntimeContext,
    SplitChapterLiveEvaluationOutcome,
    SplitChapterLiveEvaluationRequest,
)

PipelineFactory = Callable[
    [CausalChallengeScenario, EvaluationArmRuntimeContext],
    ChapterModelPipeline,
]


@dataclass(frozen=True, slots=True)
class ScoredCausalChallengeRun:
    result: CausalChallengeRunResult
    live_outcome: SplitChapterLiveEvaluationOutcome
    judge_runs: tuple[ResponseContractJudgeRun, ...]


@dataclass(frozen=True, slots=True)
class CausalChallengeSuiteExecution:
    report: CausalChallengeReport
    results: tuple[CausalChallengeRunResult, ...]
    completed_runs: tuple[ScoredCausalChallengeRun, ...]
    output_directory: Path
    judge_model_config_digest: str
    judge_evaluator_digest: str
    completion_model_policy_digest: str


_GENERATOR_ROLES = ("DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE")
_CONTRACT_FACTORIES = {
    "FIRST_MEETING_CAFE": first_meeting_contract,
    "FIRST_DATE_MUSICAL": first_date_contract,
    "SOME_DATE_YAJANG": some_date_contract,
}
_FINAL_RESPONSE_CONTEXTS: dict[str, dict[ObjectiveAct, str]] = {
    "FIRST_MEETING_CAFE": {
        ObjectiveAct.ACCEPT_WITH_CONDITION: (
            "제안은 반갑게 받아들이되 작품과 구체적인 일정은 함께 정하도록 선택권을 남긴다."
        ),
        ObjectiveAct.DEFER: (
            "제안을 비난하지 않되 아직 이르다는 뜻을 분명히 하고 약속을 확정하지 않는다."
        ),
        ObjectiveAct.DECLINE: ("불편한 이유를 장황하게 설교하지 않고 이번 제안을 분명히 거절한다."),
    },
    "FIRST_DATE_MUSICAL": {
        ObjectiveAct.ACCEPT: (
            "서로의 마음이 같다는 것을 분명하고 따뜻하게 받아들이고, 과장된 선언 없이 더 "
            "자주 보고 싶다는 뜻을 전한다."
        ),
        ObjectiveAct.DEFER: (
            "확인 발화를 비난하지 않되 아직 서로를 더 알아가야 한다는 뜻을 분명히 하고 "
            "관계를 확정하지 않는다."
        ),
        ObjectiveAct.DECLINE: (
            "정중하지만 분명하게 마음이 같지 않다는 뜻을 전하고 관계 진전을 거절한다."
        ),
    },
    "SOME_DATE_YAJANG": {
        ObjectiveAct.ACCEPT: (
            "고백을 분명하고 따뜻하게 받아들이고, 술기운이나 분위기 탓으로 돌리지 않은 채 "
            "서로 연인이 되자는 뜻을 전한다."
        ),
        ObjectiveAct.DEFER: (
            "고백을 비난하지 않되 지금 바로 관계를 확정하지 않고 더 천천히 확인하자는 뜻을 "
            "분명히 전한다."
        ),
        ObjectiveAct.DECLINE: (
            "정중하지만 분명하게 같은 마음이 아니라는 뜻을 전하고 연인 관계 진전을 거절한다."
        ),
    },
}


def _resolve_generator_model_configs(
    *,
    snapshot: CausalChallengeDatasetSnapshot,
    chapter_id: str,
    project_root: Path,
) -> dict[str, WriterModelConfig]:
    versions = dict(snapshot.runtime_pin_for(chapter_id).model_config_versions)
    if set(versions) != set(_GENERATOR_ROLES):
        raise ValueError("causal challenge generator model pins have invalid role coverage")
    registry = LocalModelConfigRegistry(project_root / "data" / "models")
    configs = {role: registry.resolve(versions[role]) for role in _GENERATOR_ROLES}
    if any(config.config_version != versions[role] for role, config in configs.items()):
        raise ValueError("causal challenge generator model config identity differs from pin")
    return configs


def _load_pinned_chapter_assets(
    *,
    snapshot: CausalChallengeDatasetSnapshot,
    chapter_id: str,
    project_root: Path,
) -> ChapterPromptAssets:
    directory = project_root / "data" / "chapters"
    assets = load_chapter_assets(chapter_id, directory=directory)
    pins = tuple(
        source
        for source in snapshot.manifest.asset_sources
        if source.asset_type is CausalChallengeAssetType.CHAPTER_ASSETS
        and source.revision == assets.chapter_asset_id
    )
    if len(pins) != 1:
        raise ValueError("causal challenge chapter asset has no unique manifest pin")
    matches: list[Path] = []
    for path in sorted(directory.glob("*.json")):
        payload = json.loads(path.read_bytes())
        if isinstance(payload, dict) and payload.get("chapterId") == chapter_id:
            matches.append(path)
    if len(matches) != 1:
        raise ValueError("causal challenge chapter asset file coverage differs")
    actual_digest = hashlib.sha256(matches[0].read_bytes()).hexdigest()
    if actual_digest != pins[0].digest:
        raise ValueError("causal challenge chapter asset digest differs from manifest pin")
    return assets


def _validate_generator_pipeline(
    *,
    snapshot: CausalChallengeDatasetSnapshot,
    scenario: CausalChallengeScenario,
    arm_context: EvaluationArmRuntimeContext,
    pipeline: ChapterModelPipeline,
    model_configs: dict[str, WriterModelConfig],
    project_root: Path,
) -> None:
    """Reject a miswired generator before its first provider call."""

    if not isinstance(pipeline, ChapterModelPipeline):
        raise ValueError("causal challenge pipeline factory returned an unsupported pipeline")
    if pipeline.r5_context is not arm_context.r5_generation_context:
        raise ValueError("causal challenge pipeline must use the exact arm generation context")
    assets = _load_pinned_chapter_assets(
        snapshot=snapshot,
        chapter_id=scenario.chapter_id,
        project_root=project_root,
    )
    expected_contract = _CONTRACT_FACTORIES[scenario.chapter_id](assets=assets)
    if pipeline.contract != expected_contract:
        raise ValueError("causal challenge pipeline contract differs from chapter contract")
    if pipeline.assets != assets:
        raise ValueError("causal challenge pipeline assets differ from pinned chapter assets")
    if pipeline.assessor_vocabulary != snapshot.manifest.assessor_vocabulary:
        raise ValueError("causal challenge assessor prompt vocabulary differs from dataset pin")
    if pipeline.assessment_rule_set_version != snapshot.manifest.relationship_rule_set_version:
        raise ValueError("causal challenge assessment validator rules differ from dataset pin")
    clients = dict(pipeline.role_clients)
    if set(clients) != set(_GENERATOR_ROLES):
        raise ValueError("causal challenge pipeline client role coverage differs")
    for role in _GENERATOR_ROLES:
        actual_config = getattr(clients[role], "config", None)
        if actual_config != model_configs[role]:
            raise ValueError(f"causal challenge {role} client config differs from runtime pin")


def _validate_generator_run_config_and_artifacts(
    *,
    snapshot: CausalChallengeDatasetSnapshot,
    scenario: CausalChallengeScenario,
    outcome: SplitChapterLiveEvaluationOutcome,
    project_root: Path,
    identity_policy: CompletionModelIdentityPolicy,
    allow_mutable_model_alias: bool,
) -> None:
    runtime_pin = snapshot.runtime_pin_for(scenario.chapter_id)
    expected_prompts = dict(runtime_pin.prompt_versions)
    configs = _resolve_generator_model_configs(
        snapshot=snapshot,
        chapter_id=scenario.chapter_id,
        project_root=project_root,
    )
    run_config = outcome.run_config
    prompt_config = run_config.get("prompts") if isinstance(run_config, dict) else None
    actual_prompts = prompt_config.get("versions") if isinstance(prompt_config, dict) else None
    if actual_prompts != expected_prompts:
        raise ResponseContractJudgeError(
            "live causal challenge prompt pins differ from snapshot runtime pins"
        )
    actual_models = run_config.get("models") if isinstance(run_config, dict) else None
    if not isinstance(actual_models, dict) or set(actual_models) != set(_GENERATOR_ROLES):
        raise ResponseContractJudgeError(
            "live causal challenge generator model role coverage differs"
        )
    for role in _GENERATOR_ROLES:
        actual = actual_models.get(role)
        config = configs[role]
        expected = {
            "configVersion": config.config_version,
            "configDigest": config.source_digest,
            "provider": config.provider,
            "model": config.model,
            "reasoningEffort": config.reasoning_effort,
            "maxOutputTokens": config.max_output_tokens,
        }
        if not isinstance(actual, dict) or any(
            actual.get(key) != value for key, value in expected.items()
        ):
            raise ResponseContractJudgeError(
                f"live causal challenge {role} run config differs from local model config"
            )

    rows = tuple(outcome.turn_results)
    expected_prompt_hashes, frame = _canonical_generator_prompt_hashes(
        snapshot=snapshot,
        scenario=scenario,
        outcome=outcome,
        project_root=project_root,
        configs=configs,
    )
    arm_context = build_causal_challenge_arm_runtime_context(
        snapshot=snapshot,
        scenario=scenario,
        project_root=project_root,
    )
    generation_context = arm_context.r5_generation_context
    if generation_context is None:
        raise ResponseContractJudgeError(
            "causal challenge payload binding requires r5 generation context"
        )
    contract = _CONTRACT_FACTORIES[scenario.chapter_id](
        assets=_load_pinned_chapter_assets(
            snapshot=snapshot,
            chapter_id=scenario.chapter_id,
            project_root=project_root,
        )
    )
    parsed_assessments = {}
    for index, row in enumerate(rows):
        turn_no = scenario.turns[index].turn_no
        if index == len(rows) - 1:
            role_artifacts = (("FINAL_DIALOGUE", row.get("finalDialogue")),)
        else:
            role_artifacts = (
                ("DIALOGUE", row.get("dialogueGeneration")),
                ("ASSESSOR", row.get("assessment")),
            )
        for role, artifact in role_artifacts:
            identity_binding = identity_policy.binding_for(configs[role])
            parsed = _validate_generation_artifact(
                artifact=artifact,
                role=role,
                turn_no=turn_no,
                expected_prompt_version=expected_prompts[role],
                expected_config=configs[role],
                expected_prompt_hash=expected_prompt_hashes[(turn_no, role)][0],
                expected_prompt_messages=expected_prompt_hashes[(turn_no, role)][1],
                frame=frame,
                identity_binding=identity_binding,
                allow_mutable_model_alias=allow_mutable_model_alias,
                payload_validator=_generation_payload_validator(
                    role=role,
                    scenario=scenario,
                    row=row,
                    outcome=outcome,
                    contract=contract,
                ),
            )
            if role == "ASSESSOR":
                parsed_assessments[turn_no] = parsed
                if artifact.get("value") != _assessment_value(parsed):
                    raise ResponseContractJudgeError(
                        f"live turn {turn_no} ASSESSOR value differs from successful payload"
                    )

    _validate_assessment_settlement_replay(
        scenario=scenario,
        outcome=outcome,
        contract=contract,
        assets=_load_pinned_chapter_assets(
            snapshot=snapshot,
            chapter_id=scenario.chapter_id,
            project_root=project_root,
        ),
        parsed_assessments=parsed_assessments,
    )


def _validate_generation_artifact(
    *,
    artifact: object,
    role: str,
    turn_no: int,
    expected_prompt_version: str,
    expected_config: WriterModelConfig,
    expected_prompt_hash: str,
    expected_prompt_messages: tuple[ChatMessage, ...],
    frame: PromptFrame,
    identity_binding: CompletionModelIdentityBinding,
    allow_mutable_model_alias: bool,
    payload_validator: Callable[[object], object],
) -> object:
    if not isinstance(artifact, dict):
        raise ResponseContractJudgeError(f"live turn {turn_no} has no {role} generation provenance")
    expected_compiled = {
        "promptVersion": expected_prompt_version,
        "modelConfigVersion": expected_config.config_version,
    }
    if any(artifact.get(key) != value for key, value in expected_compiled.items()):
        raise ResponseContractJudgeError(
            f"live turn {turn_no} {role} compiled prompt differs from runtime pin"
        )
    prompt_hash = artifact.get("promptHash")
    if prompt_hash != expected_prompt_hash:
        raise ResponseContractJudgeError(
            f"live turn {turn_no} {role} compiled prompt hash differs from canonical input"
        )
    attempt_count = artifact.get("attemptCount")
    attempts = artifact.get("completionAttempts")
    prompt_hashes = artifact.get("attemptPromptHashes")
    validation_codes = artifact.get("attemptValidationCodes")
    validation_details = artifact.get("attemptValidationDetails")
    attempt_payloads = artifact.get("attemptPayloads")
    if (
        not isinstance(attempt_count, int)
        or isinstance(attempt_count, bool)
        or attempt_count not in {1, 2}
        or not isinstance(attempts, list)
        or len(attempts) != attempt_count
        or not isinstance(prompt_hashes, list)
        or len(prompt_hashes) != attempt_count
        or prompt_hashes[0] != prompt_hash
        or any(not _is_sha256(value) for value in prompt_hashes)
        or not isinstance(validation_codes, list)
        or len(validation_codes) != attempt_count
        or not isinstance(validation_details, list)
        or len(validation_details) != attempt_count
        or not isinstance(attempt_payloads, list)
        or len(attempt_payloads) != attempt_count
        or any(not isinstance(payload, dict) for payload in attempt_payloads)
        or artifact.get("repaired") is not (attempt_count == 2)
    ):
        raise ResponseContractJudgeError(
            f"live turn {turn_no} {role} generation attempt provenance is invalid"
        )
    if attempt_count == 1:
        if validation_codes != [[]] or validation_details != [[]]:
            raise ResponseContractJudgeError(
                f"live turn {turn_no} {role} successful first attempt has failure details"
            )
    else:
        first_details = validation_details[0]
        if (
            not isinstance(first_details, list)
            or not first_details
            or any(
                not isinstance(detail, dict)
                or set(detail) != {"code", "path", "message"}
                or any(
                    not isinstance(detail[field], str) or not detail[field]
                    for field in ("code", "path", "message")
                )
                for detail in first_details
            )
            or validation_codes[0] != [detail["code"] for detail in first_details]
            or validation_codes[1] != []
            or validation_details[1] != []
        ):
            raise ResponseContractJudgeError(
                f"live turn {turn_no} {role} repair validation provenance is invalid"
            )
        normalized_details = tuple(
            (detail["code"], detail["path"], detail["message"]) for detail in first_details
        )
        try:
            payload_validator(attempt_payloads[0])
        except SplitOutputValidationError as error:
            actual_details = tuple(
                (issue.code, issue.path, issue.message) for issue in error.issues
            )
            if actual_details != normalized_details:
                raise ResponseContractJudgeError(
                    f"live turn {turn_no} {role} repair details differ from validation"
                ) from error
        else:
            raise ResponseContractJudgeError(
                f"live turn {turn_no} {role} repair first payload is valid"
            )
        canonical_repair_hash = _repair_prompt_hash(
            frame=frame,
            base_prompt_messages=expected_prompt_messages,
            invalid_payload=attempt_payloads[0],
            validation_details=normalized_details,
        )
        if prompt_hashes[1] != canonical_repair_hash:
            raise ResponseContractJudgeError(
                f"live turn {turn_no} {role} repair prompt differs from canonical template"
            )
    for attempt_no, attempt in enumerate(attempts, start=1):
        if not isinstance(attempt, dict) or attempt.get("attemptNo") != attempt_no:
            raise ResponseContractJudgeError(
                f"live turn {turn_no} {role} completion attempt ordering is invalid"
            )
        identity_binding.validate_completion(
            provider=attempt.get("provider"),
            model=attempt.get("model"),
            context=f"live turn {turn_no} {role}",
        )
        _validate_immutable_completion_model(
            identity_binding,
            model=attempt.get("model"),
            context=f"live turn {turn_no} {role}",
            allow_mutable_model_alias=allow_mutable_model_alias,
        )
        response_id = attempt.get("responseId")
        if "responseId" not in attempt or (
            response_id is not None
            and (not isinstance(response_id, str) or not response_id.strip())
        ):
            raise ResponseContractJudgeError(
                f"live turn {turn_no} {role} completion response ID is invalid"
            )
    successful = attempts[-1]
    if any(artifact.get(key) != successful.get(key) for key in ("provider", "model", "responseId")):
        raise ResponseContractJudgeError(
            f"live turn {turn_no} {role} successful completion identity differs"
        )
    try:
        parsed = payload_validator(attempt_payloads[-1])
    except (SplitOutputValidationError, ValueError) as error:
        raise ResponseContractJudgeError(
            f"live turn {turn_no} {role} successful payload fails production validation"
        ) from error
    return parsed


def _generation_payload_validator(
    *,
    role: str,
    scenario: CausalChallengeScenario,
    row: dict[str, object],
    outcome: SplitChapterLiveEvaluationOutcome,
    contract,
) -> Callable[[object], object]:
    rules = RelationshipRuleSet.bootstrap()
    if role == "DIALOGUE":
        validator = CharacterDialogueValidator(rules)

        def validate_dialogue(payload: object) -> str:
            dialogue = validator.validate(
                payload,
                forbid_final_proposal=True,
                future_signal_required=contract.dialogue_policy_id != "first-meeting-v1",
            )
            if dialogue != row.get("dialogue"):
                raise ResponseContractJudgeError(
                    f"live turn {row.get('turnNo')} DIALOGUE successful payload differs from row"
                )
            return dialogue

        return validate_dialogue
    if role == "ASSESSOR":
        validator = TurnAssessmentValidator(rules)

        def validate_assessment(payload: object):
            return validator.validate(
                payload,
                user_message=str(row.get("userMessage", "")),
                character_dialogue=str(row.get("dialogue", "")),
            )

        return validate_assessment
    if role == "FINAL_DIALOGUE":
        settlement = outcome.terminal_snapshot.settlement
        if settlement is None or settlement.required_character_act is None:
            raise ResponseContractJudgeError(
                "causal challenge final payload has no deterministic settlement act"
            )
        validator = FinalChapterDialogueValidator(rules)

        def validate_final(payload: object) -> str:
            dialogue = validator.validate(
                payload,
                expected_act=settlement.required_character_act,
            )
            if dialogue != row.get("dialogue"):
                raise ResponseContractJudgeError(
                    f"live turn {row.get('turnNo')} FINAL_DIALOGUE successful payload "
                    "differs from row"
                )
            return dialogue

        return validate_final
    raise ResponseContractJudgeError(f"unsupported causal challenge generator role: {role}")


def _assessment_payload(assessment) -> dict[str, object]:
    return {
        "schemaVersion": assessment.schema_version,
        **_assessment_value(assessment),
    }


def _assessment_value(assessment) -> dict[str, object]:
    return {
        "impacts": [
            {
                "axis": impact.axis.value,
                "direction": impact.direction.value,
                "magnitude": impact.magnitude.value,
                "reasonCode": impact.reason_code,
                "evidence": impact.evidence,
            }
            for impact in assessment.impacts
        ],
        "flagCandidates": sorted(assessment.flag_candidates),
        "blockerCandidates": sorted(assessment.blocker_candidates),
        "topicEventCandidates": [
            {
                "activity": event.activity.value,
                "kind": event.kind.value,
                "actor": event.actor.value,
                "evidence": event.evidence,
                "candidateId": event.candidate_id,
            }
            for event in assessment.topic_event_candidates
        ],
        "meaningful": assessment.meaningful,
    }


def _validate_assessment_settlement_replay(
    *,
    scenario: CausalChallengeScenario,
    outcome: SplitChapterLiveEvaluationOutcome,
    contract,
    assets: ChapterPromptAssets,
    parsed_assessments: dict[int, object],
) -> None:
    """Rebuild terminal truth only from validated provider payloads and authored input."""

    runtime = ChapterRuntime(relationship_rules=RelationshipRuleSet.bootstrap())
    chapter = runtime.start(
        f"execution-replay-{scenario.scenario_id}",
        initial_state=scenario.initial_state,
        contract=contract,
        assets=assets,
    )
    rows = tuple(outcome.turn_results)
    for authored, row in zip(scenario.turns[:-1], rows[:-1], strict=True):
        dialogue = row.get("dialogue")
        assert isinstance(dialogue, str)
        chapter = runtime.commit_dialogue(
            chapter,
            user_message=authored.user_message,
            character_dialogue=dialogue,
        )
        try:
            assessment = parsed_assessments[authored.turn_no]
        except KeyError as error:
            raise ResponseContractJudgeError(
                f"live turn {authored.turn_no} has no replayable assessment"
            ) from error
        chapter = runtime.submit_assessment(
            chapter,
            turn_no=authored.turn_no,
            assessment=assessment,
        )
    terminal = scenario.turns[-1]
    chapter = runtime.begin_final_proposal(
        chapter,
        user_message=terminal.user_message,
        evidence=terminal.user_message,
    )
    chapter = runtime.settle(chapter)
    replay = chapter.settlement
    live = outcome.terminal_snapshot.settlement
    if replay is None or live is None:
        raise ResponseContractJudgeError("causal challenge settlement replay is missing")
    replay_identity = (
        replay.outcome,
        replay.required_character_act,
        tuple(replay.reason_codes),
    )
    live_identity = (
        live.outcome,
        live.required_character_act,
        tuple(live.reason_codes),
    )
    if replay_identity != live_identity:
        raise ResponseContractJudgeError(
            "live settlement outcome, act or exact reason codes differ from assessment replay"
        )


def _repair_prompt_hash(
    *,
    frame: PromptFrame,
    base_prompt_messages: tuple[ChatMessage, ...],
    invalid_payload: object,
    validation_details: tuple[tuple[str, str, str], ...],
) -> str:
    """Reconstruct the exact provider-bound repair prompt from trusted base messages."""

    return hash_messages(
        split_repair_messages(
            frame=frame,
            base_messages=base_prompt_messages,
            invalid_payload=invalid_payload,
            validation_details=validation_details,
        )
    )


def _canonical_generator_prompt_hashes(
    *,
    snapshot: CausalChallengeDatasetSnapshot,
    scenario: CausalChallengeScenario,
    outcome: SplitChapterLiveEvaluationOutcome,
    project_root: Path,
    configs: dict[str, WriterModelConfig],
) -> tuple[dict[tuple[int, str], tuple[str, tuple[ChatMessage, ...]]], PromptFrame]:
    """Independently compile every provider-bound base prompt from trusted inputs."""

    arm_context = build_causal_challenge_arm_runtime_context(
        snapshot=snapshot,
        scenario=scenario,
        project_root=project_root,
    )
    generation_context = arm_context.r5_generation_context
    if generation_context is None:
        raise ResponseContractJudgeError("causal challenge prompt binding requires r5 context")
    assets = _load_pinned_chapter_assets(
        snapshot=snapshot,
        chapter_id=scenario.chapter_id,
        project_root=project_root,
    )
    contract = _CONTRACT_FACTORIES[scenario.chapter_id](assets=assets)
    source = FileContentSource(project_root / "data")
    content = donor_chapter(source, scenario.chapter_id)
    bundle = content.prompt_bundle
    vocabulary = snapshot.manifest.assessor_vocabulary
    if vocabulary != bundle.assessor_vocabulary:
        bundle = replace(bundle, assessor_vocabulary=vocabulary)
    compiler = SplitPromptCompiler(
        assessor_vocabulary=vocabulary,
        assessor_model_config_version=configs["ASSESSOR"].config_version,
        bundle=bundle,
        frame=content.prompt_frame,
        chapter_definition=content.definition,
    )
    rows = tuple(outcome.turn_results)
    responses = tuple(row.get("dialogue") for row in rows)
    if any(not isinstance(response, str) or not response.strip() for response in responses):
        raise ResponseContractJudgeError(
            "live causal challenge cannot bind prompts to blank responses"
        )
    prior = arm_context.prior_chapter_transcripts
    carryover_policy = generation_context.carryover_policy or carryover_policy_for(prior)
    history: tuple[ChatMessage, ...] = ()
    prompts: dict[tuple[int, str], tuple[str, tuple[ChatMessage, ...]]] = {}
    for index, (turn, response) in enumerate(zip(scenario.turns, responses, strict=True)):
        assert isinstance(response, str)
        if index == len(scenario.turns) - 1:
            settlement = outcome.terminal_snapshot.settlement
            if settlement is None or settlement.required_character_act is None:
                raise ResponseContractJudgeError(
                    "causal challenge final prompt has no deterministic settlement"
                )
            final = compiler.compile_final_dialogue(
                persona=generation_context.persona,
                relationship_profile=generation_context.relationship_profile,
                prompt_input=FinalDialoguePromptInput(
                    chapter_key=scenario.chapter_id,
                    scene_key=scenario.scene_key,
                    meeting_context=scenario.meeting_context,
                    history=history,
                    user_proposal=turn.user_message,
                    outcome=settlement.outcome,
                    required_character_act=settlement.required_character_act,
                    response_context=_FINAL_RESPONSE_CONTEXTS[scenario.chapter_id][
                        settlement.required_character_act
                    ],
                    prior_chapter_transcripts=prior,
                ),
                contract=contract,
                assets=assets,
                model_config_version=configs["FINAL_DIALOGUE"].config_version,
                carryover_policy=carryover_policy,
                required_predecessors=generation_context.required_predecessors,
            )
            prompts[(turn.turn_no, "FINAL_DIALOGUE")] = (
                final.prompt_hash,
                final.messages,
            )
            continue

        row = rows[index]
        dialogue_artifact = row.get("dialogueGeneration")
        dialogue = compiler.compile_dialogue(
            persona=generation_context.persona,
            relationship_profile=generation_context.relationship_profile,
            prompt_input=DialoguePromptInput(
                chapter_key=scenario.chapter_id,
                scene_key=scenario.scene_key,
                meeting_context=scenario.meeting_context,
                history=history,
                current_user_message=turn.user_message,
                prior_chapter_transcripts=prior,
            ),
            contract=contract,
            assets=assets,
            model_config_version=configs["DIALOGUE"].config_version,
            carryover_policy=carryover_policy,
            required_predecessors=generation_context.required_predecessors,
        )
        prompts[(turn.turn_no, "DIALOGUE")] = (
            dialogue.prompt_hash,
            dialogue.messages,
        )
        assessment = compiler.compile_assessment(
            persona=generation_context.persona,
            relationship_profile=generation_context.relationship_profile,
            prompt_input=AssessmentPromptInput(
                chapter_key=scenario.chapter_id,
                scene_key=scenario.scene_key,
                meeting_context=scenario.meeting_context,
                history=history,
                current_user_message=turn.user_message,
                character_dialogue=response,
                prior_chapter_transcripts=prior,
            ),
            contract=contract,
            assets=assets,
            model_config_version=configs["ASSESSOR"].config_version,
            carryover_policy=carryover_policy,
            required_predecessors=generation_context.required_predecessors,
        )
        prompts[(turn.turn_no, "ASSESSOR")] = (
            assessment.prompt_hash,
            assessment.messages,
        )
        if not isinstance(dialogue_artifact, dict):
            raise ResponseContractJudgeError(
                f"live turn {turn.turn_no} has no dialogue generation provenance"
            )
        history = (
            *history,
            ChatMessage(ChatRole.USER, turn.user_message),
            ChatMessage(ChatRole.ASSISTANT, response),
        )
    return prompts, compiler.frame


def _generator_completion_attempts(
    outcome: SplitChapterLiveEvaluationOutcome,
) -> list[dict[str, object]]:
    flattened: list[dict[str, object]] = []
    rows = tuple(outcome.turn_results)
    for index, row in enumerate(rows):
        role_artifacts = (
            (("FINAL_DIALOGUE", row.get("finalDialogue")),)
            if index == len(rows) - 1
            else (
                ("DIALOGUE", row.get("dialogueGeneration")),
                ("ASSESSOR", row.get("assessment")),
            )
        )
        for role, artifact in role_artifacts:
            if not isinstance(artifact, dict):
                continue
            for attempt in artifact.get("completionAttempts", []):
                if isinstance(attempt, dict):
                    flattened.append(
                        {
                            "turnNo": row.get("turnNo"),
                            "role": role,
                            **attempt,
                        }
                    )
    return flattened


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _immutable_completion_identities(
    binding: CompletionModelIdentityBinding,
) -> tuple[tuple[str, str], ...]:
    resolved = tuple(
        identity
        for identity in binding.allowed_completion_identities
        if identity[1] != binding.configured_model
    )
    return resolved or binding.allowed_completion_identities


def _validate_immutable_completion_model(
    binding: CompletionModelIdentityBinding,
    *,
    model: object,
    context: str,
    allow_mutable_model_alias: bool = False,
) -> None:
    allowed = _effective_completion_identities(
        binding,
        allow_mutable_model_alias=allow_mutable_model_alias,
    )
    if (binding.provider, model) not in allowed:
        raise CompletionModelIdentityPolicyError(
            f"{context} completion must report an immutable resolved model snapshot; "
            f"actual={model!r}, allowed={list(allowed)!r}"
        )


def _effective_completion_identities(
    binding: CompletionModelIdentityBinding,
    *,
    allow_mutable_model_alias: bool,
) -> tuple[tuple[str, str], ...]:
    immutable = _immutable_completion_identities(binding)
    if not allow_mutable_model_alias:
        return immutable
    return tuple(dict.fromkeys((*immutable, (binding.provider, binding.configured_model))))


def score_causal_challenge_live_outcome(
    *,
    snapshot: CausalChallengeDatasetSnapshot,
    scenario: CausalChallengeScenario,
    repetition: int,
    outcome: SplitChapterLiveEvaluationOutcome,
    judge_client: StructuredAuthorClient,
    judge_model_config_version: str,
    project_root: Path,
    _completion_model_policy: CompletionModelIdentityPolicy | None = None,
    _judge_model_config: WriterModelConfig | None = None,
    allow_mutable_model_alias: bool = False,
) -> ScoredCausalChallengeRun:
    """Bind every atomic judgment to one completed live run and its canonical sources."""

    identity_policy = _completion_model_policy or load_completion_model_identity_policy()
    judge_config = _judge_model_config or LocalModelConfigRegistry(
        project_root / "data" / "models"
    ).resolve(judge_model_config_version)
    if judge_config.config_version != judge_model_config_version:
        raise ResponseContractJudgeError(
            "judge model config identity differs from requested version"
        )
    judge_identity_binding = identity_policy.binding_for(judge_config)
    _validate_judge_client_config(judge_client, expected_config=judge_config)
    _validate_live_identity(
        snapshot=snapshot,
        scenario=scenario,
        outcome=outcome,
        project_root=project_root,
        identity_policy=identity_policy,
        allow_mutable_model_alias=allow_mutable_model_alias,
    )
    rows = tuple(outcome.turn_results)
    history: list[ChatMessage] = []
    judge_runs: list[ResponseContractJudgeRun] = []
    responses: list[tuple[int, str]] = []
    context_digests: list[tuple[int, str]] = []
    for authored, row in zip(scenario.turns, rows, strict=True):
        response = row.get("dialogue")
        if not isinstance(response, str) or not response.strip():
            raise ResponseContractJudgeError(
                f"live turn {authored.turn_no} has no non-empty dialogue"
            )
        if authored.response_contract is None:
            raise ResponseContractJudgeError(
                f"authored turn {authored.turn_no} has no response contract"
            )
        sources = build_causal_challenge_scoring_sources(
            snapshot=snapshot,
            scenario=scenario,
            turn_no=authored.turn_no,
            current_history=tuple(history),
            project_root=project_root,
        )
        context_digest = scoring_context_digest(sources)
        judge_run = judge_response_contract(
            client=judge_client,
            model_config_version=judge_model_config_version,
            turn_no=authored.turn_no,
            contract=authored.response_contract,
            response_text=response,
            sources=sources,
        )
        _validate_atomic_judge_run(
            run=judge_run,
            authored_turn=authored,
            response_text=response,
            context_digest=context_digest,
            model_config_version=judge_model_config_version,
            completion_identity_binding=judge_identity_binding,
            allow_mutable_model_alias=allow_mutable_model_alias,
        )
        judge_runs.append(judge_run)
        responses.append((authored.turn_no, response))
        context_digests.append((authored.turn_no, context_digest))
        history.extend(
            (
                ChatMessage(ChatRole.USER, authored.user_message),
                ChatMessage(ChatRole.ASSISTANT, response),
            )
        )

    settlement = outcome.terminal_snapshot.settlement
    if settlement is None or settlement.required_character_act is None:
        raise ResponseContractJudgeError(
            "completed causal challenge run has no terminal settlement act"
        )
    evaluation = outcome.summary.get("goldenEvaluation")
    if not isinstance(evaluation, dict) or not isinstance(
        evaluation.get("terminalRouteMatch"), bool
    ):
        raise ResponseContractJudgeError(
            "completed causal challenge run has no terminal route evidence"
        )
    result = CausalChallengeRunResult(
        scenario_id=scenario.scenario_id,
        repetition=repetition,
        actual_outcome=settlement.outcome,
        actual_character_act=settlement.required_character_act,
        actual_settlement_reason_codes=tuple(settlement.reason_codes),
        terminal_route_match=evaluation["terminalRouteMatch"],
        turn_responses=tuple(responses),
        turn_context_digests=tuple(context_digests),
        contract_score=aggregate_response_contract_scores(tuple(run.score for run in judge_runs)),
    )
    scored = ScoredCausalChallengeRun(
        result=result,
        live_outcome=outcome,
        judge_runs=tuple(judge_runs),
    )
    _write_atomic_score_artifact(scored)
    return scored


def execute_causal_challenge_suite(
    *,
    snapshot: CausalChallengeDatasetSnapshot,
    project_root: Path,
    output_directory: Path,
    pipeline_factory: PipelineFactory,
    judge_client: StructuredAuthorClient,
    judge_model_config_version: str,
    judge_model_config_digest: str,
    repetitions: Sequence[int] = (1,),
    scenario_ids: Sequence[str] | None = None,
    require_complete_families: bool = True,
    allow_mutable_model_alias: bool = False,
) -> CausalChallengeSuiteExecution:
    """Execute, atomically judge and report a complete selected challenge matrix."""

    judge_definition = load_response_contract_judge_definition()
    judge_config = _resolve_judge_model_config(
        project_root=project_root,
        version=judge_model_config_version,
        expected_digest=judge_model_config_digest,
        expected_temperature=judge_definition.temperature,
    )
    identity_policy = load_completion_model_identity_policy()
    judge_identity_binding = identity_policy.binding_for(judge_config)
    _validate_judge_client_config(judge_client, expected_config=judge_config)
    selected = _selected_scenarios(
        snapshot,
        scenario_ids,
        require_complete_families=require_complete_families,
    )
    repetition_values = _repetitions(repetitions)
    generator_configs_by_chapter = {
        chapter_id: _resolve_generator_model_configs(
            snapshot=snapshot,
            chapter_id=chapter_id,
            project_root=project_root,
        )
        for chapter_id in sorted({scenario.chapter_id for scenario in selected})
    }
    for configs in generator_configs_by_chapter.values():
        for config in configs.values():
            identity_policy.binding_for(config)
    output_directory.mkdir(parents=True, exist_ok=False)
    results: list[CausalChallengeRunResult] = []
    completed: list[ScoredCausalChallengeRun] = []
    for repetition in repetition_values:
        for scenario in selected:
            run_directory = output_directory / f"repetition-{repetition:02d}" / scenario.scenario_id
            arm_context = build_causal_challenge_arm_runtime_context(
                snapshot=snapshot,
                scenario=scenario,
                project_root=project_root,
            )
            pipeline = pipeline_factory(scenario, arm_context)
            _validate_generator_pipeline(
                snapshot=snapshot,
                scenario=scenario,
                arm_context=arm_context,
                pipeline=pipeline,
                model_configs=generator_configs_by_chapter[scenario.chapter_id],
                project_root=project_root,
            )
            runner = CAUSAL_CHALLENGE_RUNNERS[scenario.chapter_id](
                project_root=project_root,
                snapshot=snapshot,
                pipeline=pipeline,
                output_directory=run_directory,
                arm_runtime_context=arm_context,
                relationship_rules=RelationshipRuleSet.bootstrap(),
            )
            try:
                outcome = runner.run(
                    SplitChapterLiveEvaluationRequest(
                        run_id=(f"causal-{scenario.scenario_id}-r{repetition:02d}"),
                        scenario_id=scenario.scenario_id,
                    )
                )
                scored = score_causal_challenge_live_outcome(
                    snapshot=snapshot,
                    scenario=scenario,
                    repetition=repetition,
                    outcome=outcome,
                    judge_client=judge_client,
                    judge_model_config_version=judge_model_config_version,
                    project_root=project_root,
                    _completion_model_policy=identity_policy,
                    _judge_model_config=judge_config,
                    allow_mutable_model_alias=allow_mutable_model_alias,
                )
            except SplitOutputInvalidAfterRepair as error:
                results.append(
                    CausalChallengeRunResult(
                        scenario_id=scenario.scenario_id,
                        repetition=repetition,
                        actual_outcome=None,
                        actual_character_act=None,
                        actual_settlement_reason_codes=None,
                        terminal_route_match=None,
                        turn_responses=None,
                        turn_context_digests=None,
                        contract_score=None,
                        quality_failure=(
                            f"{error.code}:{error.operation_name}:{','.join(error.second_codes)}"
                        ),
                    )
                )
                continue
            except (
                AuthorClientError,
                ContractScoringError,
                ResponseContractJudgeError,
            ) as error:
                results.append(
                    CausalChallengeRunResult(
                        scenario_id=scenario.scenario_id,
                        repetition=repetition,
                        actual_outcome=None,
                        actual_character_act=None,
                        actual_settlement_reason_codes=None,
                        terminal_route_match=None,
                        turn_responses=None,
                        turn_context_digests=None,
                        contract_score=None,
                        infrastructure_error=f"{type(error).__name__}: {error}",
                    )
                )
                continue
            completed.append(scored)
            results.append(scored.result)

    report_snapshot = _selected_snapshot(snapshot, selected)
    report = build_causal_challenge_report(
        report_snapshot,
        results,
        repetitions=repetition_values,
    )
    evaluator_identities = {
        (
            run.evaluator_name,
            run.evaluator_digest,
            run.model_config_version,
        )
        for scored in completed
        for run in scored.judge_runs
    }
    expected_evaluator_identity = (
        judge_definition.name,
        judge_definition.source_digest,
        judge_config.config_version,
    )
    unexpected_evaluator_identities = evaluator_identities - {expected_evaluator_identity}
    if unexpected_evaluator_identities:
        raise ValueError(
            "causal challenge run judge identity differs from its pinned evaluator; "
            f"unexpected={sorted(unexpected_evaluator_identities)}"
        )
    completion_identities = {
        (completion.provider, completion.model)
        for scored in completed
        for run in scored.judge_runs
        for completion in run.completions
    }
    allowed_completion_identities = set(
        _effective_completion_identities(
            judge_identity_binding,
            allow_mutable_model_alias=allow_mutable_model_alias,
        )
    )
    unexpected_completion_identities = sorted(completion_identities - allowed_completion_identities)
    if unexpected_completion_identities:
        raise ValueError(
            "causal challenge judge completion provider/model is outside identity policy; "
            f"allowed={sorted(allowed_completion_identities)!r}, "
            f"actual={unexpected_completion_identities}"
        )
    used_config_by_version = {
        config.config_version: config
        for configs in generator_configs_by_chapter.values()
        for config in configs.values()
    }
    used_config_by_version[judge_config.config_version] = judge_config
    used_identity_bindings = tuple(
        identity_policy.binding_for(used_config_by_version[version])
        for version in sorted(used_config_by_version)
    )
    execution_manifest = {
        "schemaVersion": "causal-challenge-execution-manifest-v1",
        "datasetId": snapshot.manifest.dataset_id,
        "datasetVersion": snapshot.manifest.version,
        "datasetManifestHash": snapshot.manifest_hash,
        "selectedScenarioIds": [scenario.scenario_id for scenario in selected],
        "selectedFamilyIds": sorted({scenario.family_id for scenario in selected}),
        "isFullSuite": report.is_full_suite,
        "releaseEligible": report.release_eligible,
        "repetitions": list(repetition_values),
        "requiredRepetitions": list(snapshot.manifest.required_repetitions),
        "referenceAssessment": {
            "file": snapshot.manifest.reference_assessment_file,
            "fileDigest": snapshot.reference_assessment_file_digest,
            "annotationMethod": (snapshot.reference_assessment_provenance.annotation_method),
            "annotatorId": snapshot.reference_assessment_provenance.annotator_id,
            "annotatedAt": snapshot.reference_assessment_provenance.annotated_at,
            "guidelineVersion": (snapshot.reference_assessment_provenance.guideline_version),
            "reviewStatus": snapshot.reference_assessment_provenance.review_status,
            "relationshipRuleSetVersion": (
                snapshot.reference_assessment_provenance.relationship_rule_set_version
            ),
            "turnAssessmentSchemaVersion": (
                snapshot.reference_assessment_provenance.turn_assessment_schema_version
            ),
        },
        "completionModelIdentityPolicy": {
            "schemaVersion": identity_policy.schema_version,
            "policyName": identity_policy.name,
            "policyDigest": identity_policy.source_digest,
            "bindings": [binding.as_manifest_dict() for binding in used_identity_bindings],
        },
        "judge": {
            "evaluatorName": judge_definition.name,
            "evaluatorDigest": judge_definition.source_digest,
            "modelConfigVersion": judge_config.config_version,
            "modelConfigDigest": judge_config.source_digest,
            "configuredProvider": judge_config.provider,
            "configuredModel": judge_config.model,
            "configuredTemperature": judge_config.temperature,
            "mutableConfiguredModelAliasAllowed": allow_mutable_model_alias,
            "judgmentSchemaVersion": judge_definition.output_schema_version,
            "maximumAttempts": judge_definition.maximum_attempts,
            "allowedCompletionIdentities": [
                {"provider": provider, "model": model}
                for provider, model in _effective_completion_identities(
                    judge_identity_binding,
                    allow_mutable_model_alias=allow_mutable_model_alias,
                )
            ],
            "observedCompletionIdentities": [
                {"provider": provider, "model": model}
                for provider, model in sorted(completion_identities)
            ],
            "completedAtomicJudgmentCount": sum(len(scored.judge_runs) for scored in completed),
        },
        "generatorRunConfigs": [
            {
                "scenarioId": scored.result.scenario_id,
                "repetition": scored.result.repetition,
                "models": scored.live_outcome.run_config.get("models"),
                "prompts": scored.live_outcome.run_config.get("prompts"),
                "persona": scored.live_outcome.run_config.get("persona"),
                "observedCompletions": _generator_completion_attempts(scored.live_outcome),
            }
            for scored in completed
        ],
    }
    (output_directory / "execution-manifest.json").write_text(
        json.dumps(execution_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output_directory / "causal-challenge-report.json").write_text(
        json.dumps(report.as_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return CausalChallengeSuiteExecution(
        report=report,
        results=tuple(results),
        completed_runs=tuple(completed),
        output_directory=output_directory,
        judge_model_config_digest=judge_model_config_digest,
        judge_evaluator_digest=judge_definition.source_digest,
        completion_model_policy_digest=identity_policy.source_digest,
    )


def _validate_live_identity(
    *,
    snapshot: CausalChallengeDatasetSnapshot,
    scenario: CausalChallengeScenario,
    outcome: SplitChapterLiveEvaluationOutcome,
    project_root: Path,
    identity_policy: CompletionModelIdentityPolicy,
    allow_mutable_model_alias: bool,
) -> None:
    if snapshot.scenario_map().get(scenario.scenario_id) is not scenario:
        raise ResponseContractJudgeError(
            "scenario is not the canonical object from the challenge snapshot"
        )
    summary = outcome.summary
    if not isinstance(summary, dict):
        raise ResponseContractJudgeError("live causal challenge summary must be an object")
    expected = {
        "datasetId": snapshot.manifest.dataset_id,
        "datasetVersion": snapshot.manifest.version,
        "manifestHash": snapshot.manifest_hash,
        "scenarioId": scenario.scenario_id,
        "runStatus": "COMPLETED",
    }
    mismatched = {
        key: (summary.get(key), value)
        for key, value in expected.items()
        if summary.get(key) != value
    }
    if mismatched:
        raise ResponseContractJudgeError(f"live causal challenge identity differs: {mismatched}")
    run_id = summary.get("runId")
    if not isinstance(run_id, str) or not run_id.strip():
        raise ResponseContractJudgeError("live causal challenge runId is missing")

    run_config = outcome.run_config
    dataset_config = run_config.get("dataset") if isinstance(run_config, dict) else None
    scenario_config = run_config.get("scenario") if isinstance(run_config, dict) else None
    persona_config = run_config.get("persona") if isinstance(run_config, dict) else None
    expected_run_config = {
        "runId": run_id,
        "dataset.id": snapshot.manifest.dataset_id,
        "dataset.version": snapshot.manifest.version,
        "dataset.manifestHash": snapshot.manifest_hash,
        "scenario.id": scenario.scenario_id,
        "scenario.expectedOutcome": scenario.expectation.outcome.value,
        "scenario.terminalTurn": len(scenario.turns),
        "persona.revision": scenario.persona_revision,
    }
    actual_run_config = {
        "runId": run_config.get("runId") if isinstance(run_config, dict) else None,
        "dataset.id": dataset_config.get("id") if isinstance(dataset_config, dict) else None,
        "dataset.version": (
            dataset_config.get("version") if isinstance(dataset_config, dict) else None
        ),
        "dataset.manifestHash": (
            dataset_config.get("manifestHash") if isinstance(dataset_config, dict) else None
        ),
        "scenario.id": (scenario_config.get("id") if isinstance(scenario_config, dict) else None),
        "scenario.expectedOutcome": (
            scenario_config.get("expectedOutcome") if isinstance(scenario_config, dict) else None
        ),
        "scenario.terminalTurn": (
            scenario_config.get("terminalTurn") if isinstance(scenario_config, dict) else None
        ),
        "persona.revision": (
            persona_config.get("revision") if isinstance(persona_config, dict) else None
        ),
    }
    run_config_mismatches = {
        key: (actual_run_config[key], value)
        for key, value in expected_run_config.items()
        if actual_run_config[key] != value
    }
    if run_config_mismatches:
        raise ResponseContractJudgeError(
            f"live causal challenge run config identity differs: {run_config_mismatches}"
        )
    runtime_config = run_config.get("runtime") if isinstance(run_config, dict) else None
    expected_runtime_semantics = {
        "relationshipRuleSetVersion": snapshot.manifest.relationship_rule_set_version,
        "assessorVocabulary": snapshot.manifest.assessor_vocabulary,
    }
    if not isinstance(runtime_config, dict) or any(
        runtime_config.get(key) != value for key, value in expected_runtime_semantics.items()
    ):
        raise ResponseContractJudgeError(
            "live causal challenge relationship semantics differ from dataset pins"
        )

    rows = tuple(outcome.turn_results)
    actual_turns = tuple(row.get("turnNo") for row in rows)
    expected_turns = tuple(turn.turn_no for turn in scenario.turns)
    if actual_turns != expected_turns:
        raise ResponseContractJudgeError(
            "live causal challenge turn coverage differs from authored turns"
        )
    for authored, row in zip(scenario.turns, rows, strict=True):
        if row.get("userMessage") != authored.user_message:
            raise ResponseContractJudgeError(
                f"live turn {authored.turn_no} user message differs from authored input"
            )
        if authored.response_contract is None:
            raise ResponseContractJudgeError(
                f"authored turn {authored.turn_no} has no response contract"
            )
        expected_contract_digest = response_contract_digest(authored.response_contract)
        if row.get("responseContractDigest") != expected_contract_digest or row.get(
            "responseContract"
        ) != response_contract_dict(authored.response_contract):
            raise ResponseContractJudgeError(
                f"live turn {authored.turn_no} response contract differs from authored contract"
            )
        expected_route = "FINAL_PROPOSAL" if authored is scenario.turns[-1] else "NORMAL_CHAT"
        if row.get("route") != expected_route:
            raise ResponseContractJudgeError(
                f"live turn {authored.turn_no} authored replay route differs"
            )

    _validate_generator_run_config_and_artifacts(
        snapshot=snapshot,
        scenario=scenario,
        outcome=outcome,
        project_root=project_root,
        identity_policy=identity_policy,
        allow_mutable_model_alias=allow_mutable_model_alias,
    )

    responses = tuple(row.get("dialogue") for row in rows)
    if any(not isinstance(response, str) or not response.strip() for response in responses):
        raise ResponseContractJudgeError("live causal challenge has a blank turn response")
    expected_messages = [
        message.as_dict()
        for authored, response in zip(scenario.turns, responses, strict=True)
        for message in (
            ChatMessage(ChatRole.USER, authored.user_message),
            ChatMessage(ChatRole.ASSISTANT, response),
        )
    ]
    transcript = outcome.transcript
    if (
        not isinstance(transcript, dict)
        or transcript.get("runId") != run_id
        or transcript.get("scenarioId") != scenario.scenario_id
        or transcript.get("messages") != expected_messages
    ):
        raise ResponseContractJudgeError(
            "live causal challenge transcript differs from turn results"
        )

    terminal = outcome.terminal_snapshot
    normal_turns = tuple(getattr(terminal, "dialogue_turns", ()))
    expected_normal = scenario.turns[:-1]
    if len(normal_turns) != len(expected_normal) or any(
        actual.turn_no != authored.turn_no
        or actual.user_message != authored.user_message
        or actual.character_dialogue != responses[index]
        for index, (authored, actual) in enumerate(zip(expected_normal, normal_turns, strict=True))
    ):
        raise ResponseContractJudgeError(
            "live causal challenge terminal snapshot differs from normal turn results"
        )
    final_proposal = getattr(terminal, "final_proposal", None)
    final_turn = scenario.turns[-1]
    if (
        final_proposal is None
        or final_proposal.turn_no != final_turn.turn_no
        or final_proposal.user_message != final_turn.user_message
        or getattr(terminal, "final_character_dialogue", None) != responses[-1]
    ):
        raise ResponseContractJudgeError(
            "live causal challenge terminal snapshot differs from final turn result"
        )

    settlement = getattr(terminal, "settlement", None)
    if settlement is None or settlement.required_character_act is None:
        raise ResponseContractJudgeError(
            "completed causal challenge run has no terminal settlement act"
        )
    settlement_identity = {
        "outcome": settlement.outcome.value,
        "requiredCharacterAct": settlement.required_character_act.value,
        "reasonCodes": list(settlement.reason_codes),
    }
    terminal_row_settlement = rows[-1].get("settlement")
    summary_settlement = summary.get("settlement")
    if any(
        not isinstance(serialized, dict)
        or any(serialized.get(key) != value for key, value in settlement_identity.items())
        for serialized in (terminal_row_settlement, summary_settlement)
    ):
        raise ResponseContractJudgeError(
            "live causal challenge serialized settlement differs from terminal snapshot"
        )
    actual_act = settlement.required_character_act.value
    actual_outcome = settlement.outcome.value
    evaluation = summary.get("goldenEvaluation")
    expected_summary = {
        "expectedOutcome": scenario.expectation.outcome.value,
        "actualOutcome": actual_outcome,
        "requiredCharacterAct": actual_act,
        "goldenStatus": (
            "PASS"
            if (
                isinstance(evaluation, dict)
                and evaluation.get("terminalRouteMatch") is True
                and settlement.outcome is scenario.expectation.outcome
                and settlement.required_character_act is scenario.expectation.expected_character_act
            )
            else "FAIL"
        ),
    }
    summary_mismatches = {
        key: (summary.get(key), value)
        for key, value in expected_summary.items()
        if summary.get(key) != value
    }
    if summary_mismatches:
        raise ResponseContractJudgeError(
            f"live causal challenge settlement summary differs: {summary_mismatches}"
        )
    expected_evaluation = {
        "goldenStatus": expected_summary["goldenStatus"],
        "outcomeMatch": settlement.outcome is scenario.expectation.outcome,
        "characterActMatch": (
            settlement.required_character_act is scenario.expectation.expected_character_act
        ),
        "expectedOutcome": scenario.expectation.outcome.value,
        "actualOutcome": actual_outcome,
        "expectedCharacterAct": scenario.expectation.expected_character_act.value,
        "actualCharacterAct": actual_act,
        "expectedTerminalTurn": len(scenario.turns),
        "actualTerminalTurn": final_turn.turn_no,
        "actualSettlementReasonCodes": list(settlement.reason_codes),
    }
    if not isinstance(evaluation, dict) or any(
        evaluation.get(key) != value for key, value in expected_evaluation.items()
    ):
        raise ResponseContractJudgeError(
            "live causal challenge Golden evaluation differs from terminal settlement"
        )


def _validate_atomic_judge_run(
    *,
    run: ResponseContractJudgeRun,
    authored_turn,
    response_text: str,
    context_digest: str,
    model_config_version: str,
    completion_identity_binding: CompletionModelIdentityBinding,
    allow_mutable_model_alias: bool,
) -> None:
    contract = authored_turn.response_contract
    if contract is None:
        raise ResponseContractJudgeError(
            f"authored turn {authored_turn.turn_no} has no response contract"
        )
    definition = load_response_contract_judge_definition()
    identity = (run.evaluator_name, run.evaluator_digest, run.model_config_version)
    expected_identity = (
        definition.name,
        definition.source_digest,
        model_config_version,
    )
    if identity != expected_identity:
        raise ResponseContractJudgeError(
            "atomic judge identity differs from its pinned evaluator and model config"
        )
    if (
        run.judgment.contract_digest != response_contract_digest(contract)
        or run.judgment.response_digest != response_digest(response_text)
        or run.judgment.context_digest != context_digest
    ):
        raise ResponseContractJudgeError(
            "atomic judgment digest binding differs from contract, response or context"
        )
    if (
        run.attempt_count != len(run.completions)
        or not 1 <= run.attempt_count <= definition.maximum_attempts
        or any(
            not isinstance(completion.provider, str)
            or not completion.provider.strip()
            or not isinstance(completion.model, str)
            or not completion.model.strip()
            or (
                completion.response_id is not None
                and (
                    not isinstance(completion.response_id, str)
                    or not completion.response_id.strip()
                )
            )
            for completion in run.completions
        )
    ):
        raise ResponseContractJudgeError("atomic judge attempt provenance is invalid")
    for attempt, completion in enumerate(run.completions, start=1):
        try:
            completion_identity_binding.validate_completion(
                provider=completion.provider,
                model=completion.model,
                context=f"atomic judge attempt {attempt}",
            )
            _validate_immutable_completion_model(
                completion_identity_binding,
                model=completion.model,
                context=f"atomic judge attempt {attempt}",
                allow_mutable_model_alias=allow_mutable_model_alias,
            )
        except CompletionModelIdentityPolicyError as error:
            # A judge trust-boundary violation invalidates the whole evaluation, rather
            # than becoming a candidate-model failure inside the report being judged.
            raise ValueError(
                f"causal challenge judge completion is outside identity policy: {error}"
            ) from error
    reparsed = parse_contract_judgment(
        run.completions[-1].payload,
        contract=contract,
        response_text=response_text,
        context_digest=context_digest,
        allowed_source_ids=run.source_ids,
    )
    if reparsed != run.judgment or run.score.judgment != run.judgment:
        raise ResponseContractJudgeError(
            "atomic judgment differs from the successful completion payload"
        )
    rebuilt = score_response_contract(
        turn_no=authored_turn.turn_no,
        contract=contract,
        judgment=run.judgment,
        response_text=response_text,
        context_digest=context_digest,
    )
    if rebuilt != run.score:
        raise ResponseContractJudgeError(
            "atomic contract score differs from its response/context judgment"
        )


def _resolve_judge_model_config(
    *,
    project_root: Path,
    version: str,
    expected_digest: str,
    expected_temperature: float,
) -> WriterModelConfig:
    if not version.strip():
        raise ValueError("judge_model_config_version must not be blank")
    if len(expected_digest) != 64 or any(
        character not in "0123456789abcdef" for character in expected_digest
    ):
        raise ValueError("judge_model_config_digest must be a lowercase SHA-256")
    config = LocalModelConfigRegistry(project_root / "data" / "models").resolve(version)
    if config.source_digest != expected_digest:
        raise ValueError("judge_model_config_digest differs from the pinned local model config")
    if config.temperature != expected_temperature:
        raise ValueError(
            "judge model config temperature differs from the evaluator model policy; "
            f"expected={expected_temperature}, actual={config.temperature}"
        )
    return config


def _validate_judge_client_config(
    client: StructuredAuthorClient,
    *,
    expected_config: WriterModelConfig,
) -> None:
    if getattr(client, "config", None) != expected_config:
        raise ValueError(
            "causal challenge judge client config differs from resolved judge model config"
        )


def _write_atomic_score_artifact(scored: ScoredCausalChallengeRun) -> None:
    payload = {
        "schemaVersion": "causal-challenge-atomic-scores-v2",
        "scenarioId": scored.result.scenario_id,
        "repetition": scored.result.repetition,
        "contractScore": scored.result.contract_score.as_dict()
        if scored.result.contract_score is not None
        else None,
        "judgeAttempts": [
            {
                "turnNo": run.score.turn_no,
                "evaluatorName": run.evaluator_name,
                "evaluatorDigest": run.evaluator_digest,
                "modelConfigVersion": run.model_config_version,
                "contractDigest": run.judgment.contract_digest,
                "responseDigest": run.judgment.response_digest,
                "contextDigest": run.judgment.context_digest,
                "sourceIds": list(run.source_ids),
                "attemptCount": run.attempt_count,
                "providers": [completion.provider for completion in run.completions],
                "models": [completion.model for completion in run.completions],
                "completions": [
                    {
                        "attemptNo": attempt,
                        "provider": completion.provider,
                        "model": completion.model,
                        "responseId": completion.response_id,
                        "structuredPayload": completion.payload,
                    }
                    for attempt, completion in enumerate(run.completions, start=1)
                ],
            }
            for run in scored.judge_runs
        ],
    }
    (scored.live_outcome.output_directory / "response-contract-scores.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _selected_scenarios(
    snapshot: CausalChallengeDatasetSnapshot,
    scenario_ids: Sequence[str] | None,
    *,
    require_complete_families: bool = True,
) -> tuple[CausalChallengeScenario, ...]:
    if scenario_ids is None:
        return tuple(sorted(snapshot.scenarios, key=lambda item: item.scenario_id))
    requested = tuple(scenario_ids)
    if not requested or len(requested) != len(set(requested)):
        raise ValueError("scenario_ids must be unique and non-empty when provided")
    scenario_map = snapshot.scenario_map()
    unknown = sorted(set(requested) - set(scenario_map))
    if unknown:
        raise ValueError(f"unknown causal challenge scenarios: {unknown}")
    selected = tuple(scenario_map[scenario_id] for scenario_id in requested)
    family_ids = {scenario.family_id for scenario in selected}
    partial = {
        family_id
        for family_id in family_ids
        if {item.scenario_id for item in snapshot.family_map()[family_id]} - set(requested)
    }
    if partial and require_complete_families:
        raise ValueError(
            f"causal challenge selection must include complete families: {sorted(partial)}"
        )
    return tuple(sorted(selected, key=lambda item: item.scenario_id))


def _selected_snapshot(
    snapshot: CausalChallengeDatasetSnapshot,
    selected: tuple[CausalChallengeScenario, ...],
) -> CausalChallengeDatasetSnapshot:
    if selected == tuple(sorted(snapshot.scenarios, key=lambda item: item.scenario_id)):
        return snapshot
    from dataclasses import replace

    return replace(snapshot, scenarios=selected)


def _repetitions(values: Sequence[int]) -> tuple[int, ...]:
    result = tuple(values)
    if (
        not result
        or len(result) != len(set(result))
        or any(
            not isinstance(value, int) or isinstance(value, bool) or value < 1 for value in result
        )
    ):
        raise ValueError("repetitions must be unique positive integers")
    return tuple(sorted(result))


__all__ = [
    "CausalChallengeSuiteExecution",
    "PipelineFactory",
    "ScoredCausalChallengeRun",
    "execute_causal_challenge_suite",
    "score_causal_challenge_live_outcome",
]
