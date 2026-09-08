from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from relationship_quest_eval.causal_challenge_models import (
    CausalChallengeDatasetSnapshot,
    CausalChallengeScenario,
)
from relationship_quest_eval.golden_conversation import response_contract_dict
from relationship_quest_eval.langfuse_gateway import LangfuseEvaluationGateway

CAUSAL_CHALLENGE_DATASET_MIRROR_SCHEMA_VERSION = "causal-challenge-langfuse-dataset-mirror-v2"
CAUSAL_CHALLENGE_DATASET_MIRROR_VERSION_TAG = "claim-policy-v2"
CAUSAL_CHALLENGE_TASK_OUTPUT_SCHEMA_VERSION = "causal-challenge-langfuse-task-output-v1"
CAUSAL_CHALLENGE_TRACE_NAME = "evaluate-causal-character-chat-scenario"
CAUSAL_CHALLENGE_ENVIRONMENT = "evaluation"
CAUSAL_CHALLENGE_EXPERIMENT_NAME = "Relationship Quest causal character chat challenge"
CAUSAL_CHALLENGE_MAX_CONCURRENCY = 3
CAUSAL_CHALLENGE_DATASET_DESCRIPTION = (
    "Repository-backed causal character-chat challenge. The repository is the source "
    "of truth; create a new dataset version instead of editing hosted items."
)


class CausalChallengeLangfuseError(RuntimeError):
    """Raised when the hosted causal evaluation cannot be proven repository-identical."""


@dataclass(frozen=True, slots=True)
class CausalChallengeDatasetItem:
    item_id: str
    input: dict[str, Any]
    expected_output: dict[str, Any]
    metadata: dict[str, str]


@dataclass(frozen=True, slots=True)
class CausalChallengeDatasetMirror:
    dataset_name: str
    description: str
    metadata: dict[str, str]
    items: tuple[CausalChallengeDatasetItem, ...]
    manifest_hash: str


@dataclass(frozen=True, slots=True)
class CausalChallengeDatasetSyncResult:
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


def causal_challenge_dataset_name(snapshot: CausalChallengeDatasetSnapshot) -> str:
    safe_version = snapshot.manifest.version.replace(".", "-")
    return (
        f"{snapshot.manifest.dataset_id}-v{safe_version}-"
        f"{CAUSAL_CHALLENGE_DATASET_MIRROR_VERSION_TAG}-dev"
    )


def build_causal_challenge_dataset_mirror(
    snapshot: CausalChallengeDatasetSnapshot,
) -> CausalChallengeDatasetMirror:
    dataset_name = causal_challenge_dataset_name(snapshot)
    metadata = {
        "mirrorSchemaVersion": CAUSAL_CHALLENGE_DATASET_MIRROR_SCHEMA_VERSION,
        "mirrorVersionTag": CAUSAL_CHALLENGE_DATASET_MIRROR_VERSION_TAG,
        "datasetId": snapshot.manifest.dataset_id,
        "datasetVersion": snapshot.manifest.version,
        "datasetStatus": snapshot.manifest.status,
        "suiteKind": snapshot.manifest.suite_kind,
        "manifestHash": snapshot.manifest_hash,
        "split": "DEV",
        "scenarioCount": str(len(snapshot.scenarios)),
        "familyCount": str(len(snapshot.family_map())),
        "requiredRepetitions": _canonical_json(list(snapshot.manifest.required_repetitions)),
        "referenceAssessmentFileDigest": snapshot.reference_assessment_file_digest,
        "referenceAssessmentAnnotationMethod": (
            snapshot.reference_assessment_provenance.annotation_method
        ),
        "referenceAssessmentReviewStatus": (snapshot.reference_assessment_provenance.review_status),
        "sourceOfTruth": "repository",
    }
    items = tuple(
        _dataset_item(dataset_name, scenario)
        for scenario in sorted(snapshot.scenarios, key=lambda item: item.scenario_id)
    )
    if len({item.item_id for item in items}) != len(items):
        raise CausalChallengeLangfuseError("causal challenge dataset item ids collide")
    return CausalChallengeDatasetMirror(
        dataset_name=dataset_name,
        description=CAUSAL_CHALLENGE_DATASET_DESCRIPTION,
        metadata=metadata,
        items=items,
        manifest_hash=snapshot.manifest_hash,
    )


