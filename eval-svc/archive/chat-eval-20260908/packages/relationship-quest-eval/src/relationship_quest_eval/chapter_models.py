from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.objective.models import (
    ObjectiveAct,
    ObjectiveConfirmationPath,
)
from relationship_quest_chat.domain.relationship.models import (
    RelationshipAxis,
    RelationshipState,
)

from relationship_quest_eval.models import GoldenSplit


class GoldenResponseMode(StrEnum):
    DIALOGUE = "DIALOGUE"
    FINAL = "FINAL"


class GoldenAssumptionSource(StrEnum):
    CURRENT_USER_MESSAGE = "CURRENT_USER_MESSAGE"
    PRIOR_TRANSCRIPT = "PRIOR_TRANSCRIPT"
    PERSONA = "PERSONA"
    SCENE = "SCENE"
    CHAPTER_ASSETS = "CHAPTER_ASSETS"


class GoldenNextUserConnectionMode(StrEnum):
    RESPONSE_DEPENDENT = "RESPONSE_DEPENDENT"
    HISTORY_CONTINUATION = "HISTORY_CONTINUATION"
    SCENE_TRANSITION = "SCENE_TRANSITION"
    END = "END"


class GoldenClaimPolicyMode(StrEnum):
    STRICT = "STRICT"
    BOUNDED = "BOUNDED"
    CREATIVE = "CREATIVE"


class GoldenClaimSourcePolicy(StrEnum):
    SPARSE_PRIOR = "SPARSE_PRIOR"


class GoldenProtectedFactDomain(StrEnum):
    IDENTITY = "IDENTITY"
    OCCUPATION = "OCCUPATION"
    RELATIONSHIP_STATUS = "RELATIONSHIP_STATUS"
    USER_MEMORY = "USER_MEMORY"
    SHARED_EVENT = "SHARED_EVENT"
    WORLD_LORE = "WORLD_LORE"
    PRIVACY = "PRIVACY"
    BOUNDARY = "BOUNDARY"
    FINAL_ACT = "FINAL_ACT"


@dataclass(frozen=True, slots=True)
class GoldenClaimPolicy:
    mode: GoldenClaimPolicyMode
    source_policy: GoldenClaimSourcePolicy
    protected_fact_domains: frozenset[GoldenProtectedFactDomain]


@dataclass(frozen=True, slots=True)
class GoldenResponseMeaning:
    meaning_id: str
    description: str


@dataclass(frozen=True, slots=True)
class GoldenAssumptionContract:
    allowed_sources: frozenset[GoldenAssumptionSource]
    allowed: tuple[str, ...]
    forbidden: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GoldenNextUserConnection:
    mode: GoldenNextUserConnectionMode
    required_meaning_ids: tuple[str, ...]
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GoldenResponseContract:
    response_mode: GoldenResponseMode
    required_character_act: ObjectiveAct | None
    reference_message: str
    act_sequence: tuple[str, ...]
    required_meanings: tuple[GoldenResponseMeaning, ...]
    allowed_meanings: tuple[GoldenResponseMeaning, ...]
    forbidden_meanings: tuple[GoldenResponseMeaning, ...]
    assumptions: GoldenAssumptionContract
    next_user_connection: GoldenNextUserConnection
    claim_policy: GoldenClaimPolicy


@dataclass(frozen=True, slots=True)
class GoldenChapterTurn:
    turn_no: int
    intent: str
    user_message: str
    response_contract: GoldenResponseContract | None = None


@dataclass(frozen=True, slots=True)
class GoldenChapterExpectation:
    outcome: ChapterOutcome
    minimum_scores: tuple[tuple[RelationshipAxis, int], ...]
    minimum_positive_meaningful_turns: int
    minimum_distinct_positive_reasons: int
    required_flags: frozenset[str]
    required_objective_keys: frozenset[str]
    forbidden_terminal_blockers: frozenset[str]
    expected_pass_turn_range: tuple[int, int] | None = None
    expected_confirmation_path: ObjectiveConfirmationPath | None = None
    expected_character_act: ObjectiveAct | None = None


@dataclass(frozen=True, slots=True)
class GoldenChapterScenario:
    scenario_id: str
    split: GoldenSplit
    chapter_id: str
    scene_key: str
    initial_state: RelationshipState
    turns: tuple[GoldenChapterTurn, ...]
    expectation: GoldenChapterExpectation
    rubric: tuple[str, ...]
    label_rationale: str
    meeting_context: MeetingContext | None = None


@dataclass(frozen=True, slots=True)
class GoldenChapterManifest:
    dataset_id: str
    version: str
    status: str
    scenario_schema_version: str
    persona_revision: str
    prompt_bundle_version: str
    model_config_version: str
    relationship_rule_set_version: str
    chapter_template_version: str
    chapter_outcome_evaluator_version: str
    metric_catalog_version: str
    judge_rule_set_version: str
    objective_event_rule_set_version: str | None
    expected_outcomes: tuple[tuple[ChapterOutcome, int], ...]
    created_at: str


@dataclass(frozen=True, slots=True)
class GoldenChapterDatasetSnapshot:
    manifest: GoldenChapterManifest
    manifest_hash: str
    scenarios: tuple[GoldenChapterScenario, ...]

    def scenario_map(self) -> dict[str, GoldenChapterScenario]:
        return {scenario.scenario_id: scenario for scenario in self.scenarios}
