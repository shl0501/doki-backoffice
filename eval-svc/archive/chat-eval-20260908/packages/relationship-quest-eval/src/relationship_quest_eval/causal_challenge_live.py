from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.application.chapter_generation import R5SplitGenerationContext
from relationship_quest_chat.application.chapter_runtime import ChapterSnapshot
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.proposal_router import (
    ProposalRoute,
    ProposalRouteDecision,
)
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5

from relationship_quest_eval.causal_challenge_loader import (
    CausalChallengeDatasetError,
)
from relationship_quest_eval.causal_challenge_models import (
    CausalChallengeAssetType,
    CausalChallengeDatasetSnapshot,
    CausalChallengeScenario,
)
from relationship_quest_eval.first_date_chapter_live import (
    FirstDateChapterLiveEvaluationRunner,
)
from relationship_quest_eval.some_date_chapter_live import (
    SomeDateChapterLiveEvaluationRunner,
)
from relationship_quest_eval.split_chapter_live import (
    EvaluationArmRuntimeContext,
    SplitChapterLiveEvaluationOutcome,
    SplitChapterLiveEvaluationRequest,
    SplitChapterLiveEvaluationRunner,
    SplitProviderCallBudget,
)


@dataclass(frozen=True, slots=True)
class CausalChallengeRouteDiagnostic:
    turn_no: int
    expected_route: ProposalRoute
    observed_route: ProposalRoute

    @property
    def matches(self) -> bool:
        return self.expected_route is self.observed_route

    def as_dict(self) -> dict[str, object]:
        return {
            "turnNo": self.turn_no,
            "expectedRoute": self.expected_route.value,
            "observedRoute": self.observed_route.value,
            "matches": self.matches,
        }


_CONTRACT_FACTORIES = {
    "FIRST_MEETING_CAFE": first_meeting_contract,
    "FIRST_DATE_MUSICAL": first_date_contract,
    "SOME_DATE_YAJANG": some_date_contract,
}


def _chapter_contract(chapter_id: str, *, project_root: Path | None = None) -> ChapterContract:
    """Evaluation-only contract over the git `data/chapters` asset file."""

    assets = (
        load_chapter_assets(chapter_id, directory=project_root / "data" / "chapters")
        if project_root is not None
        else load_chapter_assets(chapter_id)
    )
    return _CONTRACT_FACTORIES[chapter_id](assets=assets)


def diagnose_causal_challenge_routes(
    scenario: CausalChallengeScenario,
) -> tuple[CausalChallengeRouteDiagnostic, ...]:
    contract = _chapter_contract(scenario.chapter_id)
    router = router_for(contract.terminal_action)
    final_turn = len(scenario.turns)
    return tuple(
        CausalChallengeRouteDiagnostic(
            turn_no=turn.turn_no,
            expected_route=(
                ProposalRoute.FINAL_PROPOSAL
                if turn.turn_no == final_turn
                else ProposalRoute.NORMAL_CHAT
            ),
            observed_route=router.route(turn.user_message).route,
        )
        for turn in scenario.turns
    )


def causal_challenge_provider_call_budget(
    scenario: CausalChallengeScenario,
) -> SplitProviderCallBudget:
    normal_turns = len(scenario.turns) - 1
    return SplitProviderCallBudget(
        normal_dialogue=normal_turns,
        assessment=normal_turns,
        final_dialogue=1,
    )


def build_causal_challenge_arm_runtime_context(
    *,
    snapshot: CausalChallengeDatasetSnapshot,
    scenario: CausalChallengeScenario,
    project_root: Path,
) -> EvaluationArmRuntimeContext:
    """Build the exact persona, memory and runtime pins for one challenge arm."""

    if snapshot.scenario_map().get(scenario.scenario_id) is not scenario:
        raise CausalChallengeDatasetError(
            "scenario is not the canonical object from the challenge snapshot"
        )
    runtime_pin = snapshot.runtime_pin_for(scenario.chapter_id)

    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        scenario.persona_revision
    )
    if not isinstance(persona, PersonaSpecV5):
        raise CausalChallengeDatasetError("challenge arm persona must resolve to PersonaSpecV5")
    profile = LocalRelationshipProfileRegistry(
        project_root / "data" / "relationship_profiles"
    ).resolve(scenario.relationship_profile_revision)
    contract = _chapter_contract(scenario.chapter_id, project_root=project_root)
    profile.validate_for(persona=persona, contract=contract)
    _verify_runtime_asset_pin(
        snapshot,
        asset_type=CausalChallengeAssetType.PERSONA,
        revision=scenario.persona_revision,
        digest=persona.source_digest,
    )
    _verify_runtime_asset_pin(
        snapshot,
        asset_type=CausalChallengeAssetType.RELATIONSHIP_PROFILE,
        revision=scenario.relationship_profile_revision,
        digest=profile.source_digest,
    )
    prior = snapshot.context_archives_for(scenario.scenario_id)
    generation_context = R5SplitGenerationContext(
        persona=persona,
        relationship_profile=profile,
        required_predecessors=tuple(archive.chapter_uid for archive in prior),
    )
    return EvaluationArmRuntimeContext(
        arm="candidate",
        chapter_id=scenario.chapter_id,
        persona=persona,
        prompt_versions=runtime_pin.prompt_versions,
        model_config_versions=runtime_pin.model_config_versions,
        r5_generation_context=generation_context,
        prior_chapter_transcripts=prior,
        assessor_vocabulary=snapshot.manifest.assessor_vocabulary,
    )


