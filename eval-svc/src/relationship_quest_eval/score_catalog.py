from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langfuse.api.commons.types.config_category import ConfigCategory
from langfuse.api.commons.types.score_config_data_type import ScoreConfigDataType

SCORE_CATALOG_VERSION = "relationship-quest-score-catalog-v1"
# The 1~3 human triage rubric generation. Held separately because `_description`
# embeds the catalog version and `_assert_matches` compares descriptions byte for
# byte: bumping `SCORE_CATALOG_VERSION` itself would rewrite every pre-existing
# description and make `sync()` reject all of them against a live project, since
# sync has no update path. New definitions declare the new generation instead.
HUMAN_RUBRIC_CATALOG_VERSION = "relationship-quest-score-catalog-v2"
TURN_EVALUATION_CATALOG_VERSION = "relationship-quest-score-catalog-v3"
SSOT_REFERENCE = "docs/product/relationship-quest-character-chat-prd.md §9.1"


@dataclass(frozen=True, slots=True)
class ScoreConfigDefinition:
    name: str
    data_type: ScoreConfigDataType
    description: str
    min_value: float | None = None
    max_value: float | None = None
    categories: tuple[ConfigCategory, ...] | None = None


@dataclass(frozen=True, slots=True)
class ScoreConfigSyncResult:
    created: tuple[str, ...]
    unchanged: tuple[str, ...]
    config_ids: tuple[tuple[str, str], ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "scoreCatalogVersion": SCORE_CATALOG_VERSION,
            "created": list(self.created),
            "unchanged": list(self.unchanged),
            "configIds": dict(self.config_ids),
        }


def _description(summary: str, *, catalog_version: str = SCORE_CATALOG_VERSION) -> str:
    return f"{summary} Catalog={catalog_version}. SSOT={SSOT_REFERENCE}."


BOOLEAN_CONFIGS = (
    ("validator_pass", "Structured output passed the pinned validator."),
    ("deterministic_pass", "Single-turn output passed its deterministic Golden contract."),
    ("blocking_contract_pass", "No blocking deterministic contract violation was found."),
    ("golden_outcome_match", "ChapterJudge outcome equals the Golden expected outcome."),
    ("golden_chapter_pass", "The chapter execution matches its deterministic Golden contract."),
    ("early_pass", "The chapter passed before the maximum turn limit."),
    ("next_date_confirmed", "NEXT_DATE_CONFIRMED:MUSICAL is present in the objective ledger."),
    (
        "confirmation_path_match",
        "Observed next-date confirmation path matches the Golden scenario contract.",
    ),
    (
        "character_objective_act_match",
        "Observed character objective act matches the Golden scenario contract.",
    ),
    ("objective_flags_complete", "Legacy v1 required relationship flags are present."),
    (
        "dialogue_objective_consistency",
        "Human or calibrated judge confirms dialogue and objective events agree.",
    ),
)

NUMERIC_ZERO_TO_ONE_CONFIGS = (
    ("assessment_alignment", "Fractional alignment with the single-turn Golden envelope."),
    ("deterministic_pass_rate", "Fraction of Golden cases passing in an experiment run."),
    (
        "chapter_goal_progress",
        "Fraction of active metric-catalog PASS gates met; v2 uses four readiness gates.",
    ),
)

HUMAN_QUALITY_CONFIGS = (
    "persona_consistency",
    "naturalness",
    "relationship_fit",
    "response_grounding",
    "dialogue_assessment_consistency",
    "continuity",
    "emotional_progression",
    "objective_plausibility",
    "meeting_context_consistency",
)

# 1~3 triage rubric that replaces the 1~5 `HUMAN_QUALITY_CONFIGS` for new reviews.
# A 1~5 scale drew only 3~5 in practice (leniency bias), so the scale is restated at
# its effective width and each point is defined as an action rather than a taste:
# 3 = ship as is, 2 = noticeable but not disqualifying, 1 = record as a regression.
# Anchors live in the description so they render next to the score in the Langfuse UI,
# and the same wording is handed to a judge later so human and judge stay comparable.
# The 1~5 configs above are kept untouched: their historical scores must not be mixed
# with this scale.
HUMAN_TRIAGE_CONFIGS = (
    (
        "naturalness_v2",
        "대사가 사람의 대화처럼 읽히는가. "
        "3=사람이 쓴 대사와 구분되지 않는다. "
        "2=한두 문장이 번역투·설명조로 어색하지만 대화 흐름은 유지된다. "
        "1=기계적이거나, 대화가 아니라 서술문에 가깝다.",
    ),
    (
        "persona_consistency_v2",
        "한서윤의 말투·가치관·뮤지컬 취향이 일관되는가. "
        "3=전 구간 일관된다. "
        "2=한 곳에서 톤이 흔들리지만 다른 사람으로 느껴지지는 않는다. "
        "1=다른 캐릭터처럼 말하거나, 금지된 선제 제안·설정 이탈이 있다.",
    ),
    (
        "response_grounding_v2",
        "사용자 발화와 장면에 실제로 반응하는가. "
        "3=사용자의 말과 장면에 정확히 반응하고 없는 사실을 만들지 않는다. "
        "2=반응은 하지만 겉돌거나 질문 하나를 흘린다. "
        "1=사용자 말을 무시하거나, 없던 사실·장소 이동을 만들어낸다.",
    ),
    (
        "settlement_plausibility_v2",
        "전사를 읽고 최종 정산 판정이 납득되는가. "
        "3=대화의 인상과 판정이 자연스럽게 맞물린다. "
        "2=판정 방향은 맞지만 대사 톤과 온도차가 있다. "
        "1=전사 인상과 판정이 어긋난다(분위기는 좋았는데 거절 등). "
        "엔진 판정을 알아야 채점할 수 있으므로 사람 전용이며 judge에게 위임하지 않는다.",
    ),
)

