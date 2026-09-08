from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.models import RelationshipState

from relationship_quest_eval.chapter_models import GoldenChapterTurn
from relationship_quest_eval.models import GoldenSplit


class CausalChallengeFamilyDesign(StrEnum):
    CAUSAL_TRIPLET = "CAUSAL_TRIPLET"
    INVARIANCE_TRIPLET = "INVARIANCE_TRIPLET"
    PERSONA_MATRIX = "PERSONA_MATRIX"


class CausalChallengeAssetType(StrEnum):
    CHAPTER_ASSETS = "CHAPTER_ASSETS"
    PERSONA = "PERSONA"
    RELATIONSHIP_PROFILE = "RELATIONSHIP_PROFILE"


class CausalChallengeAssessmentEvidenceSource(StrEnum):
    USER = "USER"
    REFERENCE_RESPONSE = "REFERENCE_RESPONSE"


@dataclass(frozen=True, slots=True)
class CausalChallengeControls:
    surface_style: str
    terminal_template_id: str
    causal_variable: str
    causal_turn_nos: tuple[int, ...]
    controlled_turn_count: int
    family_design: CausalChallengeFamilyDesign
    context_fixture_id: str | None

    @property
    def is_paired_causal(self) -> bool:
        return self.family_design is not CausalChallengeFamilyDesign.PERSONA_MATRIX


@dataclass(frozen=True, slots=True)
class CausalChallengeExpectation:
    outcome: ChapterOutcome
    expected_character_act: ObjectiveAct
    causal_class: str
    expected_settlement_reason_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CausalChallengeContextSource:
    chapter_id: str
    dataset_directory: str
    manifest_hash: str


@dataclass(frozen=True, slots=True)
class CausalChallengeContextFixture:
    fixture_id: str
    archives: tuple[ChapterDialogueArchive, ...]


@dataclass(frozen=True, slots=True)
class CausalChallengeAssetSource:
    asset_type: CausalChallengeAssetType
    revision: str
    digest: str


@dataclass(frozen=True, slots=True)
class CausalChallengeRuntimePin:
    chapter_id: str
    prompt_versions: tuple[tuple[str, str], ...]
    model_config_versions: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class CausalChallengeReferenceAssessmentProvenance:
    annotation_method: str
    annotator_id: str
    annotated_at: str
    guideline_version: str
    review_status: str
    relationship_rule_set_version: str
    turn_assessment_schema_version: str


@dataclass(frozen=True, slots=True)
class CausalChallengeReferenceBlocker:
    code: str
    evidence: str
    evidence_source: CausalChallengeAssessmentEvidenceSource


@dataclass(frozen=True, slots=True)
class CausalChallengeReferenceAssessment:
    source_digest: str
    chapter_id: str
    turn_no: int
    assessment: TurnAssessment
    blocker_evidence: tuple[CausalChallengeReferenceBlocker, ...]


@dataclass(frozen=True, slots=True)
class CausalChallengeScenario:
    scenario_id: str
    family_id: str
    variant_id: str
    split: GoldenSplit
    persona_revision: str
    relationship_profile_revision: str
    chapter_id: str
    scene_key: str
    meeting_context: MeetingContext | None
    initial_state: RelationshipState
    controls: CausalChallengeControls
    turns: tuple[GoldenChapterTurn, ...]
    expectation: CausalChallengeExpectation
    rubric: tuple[str, ...]
    label_rationale: str


@dataclass(frozen=True, slots=True)
class CausalChallengeManifest:
    dataset_id: str
    version: str
    status: str
    scenario_schema_version: str
    suite_kind: str
    scenario_files: tuple[str, ...]
    context_sources: tuple[CausalChallengeContextSource, ...]
    asset_sources: tuple[CausalChallengeAssetSource, ...]
    context_fixture_file: str | None
    reference_assessment_file: str
    relationship_rule_set_version: str
    assessor_vocabulary: str
    required_repetitions: tuple[int, ...]
    expected_family_count: int
    expected_scenario_count: int
    variants_per_family: int
    created_at: str