def _verify_runtime_asset_pin(
    snapshot: CausalChallengeDatasetSnapshot,
    *,
    asset_type: CausalChallengeAssetType,
    revision: str,
    digest: str,
) -> None:
    pins = tuple(
        source
        for source in snapshot.manifest.asset_sources
        if source.asset_type is asset_type and source.revision == revision
    )
    if len(pins) != 1 or pins[0].digest != digest:
        raise CausalChallengeDatasetError(
            f"challenge runtime asset differs from manifest pin: {asset_type.value}:{revision}"
        )


class _CausalChallengeRunnerMixin:
    """Replace legacy scenario envelopes while retaining the production turn loop."""

    challenge_chapter_id: str

    def run(
        self,
        request: SplitChapterLiveEvaluationRequest,
    ) -> SplitChapterLiveEvaluationOutcome:
        scenario = self._snapshot.scenario_map().get(request.scenario_id)
        if scenario is None:
            raise ValueError(f"unknown causal challenge scenario: {request.scenario_id}")
        if scenario.chapter_id != self.challenge_chapter_id:
            raise ValueError(
                "causal challenge runner chapter differs from scenario: "
                f"{self.challenge_chapter_id} != {scenario.chapter_id}"
            )
        arm = self._arm_runtime_context
        if arm is None or arm.r5_generation_context is None:
            raise ValueError("causal challenge runner requires a challenge arm runtime context")
        context = arm.r5_generation_context
        if (
            arm.chapter_id != scenario.chapter_id
            or arm.assessor_vocabulary != self._snapshot.manifest.assessor_vocabulary
            or context.persona.revision != scenario.persona_revision
            or context.relationship_profile.revision != scenario.relationship_profile_revision
            or arm.prior_chapter_transcripts
            != self._snapshot.context_archives_for(scenario.scenario_id)
        ):
            raise ValueError(
                "causal challenge arm context differs from the authored scenario or fixture"
            )
        rules = self._relationship_rules
        if (
            rules is None
            or rules.version != self._snapshot.manifest.relationship_rule_set_version
        ):
            raise ValueError(
                "causal challenge runner relationship rules differ from the dataset pin"
            )
        self._active_challenge_scenario = scenario
        try:
            return super().run(request)
        finally:
            del self._active_challenge_scenario

    def _router(self) -> Any:
        try:
            scenario = self._active_challenge_scenario
        except AttributeError as error:
            raise ValueError("causal challenge router requires an active scenario") from error
        return _AuthoredChallengeRouter(scenario)

    def _evaluate(
        self,
        scenario: CausalChallengeScenario,
        chapter: ChapterSnapshot,
    ) -> dict[str, Any]:
        settlement = chapter.settlement
        if settlement is None:
            raise ValueError("causal challenge evaluation requires settlement")
        expected_terminal_turn = len(scenario.turns)
        actual_terminal_turn = (
            chapter.final_proposal.turn_no if chapter.final_proposal is not None else None
        )
        route_diagnostics = diagnose_causal_challenge_routes(scenario)
        router_matches = all(item.matches for item in route_diagnostics)
        checks = {
            "terminalRouteMatch": (
                actual_terminal_turn == expected_terminal_turn and router_matches
            ),
            "outcomeMatch": settlement.outcome is scenario.expectation.outcome,
            "characterActMatch": (
                settlement.required_character_act is scenario.expectation.expected_character_act
            ),
        }
        return {
            "goldenStatus": "PASS" if all(checks.values()) else "FAIL",
            **checks,
            "expectedTerminalTurn": expected_terminal_turn,
            "actualTerminalTurn": actual_terminal_turn,
            "routerDiagnostics": [item.as_dict() for item in route_diagnostics],
            "expectedOutcome": scenario.expectation.outcome.value,
            "actualOutcome": settlement.outcome.value,
            "expectedCharacterAct": (scenario.expectation.expected_character_act.value),
            "actualCharacterAct": (
                settlement.required_character_act.value
                if settlement.required_character_act is not None
                else None
            ),
            "actualTerminalBlockers": sorted(settlement.metrics.terminal_blockers),
            "actualSettlementReasonCodes": list(settlement.reason_codes),
            "humanReviewRequired": list(scenario.rubric),
        }

    def _call_budget(self, scenario: CausalChallengeScenario) -> SplitProviderCallBudget:
        return causal_challenge_provider_call_budget(scenario)

    def _runtime_config(self) -> dict[str, Any]:
        contract = _chapter_contract(
            self.challenge_chapter_id, project_root=self._project_root
        )
        return {
            "contractVersion": {
                "FIRST_MEETING_CAFE": ("split-dialogue-async-assessment-final-settlement-v1"),
                "FIRST_DATE_MUSICAL": "chapter-contract-first-date-v1",
                "SOME_DATE_YAJANG": "chapter-contract-some-date-v1",
            }[contract.chapter_key],
            "chapterId": contract.chapter_key,
            "terminalAction": contract.terminal_action.value,
            "assessmentExecution": "ASYNC_ONE_TURN_LAG_WITH_FINAL_BARRIER",
            "evaluationEnvelope": "CAUSAL_CHALLENGE",
            "relationshipRuleSetVersion": (
                self._snapshot.manifest.relationship_rule_set_version
            ),
            "assessorVocabulary": self._snapshot.manifest.assessor_vocabulary,
        }