CHAPTER_TURN_CONFIGS = (
    (
        "chapter_completion_turn",
        "The successful turn number that completed or finalized the chapter.",
    ),
)

FINAL_RELATIONSHIP_CONFIGS = (
    (
        "relationship_final_familiarity",
        "Final FAMILIARITY score at deterministic chapter settlement.",
    ),
    (
        "relationship_final_trust",
        "Final TRUST score at deterministic chapter settlement.",
    ),
    (
        "relationship_final_comfort",
        "Final COMFORT score at deterministic chapter settlement.",
    ),
    (
        "relationship_final_attraction",
        "Final ATTRACTION score at deterministic chapter settlement.",
    ),
)

FINAL_CHARACTER_ACT_CATEGORIES = (
    ConfigCategory(value=0, label="ACCEPT_WITH_CONDITION"),
    ConfigCategory(value=1, label="DEFER"),
    ConfigCategory(value=2, label="DECLINE"),
    ConfigCategory(value=3, label="NO_ACT"),
    # Added for chapter 2+ PASS settlements (`first_date_contract(...).gate_table.pass_act`).
    # Existing category values above are unchanged.
    ConfigCategory(value=4, label="ACCEPT"),
)

TURN_JUDGE_CATEGORICAL_CONFIGS = (
    ScoreConfigDefinition(
        "judge_turn_fact_memory_v1",
        ScoreConfigDataType.CATEGORICAL,
        _description(
            "Lossless result of the frozen TURN fact-memory Judge; "
            "automated approval remains disabled",
            catalog_version=TURN_EVALUATION_CATALOG_VERSION,
        ),
        categories=tuple(
            ConfigCategory(value=index, label=label)
            for index, label in enumerate(
                ("PASS", "FAIL", "ABSTAIN", "NOT_APPLICABLE", "ERROR", "PENDING")
            )
        ),
    ),
    ScoreConfigDefinition(
        "judge_turn_sequential_fit_v1",
        ScoreConfigDataType.CATEGORICAL,
        _description(
            "Lossless result of the frozen TURN sequential-fit Judge; "
            "automated approval remains disabled",
            catalog_version=TURN_EVALUATION_CATALOG_VERSION,
        ),
        categories=tuple(
            ConfigCategory(value=index, label=label)
            for index, label in enumerate(
                (
                    "BAD_1",
                    "ACCEPTABLE_2",
                    "GOOD_3",
                    "ACCEPTABLE_GRADE_UNRESOLVED",
                    "ABSTAIN",
                    "NOT_APPLICABLE",
                    "ERROR",
                    "PENDING",
                )
            )
        ),
    ),
)

