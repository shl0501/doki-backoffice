from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.chapter.judge import ChapterJudge
from relationship_quest_chat.domain.chapter.models import (
    CHAPTER_OUTCOME_EVALUATOR_VERSION_V2,
    CHAPTER_OUTCOME_EVALUATOR_VERSION_V3,
    ChapterOutcome,
    JudgeDecision,
    JudgeRuleSet,
    ObjectiveOfferDirective,
)
from relationship_quest_chat.domain.chapter.pacing import ObjectiveOfferPacingPolicy
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.domain.objective.engine import ObjectiveEventEngine
from relationship_quest_chat.domain.objective.models import (
    NEXT_DATE_CONFIRMED_MUSICAL,
    ObjectiveEventLedger,
    ObjectiveEventRecord,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    AppliedImpact,
    CoreTurnProposal,
    RelationshipState,
    TurnEvidenceRecord,
)
from relationship_quest_chat.ports.author import StructuredAuthorClient

from relationship_quest_eval.chapter_identity import evaluation_chapter_key
from relationship_quest_eval.chapter_models import (
    GoldenChapterDatasetSnapshot,
    GoldenChapterScenario,
)
from relationship_quest_eval.historical_budgets import (
    historical_eval_judge_rules,
    historical_eval_template,
    historical_eval_turn_limit,
)
from relationship_quest_eval.langfuse_gateway import LangfuseEvaluationGateway
from relationship_quest_eval.legacy.author_turn import AuthorTurnGenerator
from relationship_quest_eval.legacy.local_prompt_registry import LocalPromptRegistry
from relationship_quest_eval.legacy.prompt_models import PromptBuildInput
from relationship_quest_eval.observability.langfuse_prompt import (
    LangfuseManagedPromptBinding,
)
from relationship_quest_eval.timing import (
    all_attempts_streamed,
    completion_timing,
    first_token_ms,
    provider_latency_ms,
    timing_distribution,
)

CHAPTER_LIVE_RUN_SCHEMA_VERSION = "chapter-live-evaluation-run-v4"
CHAPTER_LIVE_RUNNER_VERSION = "chapter-live-evaluation-runner-v4"


@dataclass(frozen=True, slots=True)
class ChapterLiveEvaluationRequest:
    run_id: str
    scenario_id: str
    bundle_version: str

    def __post_init__(self) -> None:
        if not self.run_id.strip() or not self.scenario_id.strip():
            raise ValueError("run_id and scenario_id must not be empty")
        if not self.bundle_version.strip():
            raise ValueError("bundle_version must not be empty")


@dataclass(frozen=True, slots=True)
class ChapterLiveEvaluationOutcome:
    output_directory: Path
    run_config: dict[str, Any]
    turn_results: tuple[dict[str, Any], ...]
    transcript: dict[str, Any]
    summary: dict[str, Any]


class ChapterEvaluationArtifactWriter:
    """Writes one immutable, inspectable chapter execution."""

    def __init__(self, output_directory: Path) -> None:
        if output_directory.exists():
            raise ValueError(f"chapter evaluation output already exists: {output_directory}")
        output_directory.mkdir(parents=True, exist_ok=False)
        self.output_directory = output_directory

    def write_run_config(self, payload: dict[str, Any]) -> None:
        self._write_json("run-config.json", payload)

    def append_turn_result(self, payload: dict[str, Any]) -> None:
        target = self.output_directory / "turn-results.jsonl"
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True))
            handle.write("\n")
            handle.flush()

    def write_transcript(self, payload: dict[str, Any]) -> None:
        self._write_json("transcript.json", payload)

    def write_summary(self, payload: dict[str, Any]) -> None:
        self._write_json("summary.json", payload)

    def _write_json(self, name: str, payload: dict[str, Any]) -> None:
        with (self.output_directory / name).open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")


