"""Local Langfuse dataset/experiment readiness for the r5 cross-chapter journey suite.

The repository owns the journey suite, the experiment arms, and every payload this
module produces.  Nothing here resolves credentials, builds a client, or performs
network I/O: the caller injects an already-constructed client, so Phase 2 can prove
the dataset mirror, hosted-item selection, task output, and evaluator contracts with
fakes only.  Remote prompt versions and DatasetRun identity stay explicitly unset
until the separately approved Phase 3 execution fills them in.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from relationship_quest_chat.application.chapter_runtime import (
    SPLIT_RUNTIME_CONTRACT_VERSION,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct

from relationship_quest_eval.chapter_identity import evaluation_chapter_key
from relationship_quest_eval.cross_chapter_journey import (
    CROSS_CHAPTER_JOURNEY_SCHEMA_VERSION,
    CrossChapterJourney,
    CrossChapterJourneySnapshot,
    JourneyAttempt,
    JourneyChapter,
    JourneyExpectation,
)
from relationship_quest_eval.cross_chapter_live import (
    CrossChapterLiveEvaluationOutcome,
)
from relationship_quest_eval.langfuse_gateway import LangfuseEvaluationGateway
from relationship_quest_eval.observability.langfuse_some_date_prompt import (
    DEFAULT_SOME_DATE_PROMPT_LABEL,
)
from relationship_quest_eval.r5_candidate import (
    ExperimentArm,
    ExperimentArmSnapshot,
)
from relationship_quest_eval.split_chapter_live import (
    SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION,
    SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
)

JOURNEY_DATASET_MIRROR_SCHEMA_VERSION = "cross-chapter-journey-dataset-mirror-v1"
JOURNEY_TASK_OUTPUT_SCHEMA_VERSION = "cross-chapter-journey-task-output-v1"
JOURNEY_TRACE_NAME = "evaluate-cross-chapter-journey"
JOURNEY_ENVIRONMENT = "evaluation"
JOURNEY_MAX_CONCURRENCY = 1
JOURNEY_EXPERIMENT_NAME = "Relationship Quest persona r5 cross-chapter journey"
JOURNEY_EXPERIMENT_DESCRIPTION = (
    "Repository-owned Ch1->Ch2->Ch3 journey suite executed once per experiment arm. "
    "The dataset is candidate-neutral; persona, profile, prompt, and transcript policy "
    "belong to the arm manifest."
)
JOURNEY_DATASET_DESCRIPTION = (
    "Repository-backed DEV mirror for the Relationship Quest cross-chapter journey "
    "suite. Create a new repository version for edits; do not edit items in Langfuse."
)

_ARMS = ("baseline", "candidate")
_ROLES = ("DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE")
_GENERATED_FIELD_BY_ROLE = {
    "DIALOGUE": "dialogueGeneration",
    "ASSESSOR": "assessment",
    "FINAL_DIALOGUE": "finalDialogue",
}


class R5LangfuseGatewayError(RuntimeError):
    """Raised when a journey dataset or experiment payload cannot be built safely."""


@dataclass(frozen=True, slots=True)
class JourneyDatasetItem:
    item_id: str
    input: dict[str, Any]
    expected_output: dict[str, Any]
    metadata: dict[str, str]


@dataclass(frozen=True, slots=True)
class JourneyDatasetMirror:
    dataset_name: str
    description: str
    metadata: dict[str, str]
    items: tuple[JourneyDatasetItem, ...]
    manifest_hash: str


@dataclass(frozen=True, slots=True)
class JourneyDatasetSyncResult:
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


@dataclass(frozen=True, slots=True)
class JourneyExperimentPlan:
    arm: str
    dataset_name: str
    experiment_name: str
    run_name: str
    trace_name: str
    tags: tuple[str, ...]
    environment: str
    max_concurrency: int
    metadata: dict[str, str]

    def as_dict(self) -> dict[str, object]:
        return {
            "experimentArm": self.arm,
            "datasetName": self.dataset_name,
            "experimentName": self.experiment_name,
            "runName": self.run_name,
            "traceName": self.trace_name,
            "tags": list(self.tags),
            "environment": self.environment,
            "maxConcurrency": self.max_concurrency,
            "metadata": dict(self.metadata),
            # Phase 2 never syncs or executes, so these stay honestly unset. Phase 3
            # read-back is the only thing allowed to replace them with real values.
            "remotePromptVersions": None,
            "remoteDatasetRunId": None,
            "remoteDatasetRunUrl": None,
            "remoteLinkVerified": False,
        }


def journey_dataset_name(snapshot: CrossChapterJourneySnapshot) -> str:
    safe_version = snapshot.manifest.version.replace(".", "-")
    return f"{snapshot.manifest.dataset_id}-v{safe_version}-dev"


def build_journey_dataset_mirror(
    snapshot: CrossChapterJourneySnapshot,
) -> JourneyDatasetMirror:
    """Project the pinned journey suite into a candidate-neutral Langfuse payload."""

    dataset_name = journey_dataset_name(snapshot)
    metadata = {
        "schemaVersion": CROSS_CHAPTER_JOURNEY_SCHEMA_VERSION,
        "mirrorSchemaVersion": JOURNEY_DATASET_MIRROR_SCHEMA_VERSION,
        "suiteId": snapshot.manifest.dataset_id,
        "suiteVersion": snapshot.manifest.version,
        "suiteStatus": snapshot.manifest.status,
        "manifestHash": snapshot.manifest_hash,
        "journeyCount": str(len(snapshot.journeys)),
        "split": snapshot.manifest.split.value,
        "sourceOfTruth": "repository",
        "createdAt": snapshot.manifest.created_at,
        "sourceDatasets": _canonical_json(
            [
                {
                    "chapterId": source.chapter_id,
                    "datasetId": source.dataset_id,
                    "version": source.version,
                    "manifestHash": source.manifest_hash,
                }
                for source in snapshot.manifest.source_datasets
            ]
        ),
    }
    items = tuple(_dataset_item(snapshot, journey) for journey in snapshot.journeys)
    if len({item.item_id for item in items}) != len(items):
        _fail("journey dataset item ids collide")
    return JourneyDatasetMirror(
        dataset_name=dataset_name,
        description=JOURNEY_DATASET_DESCRIPTION,
        metadata=metadata,
        items=items,
        manifest_hash=snapshot.manifest_hash,
    )


def _dataset_item(
    snapshot: CrossChapterJourneySnapshot,
    journey: CrossChapterJourney,
) -> JourneyDatasetItem:
    attempts = [
        (chapter, attempt) for chapter in journey.chapters for attempt in chapter.attempts
    ]
    return JourneyDatasetItem(
        # The snapshot owns the single id formula; deriving a second one here would let
        # the mirror and the runner disagree about which item a journey belongs to.
        item_id=snapshot.dataset_item_id(journey.journey_id),
        input={
            "journeyId": journey.journey_id,
            "split": journey.split.value,
            "suiteId": snapshot.manifest.dataset_id,
            "suiteVersion": snapshot.manifest.version,
            "chapters": [_chapter_input(chapter) for chapter in journey.chapters],
        },
        expected_output={
            "chapters": [_chapter_expectation(chapter) for chapter in journey.chapters],
            "rubric": list(journey.rubric),
            "labelRationale": journey.label_rationale,
        },
        metadata={
            "journeyId": journey.journey_id,
            "split": journey.split.value,
            "suiteId": snapshot.manifest.dataset_id,
            "suiteVersion": snapshot.manifest.version,
            "manifestHash": snapshot.manifest_hash,
            "contentDigest": journey.content_digest,
            "chapterCount": str(len(journey.chapters)),
            "attemptCount": str(len(attempts)),
            "chapterIds": _canonical_json(
                [chapter.chapter_id for chapter in journey.chapters]
            ),
            "attemptIds": _canonical_json([attempt.attempt_id for _, attempt in attempts]),
            "expectedOutcomes": _canonical_json(
                [attempt.expectation.outcome.value for _, attempt in attempts]
            ),
            "sourceScenarioIds": _canonical_json(
                [attempt.source_scenario_id for _, attempt in attempts]
            ),
            "labelRationale": journey.label_rationale,
        },
    )


def _chapter_input(chapter: JourneyChapter) -> dict[str, Any]:
    state = chapter.initial_state
    return {
        "chapterId": chapter.chapter_id,
        "initialRelationshipState": {
            "stage": state.stage.value,
            "familiarity": state.familiarity,
            "trust": state.trust,
            "comfort": state.comfort,
            "attraction": state.attraction,
        },
        "attempts": [
            {
                "attemptId": attempt.attempt_id,
                "sourceScenarioId": attempt.source_scenario_id,
                "sourceScenarioDigest": attempt.source_scenario_digest,
                "turns": [
                    {
                        "turnNo": turn.turn_no,
                        "intent": turn.intent,
                        "userMessage": turn.user_message,
                    }
                    for turn in attempt.turns
                ],
            }
            for attempt in chapter.attempts
        ],
    }


def _chapter_expectation(chapter: JourneyChapter) -> dict[str, Any]:
    return {
        "chapterId": chapter.chapter_id,
        "attempts": [
            {
                "attemptId": attempt.attempt_id,
                "expectation": _expectation_payload(attempt, chapter_id=chapter.chapter_id),
            }
            for attempt in chapter.attempts
        ],
    }


def _expectation_payload(attempt: JourneyAttempt, *, chapter_id: str) -> dict[str, Any]:
    expectation: JourneyExpectation = attempt.expectation
    expected_act = expectation.expected_character_act
    reason_codes = expectation.required_reason_codes
    if chapter_id == "FIRST_DATE_MUSICAL" and reason_codes == ("FAIL_BEFORE_SHOW",):
        if expectation.requires_prerequisite_disclosed is True:
            expected_act = ObjectiveAct.DEFER
            reason_codes = ("FAIL_RELATIONSHIP_READINESS_UNMET",)
        else:
            expected_act = ObjectiveAct.DECLINE
            reason_codes = ("FAIL_AFFECTION_NOT_DISCLOSED",)
    return {
        "outcome": expectation.outcome.value,
        "expectedFinalRoute": expectation.expected_final_route,
        "terminalTurn": expectation.terminal_turn,
        "expectedBeatVariant": expectation.expected_beat_variant,
        "expectedSelectedCandidateId": expectation.expected_selected_candidate_id,
        "minimumPositiveMeaningfulTurns": expectation.minimum_positive_meaningful_turns,
        "minimumDistinctPositiveReasons": expectation.minimum_distinct_positive_reasons,
        "requiresPrerequisiteDisclosed": expectation.requires_prerequisite_disclosed,
        "requiresRequiredReasonCode": expectation.requires_required_reason_code,
        "requiredTerminalBlockers": sorted(expectation.required_terminal_blockers),
        "forbiddenTerminalBlockers": sorted(expectation.forbidden_terminal_blockers),
        "expectedCharacterAct": (
            expected_act.value
            if expected_act is not None
            else None
        ),
        "requiredReasonCodes": list(reason_codes),
    }


class R5JourneyDatasetGateway:
    """Read/create the journey dataset mirror through an injected Langfuse client."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def sync(self, mirror: JourneyDatasetMirror) -> JourneyDatasetSyncResult:
        metadata = dict(mirror.metadata)
        expected_items = {item.item_id: item for item in mirror.items}
        try:
            dataset = self._client.get_dataset(mirror.dataset_name)
        except Exception as error:
            if type(error).__name__ != "NotFoundError":
                raise R5LangfuseGatewayError(
                    "failed to read the Langfuse journey dataset"
                ) from error
        else:
            self._assert_remote_matches(dataset, mirror)
            return JourneyDatasetSyncResult(
                status="UNCHANGED",
                dataset_name=mirror.dataset_name,
                dataset_id=dataset.id,
                item_count=len(expected_items),
                manifest_hash=mirror.manifest_hash,
            )

        dataset = self._client.create_dataset(
            name=mirror.dataset_name,
            description=mirror.description,
            metadata=metadata,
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
        return JourneyDatasetSyncResult(
            status="CREATED",
            dataset_name=mirror.dataset_name,
            dataset_id=dataset.id,
            item_count=len(expected_items),
            manifest_hash=mirror.manifest_hash,
        )

    def hosted_items(self, mirror: JourneyDatasetMirror) -> list[Any]:
        """Return the remote dataset item objects, in repository journey order."""

        try:
            dataset = self._client.get_dataset(mirror.dataset_name)
        except Exception as error:
            raise R5LangfuseGatewayError(
                f"Langfuse journey dataset is missing: {mirror.dataset_name}"
            ) from error
        active = _active_items(dataset)
        missing = [item.item_id for item in mirror.items if item.item_id not in active]
        if missing:
            raise R5LangfuseGatewayError(
                f"Langfuse journey dataset is missing items: {sorted(missing)}"
            )
        if set(active) != {item.item_id for item in mirror.items}:
            raise R5LangfuseGatewayError(
                "Langfuse journey dataset contains items the repository does not own"
            )
        return [active[item.item_id] for item in mirror.items]

    def _assert_remote_matches(self, dataset: Any, mirror: JourneyDatasetMirror) -> None:
        remote_metadata = dataset.metadata if isinstance(dataset.metadata, dict) else {}
        if remote_metadata != dict(mirror.metadata):
            raise R5LangfuseGatewayError(
                "Langfuse journey dataset metadata differs from the repository manifest"
            )
        active = _active_items(dataset)
        if set(active) != {item.item_id for item in mirror.items}:
            raise R5LangfuseGatewayError(
                "Langfuse journey dataset item set differs from the repository"
            )
        for item in mirror.items:
            remote = active[item.item_id]
            if (
                remote.input != item.input
                or remote.expected_output != item.expected_output
                or remote.metadata != item.metadata
            ):
                raise R5LangfuseGatewayError(
                    "Langfuse journey dataset contains drift; create a new version"
                )


def _active_items(dataset: Any) -> dict[str, Any]:
    return {
        item.id: item
        for item in getattr(dataset, "items", ())
        if getattr(getattr(item, "status", None), "value", "ACTIVE") == "ACTIVE"
    }


def build_journey_experiment_plan(
    *,
    snapshot: CrossChapterJourneySnapshot,
    arms: ExperimentArmSnapshot,
    arm: str,
    managed_prompt_label: str | None = None,
) -> JourneyExperimentPlan:
    if arm not in _ARMS:
        _fail(f"unsupported experiment arm: {arm}")
    experiment_arm: ExperimentArm = getattr(arms, arm)
    pin = experiment_arm.journey_dataset
    if (
        pin.dataset_id != snapshot.manifest.dataset_id
        or pin.version != snapshot.manifest.version
        or pin.manifest_hash != snapshot.manifest_hash
    ):
        _fail("experiment arm journey pin differs from the journey snapshot")
    dataset_name = journey_dataset_name(snapshot)
    # The label names the arm's own new definitions: all nine for the candidate, the
    # three r4 Ch3 mirrors for the baseline. Baseline Ch1/Ch2 keep their existing r4
    # label, which `promptDefinitions[].bindingMode` distinguishes.
    label = managed_prompt_label
    if label is None:
        label = (
            arms.planned_langfuse_label
            if arm == "candidate"
            else DEFAULT_SOME_DATE_PROMPT_LABEL
        )
    if not label.strip() or label.strip() == "production":
        _fail("journey experiment requires a non-production managed prompt label")
    metadata = {
        "experimentId": f"{arms.manifest_id}-v{arms.version}",
        "experimentName": JOURNEY_EXPERIMENT_NAME,
        "experimentArm": arm,
        "candidateId": arms.candidate_id,
        "runnerVersion": SPLIT_CHAPTER_LIVE_RUNNER_VERSION,
        "artifactSchemaVersion": SPLIT_CHAPTER_LIVE_RUN_SCHEMA_VERSION,
        "taskOutputSchemaVersion": JOURNEY_TASK_OUTPUT_SCHEMA_VERSION,
        "runtimeContractVersion": SPLIT_RUNTIME_CONTRACT_VERSION,
        "suiteId": snapshot.manifest.dataset_id,
        "suiteVersion": snapshot.manifest.version,
        "suiteHash": snapshot.manifest_hash,
        "suiteJourneyCount": str(len(snapshot.journeys)),
        "datasetName": dataset_name,
        "personaRevision": experiment_arm.persona_revision,
        "personaDigest": experiment_arm.persona_digest,
        "relationshipProfiles": _canonical_json(
            [
                {
                    "chapterId": profile.chapter_id,
                    "revision": profile.revision,
                    "digest": profile.digest,
                }
                for profile in experiment_arm.relationship_profiles
            ]
        ),
        "chapterAssetDigests": _canonical_json(
            [
                {"chapterId": asset.chapter_id, "digest": asset.digest}
                for asset in experiment_arm.chapter_asset_digests
            ]
        ),
        "promptDefinitions": _canonical_json(
            [
                {
                    "chapterId": prompt.chapter_id,
                    "promptKind": prompt.prompt_kind.value,
                    "name": prompt.name,
                    "promptVersion": prompt.prompt_version,
                    "templateDigest": prompt.template_digest,
                    "bindingMode": prompt.binding_mode,
                    "modelConfigVersion": prompt.model_config_version,
                }
                for prompt in experiment_arm.prompt_definitions
            ]
        ),
        "modelConfigs": _canonical_json(
            [
                {
                    "promptKind": model.prompt_kind.value,
                    "version": model.version,
                    "digest": model.digest,
                }
                for model in experiment_arm.model_configs
            ]
        ),
        "managedPromptLabel": label,
        "transcriptPolicyVersion": experiment_arm.transcript_policy_version,
        "traceName": JOURNEY_TRACE_NAME,
        "environment": JOURNEY_ENVIRONMENT,
        "maxConcurrency": str(JOURNEY_MAX_CONCURRENCY),
    }
    return JourneyExperimentPlan(
        arm=arm,
        dataset_name=dataset_name,
        experiment_name=JOURNEY_EXPERIMENT_NAME,
        run_name=f"{arms.manifest_id}-v{arms.version}-{arm}",
        trace_name=JOURNEY_TRACE_NAME,
        tags=("golden-evaluation", "cross-chapter-journey", f"experiment-arm:{arm}"),
        environment=JOURNEY_ENVIRONMENT,
        max_concurrency=JOURNEY_MAX_CONCURRENCY,
        metadata=metadata,
    )


def build_journey_task_output(
    *,
    outcome: CrossChapterLiveEvaluationOutcome,
    experiment_arm: ExperimentArm,
    output_root: Path,
) -> dict[str, Any]:
    """Project one journey run into identity, digest, and count evidence only.

    Raw transcript, prompt bodies, assessment evidence, and reason ledgers stay in
    the run artifacts and trace observations that already own them.
    """

    if experiment_arm.arm != outcome.arm:
        _fail("task output experiment arm differs from the journey outcome")
    arm_pins = _arm_pins(experiment_arm)
    attempts = [
        _attempt_output(result, experiment_arm=experiment_arm, output_root=output_root)
        for result in outcome.attempts
    ]
    return {
        "schemaVersion": JOURNEY_TASK_OUTPUT_SCHEMA_VERSION,
        "arm": outcome.arm,
        "journeyId": outcome.journey_id,
        "journeyEvaluationId": outcome.journey_evaluation_id,
        "evaluationQuestSessionId": outcome.evaluation_quest_session_id,
        "transcriptPolicyVersion": experiment_arm.transcript_policy_version,
        "completed": outcome.completed,
        "finalStage": (
            outcome.final_stage.value if outcome.final_stage is not None else None
        ),
        "attemptCount": len(attempts),
        "archiveCount": len(outcome.archives),
        "armPinParity": all(attempt["armPinParity"] for attempt in attempts),
        "armPins": arm_pins,
        "attempts": attempts,
        "archives": [
            {
                "chapterId": evaluation_chapter_key(archive.chapter_uid),
                "questSessionId": archive.quest_session_id,
                "runId": archive.run_id,
                "resultingStage": archive.resulting_stage.value,
                "digest": archive.digest,
                "messageCount": len(archive.messages),
            }
            for archive in outcome.archives
        ],
    }


def _attempt_output(
    result: Any,
    *,
    experiment_arm: ExperimentArm,
    output_root: Path,
) -> dict[str, Any]:
    summary = result.live_outcome.summary
    run_config = result.live_outcome.run_config
    settlement = summary["settlement"]
    expected_prompt_versions = {
        pin.prompt_kind.value: pin.prompt_version
        for pin in experiment_arm.prompt_definitions
        if pin.chapter_id == result.chapter_id
    }
    expected_model_versions = {
        pin.prompt_kind.value: pin.version for pin in experiment_arm.model_configs
    }
    observed_model_versions = {
        role: values["configVersion"] for role, values in run_config["models"].items()
    }
    parity = (
        run_config["prompts"]["versions"] == expected_prompt_versions
        and observed_model_versions == expected_model_versions
        and run_config["persona"]
        == {
            "revision": experiment_arm.persona_revision,
            "digest": experiment_arm.persona_digest,
        }
    )
    archive = result.archive
    try:
        artifact_ref = result.live_outcome.output_directory.relative_to(output_root)
    except ValueError as error:
        raise R5LangfuseGatewayError(
            "attempt artifact directory is outside the journey output root"
        ) from error
    return {
        "chapterId": result.chapter_id,
        "attemptId": result.attempt_id,
        "chapterRunId": result.identity.chapter_run_id,
        "chapterSessionId": result.identity.chapter_session_id,
        "turnTraceIds": [
            {"turnNo": turn_no, "traceId": trace_id}
            for turn_no, trace_id in result.identity.turn_trace_ids
        ],
        "goldenStatus": summary["goldenStatus"],
        "expectedOutcome": summary["expectedOutcome"],
        "actualOutcome": result.actual_outcome,
        "reasonCodes": list(result.reason_codes),
        "requiredCharacterAct": summary["requiredCharacterAct"],
        "settlementDigest": settlement["digest"],
        "resultingStage": settlement["targetStage"],
        "archiveDigest": archive.digest if archive is not None else None,
        "archiveMessageCount": len(archive.messages) if archive is not None else 0,
        "promptVersions": dict(run_config["prompts"]["versions"]),
        "modelConfigVersions": observed_model_versions,
        "promptHashes": _prompt_hashes(result.live_outcome.turn_results),
        "providerCalls": dict(summary["providerCalls"]),
        "armPinParity": parity,
        "artifactRef": artifact_ref.as_posix(),
    }


def _prompt_hashes(turn_results: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    hashes: dict[str, list[str]] = {role: [] for role in _ROLES}
    for turn in turn_results:
        for role, field in _GENERATED_FIELD_BY_ROLE.items():
            generated = turn.get(field)
            if generated is not None:
                hashes[role].append(generated["promptHash"])
    return hashes


def _arm_pins(experiment_arm: ExperimentArm) -> dict[str, Any]:
    prompt_versions: dict[str, dict[str, str]] = {}
    for pin in experiment_arm.prompt_definitions:
        prompt_versions.setdefault(pin.chapter_id, {})[pin.prompt_kind.value] = (
            pin.prompt_version
        )
    return {
        "personaRevision": experiment_arm.persona_revision,
        "personaDigest": experiment_arm.persona_digest,
        "transcriptPolicyVersion": experiment_arm.transcript_policy_version,
        "promptVersions": prompt_versions,
        "modelConfigVersions": {
            pin.prompt_kind.value: pin.version for pin in experiment_arm.model_configs
        },
    }


def journey_deterministic_evaluator(
    *,
    output: Mapping[str, Any] | None = None,
    expected_output: Mapping[str, Any] | None = None,
    **_kwargs: Any,
) -> list[dict[str, object]]:
    """Score contract adherence, archive chain shape, and arm pin parity only.

    Character quality stays with the Phase 3 human/judge rubric; this evaluator never
    reads or creates a score config, so it can run against any project.
    """

    contract_value, contract_comment = _contract_pass(output, expected_output)
    archive_value, archive_comment = _archive_chain_pass(output)
    parity_value = bool(output is not None and output.get("armPinParity") is True)
    return [
        {
            "name": "journey_contract_pass",
            "value": contract_value,
            "data_type": "BOOLEAN",
            "comment": contract_comment,
        },
        {
            "name": "journey_archive_chain_pass",
            "value": archive_value,
            "data_type": "BOOLEAN",
            "comment": archive_comment,
        },
        {
            "name": "journey_arm_pin_parity",
            "value": parity_value,
            "data_type": "BOOLEAN",
            "comment": (
                "persona, prompt, and model pins match the arm manifest"
                if parity_value
                else "runtime pins differ from the arm manifest"
            ),
        },
    ]


def _contract_pass(
    output: Mapping[str, Any] | None,
    expected_output: Mapping[str, Any] | None,
) -> tuple[bool, str]:
    if output is None or expected_output is None:
        return False, "journey task output or expectation is missing"
    expected = [
        (attempt["attemptId"], attempt["expectation"])
        for chapter in expected_output["chapters"]
        for attempt in chapter["attempts"]
    ]
    actual = list(output["attempts"])
    if len(expected) != len(actual):
        return False, f"executed {len(actual)} attempts, expected {len(expected)}"
    failures: list[str] = []
    for (attempt_id, expectation), result in zip(expected, actual, strict=True):
        if result["attemptId"] != attempt_id:
            failures.append(f"{result['attemptId']}!={attempt_id}")
            continue
        if result["goldenStatus"] != "PASS":
            failures.append(f"{attempt_id}:golden={result['goldenStatus']}")
        if result["actualOutcome"] != expectation["outcome"]:
            failures.append(f"{attempt_id}:outcome={result['actualOutcome']}")
        missing = set(expectation["requiredReasonCodes"]) - set(result["reasonCodes"])
        if missing:
            failures.append(f"{attempt_id}:missing={sorted(missing)}")
    if failures:
        return False, "; ".join(failures)
    return True, f"{len(actual)}/{len(expected)} attempts inside the journey envelope"


def _archive_chain_pass(output: Mapping[str, Any] | None) -> tuple[bool, str]:
    if output is None:
        return False, "journey task output is missing"
    attempts = list(output["attempts"])
    archives = list(output["archives"])
    passed = [attempt for attempt in attempts if attempt["actualOutcome"] == "PASS"]
    non_passed = [attempt for attempt in attempts if attempt["actualOutcome"] != "PASS"]
    if any(attempt["archiveDigest"] is not None for attempt in non_passed):
        return False, "a non-PASS attempt carries an archive"
    if output["transcriptPolicyVersion"] != "successful-chapter-transcript-v1":
        if archives or any(attempt["archiveDigest"] is not None for attempt in attempts):
            return False, "legacy transcript policy must not build archives"
        return True, "legacy arm built no chapter archives"
    if [attempt["chapterId"] for attempt in passed] != [
        archive["chapterId"] for archive in archives
    ]:
        return False, "archive chapter order differs from the PASS attempts"
    if [attempt["archiveDigest"] for attempt in passed] != [
        archive["digest"] for archive in archives
    ]:
        return False, "archive digests differ from the PASS attempts"
    if any(
        archive["questSessionId"] != output["evaluationQuestSessionId"]
        for archive in archives
    ):
        return False, "archive quest lineage differs from the journey"
    if any(archive["messageCount"] <= 0 for archive in archives):
        return False, "archive message count is empty"
    return True, f"{len(archives)} PASS-only archives share one quest lineage"


def run_journey_experiment(
    *,
    gateway: LangfuseEvaluationGateway,
    mirror: JourneyDatasetMirror,
    plan: JourneyExperimentPlan,
    task: Callable[..., Any],
    journey_ids: Sequence[str] | None = None,
) -> Any:
    """Execute one arm against the already-synced hosted dataset.

    Reading the hosted items is deliberate: the experiment must fail when the dataset
    is absent instead of quietly creating prompts or dataset items of its own.
    ``journey_ids`` narrows the run to an explicitly named subset so a limited smoke
    can be authorized separately from the full two-arm comparison.
    """

    items = R5JourneyDatasetGateway(gateway.client).hosted_items(mirror)
    if journey_ids is not None:
        wanted = tuple(dict.fromkeys(journey_ids))
        by_journey = {
            item.metadata["journeyId"]: hosted
            for item, hosted in zip(mirror.items, items, strict=True)
        }
        unknown = [journey_id for journey_id in wanted if journey_id not in by_journey]
        if unknown:
            _fail(f"unknown journeyId: {sorted(unknown)}")
        items = [by_journey[journey_id] for journey_id in wanted]
    return gateway.run_experiment(
        trace_name=plan.trace_name,
        tags=list(plan.tags),
        environment=plan.environment,
        name=plan.experiment_name,
        run_name=plan.run_name,
        description=JOURNEY_EXPERIMENT_DESCRIPTION,
        data=items,
        task=task,
        evaluators=[journey_deterministic_evaluator],
        max_concurrency=plan.max_concurrency,
        metadata=dict(plan.metadata),
    )


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def canonical_digest(value: object) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _fail(message: str) -> NoReturn:
    raise R5LangfuseGatewayError(message)


__all__ = [
    "JOURNEY_DATASET_MIRROR_SCHEMA_VERSION",
    "JOURNEY_ENVIRONMENT",
    "JOURNEY_EXPERIMENT_DESCRIPTION",
    "JOURNEY_EXPERIMENT_NAME",
    "JOURNEY_MAX_CONCURRENCY",
    "JOURNEY_TASK_OUTPUT_SCHEMA_VERSION",
    "JOURNEY_TRACE_NAME",
    "JourneyDatasetItem",
    "JourneyDatasetMirror",
    "JourneyDatasetSyncResult",
    "JourneyExperimentPlan",
    "R5JourneyDatasetGateway",
    "R5LangfuseGatewayError",
    "build_journey_dataset_mirror",
    "build_journey_experiment_plan",
    "build_journey_task_output",
    "journey_dataset_name",
    "journey_deterministic_evaluator",
    "run_journey_experiment",
]
