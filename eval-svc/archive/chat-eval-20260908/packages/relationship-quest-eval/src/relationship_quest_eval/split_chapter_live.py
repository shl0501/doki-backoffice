from __future__ import annotations

import json
import re
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
)
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    GeneratedAssessment,
    GeneratedDialogue,
    GeneratedFinalDialogue,
    R5SplitGenerationContext,
)
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterSnapshot,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.proposal_router import (
    FinalProposalRouter,
    ProposalRoute,
)
from relationship_quest_chat.domain.chapter.settlement import FinalSettlementDecision
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.objective.models import (
    NEXT_DATE_CONFIRMED_MUSICAL,
    ObjectiveAct,
)
from relationship_quest_chat.domain.prompting.models import (
    ChatMessage,
    ChatRole,
    PersonaSpec,
)
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
)
from relationship_quest_chat.domain.relationship.models import (
    RelationshipAxis,
    RelationshipState,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

from relationship_quest_eval.chapter_identity import evaluation_chapter_key
from relationship_quest_eval.chapter_models import GoldenResponseContract
from relationship_quest_eval.donor_quest import donor_chapter
from relationship_quest_eval.golden_conversation import response_contract_dict
from relationship_quest_eval.historical_budgets import (
    historical_eval_contract,
    historical_eval_template,
)
from relationship_quest_eval.langfuse_gateway import LangfuseEvaluationGateway
from relationship_quest_eval.observability.langfuse_split_prompt import (
    LangfuseSplitPromptBinding,
    SplitPromptKind,
)
from relationship_quest_eval.response_contract_scoring import (
    response_contract_digest,
)
from relationship_quest_eval.split_golden_models import (
    SplitGoldenDatasetSnapshot,
    SplitGoldenScenario,
)
from relationship_quest_eval.timing import timing_distribution

# Run schema v2 permits optional per-turn evaluation/provenance fields. Runner v4 adds
# the provider, model and response ID for every generation attempt; it does not change
# the authored Golden schema or the production dialogue contract.
SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION = "split-chapter-live-evaluation-run-v2"
SPLIT_CHAPTER_LIVE_RUNNER_VERSION = "split-chapter-live-evaluation-runner-v4"


@dataclass(frozen=True, slots=True)
class SplitChapterLiveEvaluationRequest:
    run_id: str
    scenario_id: str
    session_id: str | None = None
    turn_trace_ids: tuple[tuple[int, str], ...] = ()

    def __post_init__(self) -> None:
        if (
            not self.run_id.strip()
            or not self.scenario_id.strip()
            or (self.session_id is not None and not self.session_id.strip())
        ):
            raise ValueError("run_id, scenario_id, and optional session_id must not be empty")
        turn_nos = tuple(turn_no for turn_no, _ in self.turn_trace_ids)
        trace_ids = tuple(trace_id for _, trace_id in self.turn_trace_ids)
        if (
            any(
                not isinstance(turn_no, int) or isinstance(turn_no, bool) or turn_no < 1
                for turn_no in turn_nos
            )
            or len(turn_nos) != len(set(turn_nos))
            or len(trace_ids) != len(set(trace_ids))
            or any(
                not isinstance(trace_id, str) or re.fullmatch(r"[0-9a-f]{32}", trace_id) is None
                for trace_id in trace_ids
            )
        ):
            raise ValueError("turn trace identities must be unique positive turns and 32-hex ids")

    @property
    def trace_session_id(self) -> str:
        return self.session_id or self.run_id

    def trace_id_for(self, turn_no: int) -> str | None:
        return dict(self.turn_trace_ids).get(turn_no)


@dataclass(frozen=True, slots=True)
class SplitProviderCallBudget:
    normal_dialogue: int
    assessment: int
    final_dialogue: int

    @property
    def base_provider_calls(self) -> int:
        return self.normal_dialogue + self.assessment + self.final_dialogue

    @property
    def maximum_provider_calls_with_repair(self) -> int:
        return self.base_provider_calls * 2

    def as_dict(self) -> dict[str, int]:
        return {
            "normalDialogue": self.normal_dialogue,
            "assessment": self.assessment,
            "finalDialogue": self.final_dialogue,
            "baseProviderCalls": self.base_provider_calls,
            "maximumProviderCallsWithRepair": self.maximum_provider_calls_with_repair,
        }


@dataclass(frozen=True, slots=True)
class SplitChapterLiveEvaluationOutcome:
    output_directory: Path
    run_config: dict[str, Any]
    turn_results: tuple[dict[str, Any], ...]
    transcript: dict[str, Any]
    summary: dict[str, Any]
    terminal_snapshot: ChapterSnapshot


@dataclass(frozen=True, slots=True)
class EvaluationArmRuntimeContext:
    """Explicit persona/carryover override for a candidate-neutral Golden journey."""

    arm: str
    chapter_id: str
    persona: PersonaSpec | PersonaSpecV5
    prompt_versions: tuple[tuple[str, str], ...]
    model_config_versions: tuple[tuple[str, str], ...]
    r5_generation_context: R5SplitGenerationContext | None = None
    # 이 arm이 프롬프트에 실어 넣을 지난 챕터 전사. 엔진의 `R5SplitGenerationContext`는
    # 콘텐츠 버전만 들고 계보는 매 호출 prompt input으로 받으므로, 평가에서 arm 단위로
    # 고정해 두는 계보는 여기가 제자리다.
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...] = ()
    # r5-lineage-only knob (2026-08-10 vocabulary rebalance): which reason vocabulary
    # this arm's assessor was compiled against ("v2" or "v3"). Arm metadata only —
    # validated in __post_init__ below, but `run()` does not read it. Engine/validator
    # pairing with `RelationshipRuleSet.v2()` is injected independently via
    # `SplitChapterLiveEvaluationRunner`'s `relationship_rules` constructor parameter
    # (cli.py's `_resolve_assessor_vocabulary` resolves both from the same vocabulary
    # value, arm-independently — this field alone cannot drive that pairing because the
    # baseline arm never carries an `EvaluationArmRuntimeContext` at all).
    assessor_vocabulary: str = "v2"
    # writer-lineage-only knob (Task W3, 2026-08-12): which writer register this arm's
    # DIALOGUE/FINAL_DIALOGUE prompts were compiled against ("v1" or "v2"). Disjoint
    # from `assessor_vocabulary` above — ASSESSOR never reads this field, and
    # DIALOGUE/FINAL_DIALOGUE never read `assessor_vocabulary`. Consumed by cli.py's
    # `_chapter_prompt_bindings` (threads it into `LangfuseModularPromptGateway.
    # resolve_all` so the managed-prompt binding fetch matches whatever
    # `SplitPromptCompiler(writer_register=...)` just compiled locally) and by
    # `_r5_chapter_arm_context`'s `prompt_versions` construction (swaps in the r5-v2
    # DIALOGUE/FINAL_DIALOGUE names for `_prompt_versions()` provenance when this is
    # "v2" — see `_R5_CHAPTER_WRITER_PROMPT_VERSIONS_V2`). Unlike `assessor_vocabulary`,
    # there is no baseline-arm counterpart to keep in sync: the legacy (non-r5) compile
    # path has no v2 writer body at all, so cli.py's `_resolve_writer_register` rejects
    # `--writer-register v2` outright for `--arm baseline` instead of silently no-op'ing
    # it the way an unread ctor kwarg normally would.
    writer_register: str = "v1"

    def __post_init__(self) -> None:
        if self.arm not in {"baseline", "candidate"}:
            raise ValueError("evaluation arm must be baseline or candidate")
        if not self.chapter_id.strip():
            raise ValueError("evaluation arm chapter_id must not be empty")
        if self.assessor_vocabulary not in {"v2", "v3"}:
            raise ValueError("evaluation arm assessor vocabulary must be v2 or v3")
        if self.writer_register not in {"v1", "v2"}:
            raise ValueError("evaluation arm writer register must be v1 or v2")
        expected_roles = ("DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE")
        if tuple(role for role, _ in self.prompt_versions) != expected_roles:
            raise ValueError("evaluation arm prompt version coverage differs")
        if tuple(role for role, _ in self.model_config_versions) != expected_roles:
            raise ValueError("evaluation arm model config coverage differs")
        if any(not version.strip() for _, version in self.prompt_versions):
            raise ValueError("evaluation arm prompt versions must not be empty")
        if any(not version.strip() for _, version in self.model_config_versions):
            raise ValueError("evaluation arm model config versions must not be empty")
        if isinstance(self.persona, PersonaSpecV5):
            context = self.r5_generation_context
            if context is None or context.persona is not self.persona:
                raise ValueError(
                    "r5 evaluation arm requires the same persona object in its generation context"
                )
        elif self.r5_generation_context is not None:
            raise ValueError("legacy evaluation arm cannot carry an r5 generation context")
        elif self.prior_chapter_transcripts:
            raise ValueError("legacy evaluation arm cannot carry prior chapter transcripts")