class ChapterLiveEvaluationRunner:
    """Generates 15 connected turns, applies the engine, and invokes ChapterJudge."""

    def __init__(
        self,
        *,
        project_root: Path,
        snapshot: GoldenChapterDatasetSnapshot,
        client: StructuredAuthorClient,
        model_config: WriterModelConfig,
        output_directory: Path,
        langfuse_gateway: LangfuseEvaluationGateway | None = None,
        managed_prompt_binding: LangfuseManagedPromptBinding | None = None,
        now: Callable[[], datetime] | None = None,
        monotonic_ns: Callable[[], int] | None = None,
    ) -> None:
        self._project_root = project_root
        self._snapshot = snapshot
        self._client = client
        self._model_config = model_config
        self._output_directory = output_directory
        self._langfuse_gateway = langfuse_gateway
        self._managed_prompt_binding = managed_prompt_binding
        self._now = now or (lambda: datetime.now(UTC))
        self._monotonic_ns = monotonic_ns or time.monotonic_ns

    def run(self, request: ChapterLiveEvaluationRequest) -> ChapterLiveEvaluationOutcome:
        scenario = self._scenario(request.scenario_id)
        prompt_registry = LocalPromptRegistry(self._project_root / "data" / "prompts")
        persona_registry = LocalPersonaRegistry(self._project_root / "data" / "personas")
        bundle = prompt_registry.resolve(request.bundle_version)
        persona = persona_registry.resolve(bundle.persona_revision)
        self._validate_pins(request, bundle, persona.revision)

        started_at = self._now()
        run_config = {
            "schemaVersion": CHAPTER_LIVE_RUN_SCHEMA_VERSION,
            "runnerVersion": CHAPTER_LIVE_RUNNER_VERSION,
            "runId": request.run_id,
            "createdAt": _timestamp(started_at),
            "dataset": {
                "id": self._snapshot.manifest.dataset_id,
                "version": self._snapshot.manifest.version,
                "status": self._snapshot.manifest.status,
                "manifestHash": self._snapshot.manifest_hash,
                "scenarioSchemaVersion": self._snapshot.manifest.scenario_schema_version,
                "chapterOutcomeEvaluatorVersion": (
                    self._snapshot.manifest.chapter_outcome_evaluator_version
                ),
                "metricCatalogVersion": self._snapshot.manifest.metric_catalog_version,
                "judgeRuleSetVersion": self._snapshot.manifest.judge_rule_set_version,
                "objectiveEventRuleSetVersion": (
                    self._snapshot.manifest.objective_event_rule_set_version
                ),
            },
            "scenario": {
                "id": scenario.scenario_id,
                "split": scenario.split.value,
                "chapterId": scenario.chapter_id,
                "sceneKey": scenario.scene_key,
                "meetingContext": (
                    scenario.meeting_context.value
                    if scenario.meeting_context is not None
                    else None
                ),
                "turnLimit": len(scenario.turns),
                "expectedOutcome": scenario.expectation.outcome.value,
                "expectedConfirmationPath": (
                    scenario.expectation.expected_confirmation_path.value
                    if scenario.expectation.expected_confirmation_path is not None
                    else None
                ),
                "expectedCharacterAct": (
                    scenario.expectation.expected_character_act.value
                    if scenario.expectation.expected_character_act is not None
                    else None
                ),
                "expectedPassTurnRange": (
                    {
                        "min": scenario.expectation.expected_pass_turn_range[0],
                        "max": scenario.expectation.expected_pass_turn_range[1],
                    }
                    if scenario.expectation.expected_pass_turn_range is not None
                    else None
                ),
            },
            "prompt": {
                "bundleVersion": bundle.bundle_version,
                "bundleDigest": bundle.source_digest,
                "authorFrameVersion": bundle.author_frame_version,
                "serviceContractVersion": bundle.service_contract_version,
                "relationshipPolicyVersion": bundle.relationship_policy_version,
                "personaRevision": persona.revision,
                "personaDigest": persona.source_digest,
                "responseSchemaVersion": bundle.response_schema_version,
                "compilerVersion": bundle.compiler_version,
                "modelConfigVersion": bundle.model_config_version,
                "relationshipRuleSetVersion": bundle.rule_set_version,
            },
            "model": _model_config_dict(self._model_config),
        }
        if self._managed_prompt_binding is not None:
            run_config["prompt"]["langfuse"] = self._managed_prompt_binding.metadata()
        writer = ChapterEvaluationArtifactWriter(self._output_directory)
        writer.write_run_config(run_config)
        generator = AuthorTurnGenerator.from_project_root(
            client=self._client,
            project_root=self._project_root,
            managed_prompt_verifier=self._managed_prompt_binding,
        )

        gateway = self._langfuse_gateway
        propagation = (
            gateway.propagate_attributes(
                trace_name="evaluate-golden-chapter",
                session_id=request.run_id,
                tags=[
                    "golden-evaluation",
                    "core-chapter",
                    f"expected-{scenario.expectation.outcome.value.lower()}",
                ],
                version=request.bundle_version,
                metadata={
                    "run_id": request.run_id,
                    "scenario_id": scenario.scenario_id,
                    "manifest_hash": self._snapshot.manifest_hash,
                    "expected_outcome": scenario.expectation.outcome.value,
                },
            )
            if gateway is not None
            else nullcontext()
        )
        trace_id: str | None = None
        with propagation:
            observation = (
                gateway.start_observation(
                    name="evaluate-golden-chapter",
                    as_type="chain",
                    input=_trace_input(scenario),
                    metadata={
                        "runId": request.run_id,
                        "scenarioId": scenario.scenario_id,
                        "manifestHash": self._snapshot.manifest_hash,
                        "promptBundleVersion": request.bundle_version,
                    },
                    version=CHAPTER_LIVE_RUNNER_VERSION,
                )
                if gateway is not None
                else nullcontext()
            )
            with observation:
                if gateway is not None:
                    trace_id = gateway.get_current_trace_id()
                (
                    turn_results,
                    transcript,
                    final_state,
                    ledger,
                    objective_ledger,
                    decision,
                ) = self._execute(
                    request=request,
                    scenario=scenario,
                    generator=generator,
                    writer=writer,
                )
                completion_turn = len(turn_results)
                evaluation = _evaluate_expectation(
                    scenario,
                    final_state,
                    decision,
                    objective_ledger=objective_ledger,
                    completion_turn=completion_turn,
                )
                if gateway is not None:
                    gateway.update_current_span(
                        output={
                            "actualOutcome": decision.outcome.value,
                            "expectedOutcome": scenario.expectation.outcome.value,
                            "metricCatalogVersion": (
                                self._snapshot.manifest.metric_catalog_version
                            ),
                            "goldenStatus": evaluation["goldenStatus"],
                            "goalProgress": evaluation["goalProgress"],
                            "finalState": _state_dict(final_state),
                            "objectiveEvents": evaluation["objectiveEvents"],
                            "confirmation": evaluation["confirmation"],
                            "judge": _decision_dict(decision),
                            "completionTurn": completion_turn,
                            "earlyCompletion": completion_turn < len(scenario.turns),
                        },
                        metadata={
                            "decisionDigest": decision.digest,
                            "positiveMeaningfulTurns": (
                                decision.metrics.positive_meaningful_turns
                            ),
                            "distinctPositiveReasonCount": len(
                                decision.metrics.distinct_positive_reasons
                            ),
                            "objectiveLedgerDigest": objective_ledger.digest,
                        },
                    )
                    _score_trace(
                        gateway,
                        evaluation,
                        decision,
                        metric_catalog_version=(
                            self._snapshot.manifest.metric_catalog_version
                        ),
                    )

        trace_url = gateway.trace_url(trace_id) if gateway is not None and trace_id else None
        if gateway is not None:
            gateway.flush()
        transcript_payload = {
            "schemaVersion": CHAPTER_LIVE_RUN_SCHEMA_VERSION,
            "runId": request.run_id,
            "scenarioId": scenario.scenario_id,
            "messages": [message.as_dict() for message in transcript],
        }
        writer.write_transcript(transcript_payload)
        summary = {
            "schemaVersion": CHAPTER_LIVE_RUN_SCHEMA_VERSION,
            "runnerVersion": CHAPTER_LIVE_RUNNER_VERSION,
            "runId": request.run_id,
            "runStatus": "COMPLETED",
            "goldenStatus": evaluation["goldenStatus"],
            "startedAt": _timestamp(started_at),
            "endedAt": _timestamp(self._now()),
            "datasetId": self._snapshot.manifest.dataset_id,
            "datasetVersion": self._snapshot.manifest.version,
            "manifestHash": self._snapshot.manifest_hash,
            "scenarioId": scenario.scenario_id,
            "expectedOutcome": scenario.expectation.outcome.value,
            "actualOutcome": decision.outcome.value,
            "turnsCompleted": len(turn_results),
            "completionTurn": len(turn_results),
            "earlyCompletion": len(turn_results) < len(scenario.turns),
            "completionAction": decision.completion_action.value,
            "targetStage": (
                decision.target_stage.value if decision.target_stage is not None else None
            ),
            "nextChapterId": (
                evaluation_chapter_key(decision.next_chapter_uid)
                if decision.next_chapter_uid is not None
                else None
            ),
            "finalState": _state_dict(final_state),
            "judge": _decision_dict(decision),
            "objectiveLedger": _objective_ledger_dict(objective_ledger),
            "goldenEvaluation": evaluation,
            "providerAttemptCount": sum(result["attemptCount"] for result in turn_results),
            "repairSucceeded": sum(result["repairSucceeded"] for result in turn_results),
            "usageTotals": _usage_totals(turn_results),
            "latencyMs": timing_distribution(result["latencyMs"] for result in turn_results),
            "timeToFirstTokenMs": timing_distribution(
                result["timeToFirstTokenMs"] for result in turn_results
            ),
            "providerLatencyMs": timing_distribution(
                result["providerLatencyMs"] for result in turn_results
            ),
            "traceId": trace_id,
            "traceUrl": trace_url,
            "traceStatus": "FLUSHED" if gateway is not None else "NOT_CONFIGURED",
            "artifacts": {
                "runConfig": "run-config.json",
                "turnResults": "turn-results.jsonl",
                "transcript": "transcript.json",
                "summary": "summary.json",
            },
        }
        writer.write_summary(summary)
        return ChapterLiveEvaluationOutcome(
            output_directory=self._output_directory,
            run_config=run_config,
            turn_results=tuple(turn_results),
            transcript=transcript_payload,
            summary=summary,
        )

    def _execute(
        self,
        *,
        request: ChapterLiveEvaluationRequest,
        scenario: GoldenChapterScenario,
        generator: AuthorTurnGenerator,
        writer: ChapterEvaluationArtifactWriter,
    ) -> tuple[
        list[dict[str, Any]],
        tuple[ChatMessage, ...],
        RelationshipState,
        EvidenceLedger,
        ObjectiveEventLedger,
        JudgeDecision,
    ]:
        # Historical pinned dataset replay: use the budget it was authored under.
        template = historical_eval_template()
        state = scenario.initial_state
        ledger = EvidenceLedger(run_id=request.run_id)
        objective_ledger = ObjectiveEventLedger(run_id=request.run_id)
        history: tuple[ChatMessage, ...] = ()
        results: list[dict[str, Any]] = []
        engine = RelationshipEngine()
        objective_engine = ObjectiveEventEngine()
        # Paired with the historical template above: ChapterJudge requires the
        # template and rule-set budgets to agree.
        judge_rules = historical_eval_judge_rules(
            JudgeRuleSet.for_evaluator_version(
                self._snapshot.manifest.chapter_outcome_evaluator_version
            )
        )
        pacing_policy = ObjectiveOfferPacingPolicy(judge_rules)
        judge = ChapterJudge(judge_rules)
        decision: JudgeDecision | None = None
        for turn in scenario.turns:
            objective_offer_directive = (
                pacing_policy.directive(
                    turn_no=turn.turn_no,
                    state=state,
                    ledger=ledger,
                    objective_ledger=objective_ledger,
                )
                if self._snapshot.manifest.chapter_outcome_evaluator_version
                in {
                    CHAPTER_OUTCOME_EVALUATOR_VERSION_V2,
                    CHAPTER_OUTCOME_EVALUATOR_VERSION_V3,
                }
                else ObjectiveOfferDirective.NONE
            )
            prompt_input = PromptBuildInput(
                chapter_id=scenario.chapter_id,
                scene_key=scenario.scene_key,
                relationship_state=state,
                recent_history=history,
                current_user_message=turn.user_message,
                turn_no=turn.turn_no,
                turn_limit=template.turn_limit,
                objective_offer_directive=objective_offer_directive,
                meeting_context=scenario.meeting_context,
            )
            started_ns = self._monotonic_ns()
            generated = generator.generate(
                prompt_input=prompt_input,
                bundle_version=request.bundle_version,
            )
            elapsed_ms = max(
                0, round((self._monotonic_ns() - started_ns) / 1_000_000)
            )
            transition = engine.apply(
                run_id=request.run_id,
                turn_no=turn.turn_no,
                state=state,
                proposal=generated.proposal,
            )
            ledger = ledger.append(transition.evidence)
            objective_records_before = len(objective_ledger.records)
            objective_ledger = objective_engine.apply(
                run_id=request.run_id,
                turn_no=turn.turn_no,
                ledger=objective_ledger,
                candidates=generated.proposal.objective_event_candidates,
                user_message=turn.user_message,
                character_dialogue=generated.proposal.dialogue,
            )
            result = _turn_result(
                turn_no=turn.turn_no,
                intent=turn.intent,
                user_message=turn.user_message,
                proposal=generated.proposal,
                evidence=transition.evidence,
                state_before=state,
                state_after=transition.after,
                elapsed_ms=elapsed_ms,
                generated=generated,
                objective_records=objective_ledger.records[objective_records_before:],
                objective_keys=objective_ledger.objective_keys,
                objective_offer_directive=objective_offer_directive,
            )
            writer.append_turn_result(result)
            results.append(result)
            state = transition.after
            history = (
                *history,
                ChatMessage(ChatRole.USER, turn.user_message),
                ChatMessage(ChatRole.ASSISTANT, generated.proposal.dialogue),
            )
            decision = judge.try_early_pass(
                template=template,
                final_state=state,
                ledger=ledger,
                objective_ledger=objective_ledger,
            )
            if decision is not None:
                break

        if decision is None:
            decision = judge.decide(
                template=template,
                final_state=state,
                ledger=ledger,
                objective_ledger=objective_ledger,
            )
        return results, history, state, ledger, objective_ledger, decision

    def _scenario(self, scenario_id: str) -> GoldenChapterScenario:
        scenario = self._snapshot.scenario_map().get(scenario_id)
        if scenario is None:
            raise ValueError(f"unknown chapter Golden scenario: {scenario_id}")
        return scenario

    def _validate_pins(self, request, bundle, persona_revision: str) -> None:
        manifest = self._snapshot.manifest
        if request.bundle_version != manifest.prompt_bundle_version:
            raise ValueError("requested prompt bundle differs from chapter Golden manifest")
        if bundle.persona_revision != manifest.persona_revision:
            raise ValueError("prompt bundle persona differs from chapter Golden manifest")
        if persona_revision != manifest.persona_revision:
            raise ValueError("resolved persona differs from chapter Golden manifest")
        if bundle.rule_set_version != manifest.relationship_rule_set_version:
            raise ValueError("prompt rule set differs from chapter Golden manifest")
        if bundle.model_config_version != manifest.model_config_version:
            raise ValueError("prompt model config differs from chapter Golden manifest")
        if self._model_config.config_version != manifest.model_config_version:
            raise ValueError("writer model config differs from chapter Golden manifest")
        rules = JudgeRuleSet.for_evaluator_version(
            manifest.chapter_outcome_evaluator_version
        )
        if rules.version != manifest.judge_rule_set_version:
            raise ValueError("chapter Golden judge rule set pin differs")
        if rules.metric_catalog_version != manifest.metric_catalog_version:
            raise ValueError("chapter Golden metric catalog pin differs")


