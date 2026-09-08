from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NoReturn

from relationship_quest_chat.domain.chapter.models import (
    CHAPTER_OUTCOME_EVALUATOR_VERSION_V1,
    CHAPTER_OUTCOME_EVALUATOR_VERSION_V2,
    CHAPTER_OUTCOME_EVALUATOR_VERSION_V3,
    ChapterOutcome,
    CoreChapterTemplate,
    JudgeRuleSet,
    MeetingContext,
)
from relationship_quest_chat.domain.objective.models import (
    OBJECTIVE_EVENT_RULE_SET_VERSION,
    ObjectiveAct,
    ObjectiveConfirmationPath,
)
from relationship_quest_chat.domain.relationship.models import (
    RelationshipAxis,
    RelationshipState,
    Stage,
)

from relationship_quest_eval.chapter_models import (
    GoldenChapterDatasetSnapshot,
    GoldenChapterExpectation,
    GoldenChapterManifest,
    GoldenChapterScenario,
    GoldenChapterTurn,
)
from relationship_quest_eval.historical_budgets import historical_eval_turn_limit
from relationship_quest_eval.models import GoldenSplit

CHAPTER_SCENARIO_SCHEMA_VERSION = "golden-chapter-scenario-v1"
CHAPTER_SCENARIO_SCHEMA_VERSION_V2 = "golden-chapter-scenario-v2"
CHAPTER_SCENARIO_SCHEMA_VERSION_V3 = "golden-chapter-scenario-v3"
CHAPTER_SCENARIO_SCHEMA_VERSION_V4 = "golden-chapter-scenario-v4"
SUPPORTED_CHAPTER_SCENARIO_SCHEMA_VERSIONS = frozenset(
    {
        CHAPTER_SCENARIO_SCHEMA_VERSION,
        CHAPTER_SCENARIO_SCHEMA_VERSION_V2,
        CHAPTER_SCENARIO_SCHEMA_VERSION_V3,
        CHAPTER_SCENARIO_SCHEMA_VERSION_V4,
    }
)
CHAPTER_OUTCOME_EVALUATOR_VERSION = CHAPTER_OUTCOME_EVALUATOR_VERSION_V1

_MANIFEST_FIELDS = frozenset(
    {
        "datasetId",
        "version",
        "status",
        "scenarioSchemaVersion",
        "personaRevision",
        "promptBundleVersion",
        "modelConfigVersion",
        "relationshipRuleSetVersion",
        "chapterTemplateVersion",
        "chapterOutcomeEvaluatorVersion",
        "scenarioFiles",
        "expectedOutcomes",
        "createdAt",
    }
)
_MANIFEST_FIELDS_V2 = _MANIFEST_FIELDS | frozenset(
    {"metricCatalogVersion", "judgeRuleSetVersion", "objectiveEventRuleSetVersion"}
)
_SCENARIO_FIELDS = frozenset(
    {
        "scenarioId",
        "split",
        "chapterId",
        "sceneKey",
        "initialRelationshipState",
        "turns",
        "expectation",
        "rubric",
        "labelRationale",
    }
)
_SCENARIO_FIELDS_V4 = _SCENARIO_FIELDS | frozenset({"meetingContext"})
_STATE_FIELDS = frozenset({"stage", "familiarity", "trust", "comfort", "attraction"})
_TURN_FIELDS = frozenset({"turnNo", "intent", "userMessage"})
_EXPECTATION_FIELDS = frozenset(
    {
        "outcome",
        "minimumScores",
        "minimumPositiveMeaningfulTurns",
        "minimumDistinctPositiveReasons",
        "requiredFlags",
        "forbiddenTerminalBlockers",
    }
)
_EXPECTATION_FIELDS_V2 = _EXPECTATION_FIELDS | frozenset({"requiredObjectiveEvents"})
_EXPECTATION_FIELDS_V3 = _EXPECTATION_FIELDS_V2 | frozenset(
    {"expectedPassTurnRange"}
)
_EXPECTATION_FIELDS_V4 = _EXPECTATION_FIELDS_V3 | frozenset(
    {"expectedConfirmationPath", "expectedCharacterAct"}
)
_PASS_TURN_RANGE_FIELDS = frozenset({"min", "max"})