@dataclass(frozen=True, slots=True)
class _TraceContext:
    trace_id: str
    parent_span_id: str
    trace_name: str


@dataclass(frozen=True, slots=True)
class _PendingAssessment:
    session_id: str
    scenario_id: str
    manifest_hash: str
    turn_no: int
    prompt_input: AssessmentPromptInput
    trace_context: _TraceContext | None
    response_contract: GoldenResponseContract | None


def split_provider_call_budget(
    scenario: SplitGoldenScenario,
) -> SplitProviderCallBudget:
    final_is_proposal = scenario.expectation.expected_final_route is ProposalRoute.FINAL_PROPOSAL
    normal_turns = len(scenario.turns) - int(final_is_proposal)
    return SplitProviderCallBudget(
        normal_dialogue=normal_turns,
        assessment=normal_turns,
        final_dialogue=int(final_is_proposal),
    )


class SplitChapterLiveEvaluationRunner:
    """Runs the production-shaped split flow with a one-turn assessment lag."""

    def __init__(
        self,
        *,
        project_root: Path,
        snapshot: SplitGoldenDatasetSnapshot,
        pipeline: ChapterModelPipeline,
        output_directory: Path,
        langfuse_gateway: LangfuseEvaluationGateway | None = None,
        managed_prompt_bindings: (dict[SplitPromptKind, LangfuseSplitPromptBinding] | None) = None,
        arm_runtime_context: EvaluationArmRuntimeContext | None = None,
        relationship_rules: RelationshipRuleSet | None = None,
        resolved_assessor_prompt_version: str | None = None,
        # 2026-08-12 assessor vendor A/B seam (assessor-vendor-ab design, Task 3): set
        # by the CLI handler when `--assessor-model-config` is active. The ASSESSOR
        # Langfuse managed prompt is byte-pinned to the default (Gemini) model config,
        # so it cannot verify a compiled prompt stamped with an overridden vendor's
        # config version — the caller omits `SplitPromptKind.ASSESSOR` from
        # `managed_prompt_bindings` entirely in that case, and this string records why
        # `_run_config` should report `prompts.langfuse.ASSESSOR` as an explicit null
        # rather than silently missing.
        assessor_binding_skip_reason: str | None = None,
        # 2026-08-12 assessor vendor A/B seam, final-review fix (finding I1): sibling
        # of `assessor_binding_skip_reason` above, closing the gap it left open.
        # `run()` used to resolve `models` in `run-config.json` purely from
        # `_model_config_versions()` (the arm context's or the dataset manifest's
        # pinned versions — the Golden loader guard forces the manifest to the
        # Gemini constants), so it never learned about the CLI's own, separate
        # `model_configs` override used for the dry-run block / env pre-check /
        # provider client. Per-role override applied in `_model_config_versions()`;
        # `None`/empty (every call site except the CLI's override branch) leaves that
        # method's return value byte-identical to before this knob existed.
        model_config_version_overrides: dict[str, str] | None = None,
    ) -> None:
        self._project_root = project_root
        self._snapshot = snapshot
        self._pipeline = pipeline
        self._output_directory = output_directory
        self._langfuse_gateway = langfuse_gateway
        self._managed_prompt_bindings = managed_prompt_bindings or {}
        self._assessor_binding_skip_reason = assessor_binding_skip_reason
        self._model_config_version_overrides = dict(model_config_version_overrides or {})
        self._arm_runtime_context = arm_runtime_context
        # Independent of `arm_runtime_context` on purpose: which relationship rules the
        # engine should recognize depends on which assessor *vocabulary* produced the
        # turn (v2 vs v3), not on which arm compiled it (candidate vs baseline) — the
        # caller (cli.py's `_resolve_assessor_vocabulary`) resolves that once and passes
        # the answer straight through, so this stays correct even for the baseline arm,
        # which never carries an `arm_runtime_context` at all.
        self._relationship_rules = relationship_rules
        # Sibling of `relationship_rules` above, same reason: `_prompt_versions()`'s
        # baseline branch (no `arm_runtime_context`) otherwise reports this chapter's
        # static/manifest ASSESSOR pin unconditionally, so a baseline+v3 run's
        # `run-config.json` would misstate which assessor body actually compiled (A/B
        # binding-wiring park item, docs/superpowers/plans/2026-08-10-assessor-v3-
        # reason-rebalance.md "계획 밖" #0). `None` (the default) leaves every existing
        # caller's provenance byte-identical; only cli.py's resolved-plan callers pass a
        # value. The candidate branch ignores this — its `arm_runtime_context.
        # prompt_versions` is already correct.
        self._resolved_assessor_prompt_version = resolved_assessor_prompt_version
        if arm_runtime_context is None:
            if pipeline.r5_context is not None:
                raise ValueError("r5 evaluation pipeline requires an explicit arm runtime context")
        elif arm_runtime_context.r5_generation_context is not pipeline.r5_context:
            raise ValueError(
                "evaluation arm and pipeline must share the same r5 generation context"
            )

    def run(
        self,
        request: SplitChapterLiveEvaluationRequest,
    ) -> SplitChapterLiveEvaluationOutcome:
        scenario = self._snapshot.scenario_map().get(request.scenario_id)
        if scenario is None:
            raise ValueError(f"unknown split Golden scenario: {request.scenario_id}")
        if request.turn_trace_ids and tuple(
            turn_no for turn_no, _ in request.turn_trace_ids
        ) != tuple(turn.turn_no for turn in scenario.turns):
            raise ValueError("turn trace identity coverage differs from scenario turns")
        if self._output_directory.exists():
            raise ValueError(f"split chapter output already exists: {self._output_directory}")
        if self._arm_runtime_context is None:
            persona = LocalPersonaRegistry(self._project_root / "data" / "personas").resolve(
                self._snapshot.manifest.persona_revision
            )
            prior_chapter_transcripts = ()
        else:
            persona = self._arm_runtime_context.persona
            prior_chapter_transcripts = self._arm_runtime_context.prior_chapter_transcripts
        model_registry = LocalModelConfigRegistry(self._project_root / "data" / "models")
        model_configs = {
            role: model_registry.resolve(version) for role, version in self._model_config_versions()
        }
        run_config = self._run_config(request, scenario, persona, model_configs)
        started_at = _timestamp(datetime.now(UTC))
        runtime = ChapterRuntime(relationship_rules=self._relationship_rules)
        chapter = self._start_chapter(runtime, request.run_id, scenario)
        router = self._router()
        meeting_context = self._meeting_context(scenario)
        history: tuple[ChatMessage, ...] = ()
        transcript: list[ChatMessage] = []
        result_by_turn: dict[int, dict[str, Any]] = {}
        pending: _PendingAssessment | None = None
        trace_ids: list[str] = []
        terminal_trace_context: _TraceContext | None = None
        generated_dialogues: list[GeneratedDialogue] = []
        generated_assessments: list[GeneratedAssessment] = []
        generated_finals: list[GeneratedFinalDialogue] = []

        for turn in scenario.turns:
            decision = router.route(turn.user_message)
            if decision.route is ProposalRoute.FINAL_PROPOSAL:
                chapter = runtime.begin_final_proposal(
                    chapter,
                    user_message=turn.user_message,
                    evidence=decision.evidence or turn.user_message,
                )
                if pending is not None:
                    chapter, generated_assessment = self._drain_assessment(
                        runtime=runtime,
                        chapter=chapter,
                        persona=persona,
                        pending=pending,
                    )
                    generated_assessments.append(generated_assessment)
                    result_by_turn[pending.turn_no]["assessment"] = _generated_assessment_dict(
                        generated_assessment
                    )
                    pending = None
                chapter = runtime.settle(chapter)
                if chapter.settlement is None or chapter.settlement.required_character_act is None:
                    raise ValueError("proposal settlement did not produce a character act")
                final_input = FinalDialoguePromptInput(
                    chapter_key=scenario.chapter_id,
                    scene_key=scenario.scene_key,
                    meeting_context=meeting_context,
                    history=history,
                    user_proposal=turn.user_message,
                    outcome=chapter.settlement.outcome,
                    required_character_act=chapter.settlement.required_character_act,
                    response_context=self._response_context_for(chapter.settlement),
                    prior_chapter_transcripts=prior_chapter_transcripts,
                )
                generated_final, trace_context = self._generate_final_observed(
                    request=request,
                    scenario=scenario,
                    turn_no=turn.turn_no,
                    user_message=turn.user_message,
                    persona=persona,
                    prompt_input=final_input,
                    settlement=chapter.settlement,
                    relationship_state=chapter.state,
                    response_contract=turn.response_contract,
                )
                if trace_context is not None:
                    trace_ids.append(trace_context.trace_id)
                    terminal_trace_context = trace_context
                generated_finals.append(generated_final)
                chapter = runtime.complete(
                    chapter,
                    final_character_dialogue=generated_final.dialogue,
                )
                transcript.extend(
                    (
                        ChatMessage(ChatRole.USER, turn.user_message),
                        ChatMessage(ChatRole.ASSISTANT, generated_final.dialogue),
                    )
                )
                terminal_result = {
                    "turnNo": turn.turn_no,
                    "intent": turn.intent,
                    "route": decision.route.value,
                    "userMessage": turn.user_message,
                    "dialogue": generated_final.dialogue,
                    "finalDialogue": _generated_final_dict(generated_final),
                    "settlement": _settlement_dict(chapter.settlement),
                }
                _add_response_contract(terminal_result, turn.response_contract)
                result_by_turn[turn.turn_no] = terminal_result
                break

            history_before = history
            dialogue_input = DialoguePromptInput(
                chapter_key=scenario.chapter_id,
                scene_key=scenario.scene_key,
                meeting_context=meeting_context,
                history=history_before,
                current_user_message=turn.user_message,
                prior_chapter_transcripts=prior_chapter_transcripts,
            )
            generated_dialogue, trace_context = self._generate_dialogue_observed(
                request=request,
                scenario=scenario,
                turn_no=turn.turn_no,
                user_message=turn.user_message,
                persona=persona,
                prompt_input=dialogue_input,
                response_contract=turn.response_contract,
            )
            if trace_context is not None:
                trace_ids.append(trace_context.trace_id)
                terminal_trace_context = trace_context
            generated_dialogues.append(generated_dialogue)
            chapter = runtime.commit_dialogue(
                chapter,
                user_message=turn.user_message,
                character_dialogue=generated_dialogue.dialogue,
            )
            transcript.extend(
                (
                    ChatMessage(ChatRole.USER, turn.user_message),
                    ChatMessage(ChatRole.ASSISTANT, generated_dialogue.dialogue),
                )
            )
            history = tuple(transcript)
            turn_result = {
                "turnNo": turn.turn_no,
                "intent": turn.intent,
                "route": decision.route.value,
                "userMessage": turn.user_message,
                "dialogue": generated_dialogue.dialogue,
                "dialogueGeneration": _generated_dialogue_dict(generated_dialogue),
                "assessment": None,
            }
            _add_response_contract(turn_result, turn.response_contract)
            result_by_turn[turn.turn_no] = turn_result
            current_pending = _PendingAssessment(
                session_id=request.trace_session_id,
                scenario_id=scenario.scenario_id,
                manifest_hash=self._snapshot.manifest_hash,
                turn_no=turn.turn_no,
                prompt_input=AssessmentPromptInput(
                    chapter_key=scenario.chapter_id,
                    scene_key=scenario.scene_key,
                    meeting_context=meeting_context,
                    history=history_before,
                    current_user_message=turn.user_message,
                    character_dialogue=generated_dialogue.dialogue,
                    prior_chapter_transcripts=prior_chapter_transcripts,
                ),
                trace_context=trace_context,
                response_contract=turn.response_contract,
            )
            if pending is not None:
                chapter, generated_assessment = self._drain_assessment(
                    runtime=runtime,
                    chapter=chapter,
                    persona=persona,
                    pending=pending,
                )
                generated_assessments.append(generated_assessment)
                result_by_turn[pending.turn_no]["assessment"] = _generated_assessment_dict(
                    generated_assessment
                )
            pending = current_pending

        if pending is not None:
            chapter, generated_assessment = self._drain_assessment(
                runtime=runtime,
                chapter=chapter,
                persona=persona,
                pending=pending,
            )
            generated_assessments.append(generated_assessment)
            result_by_turn[pending.turn_no]["assessment"] = _generated_assessment_dict(
                generated_assessment
            )
        if chapter.settlement is None:
            chapter = runtime.settle(chapter)
        if chapter.settlement is None:
            raise ValueError("chapter did not settle")

        evaluation = self._evaluate(scenario, chapter)
        if self._langfuse_gateway is not None and terminal_trace_context is not None:
            self._record_settlement_observed(
                request=request,
                scenario=scenario,
                trace_context=terminal_trace_context,
                chapter=chapter,
                terminal_turn_no=(
                    chapter.final_proposal.turn_no
                    if chapter.final_proposal is not None
                    else len(chapter.dialogue_turns)
                ),
                terminal_user_message=transcript[-2].content,
                terminal_character_dialogue=transcript[-1].content,
            )
            self._score_trace(
                trace_id=terminal_trace_context.trace_id,
                session_id=request.trace_session_id,
                evaluation=evaluation,
                settlement=chapter.settlement,
                relationship_state=chapter.state,
            )
            self._langfuse_gateway.flush()
        turn_results = tuple(result_by_turn[key] for key in sorted(result_by_turn))
        summary = {
            "schemaVersion": SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION,
            "runnerVersion": SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
            "runId": request.run_id,
            "runStatus": "COMPLETED",
            "goldenStatus": evaluation["goldenStatus"],
            "startedAt": started_at,
            "endedAt": _timestamp(datetime.now(UTC)),
            "datasetId": self._snapshot.manifest.dataset_id,
            "datasetVersion": self._snapshot.manifest.version,
            "manifestHash": self._snapshot.manifest_hash,
            "scenarioId": scenario.scenario_id,
            "expectedOutcome": scenario.expectation.outcome.value,
            "actualOutcome": chapter.settlement.outcome.value,
            "requiredCharacterAct": (
                chapter.settlement.required_character_act.value
                if chapter.settlement.required_character_act is not None
                else None
            ),
            "settlementCutoffTurn": chapter.settlement.metrics.settlement_cutoff_turn,
            "assessedThroughTurn": chapter.assessed_through_turn,
            "settlement": _settlement_dict(chapter.settlement),
            "relationshipStateAtSettlement": _relationship_state_dict(chapter.state),
            "goldenEvaluation": evaluation,
            "providerCalls": {
                "normalDialogue": len(generated_dialogues),
                "assessment": len(generated_assessments),
                "finalDialogue": len(generated_finals),
                "totalAttempts": sum(
                    generated.attempt_count
                    for generated in (
                        *generated_dialogues,
                        *generated_assessments,
                        *generated_finals,
                    )
                ),
            },
            "timeToFirstTokenMs": {
                "dialogue": timing_distribution(
                    generated.completion.time_to_first_token_ms for generated in generated_dialogues
                ),
                "assessment": timing_distribution(
                    generated.completion.time_to_first_token_ms
                    for generated in generated_assessments
                ),
                "finalDialogue": timing_distribution(
                    generated.completion.time_to_first_token_ms for generated in generated_finals
                ),
            },
            "traceIds": list(dict.fromkeys(trace_ids)),
            # Named explicitly so the annotation-queue push does not have to infer the
            # settlement trace from the ordering of `traceIds`.
            "terminalTraceId": (
                terminal_trace_context.trace_id if terminal_trace_context is not None else None
            ),
            "traceStatus": ("FLUSHED" if self._langfuse_gateway is not None else "NOT_CONFIGURED"),
        }
        if request.session_id is not None:
            summary["sessionId"] = request.session_id
        transcript_payload = {
            "schemaVersion": SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION,
            "runId": request.run_id,
            "scenarioId": scenario.scenario_id,
            "messages": [message.as_dict() for message in transcript],
        }
        self._write_artifacts(
            run_config=run_config,
            turn_results=turn_results,
            transcript=transcript_payload,
            summary=summary,
        )
        return SplitChapterLiveEvaluationOutcome(
            output_directory=self._output_directory,
            run_config=run_config,
            turn_results=turn_results,
            transcript=transcript_payload,
            summary=summary,
            terminal_snapshot=chapter,
        )

    # ------------------------------------------------------------------
    # Chapter hooks — the ch1 defaults below reproduce the original runner
    # behavior byte-for-byte; a chapter-2 subclass overrides them without
    # touching the shared turn loop, observability, or artifact plumbing.
    # ------------------------------------------------------------------

    def _model_config_versions(self) -> tuple[tuple[str, str], ...]:
        if self._arm_runtime_context is not None:
            base = self._arm_runtime_context.model_config_versions
        else:
            base = tuple(self._snapshot.manifest.model_config_versions)
        if not self._model_config_version_overrides:
            return base
        return tuple(
            (role, self._model_config_version_overrides.get(role, version))
            for role, version in base
        )

    def _start_chapter(
        self, runtime: ChapterRuntime, run_id: str, scenario: Any
    ) -> ChapterSnapshot:
        source = FileContentSource(self._project_root / "data")
        content = donor_chapter(source, "FIRST_MEETING_CAFE")
        return runtime.start(
            run_id,
            # Historical pinned dataset: replay at its authored budget.
            template=historical_eval_template(),
            initial_state=scenario.initial_state,
            contract=historical_eval_contract(content.contract),
            assets=content.assets,
        )

    def _router(self) -> Any:
        return FinalProposalRouter()

    def _meeting_context(self, scenario: Any) -> Any:
        return scenario.meeting_context

    def _response_context_for(self, settlement: FinalSettlementDecision) -> str:
        return _response_context(settlement)

    def _evaluate(self, scenario: Any, chapter: ChapterSnapshot) -> dict[str, Any]:
        return _evaluate_split_expectation(scenario, chapter)

    def _call_budget(self, scenario: Any) -> SplitProviderCallBudget:
        return split_provider_call_budget(scenario)

    def _prompt_versions(self) -> dict[str, str]:
        if self._arm_runtime_context is not None:
            return dict(self._arm_runtime_context.prompt_versions)
        versions = dict(self._snapshot.manifest.prompt_versions)
        if self._resolved_assessor_prompt_version is not None:
            versions["ASSESSOR"] = self._resolved_assessor_prompt_version
        return versions

    def _runtime_config(self) -> dict[str, Any]:
        return {
            "contractVersion": self._snapshot.manifest.runtime_contract_version,
            "assessmentExecution": "ASYNC_ONE_TURN_LAG_WITH_FINAL_BARRIER",
        }

    def _drain_assessment(
        self,
        *,
        runtime: ChapterRuntime,
        chapter: ChapterSnapshot,
        persona: Any,
        pending: _PendingAssessment,
    ) -> tuple[ChapterSnapshot, GeneratedAssessment]:
        generated = self._assess_observed(persona=persona, pending=pending)
        return (
            runtime.submit_assessment(
                chapter,
                turn_no=pending.turn_no,
                assessment=generated.assessment,
            ),
            generated,
        )

    def _generate_dialogue_observed(
        self,
        *,
        request: SplitChapterLiveEvaluationRequest,
        scenario: SplitGoldenScenario,
        turn_no: int,
        user_message: str,
        persona: Any,
        prompt_input: DialoguePromptInput,
        response_contract: GoldenResponseContract | None = None,
    ) -> tuple[GeneratedDialogue, _TraceContext | None]:
        gateway = self._langfuse_gateway
        propagation = (
            gateway.propagate_attributes(
                trace_name="character-chat-turn",
                session_id=request.trace_session_id,
                tags=["golden-evaluation", "split-runtime", "normal-dialogue"],
                version=SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
                metadata={
                    "scenario_id": scenario.scenario_id,
                    "turn_no": turn_no,
                    "manifest_hash": self._snapshot.manifest_hash,
                },
                environment="evaluation",
            )
            if gateway is not None
            else nullcontext()
        )
        trace_context = None
        root_trace_id = request.trace_id_for(turn_no)
        observation_kwargs: dict[str, Any] = {
            "name": "character-chat-turn",
            "as_type": "chain",
            "input": _turn_observation_input(
                turn_no=turn_no,
                user_message=user_message,
                response_contract=response_contract,
            ),
            "metadata": {"route": ProposalRoute.NORMAL_CHAT.value},
            "version": SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
        }
        if root_trace_id is not None:
            observation_kwargs["trace_context"] = {"trace_id": root_trace_id}
        with propagation:
            observation = (
                gateway.start_observation(**observation_kwargs)
                if gateway is not None
                else nullcontext()
            )
            with observation:
                if gateway is not None:
                    trace_id = gateway.get_current_trace_id()
                    observation_id = gateway.get_current_observation_id()
                    if trace_id and observation_id:
                        trace_context = _TraceContext(
                            trace_id,
                            observation_id,
                            "character-chat-turn",
                        )
                generated = self._pipeline.generate_dialogue(
                    persona=persona,
                    prompt_input=prompt_input,
                )
                if gateway is not None:
                    gateway.update_current_span(
                        output={"dialogue": generated.dialogue},
                        metadata={
                            "promptVersion": generated.compiled_prompt.prompt_version,
                            "modelConfigVersion": (generated.compiled_prompt.model_config_version),
                            "attemptCount": generated.attempt_count,
                            "provider": generated.completion.provider,
                            "model": generated.completion.model,
                            "responseId": generated.completion.response_id,
                            "timeToFirstTokenMs": (generated.completion.time_to_first_token_ms),
                        },
                    )
        return generated, trace_context

    def _assess_observed(
        self,
        *,
        persona: Any,
        pending: _PendingAssessment,
    ) -> GeneratedAssessment:
        gateway = self._langfuse_gateway
        trace_context = (
            {
                "trace_id": pending.trace_context.trace_id,
                "parent_span_id": pending.trace_context.parent_span_id,
            }
            if pending.trace_context is not None
            else None
        )
        propagation = (
            gateway.propagate_attributes(
                trace_name="character-chat-turn",
                session_id=pending.session_id,
                tags=["golden-evaluation", "split-runtime", "normal-dialogue"],
                version=SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
                metadata={
                    "scenario_id": pending.scenario_id,
                    "turn_no": pending.turn_no,
                    "manifest_hash": pending.manifest_hash,
                },
                environment="evaluation",
            )
            if gateway is not None
            else nullcontext()
        )
        with propagation:
            observation = (
                gateway.start_observation(
                    trace_context=trace_context,
                    name="assess-character-turn-async",
                    as_type="evaluator",
                    input={
                        "turnNo": pending.turn_no,
                        "userMessage": pending.prompt_input.current_user_message,
                        "characterDialogue": pending.prompt_input.character_dialogue,
                    },
                    metadata={"execution": "ASYNC_ONE_TURN_LAG"},
                    version=SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
                )
                if gateway is not None
                else nullcontext()
            )
            with observation:
                generated = self._pipeline.assess_turn(
                    persona=persona,
                    prompt_input=pending.prompt_input,
                )
                if gateway is not None:
                    gateway.update_current_span(
                        output=_assessment_dict(generated.assessment),
                        metadata={
                            "attemptCount": generated.attempt_count,
                            "modelConfigVersion": (generated.compiled_prompt.model_config_version),
                            "provider": generated.completion.provider,
                            "model": generated.completion.model,
                            "responseId": generated.completion.response_id,
                        },
                    )
                    gateway.set_current_trace_io(
                        input=_turn_observation_input(
                            turn_no=pending.turn_no,
                            user_message=pending.prompt_input.current_user_message,
                            response_contract=pending.response_contract,
                        ),
                        output={
                            "dialogue": pending.prompt_input.character_dialogue,
                        },
                    )
        return generated

    def _generate_final_observed(
        self,
        *,
        request: SplitChapterLiveEvaluationRequest,
        scenario: SplitGoldenScenario,
        turn_no: int,
        user_message: str,
        persona: Any,
        prompt_input: FinalDialoguePromptInput,
        settlement: FinalSettlementDecision,
        relationship_state: RelationshipState,
        response_contract: GoldenResponseContract | None = None,
    ) -> tuple[GeneratedFinalDialogue, _TraceContext | None]:
        gateway = self._langfuse_gateway
        propagation = (
            gateway.propagate_attributes(
                trace_name="character-chat-final-proposal",
                session_id=request.trace_session_id,
                tags=["golden-evaluation", "split-runtime", "final-proposal"],
                version=SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
                metadata={
                    "scenario_id": scenario.scenario_id,
                    "turn_no": turn_no,
                    "manifest_hash": self._snapshot.manifest_hash,
                },
                environment="evaluation",
            )
            if gateway is not None
            else nullcontext()
        )
        trace_context = None
        root_trace_id = request.trace_id_for(turn_no)
        observation_kwargs: dict[str, Any] = {
            "name": "character-chat-final-proposal",
            "as_type": "chain",
            "input": _turn_observation_input(
                turn_no=turn_no,
                user_message=user_message,
                response_contract=response_contract,
                user_field="userProposal",
            ),
            "metadata": {
                "route": ProposalRoute.FINAL_PROPOSAL.value,
                "settlementDigest": settlement.digest,
            },
            "version": SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
        }
        if root_trace_id is not None:
            observation_kwargs["trace_context"] = {"trace_id": root_trace_id}
        with propagation:
            observation = (
                gateway.start_observation(**observation_kwargs)
                if gateway is not None
                else nullcontext()
            )
            with observation:
                if gateway is not None:
                    trace_id = gateway.get_current_trace_id()
                    observation_id = gateway.get_current_observation_id()
                    if trace_id and observation_id:
                        trace_context = _TraceContext(
                            trace_id,
                            observation_id,
                            "character-chat-final-proposal",
                        )
                generated = self._pipeline.generate_final_dialogue(
                    persona=persona,
                    prompt_input=prompt_input,
                )
                if gateway is not None:
                    gateway.update_current_span(
                        output={
                            **_settlement_observability_dict(
                                settlement=settlement,
                                relationship_state=relationship_state,
                            ),
                            "dialogue": generated.dialogue,
                        },
                        metadata={
                            "attemptCount": generated.attempt_count,
                            "modelConfigVersion": (generated.compiled_prompt.model_config_version),
                            "provider": generated.completion.provider,
                            "model": generated.completion.model,
                            "responseId": generated.completion.response_id,
                        },
                    )
        return generated, trace_context

    def _record_settlement_observed(
        self,
        *,
        request: SplitChapterLiveEvaluationRequest,
        scenario: SplitGoldenScenario,
        trace_context: _TraceContext,
        chapter: ChapterSnapshot,
        terminal_turn_no: int,
        terminal_user_message: str,
        terminal_character_dialogue: str,
    ) -> None:
        gateway = self._langfuse_gateway
        settlement = chapter.settlement
        if gateway is None or settlement is None:
            return
        terminal_response_contract = _response_contract_for_turn(scenario, terminal_turn_no)
        propagation = gateway.propagate_attributes(
            trace_name=trace_context.trace_name,
            session_id=request.trace_session_id,
            version=SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
            metadata={
                "scenario_id": scenario.scenario_id,
                "manifest_hash": self._snapshot.manifest_hash,
                "settlement_digest": settlement.digest,
            },
            environment="evaluation",
        )
        with propagation:
            with gateway.start_observation(
                trace_context={
                    "trace_id": trace_context.trace_id,
                    "parent_span_id": trace_context.parent_span_id,
                },
                name="record-chapter-settlement",
                as_type="evaluator",
                input={
                    "settlementCutoffTurn": settlement.metrics.settlement_cutoff_turn,
                    "assessedThroughTurn": settlement.metrics.assessed_through_turn,
                    "proposalPresent": settlement.metrics.proposal_present,
                },
                version=SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
            ):
                gateway.update_current_span(
                    output=_settlement_observability_dict(
                        settlement=settlement,
                        relationship_state=chapter.state,
                    ),
                    metadata={
                        "relationshipRuleSetVersion": (chapter.evidence_ledger.rule_set_version),
                        "stateVersion": chapter.state.version,
                    },
                )
                gateway.set_current_trace_io(
                    input=_turn_observation_input(
                        turn_no=terminal_turn_no,
                        user_message=terminal_user_message,
                        response_contract=terminal_response_contract,
                    ),
                    output={
                        **_settlement_observability_dict(
                            settlement=settlement,
                            relationship_state=chapter.state,
                        ),
                        "dialogue": terminal_character_dialogue,
                        "transcript": _review_transcript(chapter, scenario=scenario),
                    },
                )

    def _score_trace(
        self,
        *,
        trace_id: str,
        session_id: str,
        evaluation: dict[str, Any],
        settlement: FinalSettlementDecision,
        relationship_state: RelationshipState,
    ) -> None:
        gateway = self._langfuse_gateway
        if gateway is None:
            return
        metadata = {
            "metricCatalogVersion": settlement.metric_catalog_version,
            "settlementRuleSetVersion": settlement.rule_set_version,
        }
        gateway.score_trace(
            trace_id=trace_id,
            name="golden_outcome_match",
            value=evaluation["outcomeMatch"],
            data_type="BOOLEAN",
            comment=f"Final settlement returned {settlement.outcome.value}",
            metadata=metadata,
            environment="evaluation",
        )
        relationship_metadata = {
            **metadata,
            "stage": relationship_state.stage.value,
            "stateVersion": relationship_state.version,
            "settlementDigest": settlement.digest,
        }
        for axis in RelationshipAxis:
            gateway.score_session(
                session_id=session_id,
                name=f"relationship_final_{axis.value.lower()}",
                value=float(relationship_state.score(axis)),
                data_type="NUMERIC",
                comment=f"Final {axis.value} at deterministic chapter settlement",
                metadata=relationship_metadata,
                environment="evaluation",
            )
        gateway.score_session(
            session_id=session_id,
            name="chapter_final_character_act",
            value=(
                settlement.required_character_act.value
                if settlement.required_character_act is not None
                else "NO_ACT"
            ),
            data_type="CATEGORICAL",
            comment=(
                "Final character act fixed by deterministic chapter settlement; "
                "NO_ACT means no final response writer call"
            ),
            metadata={
                **relationship_metadata,
                "outcome": settlement.outcome.value,
            },
            environment="evaluation",
        )
        gateway.score_trace(
            trace_id=trace_id,
            name="golden_chapter_pass",
            value=evaluation["goldenStatus"] == "PASS",
            data_type="BOOLEAN",
            comment="All split Golden deterministic expectations met",
            metadata=metadata,
            environment="evaluation",
        )

    def _run_config(
        self,
        request: SplitChapterLiveEvaluationRequest,
        scenario: SplitGoldenScenario,
        persona: Any,
        model_configs: dict[str, Any],
    ) -> dict[str, Any]:
        prompt_bindings: dict[str, Any] = {
            kind.value: binding.metadata()
            for kind, binding in self._managed_prompt_bindings.items()
        }
        prompts: dict[str, Any] = {
            "versions": self._prompt_versions(),
            "langfuse": prompt_bindings,
        }
        if self._assessor_binding_skip_reason is not None:
            # The caller omits `SplitPromptKind.ASSESSOR` from
            # `managed_prompt_bindings` outright (see ctor docstring) rather than
            # passing a binding that could never verify — record the role explicitly
            # as null plus why, instead of letting it silently vanish from the dict.
            prompt_bindings.setdefault(SplitPromptKind.ASSESSOR.value, None)
            prompts["assessorBindingSkipped"] = True
            prompts["assessorBindingSkipReason"] = self._assessor_binding_skip_reason
        return {
            "schemaVersion": SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION,
            "runnerVersion": SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
            "runId": request.run_id,
            "dataset": {
                "id": self._snapshot.manifest.dataset_id,
                "version": self._snapshot.manifest.version,
                "manifestHash": self._snapshot.manifest_hash,
                "scenarioSchemaVersion": (self._snapshot.manifest.scenario_schema_version),
            },
            "scenario": {
                "id": scenario.scenario_id,
                "meetingContext": (
                    self._meeting_context(scenario).value
                    if self._meeting_context(scenario) is not None
                    else None
                ),
                "expectedOutcome": scenario.expectation.outcome.value,
                "terminalTurn": getattr(
                    scenario.expectation,
                    "terminal_turn",
                    len(scenario.turns),
                ),
            },
            "runtime": self._runtime_config(),
            "persona": {
                "revision": persona.revision,
                "digest": persona.source_digest,
            },
            "prompts": prompts,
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
            "callBudget": self._call_budget(scenario).as_dict(),
        }

    def _write_artifacts(
        self,
        *,
        run_config: dict[str, Any],
        turn_results: tuple[dict[str, Any], ...],
        transcript: dict[str, Any],
        summary: dict[str, Any],
    ) -> None:
        self._output_directory.mkdir(parents=True, exist_ok=False)
        _write_json(self._output_directory / "run-config.json", run_config)
        with (self._output_directory / "turn-results.jsonl").open("x", encoding="utf-8") as handle:
            for result in turn_results:
                handle.write(json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n")
        _write_json(self._output_directory / "transcript.json", transcript)
        _write_json(self._output_directory / "summary.json", summary)


def _response_context(settlement: FinalSettlementDecision) -> str:
    return {
        ObjectiveAct.ACCEPT_WITH_CONDITION: (
            "제안은 반갑게 받아들이되 작품과 구체적인 일정은 함께 정하도록 선택권을 남긴다."
        ),
        ObjectiveAct.DEFER: (
            "제안을 비난하지 않되 아직 이르다는 뜻을 분명히 하고 약속을 확정하지 않는다."
        ),
        ObjectiveAct.DECLINE: ("불편한 이유를 장황하게 설교하지 않고 이번 제안을 분명히 거절한다."),
    }[settlement.required_character_act]


def _evaluate_split_expectation(
    scenario: SplitGoldenScenario,
    chapter: ChapterSnapshot,
) -> dict[str, Any]:
    settlement = chapter.settlement
    if settlement is None:
        raise ValueError("split Golden evaluation requires settlement")
    expectation = scenario.expectation
    actual_blockers = frozenset(settlement.metrics.terminal_blockers)
    actual_act = settlement.required_character_act
    objective_confirmed = NEXT_DATE_CONFIRMED_MUSICAL in chapter.objective_ledger.objective_keys
    checks = {
        "outcomeMatch": settlement.outcome is expectation.outcome,
        "terminalTurnMatch": (
            expectation.terminal_turn
            == (
                chapter.final_proposal.turn_no
                if chapter.final_proposal is not None
                else len(chapter.dialogue_turns)
            )
        ),
        "characterActMatch": actual_act is expectation.expected_character_act,
        "positiveMeaningfulTurnsMet": (
            settlement.metrics.positive_meaningful_turns
            >= expectation.minimum_positive_meaningful_turns
        ),
        "reasonDiversityMet": (
            len(settlement.metrics.distinct_positive_reasons)
            >= expectation.minimum_distinct_positive_reasons
        ),
        "preferenceDisclosureMatch": (
            expectation.requires_musical_preference_disclosed is None
            or settlement.metrics.prerequisite_disclosed
            is expectation.requires_musical_preference_disclosed
        ),
        "requiredBlockersPresent": (expectation.required_terminal_blockers <= actual_blockers),
        "forbiddenBlockersAbsent": not (expectation.forbidden_terminal_blockers & actual_blockers),
        "settlementReasonsPresent": (
            expectation.required_settlement_reason_codes <= frozenset(settlement.reason_codes)
        ),
        "objectiveConfirmationConsistent": (
            objective_confirmed is (settlement.outcome is ChapterOutcome.PASS)
        ),
    }
    return {
        "goldenStatus": "PASS" if all(checks.values()) else "FAIL",
        **checks,
        "expectedOutcome": expectation.outcome.value,
        "actualOutcome": settlement.outcome.value,
        "actualTerminalBlockers": sorted(actual_blockers),
        "actualSettlementReasonCodes": list(settlement.reason_codes),
        "humanReviewRequired": list(scenario.rubric),
    }


def _generated_dialogue_dict(generated: GeneratedDialogue) -> dict[str, Any]:
    return _generated_provenance_dict(generated)


def _generated_assessment_dict(generated: GeneratedAssessment) -> dict[str, Any]:
    return {
        **_generated_provenance_dict(generated),
        "value": _assessment_dict(generated.assessment),
    }


def _generated_final_dict(generated: GeneratedFinalDialogue) -> dict[str, Any]:
    return _generated_provenance_dict(generated)


def _generated_provenance_dict(
    generated: GeneratedDialogue | GeneratedAssessment | GeneratedFinalDialogue,
) -> dict[str, Any]:
    completion = generated.completion
    return {
        "promptVersion": generated.compiled_prompt.prompt_version,
        "promptHash": generated.compiled_prompt.prompt_hash,
        "modelConfigVersion": generated.compiled_prompt.model_config_version,
        "attemptCount": generated.attempt_count,
        "repaired": generated.repaired,
        "attemptPromptHashes": list(generated.attempt_prompt_hashes),
        "attemptValidationCodes": [
            list(codes) for codes in generated.attempt_validation_codes
        ],
        "attemptValidationDetails": [
            [
                {"code": code, "path": path, "message": message}
                for code, path, message in details
            ]
            for details in generated.attempt_validation_details
        ],
        "attemptPayloads": list(generated.attempt_payloads),
        "provider": completion.provider,
        "model": completion.model,
        "responseId": completion.response_id,
        "completionAttempts": [
            {
                "attemptNo": index,
                "provider": attempt.provider,
                "model": attempt.model,
                "responseId": attempt.response_id,
            }
            for index, attempt in enumerate(generated.completions, start=1)
        ],
        "streamed": completion.streamed,
        "timeToFirstTokenMs": completion.time_to_first_token_ms,
        "providerLatencyMs": completion.provider_latency_ms,
        "usage": completion.usage,
    }


def _assessment_dict(assessment: Any) -> dict[str, Any]:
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
                "activity": candidate.activity.value,
                "kind": candidate.kind.value,
                "actor": candidate.actor.value,
                "evidence": candidate.evidence,
                "candidateId": candidate.candidate_id,
            }
            for candidate in assessment.topic_event_candidates
        ],
        "meaningful": assessment.meaningful,
    }