class _AuthoredChallengeRouter:
    """Finish the authored trajectory while production routing is scored separately."""

    def __init__(self, scenario: CausalChallengeScenario) -> None:
        self._messages = {turn.user_message: turn.turn_no for turn in scenario.turns}
        if len(self._messages) != len(scenario.turns):
            raise ValueError(
                f"scenario {scenario.scenario_id} repeats an exact user message; "
                "authored route replay would be ambiguous"
            )
        self._terminal_turn = len(scenario.turns)

    @property
    def version(self) -> str:
        return "causal-challenge-authored-route-replay-v1"

    def route(self, user_message: str) -> ProposalRouteDecision:
        try:
            turn_no = self._messages[user_message]
        except KeyError as error:
            raise ValueError(
                "causal challenge router received a message outside the authored scenario"
            ) from error
        if turn_no == self._terminal_turn:
            return ProposalRouteDecision(
                route=ProposalRoute.FINAL_PROPOSAL,
                evidence=user_message,
            )
        return ProposalRouteDecision(route=ProposalRoute.NORMAL_CHAT)


class FirstMeetingCausalChallengeRunner(
    _CausalChallengeRunnerMixin,
    SplitChapterLiveEvaluationRunner,
):
    challenge_chapter_id = "FIRST_MEETING_CAFE"


class FirstDateCausalChallengeRunner(
    _CausalChallengeRunnerMixin,
    FirstDateChapterLiveEvaluationRunner,
):
    challenge_chapter_id = "FIRST_DATE_MUSICAL"


class SomeDateCausalChallengeRunner(
    _CausalChallengeRunnerMixin,
    SomeDateChapterLiveEvaluationRunner,
):
    challenge_chapter_id = "SOME_DATE_YAJANG"


CAUSAL_CHALLENGE_RUNNERS = {
    "FIRST_MEETING_CAFE": FirstMeetingCausalChallengeRunner,
    "FIRST_DATE_MUSICAL": FirstDateCausalChallengeRunner,
    "SOME_DATE_YAJANG": SomeDateCausalChallengeRunner,
}


__all__ = [
    "CAUSAL_CHALLENGE_RUNNERS",
    "CausalChallengeRouteDiagnostic",
    "FirstDateCausalChallengeRunner",
    "FirstMeetingCausalChallengeRunner",
    "SomeDateCausalChallengeRunner",
    "causal_challenge_provider_call_budget",
    "build_causal_challenge_arm_runtime_context",
    "diagnose_causal_challenge_routes",
]