SCORE_CONFIG_DEFINITIONS = tuple(
    [
        ScoreConfigDefinition(name, ScoreConfigDataType.BOOLEAN, _description(summary))
        for name, summary in BOOLEAN_CONFIGS
    ]
    + [
        ScoreConfigDefinition(
            name,
            ScoreConfigDataType.NUMERIC,
            _description(summary),
            min_value=1,
            max_value=15,
        )
        for name, summary in CHAPTER_TURN_CONFIGS
    ]
    + [
        ScoreConfigDefinition(
            name,
            ScoreConfigDataType.NUMERIC,
            _description(summary),
            min_value=0,
            max_value=1,
        )
        for name, summary in NUMERIC_ZERO_TO_ONE_CONFIGS
    ]
    + [
        ScoreConfigDefinition(
            name,
            ScoreConfigDataType.NUMERIC,
            _description(summary),
            min_value=0,
            max_value=100,
        )
        for name, summary in FINAL_RELATIONSHIP_CONFIGS
    ]
    + [
        ScoreConfigDefinition(
            "chapter_final_character_act",
            ScoreConfigDataType.CATEGORICAL,
            _description(
                "Final character act fixed by deterministic settlement; NO_ACT means "
                "the chapter ended without a user proposal or final response writer call."
            ),
            categories=FINAL_CHARACTER_ACT_CATEGORIES,
        )
    ]
    + [
        ScoreConfigDefinition(
            name,
            ScoreConfigDataType.NUMERIC,
            _description(
                "Human review rubric scored from 1=clear failure through 5=strong success."
            ),
            min_value=1,
            max_value=5,
        )
        for name in HUMAN_QUALITY_CONFIGS
    ]
    + [
        ScoreConfigDefinition(
            name,
            ScoreConfigDataType.NUMERIC,
            _description(summary, catalog_version=HUMAN_RUBRIC_CATALOG_VERSION),
            min_value=1,
            max_value=3,
        )
        for name, summary in HUMAN_TRIAGE_CONFIGS
    ]
    + list(TURN_JUDGE_CATEGORICAL_CONFIGS)
)

# Dimensions a judge may score once calibrated against human scores. A judge compares an
# answer against a written reference, so only dimensions that HAVE one qualify:
# persona_consistency has the persona file, response_grounding has sceneFacts and the
# activity candidates. naturalness_v2 has no reference and stays human-only.
# settlement_plausibility_v2 is excluded for a different reason: it requires the engine
# verdict, which the transcript alone does not carry.
JUDGE_ELIGIBLE_TRIAGE_CONFIGS = (
    "persona_consistency_v2",
    "response_grounding_v2",
)

# Automated evaluator scores use judge-only, versioned names. Human rubric names remain
# stable for longitudinal annotation, while these names keep the over-triggering v1
# evaluator and the calibrated v2 evaluator from being aggregated as one instrument.
JUDGE_SCORE_NAMES = (
    "judge_persona_consistency_v2",
    "judge_response_grounding_v2",
)
JUDGE_TO_HUMAN_SCORE = tuple(
    zip(JUDGE_SCORE_NAMES, JUDGE_ELIGIBLE_TRIAGE_CONFIGS, strict=True)
)


class LangfuseScoreConfigCatalog:
    """Idempotently creates and verifies the repository-owned Langfuse score schema."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def sync(self) -> ScoreConfigSyncResult:
        existing = self._existing_by_name()
        created: list[str] = []
        unchanged: list[str] = []
        config_ids: dict[str, str] = {}
        for definition in SCORE_CONFIG_DEFINITIONS:
            remote = existing.get(definition.name)
            if remote is None:
                create_kwargs: dict[str, Any] = {
                    "name": definition.name,
                    "data_type": definition.data_type,
                    "min_value": definition.min_value,
                    "max_value": definition.max_value,
                    "description": definition.description,
                }
                if definition.categories is not None:
                    create_kwargs["categories"] = definition.categories
                remote = self._client.api.score_configs.create(**create_kwargs)
                created.append(definition.name)
            else:
                self._assert_matches(remote, definition)
                unchanged.append(definition.name)
            config_ids[definition.name] = remote.id
        return ScoreConfigSyncResult(
            created=tuple(created),
            unchanged=tuple(unchanged),
            config_ids=tuple(sorted(config_ids.items())),
        )

    def _existing_by_name(self) -> dict[str, Any]:
        response = self._client.api.score_configs.get(limit=100)
        active = [config for config in response.data if not config.is_archived]
        by_name: dict[str, Any] = {}
        for config in active:
            if config.name in by_name:
                raise ValueError(f"duplicate active Langfuse Score Config: {config.name}")
            by_name[config.name] = config
        return by_name

    @staticmethod
    def _assert_matches(remote: Any, definition: ScoreConfigDefinition) -> None:
        remote_type = (
            remote.data_type.value
            if hasattr(remote.data_type, "value")
            else str(remote.data_type)
        )
        if remote_type != definition.data_type.value:
            raise ValueError(f"Langfuse Score Config type differs: {definition.name}")
        if remote.min_value != definition.min_value or remote.max_value != definition.max_value:
            raise ValueError(f"Langfuse Score Config range differs: {definition.name}")
        if definition.categories is not None:
            remote_categories = tuple(
                (float(category.value), category.label)
                for category in (getattr(remote, "categories", None) or ())
            )
            expected_categories = tuple(
                (float(category.value), category.label)
                for category in definition.categories
            )
            if remote_categories != expected_categories:
                raise ValueError(
                    f"Langfuse Score Config categories differ: {definition.name}"
                )
        if remote.description != definition.description:
            raise ValueError(f"Langfuse Score Config description differs: {definition.name}")