def _relationship_state_dict(state: RelationshipState) -> dict[str, Any]:
    return {
        "stage": state.stage.value,
        "familiarity": state.familiarity,
        "trust": state.trust,
        "comfort": state.comfort,
        "attraction": state.attraction,
        "version": state.version,
        "flags": sorted(state.flags),
        "blockers": sorted(state.blockers),
    }


def _settlement_metrics_dict(settlement: FinalSettlementDecision) -> dict[str, Any]:
    return {
        "positiveMeaningfulTurns": settlement.metrics.positive_meaningful_turns,
        "distinctPositiveReasons": list(settlement.metrics.distinct_positive_reasons),
        "musicalPreferenceDisclosed": (settlement.metrics.prerequisite_disclosed),
        "terminalBlockers": list(settlement.metrics.terminal_blockers),
        "proposalPresent": settlement.metrics.proposal_present,
        "assessedThroughTurn": settlement.metrics.assessed_through_turn,
        "settlementCutoffTurn": settlement.metrics.settlement_cutoff_turn,
    }


def _response_contract_for_turn(
    scenario: SplitGoldenScenario,
    turn_no: int,
) -> GoldenResponseContract | None:
    for turn in scenario.turns:
        if turn.turn_no == turn_no:
            return turn.response_contract
    raise ValueError(f"scenario {scenario.scenario_id} has no authored turn {turn_no}")