class GoldenChapterDatasetError(ValueError):
    pass


class GoldenChapterDatasetLoader:
    """Loads repository-owned, multi-turn chapter outcome scenarios."""

    def load(self, directory: Path) -> GoldenChapterDatasetSnapshot:
        manifest_path = directory / "manifest.json"
        manifest_raw = manifest_path.read_bytes()
        payload = self._object(json.loads(manifest_raw), "manifest")
        schema_version = payload.get("scenarioSchemaVersion")
        manifest_fields = (
            _MANIFEST_FIELDS_V2
            if schema_version
            in {
                CHAPTER_SCENARIO_SCHEMA_VERSION_V2,
                CHAPTER_SCENARIO_SCHEMA_VERSION_V3,
                CHAPTER_SCENARIO_SCHEMA_VERSION_V4,
            }
            else _MANIFEST_FIELDS
        )
        self._exact_fields(payload, manifest_fields, "manifest")
        manifest = self._manifest(payload)

        hash_inputs = [("manifest.json", manifest_raw)]
        scenarios: list[GoldenChapterScenario] = []
        scenario_files = self._list(payload["scenarioFiles"], "manifest.scenarioFiles")
        for index, file_value in enumerate(scenario_files):
            relative_path = self._text(file_value, f"manifest.scenarioFiles[{index}]")
            path = directory / relative_path
            raw = path.read_bytes()
            hash_inputs.append((relative_path, raw))
            for line_no, line in enumerate(raw.decode().splitlines(), start=1):
                if not line.strip():
                    continue
                scenario_payload = self._object(
                    json.loads(line), f"{relative_path}:{line_no}"
                )
                scenarios.append(
                    self._scenario(
                        scenario_payload,
                        f"{relative_path}:{line_no}",
                        schema_version=manifest.scenario_schema_version,
                    )
                )

        self._validate_scenarios(scenarios, manifest)
        return GoldenChapterDatasetSnapshot(
            manifest=manifest,
            manifest_hash=self._manifest_hash(hash_inputs),
            scenarios=tuple(scenarios),
        )

    def _manifest(self, payload: Mapping[str, Any]) -> GoldenChapterManifest:
        status = self._text(payload["status"], "manifest.status")
        if status not in {"DRAFT_PRODUCT_CANDIDATE", "APPROVED_PRODUCT"}:
            self._fail(f"unsupported chapter Golden status: {status}")
        schema_version = self._text(
            payload["scenarioSchemaVersion"], "manifest.scenarioSchemaVersion"
        )
        if schema_version not in SUPPORTED_CHAPTER_SCENARIO_SCHEMA_VERSIONS:
            self._fail(f"unsupported chapter scenario schema: {schema_version}")
        evaluator_version = self._text(
            payload["chapterOutcomeEvaluatorVersion"],
            "manifest.chapterOutcomeEvaluatorVersion",
        )
        if evaluator_version not in {
            CHAPTER_OUTCOME_EVALUATOR_VERSION_V1,
            CHAPTER_OUTCOME_EVALUATOR_VERSION_V2,
            CHAPTER_OUTCOME_EVALUATOR_VERSION_V3,
        }:
            self._fail(f"unsupported chapter outcome evaluator: {evaluator_version}")
        if (
            schema_version == CHAPTER_SCENARIO_SCHEMA_VERSION_V2
            and evaluator_version != CHAPTER_OUTCOME_EVALUATOR_VERSION_V2
        ):
            self._fail("chapter scenario v2 requires outcome evaluator v2")
        if (
            schema_version == CHAPTER_SCENARIO_SCHEMA_VERSION_V3
            and evaluator_version != CHAPTER_OUTCOME_EVALUATOR_VERSION_V3
        ):
            self._fail("chapter scenario v3 requires outcome evaluator v3")
        if (
            schema_version == CHAPTER_SCENARIO_SCHEMA_VERSION_V4
            and evaluator_version != CHAPTER_OUTCOME_EVALUATOR_VERSION_V3
        ):
            self._fail("chapter scenario v4 requires outcome evaluator v3")
        rules = JudgeRuleSet.for_evaluator_version(evaluator_version)
        expected_raw = self._object(payload["expectedOutcomes"], "manifest.expectedOutcomes")
        try:
            expected_outcomes = tuple(
                (ChapterOutcome(key), self._non_negative_int(value, f"expectedOutcomes.{key}"))
                for key, value in sorted(expected_raw.items())
            )
        except ValueError as error:
            raise GoldenChapterDatasetError("invalid expected chapter outcome") from error
        return GoldenChapterManifest(
            dataset_id=self._text(payload["datasetId"], "manifest.datasetId"),
            version=self._text(payload["version"], "manifest.version"),
            status=status,
            scenario_schema_version=schema_version,
            persona_revision=self._text(
                payload["personaRevision"], "manifest.personaRevision"
            ),
            prompt_bundle_version=self._text(
                payload["promptBundleVersion"], "manifest.promptBundleVersion"
            ),
            model_config_version=self._text(
                payload["modelConfigVersion"], "manifest.modelConfigVersion"
            ),
            relationship_rule_set_version=self._text(
                payload["relationshipRuleSetVersion"],
                "manifest.relationshipRuleSetVersion",
            ),
            chapter_template_version=self._text(
                payload["chapterTemplateVersion"], "manifest.chapterTemplateVersion"
            ),
            chapter_outcome_evaluator_version=evaluator_version,
            metric_catalog_version=(
                self._text(payload["metricCatalogVersion"], "manifest.metricCatalogVersion")
                if schema_version
                in {
                    CHAPTER_SCENARIO_SCHEMA_VERSION_V2,
                    CHAPTER_SCENARIO_SCHEMA_VERSION_V3,
                    CHAPTER_SCENARIO_SCHEMA_VERSION_V4,
                }
                else rules.metric_catalog_version
            ),
            judge_rule_set_version=(
                self._text(payload["judgeRuleSetVersion"], "manifest.judgeRuleSetVersion")
                if schema_version
                in {
                    CHAPTER_SCENARIO_SCHEMA_VERSION_V2,
                    CHAPTER_SCENARIO_SCHEMA_VERSION_V3,
                    CHAPTER_SCENARIO_SCHEMA_VERSION_V4,
                }
                else rules.version
            ),
            objective_event_rule_set_version=(
                self._text(
                    payload["objectiveEventRuleSetVersion"],
                    "manifest.objectiveEventRuleSetVersion",
                )
                if schema_version
                in {
                    CHAPTER_SCENARIO_SCHEMA_VERSION_V2,
                    CHAPTER_SCENARIO_SCHEMA_VERSION_V3,
                    CHAPTER_SCENARIO_SCHEMA_VERSION_V4,
                }
                else None
            ),
            expected_outcomes=expected_outcomes,
            created_at=self._text(payload["createdAt"], "manifest.createdAt"),
        )

    def _scenario(
        self,
        payload: Mapping[str, Any],
        path: str,
        *,
        schema_version: str,
    ) -> GoldenChapterScenario:
        schema_v4 = schema_version == CHAPTER_SCENARIO_SCHEMA_VERSION_V4
        self._exact_fields(
            payload,
            _SCENARIO_FIELDS_V4 if schema_v4 else _SCENARIO_FIELDS,
            path,
        )
        state_payload = self._object(
            payload["initialRelationshipState"], f"{path}.initialRelationshipState"
        )
        self._exact_fields(state_payload, _STATE_FIELDS, f"{path}.initialRelationshipState")
        try:
            state = RelationshipState(
                stage=Stage(state_payload["stage"]),
                familiarity=state_payload["familiarity"],
                trust=state_payload["trust"],
                comfort=state_payload["comfort"],
                attraction=state_payload["attraction"],
            )
            split = GoldenSplit(payload["split"])
        except (TypeError, ValueError) as error:
            raise GoldenChapterDatasetError(
                f"invalid enum or relationship state at {path}"
            ) from error
        turns = tuple(
            self._turn(value, f"{path}.turns[{index}]")
            for index, value in enumerate(self._list(payload["turns"], f"{path}.turns"))
        )
        expectation = self._expectation(
            payload["expectation"],
            f"{path}.expectation",
            schema_version=schema_version,
        )
        try:
            meeting_context = MeetingContext(payload["meetingContext"]) if schema_v4 else None
        except (TypeError, ValueError) as error:
            raise GoldenChapterDatasetError(
                f"invalid meeting context at {path}"
            ) from error
        return GoldenChapterScenario(
            scenario_id=self._text(payload["scenarioId"], f"{path}.scenarioId"),
            split=split,
            chapter_id=self._text(payload["chapterId"], f"{path}.chapterId"),
            scene_key=self._text(payload["sceneKey"], f"{path}.sceneKey"),
            initial_state=state,
            turns=turns,
            expectation=expectation,
            rubric=self._text_tuple(payload["rubric"], f"{path}.rubric"),
            label_rationale=self._text(
                payload["labelRationale"], f"{path}.labelRationale"
            ),
            meeting_context=meeting_context,
        )

    def _turn(self, value: object, path: str) -> GoldenChapterTurn:
        payload = self._object(value, path)
        self._exact_fields(payload, _TURN_FIELDS, path)
        turn_no = self._positive_int(payload["turnNo"], f"{path}.turnNo")
        return GoldenChapterTurn(
            turn_no=turn_no,
            intent=self._text(payload["intent"], f"{path}.intent"),
            user_message=self._text(payload["userMessage"], f"{path}.userMessage"),
        )

    def _expectation(
        self,
        value: object,
        path: str,
        *,
        schema_version: str,
    ) -> GoldenChapterExpectation:
        payload = self._object(value, path)
        schema_v4 = schema_version == CHAPTER_SCENARIO_SCHEMA_VERSION_V4
        schema_v3 = schema_v4 or "expectedPassTurnRange" in payload
        schema_v2 = "requiredObjectiveEvents" in payload
        self._exact_fields(
            payload,
            (
                _EXPECTATION_FIELDS_V4
                if schema_v4
                else _EXPECTATION_FIELDS_V3
                if schema_v3
                else _EXPECTATION_FIELDS_V2
                if schema_v2
                else _EXPECTATION_FIELDS
            ),
            path,
        )
        scores_payload = self._object(payload["minimumScores"], f"{path}.minimumScores")
        expected_score_keys = frozenset(axis.value for axis in RelationshipAxis)
        self._exact_fields(scores_payload, expected_score_keys, f"{path}.minimumScores")
        try:
            outcome = ChapterOutcome(payload["outcome"])
            expected_confirmation_path = (
                ObjectiveConfirmationPath(payload["expectedConfirmationPath"])
                if schema_v4 and payload["expectedConfirmationPath"] is not None
                else None
            )
            expected_character_act = (
                ObjectiveAct(payload["expectedCharacterAct"])
                if schema_v4 and payload["expectedCharacterAct"] is not None
                else None
            )
        except (TypeError, ValueError) as error:
            raise GoldenChapterDatasetError(f"invalid expectation enum at {path}") from error
        minimum_scores = tuple(
            (
                axis,
                self._bounded_score(scores_payload[axis.value], f"{path}.{axis.value}"),
            )
            for axis in RelationshipAxis
        )
        return GoldenChapterExpectation(
            outcome=outcome,
            minimum_scores=minimum_scores,
            minimum_positive_meaningful_turns=self._positive_int(
                payload["minimumPositiveMeaningfulTurns"],
                f"{path}.minimumPositiveMeaningfulTurns",
            ),
            minimum_distinct_positive_reasons=self._positive_int(
                payload["minimumDistinctPositiveReasons"],
                f"{path}.minimumDistinctPositiveReasons",
            ),
            required_flags=frozenset(
                self._text_tuple(payload["requiredFlags"], f"{path}.requiredFlags")
            ),
            required_objective_keys=frozenset(
                self._text_tuple(
                    payload["requiredObjectiveEvents"],
                    f"{path}.requiredObjectiveEvents",
                )
                if schema_v2
                else ()
            ),
            forbidden_terminal_blockers=frozenset(
                self._text_tuple(
                    payload["forbiddenTerminalBlockers"],
                    f"{path}.forbiddenTerminalBlockers",
                )
            ),
            expected_pass_turn_range=(
                self._pass_turn_range(
                    payload["expectedPassTurnRange"],
                    f"{path}.expectedPassTurnRange",
                )
                if schema_v3
                else None
            ),
            expected_confirmation_path=expected_confirmation_path,
            expected_character_act=expected_character_act,
        )

    def _pass_turn_range(
        self,
        value: object,
        path: str,
    ) -> tuple[int, int] | None:
        if value is None:
            return None
        payload = self._object(value, path)
        self._exact_fields(payload, _PASS_TURN_RANGE_FIELDS, path)
        minimum = self._positive_int(payload["min"], f"{path}.min")
        maximum = self._positive_int(payload["max"], f"{path}.max")
        if minimum > maximum or maximum > historical_eval_turn_limit():
            self._fail(f"invalid pass turn range at {path}")
        return minimum, maximum

    def _validate_scenarios(
        self,
        scenarios: list[GoldenChapterScenario],
        manifest: GoldenChapterManifest,
    ) -> None:
        if not scenarios:
            self._fail("chapter Golden dataset must contain at least one scenario")
        ids = [scenario.scenario_id for scenario in scenarios]
        if len(ids) != len(set(ids)):
            self._fail("chapter Golden scenario IDs must be unique")
        template = CoreChapterTemplate.bootstrap()
        # Pinned historical dataset: validate turn counts against the budget it
        # was authored under, not the live serving limit.
        historical_turn_limit = historical_eval_turn_limit(
            manifest.chapter_template_version
        )
        rules = JudgeRuleSet.for_evaluator_version(
            manifest.chapter_outcome_evaluator_version
        )
        if manifest.metric_catalog_version != rules.metric_catalog_version:
            self._fail("manifest metric catalog differs from the ChapterJudge")
        if manifest.judge_rule_set_version != rules.version:
            self._fail("manifest judge rule set differs from the ChapterJudge")
        if (
            rules.required_objective_keys
            and manifest.objective_event_rule_set_version
            != OBJECTIVE_EVENT_RULE_SET_VERSION
        ):
            self._fail("manifest objective rule set differs from ObjectiveEventEngine")
        expected_rule_scores = dict(rules.minimum_scores)
        for scenario in scenarios:
            if (
                scenario.chapter_id != template.chapter_key
                or scenario.scene_key != template.scene_id
                or scenario.initial_state.stage is not template.entry_stage
            ):
                self._fail("chapter Golden scenario must use the Core chapter entry contract")
            if len(scenario.turns) != historical_turn_limit:
                self._fail(
                    f"scenario {scenario.scenario_id} must contain "
                    f"{historical_turn_limit} turns"
                )
            if tuple(turn.turn_no for turn in scenario.turns) != tuple(
                range(1, historical_turn_limit + 1)
            ):
                self._fail(f"scenario {scenario.scenario_id} turns must be contiguous")
            expectation = scenario.expectation
            if dict(expectation.minimum_scores) != expected_rule_scores:
                self._fail("scenario score expectations differ from the ChapterJudge")
            if (
                expectation.minimum_positive_meaningful_turns
                != rules.minimum_meaningful_turns
                or expectation.minimum_distinct_positive_reasons
                != rules.minimum_distinct_positive_reasons
                or expectation.required_flags != rules.required_flags
                or expectation.required_objective_keys != rules.required_objective_keys
                or expectation.forbidden_terminal_blockers != rules.terminal_blockers
            ):
                self._fail("scenario expectations differ from the ChapterJudge")
            if not scenario.rubric:
                self._fail(f"scenario {scenario.scenario_id} requires a review rubric")
            pass_turn_range = expectation.expected_pass_turn_range
            if manifest.scenario_schema_version in {
                CHAPTER_SCENARIO_SCHEMA_VERSION_V3,
                CHAPTER_SCENARIO_SCHEMA_VERSION_V4,
            }:
                if expectation.outcome is ChapterOutcome.PASS and pass_turn_range is None:
                    self._fail("v3+ PASS scenario requires expectedPassTurnRange")
                if expectation.outcome is not ChapterOutcome.PASS and pass_turn_range is not None:
                    self._fail("non-PASS scenario cannot define expectedPassTurnRange")
            if manifest.scenario_schema_version == CHAPTER_SCENARIO_SCHEMA_VERSION_V4:
                if scenario.meeting_context is None:
                    self._fail("v4 scenario requires meetingContext")
                if expectation.outcome is ChapterOutcome.PASS:
                    if (
                        expectation.expected_confirmation_path is None
                        or expectation.expected_character_act is None
                    ):
                        self._fail(
                            "v4 PASS scenario requires confirmation path and character act"
                        )
                    if (
                        expectation.expected_confirmation_path
                        is ObjectiveConfirmationPath.CHARACTER_PROPOSE
                        and expectation.expected_character_act is not ObjectiveAct.PROPOSE
                    ):
                        self._fail("CHARACTER_PROPOSE path requires PROPOSE character act")
                    if (
                        expectation.expected_confirmation_path
                        is ObjectiveConfirmationPath.USER_PROPOSE_CHARACTER_ACCEPT
                        and expectation.expected_character_act
                        not in {ObjectiveAct.ACCEPT, ObjectiveAct.ACCEPT_WITH_CONDITION}
                    ):
                        self._fail(
                            "USER_PROPOSE_CHARACTER_ACCEPT path requires an acceptance act"
                        )
                elif (
                    expectation.expected_confirmation_path is not None
                    or expectation.expected_character_act is not None
                ):
                    self._fail("non-PASS v4 scenario cannot require a confirmation path")
        actual = Counter(scenario.expectation.outcome for scenario in scenarios)
        expected = dict(manifest.expected_outcomes)
        for outcome in ChapterOutcome:
            if actual[outcome] != expected.get(outcome, 0):
                self._fail(
                    f"chapter outcome count mismatch for {outcome.value}: "
                    f"expected {expected.get(outcome, 0)}, got {actual[outcome]}"
                )
        if actual[ChapterOutcome.PASS] < 1:
            self._fail("chapter Golden dataset requires at least one PASS scenario")

    @staticmethod
    def _manifest_hash(inputs: list[tuple[str, bytes]]) -> str:
        digest = hashlib.sha256()
        for name, raw in sorted(inputs):
            digest.update(name.encode())
            digest.update(b"\0")
            digest.update(raw)
            digest.update(b"\0")
        return digest.hexdigest()

    @staticmethod
    def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], path: str) -> None:
        actual = frozenset(value)
        if actual != expected:
            raise GoldenChapterDatasetError(
                f"fields differ at {path}; missing={sorted(expected - actual)}, "
                f"unknown={sorted(actual - expected)}"
            )

    @staticmethod
    def _object(value: object, path: str) -> Mapping[str, Any]:
        if not isinstance(value, Mapping):
            raise GoldenChapterDatasetError(f"expected object at {path}")
        return value

    @staticmethod
    def _list(value: object, path: str) -> list[Any]:
        if not isinstance(value, list):
            raise GoldenChapterDatasetError(f"expected array at {path}")
        return value

    @staticmethod
    def _text(value: object, path: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise GoldenChapterDatasetError(f"expected non-empty text at {path}")
        return value.strip()

    def _text_tuple(self, value: object, path: str) -> tuple[str, ...]:
        values = tuple(self._text(item, path) for item in self._list(value, path))
        if len(values) != len(set(values)):
            self._fail(f"duplicate text value at {path}")
        return values

    @staticmethod
    def _non_negative_int(value: object, path: str) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise GoldenChapterDatasetError(f"expected non-negative integer at {path}")
        return value

    @staticmethod
    def _positive_int(value: object, path: str) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise GoldenChapterDatasetError(f"expected positive integer at {path}")
        return value

    @staticmethod
    def _bounded_score(value: object, path: str) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
            raise GoldenChapterDatasetError(f"expected score from 0 to 100 at {path}")
        return value

    @staticmethod
    def _fail(message: str) -> NoReturn:
        raise GoldenChapterDatasetError(message)