def _turn_result(
    *,
    turn_no: int,
    intent: str,
    user_message: str,
    proposal: CoreTurnProposal,
    evidence: TurnEvidenceRecord,
    state_before: RelationshipState,
    state_after: RelationshipState,
    elapsed_ms: int,
    generated,
    objective_records: tuple[ObjectiveEventRecord, ...],
    objective_keys: frozenset[str],
    objective_offer_directive: ObjectiveOfferDirective,
) -> dict[str, Any]:
    return {
        "turnNo": turn_no,
        "intent": intent,
        "userMessage": user_message,
        "dialogue": proposal.dialogue,
        "assessment": _proposal_assessment_dict(proposal),
        "appliedEvidence": _evidence_dict(evidence),
        "objectiveEvents": [_objective_event_dict(record) for record in objective_records],
        "objectiveKeysAfter": sorted(objective_keys),
        "objectiveOfferDirective": objective_offer_directive.value,
        "stateBefore": _state_dict(state_before),
        "stateAfter": _state_dict(state_after),
        "latencyMs": elapsed_ms,
        "streamed": all_attempts_streamed(generated.completions),
        "timeToFirstTokenMs": first_token_ms(generated.completions),
        "providerLatencyMs": provider_latency_ms(generated.completions),
        "attemptTimings": [
            completion_timing(completion, index)
            for index, completion in enumerate(generated.completions, start=1)
        ],
        "attemptCount": generated.attempt_count,
        "repairAttempted": generated.attempt_count > 1,
        "repairSucceeded": generated.repaired,
        "promptHashes": list(generated.attempt_prompt_hashes),
        "componentHashes": generated.compiled_prompt.component_hash_map(),
        "provider": generated.provider,
        "model": generated.model,
        "usage": generated.usage,
        "responseIds": [completion.response_id for completion in generated.completions],
        "rawPayloads": [completion.payload for completion in generated.completions],
        "validationCodes": [list(codes) for codes in generated.attempt_validation_codes],
    }