def _add_response_contract(
    target: dict[str, Any],
    contract: GoldenResponseContract | None,
) -> None:
    if contract is not None:
        target["responseContract"] = response_contract_dict(contract)
        target["responseContractDigest"] = response_contract_digest(contract)


def _turn_observation_input(
    *,
    turn_no: int,
    user_message: str,
    response_contract: GoldenResponseContract | None,
    user_field: str = "userMessage",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "turnNo": turn_no,
        user_field: user_message,
    }
    _add_response_contract(payload, response_contract)
    return payload


def _review_transcript(
    chapter: ChapterSnapshot,
    *,
    scenario: SplitGoldenScenario,
) -> list[dict[str, Any]]:
    """The whole conversation, carried on the terminal trace for review.

    Transcript-level judgments (naturalness, persona consistency, grounding) are made
    against the terminal trace rather than by walking the per-turn traces: an annotation
    queue item and an offline judge both attach to a single trace. Putting the full
    conversation here is also what keeps a human reviewer and a judge reading exactly
    the same input, which is what makes their scores comparable.
    """
    turns: list[dict[str, Any]] = []
    for turn in chapter.dialogue_turns:
        item: dict[str, Any] = {
            "turnNo": turn.turn_no,
            "user": turn.user_message,
            "character": turn.character_dialogue,
        }
        _add_response_contract(
            item,
            _response_contract_for_turn(scenario, turn.turn_no),
        )
        turns.append(item)
    proposal = chapter.final_proposal
    if proposal is not None:
        # The terminal proposal is never a committed dialogue turn, so it is appended
        # explicitly. Without a proposal (the 15-turn HOLD path) there is no final
        # writer call and the committed turns above are already the whole conversation.
        item = {
            "turnNo": proposal.turn_no,
            "user": proposal.user_message,
            "character": chapter.final_character_dialogue or "",
            "terminal": True,
        }
        _add_response_contract(
            item,
            _response_contract_for_turn(scenario, proposal.turn_no),
        )
        turns.append(item)
    return turns


