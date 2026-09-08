"""Chapter-3 (`SOME_DATE_YAJANG`) adapter over the shared split live turn loop."""

from __future__ import annotations

from typing import Any

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterSnapshot,
)
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.chapter.settlement import FinalSettlementDecision
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.objective.models import ObjectiveAct

from relationship_quest_eval.historical_budgets import historical_eval_contract
from relationship_quest_eval.legacy.split_compiler import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    SOME_DATE_ASSESSOR_PROMPT_VERSION,
    SOME_DATE_DIALOGUE_PROMPT_VERSION,
    SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
)
from relationship_quest_eval.some_date_golden_loader import (
    SomeDateGoldenScenario,
)
from relationship_quest_eval.split_chapter_live import (
    SplitChapterLiveEvaluationRunner,
    SplitProviderCallBudget,
)

SOME_DATE_CONFESS_ROUTE = "CONFESS"

SOME_DATE_MODEL_CONFIG_VERSIONS: tuple[tuple[str, str], ...] = (
    ("DIALOGUE", DIALOGUE_MODEL_CONFIG_VERSION),
    ("ASSESSOR", ASSESSOR_MODEL_CONFIG_VERSION),
    ("FINAL_DIALOGUE", FINAL_DIALOGUE_MODEL_CONFIG_VERSION),
)

SOME_DATE_PROMPT_VERSIONS: dict[str, str] = {
    "DIALOGUE": SOME_DATE_DIALOGUE_PROMPT_VERSION,
    "ASSESSOR": SOME_DATE_ASSESSOR_PROMPT_VERSION,
    "FINAL_DIALOGUE": SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
}

_SOME_DATE_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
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
}


def some_date_provider_call_budget(
    scenario: SomeDateGoldenScenario,
) -> SplitProviderCallBudget:
    final_is_proposal = scenario.expectation.expected_final_route == SOME_DATE_CONFESS_ROUTE
    normal_turns = len(scenario.turns) - int(final_is_proposal)
    return SplitProviderCallBudget(
        normal_dialogue=normal_turns,
        assessment=normal_turns,
        final_dialogue=int(final_is_proposal),
    )


class SomeDateChapterLiveEvaluationRunner(SplitChapterLiveEvaluationRunner):
    """Runs Ch3 without duplicating Ch1/Ch2 turn, tracing, or artifact plumbing."""

    def __init__(
        self,
        *,
        contract: ChapterContract | None = None,
        assets: ChapterPromptAssets | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        if assets is None:
            assets = load_chapter_assets(
                contract.chapter_key if contract is not None else "SOME_DATE_YAJANG"
            )
        self._assets = assets
        # Historical pinned dataset replay: budget comes from the dataset's era.
        self._contract = historical_eval_contract(
            contract if contract is not None else some_date_contract(assets=assets)
        )

    def _model_config_versions(self) -> tuple[tuple[str, str], ...]:
        if self._arm_runtime_context is not None:
            return self._arm_runtime_context.model_config_versions
        return SOME_DATE_MODEL_CONFIG_VERSIONS

    def _start_chapter(
        self, runtime: ChapterRuntime, run_id: str, scenario: Any
    ) -> ChapterSnapshot:
        return runtime.start(
            run_id,
            contract=self._contract,
            assets=self._assets,
            initial_state=scenario.initial_state,
        )

    def _router(self) -> Any:
        return router_for(self._contract.terminal_action)

    def _meeting_context(self, scenario: Any) -> Any:
        return None

    def _response_context_for(self, settlement: FinalSettlementDecision) -> str:
        if settlement.required_character_act is None:
            raise ValueError("some-date final dialogue requires a character act")
        return _SOME_DATE_RESPONSE_CONTEXTS[settlement.required_character_act]

    def _evaluate(self, scenario: Any, chapter: ChapterSnapshot) -> dict[str, Any]:
        return _evaluate_some_date_expectation(
            scenario,
            chapter,
            contract=self._contract,
        )

    def _call_budget(self, scenario: Any) -> SplitProviderCallBudget:
        return some_date_provider_call_budget(scenario)

    def _prompt_versions(self) -> dict[str, str]:
        if self._arm_runtime_context is not None:
            return dict(self._arm_runtime_context.prompt_versions)
        versions = dict(SOME_DATE_PROMPT_VERSIONS)
        if self._resolved_assessor_prompt_version is not None:
            versions["ASSESSOR"] = self._resolved_assessor_prompt_version
        return versions

    def _runtime_config(self) -> dict[str, Any]:
        return {
            "contractVersion": "chapter-contract-some-date-v1",
            "chapterId": self._contract.chapter_key,
            "terminalAction": self._contract.terminal_action.value,
            "assessmentExecution": "ASYNC_ONE_TURN_LAG_WITH_FINAL_BARRIER",
        }


def _evaluate_some_date_expectation(
    scenario: SomeDateGoldenScenario,
    chapter: ChapterSnapshot,
    *,
    contract: ChapterContract,
) -> dict[str, Any]:
    settlement = chapter.settlement
    if settlement is None:
        raise ValueError("some-date Golden evaluation requires settlement")
    expectation = scenario.expectation
    actual_blockers = frozenset(settlement.metrics.terminal_blockers)
    required_reason = contract.gate_table.required_reason_code
    required_reason_present = (
        required_reason is not None
        and required_reason in settlement.metrics.distinct_positive_reasons
    )
    checks = {
        "outcomeMatch": settlement.outcome is expectation.outcome,
        "terminalTurnMatch": expectation.terminal_turn
        == (
            chapter.final_proposal.turn_no
            if chapter.final_proposal is not None
            else len(chapter.dialogue_turns)
        ),
        "characterActMatch": (
            settlement.required_character_act is expectation.expected_character_act
        ),
        "readinessMetWhenPass": (
            expectation.outcome is not ChapterOutcome.PASS
            or (
                settlement.metrics.positive_meaningful_turns
                >= expectation.minimum_positive_meaningful_turns
                and len(settlement.metrics.distinct_positive_reasons)
                >= expectation.minimum_distinct_positive_reasons
            )
        ),
        "vulnerabilityDisclosureMatch": (
            expectation.requires_vulnerability_disclosed is None
            or settlement.metrics.prerequisite_disclosed
            is expectation.requires_vulnerability_disclosed
        ),
        "requiredReasonMatch": (
            expectation.requires_thoughtful_self_disclosure_reason is None
            or required_reason_present is expectation.requires_thoughtful_self_disclosure_reason
        ),
        "requiredBlockersPresent": (expectation.required_terminal_blockers <= actual_blockers),
        "forbiddenBlockersAbsent": not (expectation.forbidden_terminal_blockers & actual_blockers),
        "settlementReasonsPresent": (
            expectation.required_settlement_reason_codes <= frozenset(settlement.reason_codes)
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


__all__ = [
    "SOME_DATE_CONFESS_ROUTE",
    "SOME_DATE_MODEL_CONFIG_VERSIONS",
    "SOME_DATE_PROMPT_VERSIONS",
    "SomeDateChapterLiveEvaluationRunner",
    "some_date_provider_call_budget",
]
