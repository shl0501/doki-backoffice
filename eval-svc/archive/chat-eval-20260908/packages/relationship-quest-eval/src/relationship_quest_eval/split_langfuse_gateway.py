from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from relationship_quest_eval.first_date_golden_loader import (
    FirstDateGoldenDatasetSnapshot,
    FirstDateGoldenScenario,
)
from relationship_quest_eval.split_golden_models import (
    SplitGoldenDatasetSnapshot,
    SplitGoldenScenario,
)


class LangfuseSplitDatasetError(RuntimeError):
    """Raised when the split Golden mirror cannot be synchronized safely."""


@dataclass(frozen=True, slots=True)
class LangfuseSplitDatasetSyncResult:
    status: str
    dataset_name: str
    dataset_id: str
    item_count: int
    manifest_hash: str

    def as_dict(self) -> dict[str, object]:
        return {
            "syncStatus": self.status,
            "datasetName": self.dataset_name,
            "datasetId": self.dataset_id,
            "itemCount": self.item_count,
            "manifestHash": self.manifest_hash,
        }


class LangfuseSplitDatasetGateway:
    """Publishes the repository-owned split Golden DEV set as a Langfuse mirror."""

    def __init__(self, client: Any) -> None:
        self._client = client

    @staticmethod
    def dataset_name(snapshot: SplitGoldenDatasetSnapshot) -> str:
        safe_version = snapshot.manifest.version.replace(".", "-")
        return f"{snapshot.manifest.dataset_id}-v{safe_version}-dev"

    def sync_dev_dataset(
        self,
        snapshot: SplitGoldenDatasetSnapshot,
    ) -> LangfuseSplitDatasetSyncResult:
        dataset_name = self.dataset_name(snapshot)
        metadata = {
            "datasetId": snapshot.manifest.dataset_id,
            "datasetVersion": snapshot.manifest.version,
            "manifestHash": snapshot.manifest_hash,
            "scenarioSchemaVersion": snapshot.manifest.scenario_schema_version,
            "personaRevision": snapshot.manifest.persona_revision,
            "runtimeContractVersion": snapshot.manifest.runtime_contract_version,
            "promptVersions": dict(snapshot.manifest.prompt_versions),
            "modelConfigVersions": dict(snapshot.manifest.model_config_versions),
            "split": "DEV",
            "sourceOfTruth": "repository",
        }
        expected_items = {
            self.dataset_item_id(dataset_name, scenario.scenario_id): _item_payload(
                snapshot, scenario
            )
            for scenario in sorted(
                snapshot.scenarios,
                key=lambda value: value.scenario_id,
            )
            if scenario.split.value == "DEV"
        }
        return self._sync_named_dataset(
            dataset_name=dataset_name,
            metadata=metadata,
            expected_items=expected_items,
            manifest_hash=snapshot.manifest_hash,
            description=(
                "Repository-backed DEV mirror for the split Relationship Quest "
                "chapter Golden set. Create a new repository version for edits."
            ),
        )

    def sync_first_date_dev_dataset(
        self,
        snapshot: FirstDateGoldenDatasetSnapshot,
    ) -> LangfuseSplitDatasetSyncResult:
        safe_version = snapshot.manifest.version.replace(".", "-")
        dataset_name = f"{snapshot.manifest.dataset_id}-v{safe_version}-dev"
        metadata = {
            "datasetId": snapshot.manifest.dataset_id,
            "datasetVersion": snapshot.manifest.version,
            "manifestHash": snapshot.manifest_hash,
            "scenarioSchemaVersion": snapshot.manifest.scenario_schema_version,
            "status": snapshot.manifest.status,
            "personaRevision": snapshot.manifest.persona_revision,
            "contractSource": snapshot.manifest.contract_source,
            "chapterId": snapshot.manifest.chapter_id,
            "sceneKey": snapshot.manifest.scene_key,
            "activityCandidates": [
                {
                    "candidateId": candidate.candidate_id,
                    "title": candidate.title,
                    "isDefault": candidate.is_default,
                }
                for candidate in snapshot.manifest.activity_candidates
            ],
            "split": "DEV",
            "sourceOfTruth": "repository",
        }
        expected_items = {
            self.dataset_item_id(
                dataset_name, scenario.scenario_id
            ): _first_date_item_payload(snapshot, scenario)
            for scenario in sorted(
                snapshot.scenarios,
                key=lambda value: value.scenario_id,
            )
            if scenario.split.value == "DEV"
        }
        return self._sync_named_dataset(
            dataset_name=dataset_name,
            metadata=metadata,
            expected_items=expected_items,
            manifest_hash=snapshot.manifest_hash,
            description=(
                "Repository-backed DEV mirror for the first-date (ch2) Relationship "
                "Quest Golden set. Create a new repository version for edits."
            ),
        )

    def _sync_named_dataset(
        self,
        *,
        dataset_name: str,
        metadata: dict[str, Any],
        expected_items: dict[str, dict[str, dict[str, object]]],
        manifest_hash: str,
        description: str,
    ) -> LangfuseSplitDatasetSyncResult:
        created = False
        try:
            dataset = self._client.get_dataset(dataset_name)
        except Exception as error:
            if type(error).__name__ != "NotFoundError":
                raise LangfuseSplitDatasetError(
                    "failed to read split Golden dataset"
                ) from error
            dataset = self._client.create_dataset(
                name=dataset_name,
                description=description,
                metadata=metadata,
            )
            created = True
        else:
            remote_metadata = dataset.metadata if isinstance(dataset.metadata, dict) else {}
            if remote_metadata != metadata:
                raise LangfuseSplitDatasetError(
                    "Langfuse split dataset metadata differs from repository manifest"
                )
            active_items = {
                item.id: item
                for item in getattr(dataset, "items", ())
                if getattr(getattr(item, "status", None), "value", "ACTIVE")
                == "ACTIVE"
            }
            if set(active_items) != set(expected_items):
                raise LangfuseSplitDatasetError(
                    "Langfuse split dataset item set differs from repository"
                )
            for item_id, expected in expected_items.items():
                item = active_items[item_id]
                if (
                    item.input != expected["input"]
                    or item.expected_output != expected["expected_output"]
                    or item.metadata != expected["metadata"]
                ):
                    raise LangfuseSplitDatasetError(
                        "Langfuse split dataset contains drift; create a new version"
                    )
            return LangfuseSplitDatasetSyncResult(
                status="UNCHANGED",
                dataset_name=dataset_name,
                dataset_id=dataset.id,
                item_count=len(expected_items),
                manifest_hash=manifest_hash,
            )

        for item_id, payload in expected_items.items():
            self._client.create_dataset_item(
                dataset_name=dataset_name,
                id=item_id,
                input=payload["input"],
                expected_output=payload["expected_output"],
                metadata=payload["metadata"],
            )
        self._client.flush()
        return LangfuseSplitDatasetSyncResult(
            status="CREATED" if created else "RESUMED",
            dataset_name=dataset_name,
            dataset_id=dataset.id,
            item_count=len(expected_items),
            manifest_hash=manifest_hash,
        )

    @staticmethod
    def dataset_item_id(dataset_name: str, scenario_id: str) -> str:
        return str(
            uuid5(
                NAMESPACE_URL,
                f"relationship-quest:{dataset_name}:{scenario_id}",
            )
        )