@dataclass(frozen=True, slots=True)
class CausalChallengeDatasetSnapshot:
    manifest: CausalChallengeManifest
    manifest_hash: str
    scenarios: tuple[CausalChallengeScenario, ...]
    context_fixtures: tuple[CausalChallengeContextFixture, ...]
    canonical_context_archives: tuple[tuple[str, tuple[ChapterDialogueArchive, ...]], ...]
    canonical_runtime_pins: tuple[CausalChallengeRuntimePin, ...]
    reference_assessment_provenance: CausalChallengeReferenceAssessmentProvenance
    reference_assessment_file_digest: str
    reference_assessments: tuple[CausalChallengeReferenceAssessment, ...]

    @property
    def context_sources(self) -> tuple[CausalChallengeContextSource, ...]:
        return self.manifest.context_sources

    def scenario_map(self) -> dict[str, CausalChallengeScenario]:
        return {scenario.scenario_id: scenario for scenario in self.scenarios}

    def family_map(self) -> dict[str, tuple[CausalChallengeScenario, ...]]:
        families: dict[str, list[CausalChallengeScenario]] = {}
        for scenario in self.scenarios:
            families.setdefault(scenario.family_id, []).append(scenario)
        return {
            family_id: tuple(sorted(members, key=lambda item: item.variant_id))
            for family_id, members in families.items()
        }

    def context_fixture_map(self) -> dict[str, CausalChallengeContextFixture]:
        return {fixture.fixture_id: fixture for fixture in self.context_fixtures}

    def context_archives_for(self, scenario_id: str) -> tuple[ChapterDialogueArchive, ...]:
        try:
            scenario = self.scenario_map()[scenario_id]
        except KeyError as error:
            raise KeyError(f"unknown causal challenge scenario: {scenario_id}") from error
        fixture_id = scenario.controls.context_fixture_id
        if fixture_id is not None:
            try:
                return self.context_fixture_map()[fixture_id].archives
            except KeyError as error:
                raise KeyError(f"unknown causal challenge context fixture: {fixture_id}") from error
        try:
            return dict(self.canonical_context_archives)[scenario.chapter_id]
        except KeyError as error:
            raise KeyError(
                f"no canonical context archives for chapter: {scenario.chapter_id}"
            ) from error

    def runtime_pin_for(self, chapter_id: str) -> CausalChallengeRuntimePin:
        try:
            return {pin.chapter_id: pin for pin in self.canonical_runtime_pins}[chapter_id]
        except KeyError as error:
            raise KeyError(f"no canonical runtime pin for chapter: {chapter_id}") from error

    def reference_assessment_for(
        self,
        scenario: CausalChallengeScenario,
        *,
        turn_no: int,
    ) -> TurnAssessment:
        digest = reference_assessment_source_digest(scenario, turn_no=turn_no)
        matches = tuple(
            record.assessment
            for record in self.reference_assessments
            if record.source_digest == digest
        )
        if len(matches) != 1:
            raise KeyError(
                "no unique reference semantic assessment for "
                f"{scenario.chapter_id} turn {turn_no}"
            )
        return matches[0]


def reference_assessment_source_digest(
    scenario: CausalChallengeScenario,
    *,
    turn_no: int,
) -> str:
    """Bind an assessment to exact reference semantics without using labels or IDs."""

    import hashlib
    import json

    if turn_no < 1 or turn_no >= len(scenario.turns):
        raise ValueError("reference assessment turn must be preterminal")
    history = []
    for turn in scenario.turns[:turn_no]:
        contract = turn.response_contract
        if contract is None:
            raise ValueError(f"turn {turn.turn_no} has no response contract")
        history.append(
            {
                "turnNo": turn.turn_no,
                "userMessage": turn.user_message,
                "referenceResponse": contract.reference_message,
            }
        )
    canonical = json.dumps(
        {"chapterId": scenario.chapter_id, "history": history},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


__all__ = [
    "CausalChallengeAssetSource",
    "CausalChallengeAssetType",
    "CausalChallengeAssessmentEvidenceSource",
    "CausalChallengeContextFixture",
    "CausalChallengeContextSource",
    "CausalChallengeControls",
    "CausalChallengeDatasetSnapshot",
    "CausalChallengeExpectation",
    "CausalChallengeFamilyDesign",
    "CausalChallengeManifest",
    "CausalChallengeReferenceAssessment",
    "CausalChallengeReferenceAssessmentProvenance",
    "CausalChallengeReferenceBlocker",
    "CausalChallengeRuntimePin",
    "CausalChallengeScenario",
    "reference_assessment_source_digest",
]
