from __future__ import annotations

from dataclasses import dataclass

from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.models import RelationshipState

from relationship_quest_eval.chapter_models import GoldenChapterTurn
from relationship_quest_eval.models import GoldenSplit
from relationship_quest_eval.modular_golden import ModularGoldenContext


@dataclass(frozen=True, slots=True)
class SplitGoldenExpectation:
    outcome: ChapterOutcome
    expected_final_route: ProposalRoute
    terminal_turn: int
    minimum_positive_meaningful_turns: int
    minimum_distinct_positive_reasons: int
    requires_musical_preference_disclosed: bool | None
    required_terminal_blockers: frozenset[str]
    forbidden_terminal_blockers: frozenset[str]
    expected_character_act: ObjectiveAct | None
    required_settlement_reason_codes: frozenset[str]


@dataclass(frozen=True, slots=True)
class SplitGoldenScenario:
    scenario_id: str
    split: GoldenSplit
    chapter_id: str
    scene_key: str
    meeting_context: MeetingContext
    initial_state: RelationshipState
    turns: tuple[GoldenChapterTurn, ...]
    expectation: SplitGoldenExpectation
    rubric: tuple[str, ...]
    label_rationale: str


@dataclass(frozen=True, slots=True)
class SplitGoldenManifest:
    dataset_id: str
    version: str
    status: str
    scenario_schema_version: str
    persona_revision: str
    runtime_contract_version: str
    prompt_versions: tuple[tuple[str, str], ...]
    model_config_versions: tuple[tuple[str, str], ...]
    relationship_rule_set_version: str
    chapter_template_version: str
    proposal_router_version: str
    settlement_rule_set_version: str
    metric_catalog_version: str
    topic_event_rule_set_version: str
    objective_event_rule_set_version: str
    expected_outcomes: tuple[tuple[ChapterOutcome, int], ...]
    created_at: str
    modular_context: ModularGoldenContext | None = None


@dataclass(frozen=True, slots=True)
class SplitGoldenDatasetSnapshot:
    manifest: SplitGoldenManifest
    manifest_hash: str
    scenarios: tuple[SplitGoldenScenario, ...]

    def scenario_map(self) -> dict[str, SplitGoldenScenario]:
        return {scenario.scenario_id: scenario for scenario in self.scenarios}


__all__ = [
    "SplitGoldenDatasetSnapshot",
    "SplitGoldenExpectation",
    "SplitGoldenManifest",
    "SplitGoldenScenario",
]
