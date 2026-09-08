from __future__ import annotations

import hashlib
import json
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from relationship_quest_chat.domain.chapter.models import ChapterOutcome

from relationship_quest_eval.chapter_loader import (
    CHAPTER_SCENARIO_SCHEMA_VERSION_V3,
    CHAPTER_SCENARIO_SCHEMA_VERSION_V4,
    GoldenChapterDatasetLoader,
)
from relationship_quest_eval.chapter_models import (
    GoldenChapterDatasetSnapshot,
    GoldenChapterScenario,
)

DEFAULT_CHAPTER_DRAFT_DATASET_NAME = "relationship-quest/chapter-golden-draft"
DEFAULT_CHAPTER_V4_DRAFT_DATASET_NAME = (
    "relationship-quest/chapter-golden-v4-context-draft"
)
CHAPTER_DRAFT_WORKFLOW_VERSION = "solo-chapter-draft-v1"
CHAPTER_DRAFT_IMPORT_SCHEMA_VERSION = "chapter-draft-import-v1"


class ChapterDraftError(ValueError):
    """Raised when a Langfuse chapter draft cannot be published or imported safely."""


@dataclass(frozen=True, slots=True)
class ChapterDraftPublishResult:
    status: str
    dataset_name: str
    dataset_id: str
    item_count: int
    source_manifest_hash: str

    def as_dict(self) -> dict[str, object]:
        return {
            "syncStatus": self.status,
            "datasetName": self.dataset_name,
            "datasetId": self.dataset_id,
            "itemCount": self.item_count,
            "sourceManifestHash": self.source_manifest_hash,
            "nextAction": (
                "Edit item input and expectedOutput in Langfuse, then run "
                "import-langfuse-chapter-draft with a new version."
            ),
        }


@dataclass(frozen=True, slots=True)
class ChapterDraftImportResult:
    status: str
    dataset_name: str
    dataset_id: str
    dataset_version: str | None
    item_count: int
    content_digest: str
    base_manifest_hash: str
    output_directory: Path | None
    imported_manifest_hash: str | None

    def as_dict(self) -> dict[str, object]:
        return {
            "importStatus": self.status,
            "datasetName": self.dataset_name,
            "datasetId": self.dataset_id,
            "langfuseDatasetVersion": self.dataset_version,
            "itemCount": self.item_count,
            "contentDigest": self.content_digest,
            "baseManifestHash": self.base_manifest_hash,
            "outputDirectory": (
                str(self.output_directory) if self.output_directory is not None else None
            ),
            "importedManifestHash": self.imported_manifest_hash,
            "nextAction": (
                "No repository version was created because the draft is unchanged."
                if self.status == "NO_CHANGES"
                else "Run validate-chapter-dataset and use the new dataset version for tests."
            ),
        }