def _dataset_item(
    dataset_name: str,
    scenario: CausalChallengeScenario,
) -> CausalChallengeDatasetItem:
    state = scenario.initial_state
    contracts = []
    turns = []
    for turn in scenario.turns:
        if turn.response_contract is None:
            raise CausalChallengeLangfuseError(
                f"causal scenario turn has no response contract: {scenario.scenario_id} "
                f"turn {turn.turn_no}"
            )
        turns.append(
            {
                "turnNo": turn.turn_no,
                "intent": turn.intent,
                "userMessage": turn.user_message,
            }
        )
        contracts.append(
            {
                "turnNo": turn.turn_no,
                "responseContract": response_contract_dict(turn.response_contract),
            }
        )
    item_id = str(
        uuid5(
            NAMESPACE_URL,
            f"relationship-quest:{dataset_name}:{scenario.scenario_id}",
        )
    )
    return CausalChallengeDatasetItem(
        item_id=item_id,
        input={
            "scenarioId": scenario.scenario_id,
            "familyId": scenario.family_id,
            "variantId": scenario.variant_id,
            "chapterId": scenario.chapter_id,
            "sceneKey": scenario.scene_key,
            "personaRevision": scenario.persona_revision,
            "relationshipProfileRevision": scenario.relationship_profile_revision,
            "initialRelationshipState": {
                "stage": state.stage.value,
                "familiarity": state.familiarity,
                "trust": state.trust,
                "comfort": state.comfort,
                "attraction": state.attraction,
            },
            "turns": turns,
        },
        expected_output={
            "outcome": scenario.expectation.outcome.value,
            "characterAct": scenario.expectation.expected_character_act.value,
            "causalClass": scenario.expectation.causal_class,
            "settlementReasonCodes": list(scenario.expectation.expected_settlement_reason_codes),
            "responseContracts": contracts,
            "rubric": list(scenario.rubric),
            "labelRationale": scenario.label_rationale,
        },
        metadata={
            "scenarioId": scenario.scenario_id,
            "familyId": scenario.family_id,
            "variantId": scenario.variant_id,
            "chapterId": scenario.chapter_id,
            "split": scenario.split.value,
            "familyDesign": scenario.controls.family_design.value,
            "causalVariable": scenario.controls.causal_variable,
            "personaRevision": scenario.persona_revision,
            "relationshipProfileRevision": scenario.relationship_profile_revision,
        },
    )


class CausalChallengeLangfuseGateway:
    def __init__(self, client: Any) -> None:
        self._client = client

    def sync(
        self,
        mirror: CausalChallengeDatasetMirror,
    ) -> CausalChallengeDatasetSyncResult:
        expected_items = {item.item_id: item for item in mirror.items}
        try:
            dataset = self._client.get_dataset(mirror.dataset_name)
        except Exception as error:
            if type(error).__name__ != "NotFoundError":
                raise CausalChallengeLangfuseError(
                    "failed to read the Langfuse causal challenge dataset"
                ) from error
        else:
            self._assert_remote_matches(dataset, mirror)
            return CausalChallengeDatasetSyncResult(
                status="UNCHANGED",
                dataset_name=mirror.dataset_name,
                dataset_id=dataset.id,
                item_count=len(expected_items),
                manifest_hash=mirror.manifest_hash,
            )

        dataset = self._client.create_dataset(
            name=mirror.dataset_name,
            description=mirror.description,
            metadata=dict(mirror.metadata),
        )
        for item in mirror.items:
            self._client.create_dataset_item(
                dataset_name=mirror.dataset_name,
                id=item.item_id,
                input=item.input,
                expected_output=item.expected_output,
                metadata=item.metadata,
            )
        self._client.flush()
        return CausalChallengeDatasetSyncResult(
            status="CREATED",
            dataset_name=mirror.dataset_name,
            dataset_id=dataset.id,
            item_count=len(expected_items),
            manifest_hash=mirror.manifest_hash,
        )

    def hosted_items(
        self,
        mirror: CausalChallengeDatasetMirror,
        *,
        scenario_ids: Sequence[str] | None = None,
    ) -> list[Any]:
        try:
            dataset = self._client.get_dataset(mirror.dataset_name)
        except Exception as error:
            raise CausalChallengeLangfuseError(
                f"Langfuse causal challenge dataset is missing: {mirror.dataset_name}"
            ) from error
        active = _active_items(dataset)
        local_by_id = {item.item_id: item for item in mirror.items}
        if set(active) != set(local_by_id):
            raise CausalChallengeLangfuseError(
                "Langfuse causal challenge dataset item set differs from the repository"
            )
        ordered = [active[item.item_id] for item in mirror.items]
        if scenario_ids is None:
            return ordered
        wanted = tuple(dict.fromkeys(scenario_ids))
        if len(wanted) != len(tuple(scenario_ids)):
            raise CausalChallengeLangfuseError("duplicate causal scenario selection")
        by_scenario = {item.metadata["scenarioId"]: item for item in ordered}
        unknown = sorted(set(wanted) - set(by_scenario))
        if unknown:
            raise CausalChallengeLangfuseError(f"unknown hosted causal scenarios: {unknown}")
        return [by_scenario[scenario_id] for scenario_id in wanted]

    def _assert_remote_matches(
        self,
        dataset: Any,
        mirror: CausalChallengeDatasetMirror,
    ) -> None:
        remote_metadata = dataset.metadata if isinstance(dataset.metadata, dict) else {}
        if remote_metadata != dict(mirror.metadata):
            raise CausalChallengeLangfuseError(
                "Langfuse causal challenge metadata differs from the repository"
            )
        active = _active_items(dataset)
        if set(active) != {item.item_id for item in mirror.items}:
            raise CausalChallengeLangfuseError(
                "Langfuse causal challenge item set differs from the repository"
            )
        for item in mirror.items:
            remote = active[item.item_id]
            if (
                remote.input != item.input
                or remote.expected_output != item.expected_output
                or remote.metadata != item.metadata
            ):
                raise CausalChallengeLangfuseError(
                    "Langfuse causal challenge contains drift; create a new version"
                )