def _proposal_assessment_dict(proposal: CoreTurnProposal) -> dict[str, Any]:
    return {
        "impacts": [
            {
                "axis": impact.axis.value,
                "direction": impact.direction.value,
                "magnitude": impact.magnitude.value,
                "reasonCode": impact.reason_code,
                "evidence": impact.evidence,
            }
            for impact in proposal.impacts
        ],
        "flagCandidates": sorted(proposal.flag_candidates),
        "blockerCandidates": sorted(proposal.blocker_candidates),
        "objectiveEventCandidates": [
            {
                "activity": candidate.activity.value,
                "act": candidate.act.value,
                "actor": candidate.actor.value,
                "evidence": candidate.evidence,
            }
            for candidate in proposal.objective_event_candidates
        ],
        "meaningful": proposal.meaningful,
    }


def _evidence_dict(evidence: TurnEvidenceRecord) -> dict[str, Any]:
    return {
        "reasonCodes": sorted(evidence.reason_codes),
        "flagsAdded": sorted(evidence.flags_added),
        "blockersAdded": sorted(evidence.blockers_added),
        "meaningful": evidence.meaningful,
        "positive": evidence.positive,
        "appliedImpacts": [_applied_impact_dict(impact) for impact in evidence.applied_impacts],
        "proposalDigest": evidence.proposal_digest,
        "ruleSetVersion": evidence.rule_set_version,
    }