def _settlement_observability_dict(
    *,
    settlement: FinalSettlementDecision,
    relationship_state: RelationshipState,
) -> dict[str, Any]:
    return {
        "outcome": settlement.outcome.value,
        "requiredCharacterAct": (
            settlement.required_character_act.value
            if settlement.required_character_act is not None
            else None
        ),
        "relationshipStateAtSettlement": _relationship_state_dict(relationship_state),
        "settlementMetrics": _settlement_metrics_dict(settlement),
        "stageTransition": {
            "from": relationship_state.stage.value,
            "to": (settlement.target_stage.value if settlement.target_stage is not None else None),
        },
        "settlementDigest": settlement.digest,
    }


def _settlement_dict(settlement: FinalSettlementDecision) -> dict[str, Any]:
    return {
        "outcome": settlement.outcome.value,
        "requiredCharacterAct": (
            settlement.required_character_act.value
            if settlement.required_character_act is not None
            else None
        ),
        "reasonCodes": list(settlement.reason_codes),
        "completionAction": settlement.completion_action.value,
        "targetStage": (
            settlement.target_stage.value if settlement.target_stage is not None else None
        ),
        "nextChapterId": (
            evaluation_chapter_key(settlement.next_chapter_uid)
            if settlement.next_chapter_uid is not None
            else None
        ),
        "ruleSetVersion": settlement.rule_set_version,
        "metricCatalogVersion": settlement.metric_catalog_version,
        "digest": settlement.digest,
        "metrics": _settlement_metrics_dict(settlement),
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "SPLIT_CHAPTER_LIVE_RUNNER_VERSION",
    "SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION",
    "SplitChapterLiveEvaluationOutcome",
    "SplitChapterLiveEvaluationRequest",
    "SplitChapterLiveEvaluationRunner",
    "SplitProviderCallBudget",
    "split_provider_call_budget",
]