def _item_payload(
    snapshot: SplitGoldenDatasetSnapshot,
    scenario: SplitGoldenScenario,
) -> dict[str, dict[str, object]]:
    expectation = scenario.expectation
    return {
        "input": {
            "scenarioId": scenario.scenario_id,
            "chapterId": scenario.chapter_id,
            "sceneKey": scenario.scene_key,
            "meetingContext": scenario.meeting_context.value,
            "initialRelationshipState": {
                "stage": scenario.initial_state.stage.value,
                "familiarity": scenario.initial_state.familiarity,
                "trust": scenario.initial_state.trust,
                "comfort": scenario.initial_state.comfort,
                "attraction": scenario.initial_state.attraction,
            },
            "turns": [
                {
                    "turnNo": turn.turn_no,
                    "intent": turn.intent,
                    "userMessage": turn.user_message,
                }
                for turn in scenario.turns
            ],
        },
        "expected_output": {
            "expectation": {
                "outcome": expectation.outcome.value,
                "expectedFinalRoute": expectation.expected_final_route.value,
                "terminalTurn": expectation.terminal_turn,
                "minimumPositiveMeaningfulTurns": (
                    expectation.minimum_positive_meaningful_turns
                ),
                "minimumDistinctPositiveReasons": (
                    expectation.minimum_distinct_positive_reasons
                ),
                "requiresMusicalPreferenceDisclosed": (
                    expectation.requires_musical_preference_disclosed
                ),
                "requiredTerminalBlockers": sorted(
                    expectation.required_terminal_blockers
                ),
                "forbiddenTerminalBlockers": sorted(
                    expectation.forbidden_terminal_blockers
                ),
                "expectedCharacterAct": (
                    expectation.expected_character_act.value
                    if expectation.expected_character_act is not None
                    else None
                ),
                "requiredSettlementReasonCodes": sorted(
                    expectation.required_settlement_reason_codes
                ),
            },
            "rubric": list(scenario.rubric),
        },
        "metadata": {
            "scenarioId": scenario.scenario_id,
            "split": scenario.split.value,
            "expectedOutcome": expectation.outcome.value,
            "meetingContext": scenario.meeting_context.value,
            "manifestHash": snapshot.manifest_hash,
            "labelRationale": scenario.label_rationale,
        },
    }


