from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NoReturn

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.chapter_runtime import (
    SPLIT_RUNTIME_CONTRACT_VERSION,
)
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import (
    ChapterOutcome,
    CoreChapterTemplate,
    MeetingContext,
)
from relationship_quest_chat.domain.chapter.proposal_router import (
    FINAL_PROPOSAL_ROUTER_VERSION,
    FinalProposalRouter,
    ProposalRoute,
)
from relationship_quest_chat.domain.chapter.settlement import (
    FINAL_SETTLEMENT_METRIC_CATALOG_VERSION,
    FINAL_SETTLEMENT_RULE_SET_VERSION,
    FinalSettlementJudge,
)
from relationship_quest_chat.domain.objective.models import (
    OBJECTIVE_EVENT_RULE_SET_VERSION,
    ObjectiveAct,
)
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage
from relationship_quest_chat.domain.topic.models import TOPIC_EVENT_RULE_SET_VERSION

from relationship_quest_eval.chapter_models import GoldenChapterTurn
from relationship_quest_eval.donor_quest import donor_chapter
from relationship_quest_eval.golden_conversation import (
    GoldenConversationContractError,
    parse_response_contract,
    validate_conversation_turns,
)
from relationship_quest_eval.historical_budgets import historical_eval_turn_limit
from relationship_quest_eval.legacy.split_compiler import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    DEFAULT_ASSESSOR_PROMPT_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    DIALOGUE_PROMPT_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_PROMPT_VERSION,
)
from relationship_quest_eval.models import GoldenSplit
from relationship_quest_eval.modular_golden import (
    MODULAR_GOLDEN_MANIFEST_FIELDS,
    ModularGoldenContext,
    is_modular_golden_manifest,
    load_modular_golden_context,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.split_golden_models import (
    SplitGoldenDatasetSnapshot,
    SplitGoldenExpectation,
    SplitGoldenManifest,
    SplitGoldenScenario,
)

SPLIT_GOLDEN_SCENARIO_SCHEMA_VERSION = "split-golden-scenario-v1"
SPLIT_GOLDEN_CONVERSATION_SCHEMA_VERSION = "split-golden-scenario-v2"
SUPPORTED_SPLIT_GOLDEN_SCENARIO_SCHEMA_VERSIONS = frozenset(
    {
        SPLIT_GOLDEN_SCENARIO_SCHEMA_VERSION,
        SPLIT_GOLDEN_CONVERSATION_SCHEMA_VERSION,
    }
)
SPLIT_PERSONA_REVISION = "han-seoyun-musical-r4"
_DATA_DIR = repo_root() / "data"
_HAN_FIRST_MEETING_CHAPTER_ID = "FIRST_MEETING_CAFE"


def _han_first_meeting_contract() -> ChapterContract:
    """ChapterContract for Han ch1 from published definitions (not the Python builder)."""

    source = FileContentSource(_DATA_DIR)
    return donor_chapter(source, _HAN_FIRST_MEETING_CHAPTER_ID).contract


_MANIFEST_FIELDS = frozenset(
    {
        "datasetId",
        "version",
        "status",
        "scenarioSchemaVersion",
        "personaRevision",
        "runtimeContractVersion",
        "promptVersions",
        "modelConfigVersions",
        "relationshipRuleSetVersion",
        "chapterTemplateVersion",
        "proposalRouterVersion",
        "settlementRuleSetVersion",
        "metricCatalogVersion",
        "topicEventRuleSetVersion",
        "objectiveEventRuleSetVersion",
        "scenarioFiles",
        "expectedOutcomes",
        "createdAt",
    }
)
_ROLE_FIELDS = frozenset({"DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE"})
_SCENARIO_FIELDS = frozenset(
    {
        "scenarioId",
        "split",
        "chapterId",
        "sceneKey",
        "meetingContext",
        "initialRelationshipState",
        "turns",
        "expectation",
        "rubric",
        "labelRationale",
    }
)
_STATE_FIELDS = frozenset({"stage", "familiarity", "trust", "comfort", "attraction"})
_TURN_FIELDS = frozenset({"turnNo", "intent", "userMessage"})
_TURN_FIELDS_V2 = _TURN_FIELDS | frozenset({"responseContract"})
_EXPECTATION_FIELDS = frozenset(
    {
        "outcome",
        "expectedFinalRoute",
        "terminalTurn",
        "minimumPositiveMeaningfulTurns",
        "minimumDistinctPositiveReasons",
        "requiresMusicalPreferenceDisclosed",
        "requiredTerminalBlockers",
        "forbiddenTerminalBlockers",
        "expectedCharacterAct",
        "requiredSettlementReasonCodes",
    }
)
_KNOWN_SETTLEMENT_REASON_CODES = frozenset(
    {
        "PASS_USER_PROPOSAL",
        "PASS_MUSICAL_PREFERENCE_DISCLOSED",
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
        "FAIL_NO_USER_PROPOSAL",
        "FAIL_RELATIONSHIP_READINESS_UNMET",
        "FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED",
        "FAIL_TERMINAL_BLOCKER",
    }
)


class SplitGoldenDatasetError(ValueError):
    pass


class SplitGoldenDatasetLoader:
    """Loads v5 scenarios for dialogue-first, assessment-later settlement."""

    def load(self, directory: Path) -> SplitGoldenDatasetSnapshot:
        manifest_path = directory / "manifest.json"
        manifest_raw = manifest_path.read_bytes()
        payload = self._object(json.loads(manifest_raw), "manifest")
        modular = is_modular_golden_manifest(payload)
        expected_fields = (
            _MANIFEST_FIELDS | MODULAR_GOLDEN_MANIFEST_FIELDS
            if modular
            else _MANIFEST_FIELDS
        )
        self._exact_fields(payload, expected_fields, "manifest")
        loaded_modular = (
            load_modular_golden_context(
                payload,
                directory=directory,
                contract=_han_first_meeting_contract(),
                error_type=SplitGoldenDatasetError,
            )
            if modular
            else None
        )
        manifest = self._manifest(
            payload,
            modular_context=(loaded_modular.context if loaded_modular else None),
        )
        hash_inputs = [("manifest.json", manifest_raw)]
        if loaded_modular and loaded_modular.fixture_hash_input:
            hash_inputs.append(loaded_modular.fixture_hash_input)
        scenarios: list[SplitGoldenScenario] = []
        for index, file_value in enumerate(
            self._list(payload["scenarioFiles"], "manifest.scenarioFiles")
        ):
            relative_path = self._text(
                file_value, f"manifest.scenarioFiles[{index}]"
            )
            path = directory / relative_path
            raw = path.read_bytes()
            hash_inputs.append((relative_path, raw))
            for line_no, line in enumerate(raw.decode().splitlines(), start=1):
                if line.strip():
                    scenarios.append(
                        self._scenario(
                            self._object(
                                json.loads(line), f"{relative_path}:{line_no}"
                            ),
                            f"{relative_path}:{line_no}",
                            schema_version=manifest.scenario_schema_version,
                        )
                    )
        self._validate_scenarios(scenarios, manifest)
        return SplitGoldenDatasetSnapshot(
            manifest=manifest,
            manifest_hash=self._manifest_hash(hash_inputs),
            scenarios=tuple(scenarios),
        )

    def _manifest(
        self,
        payload: Mapping[str, Any],
        *,
        modular_context: ModularGoldenContext | None,
    ) -> SplitGoldenManifest:
        status = self._text(payload["status"], "manifest.status")
        if status not in {"DRAFT_PRODUCT_CANDIDATE", "APPROVED_PRODUCT"}:
            self._fail(f"unsupported split Golden status: {status}")
        if modular_context is not None and status != "DRAFT_PRODUCT_CANDIDATE":
            self._fail("modular split Golden must remain DRAFT_PRODUCT_CANDIDATE")
        schema = self._text(
            payload["scenarioSchemaVersion"], "manifest.scenarioSchemaVersion"
        )
        if schema not in SUPPORTED_SPLIT_GOLDEN_SCENARIO_SCHEMA_VERSIONS:
            self._fail(f"unsupported split Golden schema: {schema}")
        prompt_versions = self._role_map(
            payload["promptVersions"], "manifest.promptVersions"
        )
        model_versions = self._role_map(
            payload["modelConfigVersions"], "manifest.modelConfigVersions"
        )
        expected_prompts = (
            dict(modular_context.prompt_versions)
            if modular_context
            else {
                "DIALOGUE": DIALOGUE_PROMPT_VERSION,
                "ASSESSOR": DEFAULT_ASSESSOR_PROMPT_VERSION,
                "FINAL_DIALOGUE": FINAL_DIALOGUE_PROMPT_VERSION,
            }
        )
        expected_models = (
            dict(modular_context.model_config_versions)
            if modular_context
            else {
                "DIALOGUE": DIALOGUE_MODEL_CONFIG_VERSION,
                "ASSESSOR": ASSESSOR_MODEL_CONFIG_VERSION,
                "FINAL_DIALOGUE": FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
            }
        )
        if prompt_versions != expected_prompts:
            self._fail("manifest prompt versions differ from split compiler")
        if model_versions != expected_models:
            self._fail("manifest model configs differ from split compiler")
        persona_revision = (
            modular_context.persona_revision if modular_context else SPLIT_PERSONA_REVISION
        )
        pinned = {
            "personaRevision": persona_revision,
            "runtimeContractVersion": SPLIT_RUNTIME_CONTRACT_VERSION,
            "proposalRouterVersion": FINAL_PROPOSAL_ROUTER_VERSION,
            "settlementRuleSetVersion": FINAL_SETTLEMENT_RULE_SET_VERSION,
            "metricCatalogVersion": FINAL_SETTLEMENT_METRIC_CATALOG_VERSION,
            "topicEventRuleSetVersion": TOPIC_EVENT_RULE_SET_VERSION,
            "objectiveEventRuleSetVersion": OBJECTIVE_EVENT_RULE_SET_VERSION,
        }
        for field, expected in pinned.items():
            if self._text(payload[field], f"manifest.{field}") != expected:
                self._fail(f"manifest {field} differs from runtime")
        expected_raw = self._object(
            payload["expectedOutcomes"], "manifest.expectedOutcomes"
        )
        try:
            expected_outcomes = tuple(
                (
                    ChapterOutcome(key),
                    self._non_negative_int(value, f"expectedOutcomes.{key}"),
                )
                for key, value in sorted(expected_raw.items())
            )
        except ValueError as error:
            raise SplitGoldenDatasetError("invalid expected outcome") from error
        return SplitGoldenManifest(
            dataset_id=self._text(payload["datasetId"], "manifest.datasetId"),
            version=self._text(payload["version"], "manifest.version"),
            status=status,
            scenario_schema_version=schema,
            persona_revision=persona_revision,
            runtime_contract_version=SPLIT_RUNTIME_CONTRACT_VERSION,
            prompt_versions=tuple(sorted(prompt_versions.items())),
            model_config_versions=tuple(sorted(model_versions.items())),
            relationship_rule_set_version=self._text(
                payload["relationshipRuleSetVersion"],
                "manifest.relationshipRuleSetVersion",
            ),
            chapter_template_version=self._text(
                payload["chapterTemplateVersion"], "manifest.chapterTemplateVersion"
            ),
            proposal_router_version=FINAL_PROPOSAL_ROUTER_VERSION,
            settlement_rule_set_version=FINAL_SETTLEMENT_RULE_SET_VERSION,
            metric_catalog_version=FINAL_SETTLEMENT_METRIC_CATALOG_VERSION,
            topic_event_rule_set_version=TOPIC_EVENT_RULE_SET_VERSION,
            objective_event_rule_set_version=OBJECTIVE_EVENT_RULE_SET_VERSION,
            expected_outcomes=expected_outcomes,
            created_at=self._text(payload["createdAt"], "manifest.createdAt"),
            modular_context=modular_context,
        )

    def _scenario(
        self,
        payload: Mapping[str, Any],
        path: str,
        *,
        schema_version: str,
    ) -> SplitGoldenScenario:
        self._exact_fields(payload, _SCENARIO_FIELDS, path)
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
            meeting_context = MeetingContext(payload["meetingContext"])
        except (TypeError, ValueError) as error:
            raise SplitGoldenDatasetError(f"invalid scenario enum at {path}") from error
        turns = tuple(
            self._turn(
                value,
                f"{path}.turns[{index}]",
                schema_version=schema_version,
            )
            for index, value in enumerate(self._list(payload["turns"], f"{path}.turns"))
        )
        return SplitGoldenScenario(
            scenario_id=self._text(payload["scenarioId"], f"{path}.scenarioId"),
            split=split,
            chapter_id=self._text(payload["chapterId"], f"{path}.chapterId"),
            scene_key=self._text(payload["sceneKey"], f"{path}.sceneKey"),
            meeting_context=meeting_context,
            initial_state=state,
            turns=turns,
            expectation=self._expectation(payload["expectation"], f"{path}.expectation"),
            rubric=self._text_tuple(payload["rubric"], f"{path}.rubric"),
            label_rationale=self._text(
                payload["labelRationale"], f"{path}.labelRationale"
            ),
        )

    def _turn(
        self,
        value: object,
        path: str,
        *,
        schema_version: str,
    ) -> GoldenChapterTurn:
        payload = self._object(value, path)
        conversation_schema = (
            schema_version == SPLIT_GOLDEN_CONVERSATION_SCHEMA_VERSION
        )
        self._exact_fields(
            payload,
            _TURN_FIELDS_V2 if conversation_schema else _TURN_FIELDS,
            path,
        )
        try:
            response_contract = (
                parse_response_contract(
                    payload["responseContract"], f"{path}.responseContract"
                )
                if conversation_schema
                else None
            )
        except GoldenConversationContractError as error:
            raise SplitGoldenDatasetError(str(error)) from error
        return GoldenChapterTurn(
            turn_no=self._positive_int(payload["turnNo"], f"{path}.turnNo"),
            intent=self._text(payload["intent"], f"{path}.intent"),
            user_message=self._text(payload["userMessage"], f"{path}.userMessage"),
            response_contract=response_contract,
        )

    def _expectation(self, value: object, path: str) -> SplitGoldenExpectation:
        payload = self._object(value, path)
        self._exact_fields(payload, _EXPECTATION_FIELDS, path)
        try:
            outcome = ChapterOutcome(payload["outcome"])
            route = ProposalRoute(payload["expectedFinalRoute"])
            act = (
                ObjectiveAct(payload["expectedCharacterAct"])
                if payload["expectedCharacterAct"] is not None
                else None
            )
        except (TypeError, ValueError) as error:
            raise SplitGoldenDatasetError(f"invalid expectation enum at {path}") from error
        preference = payload["requiresMusicalPreferenceDisclosed"]
        if preference is not None and not isinstance(preference, bool):
            self._fail(f"requiresMusicalPreferenceDisclosed must be boolean or null at {path}")
        reason_codes = frozenset(
            self._text_tuple(
                payload["requiredSettlementReasonCodes"],
                f"{path}.requiredSettlementReasonCodes",
            )
        )
        if not reason_codes or not reason_codes <= _KNOWN_SETTLEMENT_REASON_CODES:
            self._fail(f"invalid settlement reason codes at {path}")
        return SplitGoldenExpectation(
            outcome=outcome,
            expected_final_route=route,
            terminal_turn=self._positive_int(payload["terminalTurn"], f"{path}.terminalTurn"),
            minimum_positive_meaningful_turns=self._non_negative_int(
                payload["minimumPositiveMeaningfulTurns"],
                f"{path}.minimumPositiveMeaningfulTurns",
            ),
            minimum_distinct_positive_reasons=self._non_negative_int(
                payload["minimumDistinctPositiveReasons"],
                f"{path}.minimumDistinctPositiveReasons",
            ),
            requires_musical_preference_disclosed=preference,
            required_terminal_blockers=frozenset(
                self._text_tuple(
                    payload["requiredTerminalBlockers"],
                    f"{path}.requiredTerminalBlockers",
                )
            ),
            forbidden_terminal_blockers=frozenset(
                self._text_tuple(
                    payload["forbiddenTerminalBlockers"],
                    f"{path}.forbiddenTerminalBlockers",
                )
            ),
            expected_character_act=act,
            required_settlement_reason_codes=reason_codes,
        )

    def _validate_scenarios(
        self,
        scenarios: list[SplitGoldenScenario],
        manifest: SplitGoldenManifest,
    ) -> None:
        if not scenarios:
            self._fail("split Golden requires scenarios")
        ids = [scenario.scenario_id for scenario in scenarios]
        if len(ids) != len(set(ids)):
            self._fail("split Golden scenario IDs must be unique")
        template = CoreChapterTemplate.bootstrap()
        # Pinned datasets are historical evidence: validate their turn counts
        # against the budget they were authored under, not the live serving one.
        historical_turn_limit = historical_eval_turn_limit(manifest.chapter_template_version)
        router = FinalProposalRouter()
        judge = FinalSettlementJudge(_han_first_meeting_contract())
        allowed_blockers = judge.terminal_blockers
        for scenario in scenarios:
            if (
                scenario.chapter_id != template.chapter_key
                or scenario.scene_key != template.scene_id
                or scenario.initial_state.stage is not template.entry_stage
            ):
                self._fail("split Golden scenario differs from chapter entry contract")
            if not 1 <= len(scenario.turns) <= historical_turn_limit:
                self._fail(f"scenario {scenario.scenario_id} has invalid turn count")
            if tuple(turn.turn_no for turn in scenario.turns) != tuple(
                range(1, len(scenario.turns) + 1)
            ):
                self._fail(f"scenario {scenario.scenario_id} turns must be contiguous")
            expectation = scenario.expectation
            if expectation.terminal_turn != len(scenario.turns):
                self._fail(f"scenario {scenario.scenario_id} terminal turn differs")
            routes = tuple(router.route(turn.user_message).route for turn in scenario.turns)
            if any(route is ProposalRoute.FINAL_PROPOSAL for route in routes[:-1]):
                self._fail(f"scenario {scenario.scenario_id} proposes before terminal turn")
            if routes[-1] is not expectation.expected_final_route:
                self._fail(f"scenario {scenario.scenario_id} terminal route differs")
            if (
                manifest.scenario_schema_version
                == SPLIT_GOLDEN_CONVERSATION_SCHEMA_VERSION
            ):
                try:
                    validate_conversation_turns(
                        scenario.turns,
                        scenario_id=scenario.scenario_id,
                        terminal_is_proposal=(
                            expectation.expected_final_route
                            is ProposalRoute.FINAL_PROPOSAL
                        ),
                        expected_character_act=expectation.expected_character_act,
                    )
                except GoldenConversationContractError as error:
                    raise SplitGoldenDatasetError(str(error)) from error
            if expectation.expected_final_route is ProposalRoute.NORMAL_CHAT:
                if len(scenario.turns) != historical_turn_limit:
                    self._fail("no-proposal scenario must exhaust the turn limit")
                if expectation.outcome is not ChapterOutcome.FAIL:
                    self._fail("no-proposal timeout must expect FAIL")
                if expectation.expected_character_act is not None:
                    self._fail("no-proposal timeout cannot require a character act")
            else:
                # The act is authored, not derived: a failed proposal is narrated
                # as either a defer or a decline, and both are legitimate FAILs.
                if expectation.outcome is ChapterOutcome.PASS:
                    if (
                        expectation.expected_character_act
                        is not ObjectiveAct.ACCEPT_WITH_CONDITION
                    ):
                        self._fail("PASS scenario must use the chapter pass act")
                elif expectation.expected_character_act not in {
                    ObjectiveAct.DEFER,
                    ObjectiveAct.DECLINE,
                }:
                    self._fail(
                        "FAIL scenario with a proposal requires a DEFER or DECLINE act"
                    )
            if expectation.outcome is ChapterOutcome.PASS:
                if (
                    expectation.minimum_positive_meaningful_turns
                    != judge.minimum_positive_meaningful_turns
                    or expectation.minimum_distinct_positive_reasons
                    != judge.minimum_distinct_positive_reasons
                    or expectation.requires_musical_preference_disclosed is not True
                    or expectation.required_terminal_blockers
                    or expectation.forbidden_terminal_blockers != allowed_blockers
                ):
                    self._fail("PASS expectation differs from settlement rules")
            if not expectation.required_terminal_blockers <= allowed_blockers:
                self._fail("scenario requires an unknown terminal blocker")
            if not expectation.forbidden_terminal_blockers <= allowed_blockers:
                self._fail("scenario forbids an unknown terminal blocker")
            if expectation.required_terminal_blockers & expectation.forbidden_terminal_blockers:
                self._fail("terminal blocker cannot be both required and forbidden")
            if not scenario.rubric:
                self._fail(f"scenario {scenario.scenario_id} requires a rubric")
        actual = Counter(scenario.expectation.outcome for scenario in scenarios)
        expected = dict(manifest.expected_outcomes)
        for outcome in ChapterOutcome:
            if actual[outcome] != expected.get(outcome, 0):
                self._fail(
                    f"outcome count mismatch for {outcome.value}: "
                    f"expected {expected.get(outcome, 0)}, got {actual[outcome]}"
                )
        if any(actual[outcome] < 1 for outcome in ChapterOutcome):
            self._fail("split Golden requires PASS and FAIL scenarios")

    def _role_map(self, value: object, path: str) -> dict[str, str]:
        payload = self._object(value, path)
        self._exact_fields(payload, _ROLE_FIELDS, path)
        return {key: self._text(item, f"{path}.{key}") for key, item in payload.items()}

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
            raise SplitGoldenDatasetError(
                f"fields differ at {path}; missing={sorted(expected - actual)}, "
                f"unknown={sorted(actual - expected)}"
            )

    @staticmethod
    def _object(value: object, path: str) -> Mapping[str, Any]:
        if not isinstance(value, Mapping):
            raise SplitGoldenDatasetError(f"expected object at {path}")
        return value

    @staticmethod
    def _list(value: object, path: str) -> list[Any]:
        if not isinstance(value, list):
            raise SplitGoldenDatasetError(f"expected array at {path}")
        return value

    @staticmethod
    def _text(value: object, path: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise SplitGoldenDatasetError(f"expected non-empty text at {path}")
        return value.strip()

    def _text_tuple(self, value: object, path: str) -> tuple[str, ...]:
        values = tuple(self._text(item, path) for item in self._list(value, path))
        if len(values) != len(set(values)):
            self._fail(f"duplicate text at {path}")
        return values

    @staticmethod
    def _positive_int(value: object, path: str) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise SplitGoldenDatasetError(f"expected positive integer at {path}")
        return value

    @staticmethod
    def _non_negative_int(value: object, path: str) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise SplitGoldenDatasetError(f"expected non-negative integer at {path}")
        return value

    @staticmethod
    def _fail(message: str) -> NoReturn:
        raise SplitGoldenDatasetError(message)


__all__ = [
    "SPLIT_GOLDEN_CONVERSATION_SCHEMA_VERSION",
    "SPLIT_GOLDEN_SCENARIO_SCHEMA_VERSION",
    "SplitGoldenDatasetError",
    "SplitGoldenDatasetLoader",
]