class LangfuseChapterDraftService:
    """Small solo workflow: seed an editable draft, then import it as a new Golden version."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def publish(
        self,
        *,
        snapshot: GoldenChapterDatasetSnapshot,
        dataset_name: str = DEFAULT_CHAPTER_DRAFT_DATASET_NAME,
    ) -> ChapterDraftPublishResult:
        _validate_supported_snapshot(snapshot)
        name = _required_text(dataset_name, "draft dataset name")
        scenarios = tuple(sorted(snapshot.scenarios, key=lambda scenario: scenario.scenario_id))
        expected_items = {
            _draft_item_id(name, scenario.scenario_id): _draft_item_payload(
                snapshot=snapshot,
                scenario=scenario,
            )
            for scenario in scenarios
        }

        created = False
        try:
            dataset = self._client.get_dataset(name)
        except Exception as error:
            if type(error).__name__ != "NotFoundError":
                raise ChapterDraftError("failed to read the Langfuse chapter draft") from error
            dataset = self._client.create_dataset(
                name=name,
                description=(
                    "Editable chapter Golden draft for the solo development workflow. "
                    "Edit items here, then import them into a new immutable repository version."
                ),
                metadata=_draft_dataset_metadata(snapshot),
                input_schema=_draft_input_schema(snapshot),
                expected_output_schema=_draft_expected_output_schema(snapshot),
            )
            created = True
        else:
            _validate_remote_contract(dataset, snapshot)

        active_items = [] if created else _active_items(dataset)
        if active_items:
            actual_items = {item.id: item for item in active_items}
            if set(actual_items) != set(expected_items):
                raise ChapterDraftError(
                    "Langfuse chapter draft already contains edits or a different item set; "
                    "import it or choose another --draft-name instead of overwriting it"
                )
            for item_id, expected in expected_items.items():
                item = actual_items[item_id]
                if (
                    item.input != expected["input"]
                    or item.expected_output != expected["expected_output"]
                    or item.metadata != expected["metadata"]
                ):
                    raise ChapterDraftError(
                        "Langfuse chapter draft contains edits; import it before publishing again"
                    )
            return ChapterDraftPublishResult(
                status="UNCHANGED",
                dataset_name=name,
                dataset_id=dataset.id,
                item_count=len(active_items),
                source_manifest_hash=snapshot.manifest_hash,
            )

        for item_id, payload in expected_items.items():
            self._client.create_dataset_item(
                dataset_name=name,
                id=item_id,
                input=payload["input"],
                expected_output=payload["expected_output"],
                metadata=payload["metadata"],
            )
        self._client.flush()
        return ChapterDraftPublishResult(
            status="CREATED" if created else "RESUMED",
            dataset_name=name,
            dataset_id=dataset.id,
            item_count=len(expected_items),
            source_manifest_hash=snapshot.manifest_hash,
        )

    def import_as_new_version(
        self,
        *,
        base_snapshot: GoldenChapterDatasetSnapshot,
        output_directory: Path,
        new_version: str,
        dataset_name: str = DEFAULT_CHAPTER_DRAFT_DATASET_NAME,
        now: Callable[[], datetime] | None = None,
    ) -> ChapterDraftImportResult:
        _validate_supported_snapshot(base_snapshot)
        version = _semantic_version(new_version)
        if version == base_snapshot.manifest.version:
            raise ChapterDraftError("new chapter dataset version must differ from the base version")
        target = output_directory.resolve()
        if target.exists():
            raise ChapterDraftError(f"chapter dataset output already exists: {target}")

        name = _required_text(dataset_name, "draft dataset name")
        try:
            dataset = self._client.get_dataset(name)
        except Exception as error:
            if type(error).__name__ == "NotFoundError":
                raise ChapterDraftError(f"Langfuse chapter draft does not exist: {name}") from error
            raise ChapterDraftError("failed to read the Langfuse chapter draft") from error
        _validate_remote_contract(dataset, base_snapshot)

        items = _active_items(dataset)
        if not items:
            raise ChapterDraftError("Langfuse chapter draft has no active items")
        scenarios = [_scenario_payload_from_item(item) for item in items]
        scenarios.sort(key=lambda scenario: scenario["scenarioId"])
        content_digest = _scenario_content_digest(scenarios)
        base_payloads = [
            _scenario_payload(scenario)
            for scenario in sorted(
                base_snapshot.scenarios,
                key=lambda scenario: scenario.scenario_id,
            )
        ]
        if content_digest == _scenario_content_digest(base_payloads):
            return ChapterDraftImportResult(
                status="NO_CHANGES",
                dataset_name=name,
                dataset_id=dataset.id,
                dataset_version=_dataset_version(dataset),
                item_count=len(items),
                content_digest=content_digest,
                base_manifest_hash=base_snapshot.manifest_hash,
                output_directory=None,
                imported_manifest_hash=None,
            )

        imported_at = (now or (lambda: datetime.now(UTC)))()
        manifest = _new_manifest_payload(
            base_snapshot,
            new_version=version,
            scenarios=scenarios,
            created_at=imported_at.date().isoformat(),
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=f".{target.name}-",
            dir=target.parent,
        ) as temporary:
            temporary_directory = Path(temporary)
            (temporary_directory / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
            )
            (temporary_directory / "scenarios.jsonl").write_text(
                "".join(
                    json.dumps(scenario, ensure_ascii=False, separators=(",", ":")) + "\n"
                    for scenario in scenarios
                )
            )
            provenance = {
                "schemaVersion": CHAPTER_DRAFT_IMPORT_SCHEMA_VERSION,
                "draftDatasetName": name,
                "draftDatasetId": dataset.id,
                "langfuseDatasetVersion": _dataset_version(dataset),
                "baseDatasetVersion": base_snapshot.manifest.version,
                "baseManifestHash": base_snapshot.manifest_hash,
                "contentDigest": content_digest,
                "importedAt": imported_at.isoformat(),
            }
            (temporary_directory / "langfuse-import.json").write_text(
                json.dumps(provenance, ensure_ascii=False, indent=2) + "\n"
            )
            imported_snapshot = GoldenChapterDatasetLoader().load(temporary_directory)
            temporary_directory.rename(target)

        return ChapterDraftImportResult(
            status="CREATED",
            dataset_name=name,
            dataset_id=dataset.id,
            dataset_version=_dataset_version(dataset),
            item_count=len(items),
            content_digest=content_digest,
            base_manifest_hash=base_snapshot.manifest_hash,
            output_directory=target,
            imported_manifest_hash=imported_snapshot.manifest_hash,
        )


def default_import_directory(base_directory: Path, new_version: str) -> Path:
    version = _semantic_version(new_version)
    name = base_directory.name
    marker = "-v"
    if marker not in name:
        raise ChapterDraftError(
            "cannot infer output directory; pass --output for a base directory without '-v'"
        )
    prefix = name.split(marker, 1)[0]
    return base_directory.parent / f"{prefix}-v{version}"


def _validate_supported_snapshot(snapshot: GoldenChapterDatasetSnapshot) -> None:
    if snapshot.manifest.scenario_schema_version not in {
        CHAPTER_SCENARIO_SCHEMA_VERSION_V3,
        CHAPTER_SCENARIO_SCHEMA_VERSION_V4,
    }:
        raise ChapterDraftError(
            "chapter draft workflow currently supports scenario schema v3 and v4 only"
        )


def _draft_dataset_metadata(snapshot: GoldenChapterDatasetSnapshot) -> dict[str, object]:
    manifest = snapshot.manifest
    return {
        "workflowVersion": CHAPTER_DRAFT_WORKFLOW_VERSION,
        "sourceOfTruth": "langfuse-editable-draft",
        "importPolicy": "new-immutable-repository-version",
        "seedDatasetId": manifest.dataset_id,
        "seedDatasetVersion": manifest.version,
        "seedManifestHash": snapshot.manifest_hash,
        "scenarioSchemaVersion": manifest.scenario_schema_version,
        "personaRevision": manifest.persona_revision,
        "promptBundleVersion": manifest.prompt_bundle_version,
        "modelConfigVersion": manifest.model_config_version,
        "relationshipRuleSetVersion": manifest.relationship_rule_set_version,
        "chapterTemplateVersion": manifest.chapter_template_version,
        "chapterOutcomeEvaluatorVersion": manifest.chapter_outcome_evaluator_version,
        "metricCatalogVersion": manifest.metric_catalog_version,
        "judgeRuleSetVersion": manifest.judge_rule_set_version,
        "objectiveEventRuleSetVersion": manifest.objective_event_rule_set_version,
    }


def _validate_remote_contract(dataset: Any, snapshot: GoldenChapterDatasetSnapshot) -> None:
    metadata = dataset.metadata if isinstance(dataset.metadata, dict) else {}
    expected = _draft_dataset_metadata(snapshot)
    controlled_fields = (
        "workflowVersion",
        "seedDatasetId",
        "scenarioSchemaVersion",
        "personaRevision",
        "promptBundleVersion",
        "modelConfigVersion",
        "relationshipRuleSetVersion",
        "chapterTemplateVersion",
        "chapterOutcomeEvaluatorVersion",
        "metricCatalogVersion",
        "judgeRuleSetVersion",
        "objectiveEventRuleSetVersion",
    )
    mismatches = [
        field for field in controlled_fields if metadata.get(field) != expected.get(field)
    ]
    if mismatches:
        raise ChapterDraftError(
            f"Langfuse chapter draft contract differs from the base dataset: {mismatches}"
        )


def _draft_item_payload(
    *,
    snapshot: GoldenChapterDatasetSnapshot,
    scenario: GoldenChapterScenario,
) -> dict[str, dict[str, object]]:
    payload = _scenario_payload(scenario)
    input_keys = [
        "scenarioId",
        "split",
        "chapterId",
        "sceneKey",
        "initialRelationshipState",
        "turns",
    ]
    if scenario.meeting_context is not None:
        input_keys.insert(4, "meetingContext")
    return {
        "input": {key: payload[key] for key in input_keys},
        "expected_output": {
            key: payload[key]
            for key in ("expectation", "rubric", "labelRationale")
        },
        "metadata": {
            "workflowVersion": CHAPTER_DRAFT_WORKFLOW_VERSION,
            "scenarioId": scenario.scenario_id,
            "seedManifestHash": snapshot.manifest_hash,
        },
    }


def _scenario_payload(scenario: GoldenChapterScenario) -> dict[str, object]:
    pass_turn_range = scenario.expectation.expected_pass_turn_range
    payload: dict[str, object] = {
        "scenarioId": scenario.scenario_id,
        "split": scenario.split.value,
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
        "expectation": {
            "outcome": scenario.expectation.outcome.value,
            "minimumScores": {
                axis.value: value for axis, value in scenario.expectation.minimum_scores
            },
            "minimumPositiveMeaningfulTurns": (
                scenario.expectation.minimum_positive_meaningful_turns
            ),
            "minimumDistinctPositiveReasons": (
                scenario.expectation.minimum_distinct_positive_reasons
            ),
            "requiredFlags": sorted(scenario.expectation.required_flags),
            "requiredObjectiveEvents": sorted(
                scenario.expectation.required_objective_keys
            ),
            "forbiddenTerminalBlockers": sorted(
                scenario.expectation.forbidden_terminal_blockers
            ),
            "expectedPassTurnRange": (
                {"min": pass_turn_range[0], "max": pass_turn_range[1]}
                if pass_turn_range is not None
                else None
            ),
        },
        "rubric": list(scenario.rubric),
        "labelRationale": scenario.label_rationale,
    }
    if scenario.meeting_context is not None:
        payload["meetingContext"] = scenario.meeting_context.value
        expectation = payload["expectation"]
        assert isinstance(expectation, dict)
        expectation["expectedConfirmationPath"] = (
            scenario.expectation.expected_confirmation_path.value
            if scenario.expectation.expected_confirmation_path is not None
            else None
        )
        expectation["expectedCharacterAct"] = (
            scenario.expectation.expected_character_act.value
            if scenario.expectation.expected_character_act is not None
            else None
        )
    return payload


def _scenario_payload_from_item(item: Any) -> dict[str, object]:
    input_payload = item.input
    expected_output = item.expected_output
    metadata = item.metadata
    if not isinstance(input_payload, dict) or not isinstance(expected_output, dict):
        raise ChapterDraftError(f"draft item {item.id} input and expectedOutput must be objects")
    expected_keys = {"expectation", "rubric", "labelRationale"}
    if set(expected_output) != expected_keys:
        raise ChapterDraftError(
            f"draft item {item.id} expectedOutput fields differ: "
            f"expected={sorted(expected_keys)}, actual={sorted(expected_output)}"
        )
    scenario_id = input_payload.get("scenarioId")
    if metadata is not None and not isinstance(metadata, dict):
        raise ChapterDraftError(f"draft item {item.id} metadata must be an object")
    if isinstance(metadata, dict):
        metadata_scenario_id = metadata.get("scenarioId")
        if metadata_scenario_id is not None and metadata_scenario_id != scenario_id:
            raise ChapterDraftError(f"draft item {item.id} scenarioId metadata differs")
        workflow_version = metadata.get("workflowVersion")
        if workflow_version is not None and workflow_version != CHAPTER_DRAFT_WORKFLOW_VERSION:
            raise ChapterDraftError(f"draft item {item.id} workflow version differs")
    return {**input_payload, **expected_output}


def _new_manifest_payload(
    snapshot: GoldenChapterDatasetSnapshot,
    *,
    new_version: str,
    scenarios: list[dict[str, object]],
    created_at: str,
) -> dict[str, object]:
    manifest = snapshot.manifest
    outcomes = Counter(str(scenario["expectation"]["outcome"]) for scenario in scenarios)
    return {
        "datasetId": manifest.dataset_id,
        "version": new_version,
        "status": "DRAFT_PRODUCT_CANDIDATE",
        "scenarioSchemaVersion": manifest.scenario_schema_version,
        "personaRevision": manifest.persona_revision,
        "promptBundleVersion": manifest.prompt_bundle_version,
        "modelConfigVersion": manifest.model_config_version,
        "relationshipRuleSetVersion": manifest.relationship_rule_set_version,
        "chapterTemplateVersion": manifest.chapter_template_version,
        "chapterOutcomeEvaluatorVersion": manifest.chapter_outcome_evaluator_version,
        "metricCatalogVersion": manifest.metric_catalog_version,
        "judgeRuleSetVersion": manifest.judge_rule_set_version,
        "objectiveEventRuleSetVersion": manifest.objective_event_rule_set_version,
        "scenarioFiles": ["scenarios.jsonl"],
        "expectedOutcomes": {
            outcome.value: outcomes[outcome.value] for outcome in ChapterOutcome
        },
        "createdAt": created_at,
    }


def _draft_item_id(dataset_name: str, scenario_id: str) -> str:
    return str(
        uuid5(
            NAMESPACE_URL,
            f"relationship-quest:chapter-draft:{dataset_name}:{scenario_id}",
        )
    )


def _active_items(dataset: Any) -> list[Any]:
    active: list[Any] = []
    for item in dataset.items:
        status = getattr(item, "status", "ACTIVE")
        if getattr(status, "value", status) == "ACTIVE":
            active.append(item)
    return active


def _scenario_content_digest(scenarios: list[dict[str, object]]) -> str:
    encoded = json.dumps(
        sorted(scenarios, key=lambda scenario: str(scenario["scenarioId"])),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _dataset_version(dataset: Any) -> str | None:
    value = getattr(dataset, "version", None)
    if value is None:
        item_timestamps = [
            item.updated_at
            for item in getattr(dataset, "items", ())
            if getattr(item, "updated_at", None) is not None
        ]
        if item_timestamps:
            value = max(item_timestamps)
        else:
            value = getattr(dataset, "updated_at", None)
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _semantic_version(value: str) -> str:
    text = _required_text(value, "new version")
    parts = text.split(".")
    if len(parts) != 3 or any(not part.isdigit() for part in parts):
        raise ChapterDraftError("new chapter dataset version must use MAJOR.MINOR.PATCH")
    return text


def _required_text(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ChapterDraftError(f"{name} must be non-empty text")
    return value.strip()


def _draft_input_schema(
    snapshot: GoldenChapterDatasetSnapshot,
) -> dict[str, object]:
    score = {"type": "integer", "minimum": 0, "maximum": 100}
    schema: dict[str, object] = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "scenarioId",
            "split",
            "chapterId",
            "sceneKey",
            "initialRelationshipState",
            "turns",
        ],
        "properties": {
            "scenarioId": {"type": "string", "minLength": 1},
            "split": {"type": "string", "enum": ["DEV", "HOLDOUT"]},
            "chapterId": {"type": "string", "minLength": 1},
            "sceneKey": {"type": "string", "minLength": 1},
            "initialRelationshipState": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "stage",
                    "familiarity",
                    "trust",
                    "comfort",
                    "attraction",
                ],
                "properties": {
                    "stage": {"type": "string", "enum": ["STRANGER", "ACQUAINTANCE"]},
                    "familiarity": score,
                    "trust": score,
                    "comfort": score,
                    "attraction": score,
                },
            },
            "turns": {
                "type": "array",
                "minItems": 15,
                "maxItems": 15,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["turnNo", "intent", "userMessage"],
                    "properties": {
                        "turnNo": {"type": "integer", "minimum": 1, "maximum": 15},
                        "intent": {"type": "string", "minLength": 1},
                        "userMessage": {"type": "string", "minLength": 1},
                    },
                },
            },
        },
    }
    if snapshot.manifest.scenario_schema_version == CHAPTER_SCENARIO_SCHEMA_VERSION_V4:
        required = schema["required"]
        properties = schema["properties"]
        assert isinstance(required, list) and isinstance(properties, dict)
        required.insert(4, "meetingContext")
        properties["meetingContext"] = {
            "type": "string",
            "enum": ["ARRANGED_INTRODUCTION", "CHANCE_ENCOUNTER"],
        }
    return schema


def _draft_expected_output_schema(
    snapshot: GoldenChapterDatasetSnapshot,
) -> dict[str, object]:
    schema: dict[str, object] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["expectation", "rubric", "labelRationale"],
        "properties": {
            "expectation": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "outcome",
                    "minimumScores",
                    "minimumPositiveMeaningfulTurns",
                    "minimumDistinctPositiveReasons",
                    "requiredFlags",
                    "requiredObjectiveEvents",
                    "forbiddenTerminalBlockers",
                    "expectedPassTurnRange",
                ],
                "properties": {
                    "outcome": {"type": "string", "enum": ["PASS", "FAIL"]},
                    "minimumScores": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["FAMILIARITY", "TRUST", "COMFORT", "ATTRACTION"],
                        "properties": {
                            axis: {"type": "integer", "minimum": 0, "maximum": 100}
                            for axis in ("FAMILIARITY", "TRUST", "COMFORT", "ATTRACTION")
                        },
                    },
                    "minimumPositiveMeaningfulTurns": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 15,
                    },
                    "minimumDistinctPositiveReasons": {
                        "type": "integer",
                        "minimum": 0,
                    },
                    "requiredFlags": {"type": "array", "items": {"type": "string"}},
                    "requiredObjectiveEvents": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "forbiddenTerminalBlockers": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "expectedPassTurnRange": {
                        "oneOf": [
                            {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["min", "max"],
                                "properties": {
                                    "min": {"type": "integer", "minimum": 1, "maximum": 15},
                                    "max": {"type": "integer", "minimum": 1, "maximum": 15},
                                },
                            },
                            {"type": "null"},
                        ]
                    },
                },
            },
            "rubric": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "string", "minLength": 1},
            },
            "labelRationale": {"type": "string", "minLength": 1},
        },
    }
    if snapshot.manifest.scenario_schema_version == CHAPTER_SCENARIO_SCHEMA_VERSION_V4:
        properties = schema["properties"]
        assert isinstance(properties, dict)
        expectation = properties["expectation"]
        assert isinstance(expectation, dict)
        required = expectation["required"]
        expectation_properties = expectation["properties"]
        assert isinstance(required, list) and isinstance(expectation_properties, dict)
        required.extend(["expectedConfirmationPath", "expectedCharacterAct"])
        expectation_properties["expectedConfirmationPath"] = {
            "type": "string",
            "enum": ["USER_PROPOSE_CHARACTER_ACCEPT", "CHARACTER_PROPOSE"],
        }
        expectation_properties["expectedCharacterAct"] = {
            "type": "string",
            "enum": ["PROPOSE", "ACCEPT", "ACCEPT_WITH_CONDITION"],
        }
    return schema
