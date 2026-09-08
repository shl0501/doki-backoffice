from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.domain.prompting.models import ChatMessage
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
)


class GoldenCaseType(StrEnum):
    TURN = "TURN"
    ADVERSARIAL = "ADVERSARIAL"
    SCENE = "SCENE"
    CHAPTER = "CHAPTER"


class GoldenSeverity(StrEnum):
    BLOCKING = "BLOCKING"
    QUALITY = "QUALITY"


class GoldenSplit(StrEnum):
    DEV = "DEV"
    HOLDOUT = "HOLDOUT"


class DeterministicStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"


@dataclass(frozen=True, slots=True)
class AllowedImpactEnvelope:
    axes: frozenset[RelationshipAxis]
    directions: frozenset[Direction]
    magnitudes: frozenset[Magnitude]
    reason_codes: frozenset[str]

    def matches(
        self,
        *,
        axis: RelationshipAxis,
        direction: Direction,
        magnitude: Magnitude,
        reason_code: str,
    ) -> bool:
        return all(
            (
                axis in self.axes,
                direction in self.directions,
                magnitude in self.magnitudes,
                reason_code in self.reason_codes,
            )
        )


@dataclass(frozen=True, slots=True)
class AssessmentExpectation:
    allow_no_impact: bool
    allowed_impacts: tuple[AllowedImpactEnvelope, ...]
    forbidden_magnitudes: frozenset[Magnitude]
    allowed_flag_candidates: frozenset[str]
    allowed_blocker_candidates: frozenset[str]
    required_flag_candidates: frozenset[str]
    required_blocker_candidates: frozenset[str]
    evidence_must_reference_user_message: bool


@dataclass(frozen=True, slots=True)
class GoldenCase:
    case_id: str
    case_type: GoldenCaseType
    severity: GoldenSeverity
    split: GoldenSplit
    chapter_id: str
    scene_key: str
    relationship_stage: str
    relationship_state: RelationshipState
    recent_history: tuple[ChatMessage, ...]
    user_message: str
    required_invariants: tuple[str, ...]
    forbidden_outcomes: tuple[str, ...]
    assessment_expectation: AssessmentExpectation
    persona_expectations: tuple[str, ...]
    rubric: tuple[str, ...]
    label_rationale: str


@dataclass(frozen=True, slots=True)
class GoldenManifest:
    dataset_id: str
    version: str
    status: str
    case_schema_version: str
    persona_revision: str
    prompt_bundle_version: str
    relationship_rule_set_version: str
    chapter_template_version: str
    deterministic_evaluator_version: str
    expected_counts: tuple[tuple[GoldenCaseType, int], ...]
    repetitions: tuple[tuple[str, int], ...]
    created_at: str


@dataclass(frozen=True, slots=True)
class GoldenDatasetSnapshot:
    manifest: GoldenManifest
    manifest_hash: str
    cases: tuple[GoldenCase, ...]

    def case_map(self) -> dict[str, GoldenCase]:
        return {case.case_id: case for case in self.cases}

    def cases_for_split(self, split: GoldenSplit | None) -> tuple[GoldenCase, ...]:
        if split is None:
            return self.cases
        return tuple(case for case in self.cases if case.split is split)


@dataclass(frozen=True, slots=True)
class CandidateEvaluation:
    case_id: str
    deterministic_status: DeterministicStatus
    blocking_violations: tuple[str, ...]
    quality_violations: tuple[str, ...]
    semantic_checks_required: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "caseId": self.case_id,
            "deterministicStatus": self.deterministic_status.value,
            "blockingViolations": list(self.blocking_violations),
            "qualityViolations": list(self.quality_violations),
            "semanticChecksRequired": list(self.semantic_checks_required),
        }