def _first_date_item_payload(
    snapshot: FirstDateGoldenDatasetSnapshot,
    scenario: FirstDateGoldenScenario,
) -> dict[str, dict[str, object]]:
    expectation = scenario.expectation
    return {
        "input": {
            "scenarioId": scenario.scenario_id,
            "chapterId": scenario.chapter_id,
            "sceneKey": scenario.scene_key,
            "initialRelationshipState": {
                "stage": scenario.initial_state.stage.value,
                "familiarity": scenario.initial_state.familiarity,
                "trust": scenario.initial_state.trust,
                "comfort": scenario.initial_state.comfort,
                "attraction": scenario.initial_state.attraction,
            },
            "turns": [
                {
                    "turnNo": turn.turn_no,
                    "intent": turn.intent,
                    "userMessage": turn.user_message,
                }
                for turn in scenario.turns
            ],
        },
        "expected_output": {
            "expectation": {
                "outcome": expectation.outcome.value,
                "expectedFinalRoute": expectation.expected_final_route,
                "terminalTurn": expectation.terminal_turn,
                "expectedBeatVariant": expectation.expected_beat_variant,
                "expectedSelectedCandidateId": (
                    expectation.expected_selected_candidate_id
                ),
                "minimumPositiveMeaningfulTurns": (
                    expectation.minimum_positive_meaningful_turns
                ),
                "minimumDistinctPositiveReasons": (
                    expectation.minimum_distinct_positive_reasons
                ),
                "requiresAffectionDisclosed": (
                    expectation.requires_affection_disclosed
                ),
                "requiredTerminalBlockers": sorted(
                    expectation.required_terminal_blockers
                ),
                "forbiddenTerminalBlockers": sorted(
                    expectation.forbidden_terminal_blockers
                ),
                "expectedCharacterAct": (
                    expectation.expected_character_act.value
                    if expectation.expected_character_act is not None
                    else None
                ),
                "requiredSettlementReasonCodes": sorted(
                    expectation.required_settlement_reason_codes
                ),
            },
            "rubric": list(scenario.rubric),
        },
        "metadata": {
            "scenarioId": scenario.scenario_id,
            "split": scenario.split.value,
            "expectedOutcome": expectation.outcome.value,
            "manifestHash": snapshot.manifest_hash,
            "labelRationale": scenario.label_rationale,
        },
    }


__all__ = [
    "LangfuseSplitDatasetError",
    "LangfuseSplitDatasetGateway",
    "LangfuseSplitDatasetSyncResult",
]