def _applied_impact_dict(impact: AppliedImpact) -> dict[str, Any]:
    return {
        "axis": impact.axis.value,
        "direction": impact.direction.value,
        "requestedMagnitude": impact.requested_magnitude.value,
        "appliedMagnitude": impact.applied_magnitude.value,
        "reasonCode": impact.reason_code,
        "evidence": impact.evidence,
        "noveltyBasisPoints": impact.novelty_basis_points,
        "delta": impact.delta,
    }


def _state_dict(state: RelationshipState) -> dict[str, Any]:
    return {
        "stage": state.stage.value,
        "familiarity": state.familiarity,
        "trust": state.trust,
        "comfort": state.comfort,
        "attraction": state.attraction,
        "flags": sorted(state.flags),
        "blockers": sorted(state.blockers),
        "version": state.version,
    }


def _objective_event_dict(record: ObjectiveEventRecord) -> dict[str, Any]:
    return {
        "turnNo": record.turn_no,
        "activity": record.activity.value,
        "act": record.act.value,
        "actor": record.actor.value,
        "evidence": record.evidence,
        "sourceMessageDigest": record.source_message_digest,
        "ruleSetVersion": record.rule_set_version,
    }


def _objective_ledger_dict(ledger: ObjectiveEventLedger) -> dict[str, Any]:
    return {
        "processedTurns": ledger.processed_turns,
        "ruleSetVersion": ledger.rule_set_version,
        "digest": ledger.digest,
        "objectiveKeys": sorted(ledger.objective_keys),
        "records": [_objective_event_dict(record) for record in ledger.records],
    }