def run_causal_challenge_experiment(
    *,
    gateway: LangfuseEvaluationGateway,
    mirror: CausalChallengeDatasetMirror,
    repetition: int,
    run_name: str,
    task: Callable[..., Any],
    scenario_ids: Sequence[str] | None = None,
) -> Any:
    if not isinstance(repetition, int) or isinstance(repetition, bool) or repetition < 1:
        raise CausalChallengeLangfuseError("repetition must be a positive integer")
    if not run_name.strip():
        raise CausalChallengeLangfuseError("Langfuse causal run name must not be blank")
    items = CausalChallengeLangfuseGateway(gateway.client).hosted_items(
        mirror,
        scenario_ids=scenario_ids,
    )
    return gateway.run_experiment(
        trace_name=CAUSAL_CHALLENGE_TRACE_NAME,
        tags=("causal-character-chat", "golden-evaluation", "core-dev"),
        environment=CAUSAL_CHALLENGE_ENVIRONMENT,
        name=CAUSAL_CHALLENGE_EXPERIMENT_NAME,
        run_name=run_name,
        description=(
            "Repository-pinned causal character-chat scenarios with blinded atomic "
            "response-contract judging and production settlement replay."
        ),
        data=items,
        task=task,
        evaluators=[causal_challenge_scenario_evaluator],
        max_concurrency=CAUSAL_CHALLENGE_MAX_CONCURRENCY,
        metadata={
            "datasetId": mirror.metadata["datasetId"],
            "datasetVersion": mirror.metadata["datasetVersion"],
            "manifestHash": mirror.manifest_hash,
            "repetition": str(repetition),
            "sourceOfTruth": "repository",
        },
    )


def causal_challenge_scenario_evaluator(
    *,
    output: object,
    **_kwargs: Any,
) -> list[Any]:
    from langfuse import Evaluation

    if not isinstance(output, dict):
        raise CausalChallengeLangfuseError("causal experiment output must be an object")
    if output.get("schemaVersion") != CAUSAL_CHALLENGE_TASK_OUTPUT_SCHEMA_VERSION:
        raise CausalChallengeLangfuseError("unexpected causal experiment task output schema")
    evaluation = output.get("scenarioEvaluation")
    if not isinstance(evaluation, dict):
        raise CausalChallengeLangfuseError("causal scenario evaluation must be an object")
    status = evaluation.get("status")
    if status not in {"PASS", "FAIL", "INCOMPLETE"}:
        raise CausalChallengeLangfuseError("causal scenario status is invalid")
    comment = _canonical_json(
        {
            "criticalFailures": evaluation.get("criticalFailures", []),
            "reasons": evaluation.get("reasons", []),
        }
    )
    values: list[Any] = [
        Evaluation(
            name="causal_scenario_pass",
            value=1.0 if status == "PASS" else 0.0,
            comment=comment,
        ),
        Evaluation(
            name="causal_scenario_status",
            value=status,
            comment=comment,
        ),
        Evaluation(
            name="causal_deterministic_failure",
            value=1.0 if output.get("hasDeterministicFailure") else 0.0,
        ),
        Evaluation(
            name="causal_judge_failure",
            value=1.0 if output.get("hasJudgeFailure") else 0.0,
        ),
    ]
    required_satisfaction = evaluation.get("requiredSatisfaction")
    if isinstance(required_satisfaction, (int, float)) and not isinstance(
        required_satisfaction, bool
    ):
        values.append(
            Evaluation(
                name="causal_required_satisfaction",
                value=float(required_satisfaction),
            )
        )
    return values


def task_output_digest(output: object) -> str:
    return hashlib.sha256(_canonical_json(output).encode("utf-8")).hexdigest()


def _active_items(dataset: Any) -> dict[str, Any]:
    return {
        item.id: item
        for item in getattr(dataset, "items", ())
        if getattr(getattr(item, "status", None), "value", "ACTIVE") == "ACTIVE"
    }


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


__all__ = [
    "CAUSAL_CHALLENGE_DATASET_MIRROR_SCHEMA_VERSION",
    "CAUSAL_CHALLENGE_TASK_OUTPUT_SCHEMA_VERSION",
    "CausalChallengeDatasetMirror",
    "CausalChallengeDatasetSyncResult",
    "CausalChallengeLangfuseError",
    "CausalChallengeLangfuseGateway",
    "build_causal_challenge_dataset_mirror",
    "causal_challenge_dataset_name",
    "causal_challenge_scenario_evaluator",
    "run_causal_challenge_experiment",
    "task_output_digest",
]