def _decision_dict(decision: JudgeDecision) -> dict[str, Any]:
    return {
        "outcome": decision.outcome.value,
        "reasonCodes": list(decision.reason_codes),
        "objectiveKey": decision.objective_key,
        "unlockedObjectiveKey": decision.unlocked_objective_key,
        "completionAction": decision.completion_action.value,
        "targetStage": (
            decision.target_stage.value if decision.target_stage is not None else None
        ),
        "nextChapterId": (
            evaluation_chapter_key(decision.next_chapter_uid)
            if decision.next_chapter_uid is not None
            else None
        ),
        "digest": decision.digest,
        "metrics": {
            "scores": {axis.value: score for axis, score in decision.metrics.scores},
            "positiveMeaningfulTurns": decision.metrics.positive_meaningful_turns,
            "distinctPositiveReasons": list(decision.metrics.distinct_positive_reasons),
            "flags": list(decision.metrics.flags),
            "objectiveKeys": list(decision.metrics.objective_keys),
            "objectiveLedgerDigest": decision.metrics.objective_ledger_digest,
            "terminalBlockers": list(decision.metrics.terminal_blockers),
        },
    }


def _evaluate_expectation(
    scenario: GoldenChapterScenario,
    final_state: RelationshipState,
    decision: JudgeDecision,
    *,
    objective_ledger: ObjectiveEventLedger,
    completion_turn: int,
) -> dict[str, Any]:
    expectation = scenario.expectation
    score_results = {
        axis.value: {
            "actual": final_state.score(axis),
            "minimum": minimum,
            "gap": final_state.score(axis) - minimum,
            "met": final_state.score(axis) >= minimum,
        }
        for axis, minimum in expectation.minimum_scores
    }
    missing_flags = sorted(expectation.required_flags - final_state.flags)
    actual_objective_keys = set(decision.metrics.objective_keys)
    missing_objective_keys = sorted(
        expectation.required_objective_keys - actual_objective_keys
    )
    present_forbidden_blockers = sorted(
        expectation.forbidden_terminal_blockers & final_state.blockers
    )
    meaningful_met = (
        decision.metrics.positive_meaningful_turns
        >= expectation.minimum_positive_meaningful_turns
    )
    diversity_met = (
        len(decision.metrics.distinct_positive_reasons)
        >= expectation.minimum_distinct_positive_reasons
    )
    outcome_match = decision.outcome is expectation.outcome
    expected_pass_turn_range = expectation.expected_pass_turn_range
    pass_turn_met = (
        expected_pass_turn_range is None
        or (
            decision.outcome is ChapterOutcome.PASS
            and expected_pass_turn_range[0]
            <= completion_turn
            <= expected_pass_turn_range[1]
        )
    )
    actual_confirmation_path = objective_ledger.confirmation_path
    actual_character_act = objective_ledger.confirming_character_act
    confirmation_path_met = (
        expectation.expected_confirmation_path is None
        or actual_confirmation_path is expectation.expected_confirmation_path
    )
    character_act_met = (
        expectation.expected_character_act is None
        or actual_character_act is expectation.expected_character_act
    )
    if expectation.required_objective_keys:
        conditions = [
            meaningful_met,
            diversity_met,
            not missing_objective_keys,
            not present_forbidden_blockers,
        ]
    else:
        conditions = [
            *(value["met"] for value in score_results.values()),
            meaningful_met,
            diversity_met,
            not missing_flags,
            not present_forbidden_blockers,
        ]
    golden_conditions = list(conditions)
    if expectation.expected_confirmation_path is not None:
        golden_conditions.append(confirmation_path_met)
    if expectation.expected_character_act is not None:
        golden_conditions.append(character_act_met)
    goal_progress = sum(bool(value) for value in conditions) / len(conditions)
    golden_pass = outcome_match and (
        all(golden_conditions) if expectation.outcome is ChapterOutcome.PASS else True
    ) and pass_turn_met
    return {
        "goldenStatus": "PASS" if golden_pass else "FAIL",
        "outcomeMatch": outcome_match,
        "completionTurn": completion_turn,
        "earlyCompletion": completion_turn < historical_eval_turn_limit(),
        "passTurn": {
            "actual": completion_turn if decision.outcome is ChapterOutcome.PASS else None,
            "minimum": (
                expected_pass_turn_range[0]
                if expected_pass_turn_range is not None
                else None
            ),
            "maximum": (
                expected_pass_turn_range[1]
                if expected_pass_turn_range is not None
                else None
            ),
            "met": pass_turn_met,
        },
        "goalProgress": goal_progress,
        "scoreResults": score_results,
        "positiveMeaningfulTurns": {
            "actual": decision.metrics.positive_meaningful_turns,
            "minimum": expectation.minimum_positive_meaningful_turns,
            "gap": (
                decision.metrics.positive_meaningful_turns
                - expectation.minimum_positive_meaningful_turns
            ),
            "met": meaningful_met,
        },
        "distinctPositiveReasons": {
            "actual": len(decision.metrics.distinct_positive_reasons),
            "minimum": expectation.minimum_distinct_positive_reasons,
            "values": list(decision.metrics.distinct_positive_reasons),
            "met": diversity_met,
        },
        "missingRequiredFlags": missing_flags,
        "objectiveEvents": {
            "required": sorted(expectation.required_objective_keys),
            "actual": sorted(actual_objective_keys),
            "missing": missing_objective_keys,
        },
        "confirmation": {
            "expectedPath": (
                expectation.expected_confirmation_path.value
                if expectation.expected_confirmation_path is not None
                else None
            ),
            "actualPath": (
                actual_confirmation_path.value
                if actual_confirmation_path is not None
                else None
            ),
            "pathMet": confirmation_path_met,
            "expectedCharacterAct": (
                expectation.expected_character_act.value
                if expectation.expected_character_act is not None
                else None
            ),
            "actualCharacterAct": (
                actual_character_act.value if actual_character_act is not None else None
            ),
            "characterActMet": character_act_met,
            "turn": objective_ledger.confirmation_turn,
        },
        "presentForbiddenBlockers": present_forbidden_blockers,
        "humanReviewRequired": list(scenario.rubric),
    }


def _score_trace(
    gateway: LangfuseEvaluationGateway,
    evaluation: dict[str, Any],
    decision: JudgeDecision,
    *,
    metric_catalog_version: str,
) -> None:
    metadata = {"metricCatalogVersion": metric_catalog_version}
    gateway.score_current_trace(
        name="golden_outcome_match",
        value=evaluation["outcomeMatch"],
        data_type="BOOLEAN",
        comment=f"ChapterJudge returned {decision.outcome.value}",
        metadata=metadata,
    )
    gateway.score_current_trace(
        name="early_pass",
        value=evaluation["earlyCompletion"] and decision.outcome is ChapterOutcome.PASS,
        data_type="BOOLEAN",
        comment=f"Chapter completed at turn {evaluation['completionTurn']}",
        metadata=metadata,
    )
    gateway.score_current_trace(
        name="chapter_completion_turn",
        value=evaluation["completionTurn"],
        data_type="NUMERIC",
        comment=f"Completion action: {decision.completion_action.value}",
        metadata=metadata,
    )
    gateway.score_current_trace(
        name="golden_chapter_pass",
        value=evaluation["goldenStatus"] == "PASS",
        data_type="BOOLEAN",
        comment="All deterministic chapter expectations met",
        metadata=metadata,
    )
    gateway.score_current_trace(
        name="chapter_goal_progress",
        value=evaluation["goalProgress"],
        data_type="NUMERIC",
        comment="Fraction of active evidence, objective, and blocker gates met",
        metadata=metadata,
    )
    required_objectives = evaluation["objectiveEvents"]["required"]
    if required_objectives:
        gateway.score_current_trace(
            name="next_date_confirmed",
            value=NEXT_DATE_CONFIRMED_MUSICAL
            in evaluation["objectiveEvents"]["actual"],
            data_type="BOOLEAN",
            comment=(
                "Character explicitly confirmed the musical date path"
                if not evaluation["objectiveEvents"]["missing"]
                else f"Missing: {', '.join(evaluation['objectiveEvents']['missing'])}"
            ),
            metadata=metadata,
        )
    else:
        gateway.score_current_trace(
            name="objective_flags_complete",
            value=not evaluation["missingRequiredFlags"],
            data_type="BOOLEAN",
            comment=(
                "Legacy objective flags present"
                if not evaluation["missingRequiredFlags"]
                else f"Missing: {', '.join(evaluation['missingRequiredFlags'])}"
            ),
            metadata=metadata,
        )
    expected_confirmation_path = evaluation["confirmation"]["expectedPath"]
    if expected_confirmation_path is not None:
        gateway.score_current_trace(
            name="confirmation_path_match",
            value=evaluation["confirmation"]["pathMet"],
            data_type="BOOLEAN",
            comment=(
                f"Expected {expected_confirmation_path}; actual "
                f"{evaluation['confirmation']['actualPath']}"
            ),
            metadata=metadata,
        )
        gateway.score_current_trace(
            name="character_objective_act_match",
            value=evaluation["confirmation"]["characterActMet"],
            data_type="BOOLEAN",
            comment=(
                f"Expected {evaluation['confirmation']['expectedCharacterAct']}; actual "
                f"{evaluation['confirmation']['actualCharacterAct']}"
            ),
            metadata=metadata,
        )


def _trace_input(scenario: GoldenChapterScenario) -> dict[str, Any]:
    return {
        "scenarioId": scenario.scenario_id,
        "chapterId": scenario.chapter_id,
        "sceneKey": scenario.scene_key,
        "meetingContext": (
            scenario.meeting_context.value if scenario.meeting_context is not None else None
        ),
        "initialState": _state_dict(scenario.initial_state),
        "turns": [
            {
                "turnNo": turn.turn_no,
                "intent": turn.intent,
                "userMessage": turn.user_message,
            }
            for turn in scenario.turns
        ],
        "expectedOutcome": scenario.expectation.outcome.value,
        "expectedConfirmationPath": (
            scenario.expectation.expected_confirmation_path.value
            if scenario.expectation.expected_confirmation_path is not None
            else None
        ),
        "expectedCharacterAct": (
            scenario.expectation.expected_character_act.value
            if scenario.expectation.expected_character_act is not None
            else None
        ),
    }


def _model_config_dict(config: WriterModelConfig) -> dict[str, Any]:
    return {
        "configVersion": config.config_version,
        "configDigest": config.source_digest,
        "provider": config.provider,
        "endpoint": config.endpoint,
        "baseUrl": config.base_url,
        "apiKeyEnv": config.api_key_env,
        "configuredModel": config.model,
        "reasoningEffort": config.reasoning_effort,
        "temperature": config.temperature,
        "maxOutputTokens": config.max_output_tokens,
        "timeoutSeconds": config.timeout_seconds,
        "maxRetries": config.max_retries,
        "store": config.store,
        "responseDelivery": (
            "STREAM" if config.endpoint == "openai-chat-completions" else "BUFFERED"
        ),
    }


def _usage_totals(turn_results: list[dict[str, Any]]) -> dict[str, int]:
    totals: Counter[str] = Counter()
    for result in turn_results:
        usage = result["usage"]
        if not isinstance(usage, dict):
            continue
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                totals[key] += value
    return dict(sorted(totals.items()))


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
