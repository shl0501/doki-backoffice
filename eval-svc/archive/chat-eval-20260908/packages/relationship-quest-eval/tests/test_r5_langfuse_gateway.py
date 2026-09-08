from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from relationship_quest_eval.cross_chapter_journey import (
    load_cross_chapter_journey,
)
from relationship_quest_eval.cross_chapter_live import (
    CrossChapterLiveEvaluationRunner,
)
from relationship_quest_eval.langfuse_gateway import LangfuseEvaluationGateway
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.r5_candidate import load_r5_experiment_arms
from relationship_quest_eval.r5_langfuse_gateway import (
    JOURNEY_ENVIRONMENT,
    JOURNEY_MAX_CONCURRENCY,
    JOURNEY_TRACE_NAME,
    R5JourneyDatasetGateway,
    R5LangfuseGatewayError,
    build_journey_dataset_mirror,
    build_journey_experiment_plan,
    build_journey_task_output,
    journey_dataset_name,
    journey_deterministic_evaluator,
    run_journey_experiment,
)
from relationship_quest_eval.testing.journey_runtime import DeterministicAttemptRuntimeFactory
from relationship_quest_eval.testing.langfuse_fakes import FakeLangfuseJourneyClient

PROJECT_ROOT = repo_root()
JOURNEY_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-cross-chapter-journey-v1"
ARMS_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "persona-r5-cross-chapter-candidate-v1"
CONTINUOUS_JOURNEY_ID = "r5_cross_chapter_continuous_acceptance_01"


def _snapshot():
    return load_cross_chapter_journey(JOURNEY_DATASET_DIR)


def _arms(snapshot):
    return load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )


def _run_continuous(tmp_path: Path, arm_name: str):
    snapshot = _snapshot()
    arms = _arms(snapshot)
    experiment_arm = getattr(arms, arm_name)
    output_root = tmp_path / "journey"
    outcome = CrossChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        experiment_arm=experiment_arm,
        attempt_runtime_factory=DeterministicAttemptRuntimeFactory(),
        output_directory=output_root,
    ).run(CONTINUOUS_JOURNEY_ID)
    return snapshot, experiment_arm, outcome, output_root


def test_journey_dataset_mirror_pins_versioned_name_and_snapshot_item_ids() -> None:
    snapshot = _snapshot()

    mirror = build_journey_dataset_mirror(snapshot)

    assert journey_dataset_name(snapshot) == "core-cross-chapter-journey-v1-dev"
    assert mirror.dataset_name == "core-cross-chapter-journey-v1-dev"
    assert len(mirror.items) == 14
    assert [item.item_id for item in mirror.items] == [
        snapshot.dataset_item_id(journey.journey_id) for journey in snapshot.journeys
    ]


def test_journey_dataset_metadata_values_are_scalar_strings_with_canonical_json_pins() -> None:
    snapshot = _snapshot()

    mirror = build_journey_dataset_mirror(snapshot)

    assert all(isinstance(value, str) for value in mirror.metadata.values())
    assert mirror.metadata["manifestHash"] == snapshot.manifest_hash
    assert mirror.metadata["sourceOfTruth"] == "repository"
    assert mirror.metadata["split"] == "DEV"
    assert mirror.metadata["journeyCount"] == "14"
    assert json.loads(mirror.metadata["sourceDatasets"]) == [
        {
            "chapterId": source.chapter_id,
            "datasetId": source.dataset_id,
            "version": source.version,
            "manifestHash": source.manifest_hash,
        }
        for source in snapshot.manifest.source_datasets
    ]
    for item in mirror.items:
        assert all(isinstance(value, str) for value in item.metadata.values())
        assert json.loads(item.metadata["chapterIds"])
        assert item.metadata["manifestHash"] == snapshot.manifest_hash


def test_journey_dataset_item_input_materializes_turns_without_candidate_configuration() -> None:
    snapshot = _snapshot()

    mirror = build_journey_dataset_mirror(snapshot)
    item = next(
        item for item in mirror.items if item.input["journeyId"] == CONTINUOUS_JOURNEY_ID
    )

    assert [chapter["chapterId"] for chapter in item.input["chapters"]] == [
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    ]
    assert item.input["chapters"][0]["attempts"][0]["turns"]
    assert item.expected_output["chapters"][1]["attempts"][0]["expectation"][
        "requiredReasonCodes"
    ] == ["FAIL_AFFECTION_NOT_DISCLOSED"]
    encoded = json.dumps(
        {"input": item.input, "expectedOutput": item.expected_output},
        ensure_ascii=False,
    )
    for candidate_token in (
        "han-seoyun-musical-r5",
        "han-seoyun-musical-r4",
        "successful-chapter-transcript-v1",
        "persona-r5-evaluation-candidate",
    ):
        assert candidate_token not in encoded


def test_journey_dataset_sync_is_created_then_unchanged() -> None:
    snapshot = _snapshot()
    mirror = build_journey_dataset_mirror(snapshot)
    client = FakeLangfuseJourneyClient()
    gateway = R5JourneyDatasetGateway(client)

    created = gateway.sync(mirror)
    unchanged = gateway.sync(mirror)

    assert created.status == "CREATED"
    assert unchanged.status == "UNCHANGED"
    assert created.item_count == unchanged.item_count == 14
    assert client.flush_count == 1
    assert client.dataset.metadata["manifestHash"] == snapshot.manifest_hash


def test_journey_dataset_sync_rejects_remote_metadata_drift_before_any_write() -> None:
    snapshot = _snapshot()
    mirror = build_journey_dataset_mirror(snapshot)
    client = FakeLangfuseJourneyClient()
    gateway = R5JourneyDatasetGateway(client)
    gateway.sync(mirror)
    client.dataset.metadata = {**client.dataset.metadata, "manifestHash": "0" * 64}
    item_count_before = len(client.items)
    flush_count_before = client.flush_count

    with pytest.raises(R5LangfuseGatewayError, match="metadata"):
        gateway.sync(mirror)

    assert len(client.items) == item_count_before
    assert client.flush_count == flush_count_before


def test_journey_dataset_sync_rejects_remote_item_drift_before_any_write() -> None:
    snapshot = _snapshot()
    mirror = build_journey_dataset_mirror(snapshot)
    client = FakeLangfuseJourneyClient()
    gateway = R5JourneyDatasetGateway(client)
    gateway.sync(mirror)
    client.items[0].expected_output = {"chapters": []}
    flush_count_before = client.flush_count

    with pytest.raises(R5LangfuseGatewayError, match="drift"):
        gateway.sync(mirror)

    assert client.flush_count == flush_count_before


def test_hosted_items_return_the_remote_objects_not_a_local_payload_copy() -> None:
    snapshot = _snapshot()
    mirror = build_journey_dataset_mirror(snapshot)
    client = FakeLangfuseJourneyClient()
    gateway = R5JourneyDatasetGateway(client)
    gateway.sync(mirror)

    hosted = gateway.hosted_items(mirror)

    assert len(hosted) == 14
    assert all(any(item is remote for remote in client.items) for item in hosted)
    assert [item.id for item in hosted] == [item.item_id for item in mirror.items]


def test_hosted_items_reject_a_dataset_that_is_missing_journey_items() -> None:
    snapshot = _snapshot()
    mirror = build_journey_dataset_mirror(snapshot)
    client = FakeLangfuseJourneyClient()
    gateway = R5JourneyDatasetGateway(client)
    gateway.sync(mirror)
    client.items.pop()

    with pytest.raises(R5LangfuseGatewayError, match="missing"):
        gateway.hosted_items(mirror)


def test_journey_experiment_plan_pins_trace_identity_and_single_concurrency() -> None:
    snapshot = _snapshot()
    arms = _arms(snapshot)

    plan = build_journey_experiment_plan(snapshot=snapshot, arms=arms, arm="candidate")

    assert plan.arm == "candidate"
    assert plan.trace_name == JOURNEY_TRACE_NAME == "evaluate-cross-chapter-journey"
    assert plan.tags == (
        "golden-evaluation",
        "cross-chapter-journey",
        "experiment-arm:candidate",
    )
    assert plan.environment == JOURNEY_ENVIRONMENT == "evaluation"
    assert plan.max_concurrency == JOURNEY_MAX_CONCURRENCY == 1
    assert plan.dataset_name == "core-cross-chapter-journey-v1-dev"
    assert plan.run_name != build_journey_experiment_plan(
        snapshot=snapshot, arms=arms, arm="baseline"
    ).run_name


def test_journey_experiment_plan_metadata_is_scalar_with_canonical_json_pins() -> None:
    snapshot = _snapshot()
    arms = _arms(snapshot)

    plan = build_journey_experiment_plan(snapshot=snapshot, arms=arms, arm="candidate")

    assert all(isinstance(value, str) for value in plan.metadata.values())
    assert plan.metadata["experimentArm"] == "candidate"
    assert plan.metadata["candidateId"] == arms.candidate_id
    assert plan.metadata["personaRevision"] == "han-seoyun-musical-r5"
    assert plan.metadata["personaDigest"] == arms.candidate.persona_digest
    assert plan.metadata["transcriptPolicyVersion"] == "successful-chapter-transcript-v1"
    assert plan.metadata["suiteHash"] == snapshot.manifest_hash
    # Named for the suite, not the run: a --journey-id smoke reports its own count at the
    # top level, and a bare "journeyCount" here reads as that number.
    assert plan.metadata["suiteJourneyCount"] == "14"
    assert "journeyCount" not in plan.metadata
    assert plan.metadata["maxConcurrency"] == "1"
    assert plan.metadata["environment"] == "evaluation"
    assert plan.metadata["managedPromptLabel"] == arms.planned_langfuse_label
    prompt_pins = json.loads(plan.metadata["promptDefinitions"])
    assert len(prompt_pins) == 9
    assert {pin["bindingMode"] for pin in prompt_pins} == {"managed-r5-candidate-v1"}
    profiles = json.loads(plan.metadata["relationshipProfiles"])
    assert [pin["chapterId"] for pin in profiles] == [
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    ]


def test_journey_experiment_plan_records_the_label_the_run_will_actually_use() -> None:
    snapshot = _snapshot()
    arms = _arms(snapshot)

    plan = build_journey_experiment_plan(
        snapshot=snapshot,
        arms=arms,
        arm="candidate",
        managed_prompt_label="persona-r5-evaluation-candidate-b",
    )

    assert plan.metadata["managedPromptLabel"] == "persona-r5-evaluation-candidate-b"


def test_journey_experiment_plan_rejects_a_production_managed_prompt_label() -> None:
    snapshot = _snapshot()
    arms = _arms(snapshot)

    with pytest.raises(R5LangfuseGatewayError, match="non-production"):
        build_journey_experiment_plan(
            snapshot=snapshot,
            arms=arms,
            arm="candidate",
            managed_prompt_label="production",
        )


def test_journey_experiment_plan_keeps_remote_state_explicitly_unsynced() -> None:
    snapshot = _snapshot()
    arms = _arms(snapshot)

    payload = build_journey_experiment_plan(
        snapshot=snapshot, arms=arms, arm="candidate"
    ).as_dict()

    assert payload["remotePromptVersions"] is None
    assert payload["remoteDatasetRunId"] is None
    assert payload["remoteDatasetRunUrl"] is None
    assert payload["remoteLinkVerified"] is False


def test_journey_experiment_plan_rejects_an_unknown_arm() -> None:
    snapshot = _snapshot()
    arms = _arms(snapshot)

    with pytest.raises(R5LangfuseGatewayError, match="arm"):
        build_journey_experiment_plan(snapshot=snapshot, arms=arms, arm="production")


def test_journey_task_output_records_identities_digests_and_relative_artifact_refs(
    tmp_path: Path,
) -> None:
    _, experiment_arm, outcome, output_root = _run_continuous(tmp_path, "candidate")

    output = build_journey_task_output(
        outcome=outcome,
        experiment_arm=experiment_arm,
        output_root=output_root,
    )

    assert output["arm"] == "candidate"
    assert output["journeyId"] == CONTINUOUS_JOURNEY_ID
    assert output["journeyEvaluationId"] == outcome.journey_evaluation_id
    assert output["evaluationQuestSessionId"] == outcome.evaluation_quest_session_id
    assert output["completed"] is True
    assert output["finalStage"] == "DATING"
    assert [attempt["attemptId"] for attempt in output["attempts"]] == [
        "ch1-pass",
        "ch2-early-fail",
        "ch2-pass",
        "ch3-pass",
    ]
    assert [attempt["actualOutcome"] for attempt in output["attempts"]] == [
        "PASS",
        "FAIL",
        "PASS",
        "PASS",
    ]
    assert all(attempt["goldenStatus"] == "PASS" for attempt in output["attempts"])
    assert all(len(attempt["settlementDigest"]) == 64 for attempt in output["attempts"])
    assert output["attempts"][1]["archiveDigest"] is None
    assert [archive["chapterId"] for archive in output["archives"]] == [
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    ]
    assert all(archive["messageCount"] > 0 for archive in output["archives"])
    assert {archive["questSessionId"] for archive in output["archives"]} == {
        outcome.evaluation_quest_session_id
    }
    assert output["attempts"][0]["artifactRef"] == (
        f"candidate/FIRST_MEETING_CAFE/{outcome.attempts[0].identity.chapter_run_id}"
    )
    assert all(
        not Path(attempt["artifactRef"]).is_absolute() for attempt in output["attempts"]
    )
    assert all(
        len(prompt_hash) == 64
        for attempt in output["attempts"]
        for hashes in attempt["promptHashes"].values()
        for prompt_hash in hashes
    )


def test_journey_task_output_keeps_identities_unique_across_chapters(
    tmp_path: Path,
) -> None:
    _, experiment_arm, outcome, output_root = _run_continuous(tmp_path, "candidate")

    output = build_journey_task_output(
        outcome=outcome,
        experiment_arm=experiment_arm,
        output_root=output_root,
    )

    run_ids = [attempt["chapterRunId"] for attempt in output["attempts"]]
    session_ids = [attempt["chapterSessionId"] for attempt in output["attempts"]]
    trace_ids = [
        entry["traceId"] for attempt in output["attempts"] for entry in attempt["turnTraceIds"]
    ]
    assert len(set(run_ids)) == len(run_ids) == 4
    assert len(set(session_ids)) == len(session_ids) == 4
    assert not set(run_ids) & set(session_ids)
    assert len(set(trace_ids)) == len(trace_ids)


def test_journey_task_output_excludes_raw_transcript_and_assessment_evidence(
    tmp_path: Path,
) -> None:
    snapshot, experiment_arm, outcome, output_root = _run_continuous(tmp_path, "candidate")

    encoded = json.dumps(
        build_journey_task_output(
            outcome=outcome,
            experiment_arm=experiment_arm,
            output_root=output_root,
        ),
        ensure_ascii=False,
    )

    journey = snapshot.journey_map()[CONTINUOUS_JOURNEY_ID]
    user_messages = [
        turn.user_message
        for chapter in journey.chapters
        for attempt in chapter.attempts
        for turn in attempt.turns
    ]
    assert user_messages
    assert all(message not in encoded for message in user_messages)
    for archive in outcome.archives:
        assert all(message.content not in encoded for message in archive.messages)


def test_journey_evaluators_report_contract_archive_and_arm_pin_parity(
    tmp_path: Path,
) -> None:
    snapshot, experiment_arm, outcome, output_root = _run_continuous(tmp_path, "candidate")
    mirror = build_journey_dataset_mirror(snapshot)
    item = next(
        item for item in mirror.items if item.input["journeyId"] == CONTINUOUS_JOURNEY_ID
    )
    output = build_journey_task_output(
        outcome=outcome,
        experiment_arm=experiment_arm,
        output_root=output_root,
    )

    evaluations = journey_deterministic_evaluator(
        input=item.input,
        output=output,
        expected_output=item.expected_output,
        metadata=item.metadata,
    )

    assert [evaluation["name"] for evaluation in evaluations] == [
        "journey_contract_pass",
        "journey_archive_chain_pass",
        "journey_arm_pin_parity",
    ]
    assert all(evaluation["value"] is True for evaluation in evaluations)
    assert all(evaluation["data_type"] == "BOOLEAN" for evaluation in evaluations)
    assert all("config_id" not in evaluation for evaluation in evaluations)


def test_journey_contract_evaluator_fails_when_an_attempt_outcome_differs(
    tmp_path: Path,
) -> None:
    snapshot, experiment_arm, outcome, output_root = _run_continuous(tmp_path, "candidate")
    mirror = build_journey_dataset_mirror(snapshot)
    item = next(
        item for item in mirror.items if item.input["journeyId"] == CONTINUOUS_JOURNEY_ID
    )
    output = build_journey_task_output(
        outcome=outcome,
        experiment_arm=experiment_arm,
        output_root=output_root,
    )
    output["attempts"][3]["actualOutcome"] = "FAIL"

    evaluations = journey_deterministic_evaluator(
        input=item.input,
        output=output,
        expected_output=item.expected_output,
        metadata=item.metadata,
    )

    by_name = {evaluation["name"]: evaluation for evaluation in evaluations}
    assert by_name["journey_contract_pass"]["value"] is False


def test_journey_archive_evaluator_fails_when_a_fail_attempt_carries_an_archive(
    tmp_path: Path,
) -> None:
    snapshot, experiment_arm, outcome, output_root = _run_continuous(tmp_path, "candidate")
    mirror = build_journey_dataset_mirror(snapshot)
    item = next(
        item for item in mirror.items if item.input["journeyId"] == CONTINUOUS_JOURNEY_ID
    )
    output = build_journey_task_output(
        outcome=outcome,
        experiment_arm=experiment_arm,
        output_root=output_root,
    )
    output["attempts"][1]["archiveDigest"] = "0" * 64

    evaluations = journey_deterministic_evaluator(
        input=item.input,
        output=output,
        expected_output=item.expected_output,
        metadata=item.metadata,
    )

    by_name = {evaluation["name"]: evaluation for evaluation in evaluations}
    assert by_name["journey_archive_chain_pass"]["value"] is False


def test_baseline_journey_archive_evaluator_requires_an_empty_archive_chain(
    tmp_path: Path,
) -> None:
    snapshot, experiment_arm, outcome, output_root = _run_continuous(tmp_path, "baseline")
    mirror = build_journey_dataset_mirror(snapshot)
    item = next(
        item for item in mirror.items if item.input["journeyId"] == CONTINUOUS_JOURNEY_ID
    )
    output = build_journey_task_output(
        outcome=outcome,
        experiment_arm=experiment_arm,
        output_root=output_root,
    )

    evaluations = journey_deterministic_evaluator(
        input=item.input,
        output=output,
        expected_output=item.expected_output,
        metadata=item.metadata,
    )

    by_name = {evaluation["name"]: evaluation for evaluation in evaluations}
    assert output["archives"] == []
    assert by_name["journey_archive_chain_pass"]["value"] is True
    assert by_name["journey_arm_pin_parity"]["value"] is True


@contextmanager
def _null_context():
    yield None


def _record_propagate_attributes(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    import langfuse

    recorded: list[dict[str, object]] = []

    def fake_propagate_attributes(**kwargs):
        recorded.append(dict(kwargs))
        return _null_context()

    monkeypatch.setattr(langfuse, "propagate_attributes", fake_propagate_attributes)
    return recorded


def test_legacy_run_experiment_keeps_its_golden_case_trace_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = FakeLangfuseJourneyClient()
    gateway = LangfuseEvaluationGateway(client)
    recorded = _record_propagate_attributes(monkeypatch)

    def task(**_kwargs):
        return None

    gateway.run_experiment(name="legacy", data=[], task=task)

    assert recorded == [
        {"trace_name": "evaluate-golden-case", "tags": ["golden-evaluation", "core-dev"]}
    ]
    assert client.experiments == [{"name": "legacy", "data": [], "task": task}]


def test_journey_run_experiment_overrides_trace_name_tags_and_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = _snapshot()
    arms = _arms(snapshot)
    mirror = build_journey_dataset_mirror(snapshot)
    client = FakeLangfuseJourneyClient()
    gateway = LangfuseEvaluationGateway(client)
    R5JourneyDatasetGateway(client).sync(mirror)
    plan = build_journey_experiment_plan(snapshot=snapshot, arms=arms, arm="baseline")
    recorded = _record_propagate_attributes(monkeypatch)

    run_journey_experiment(
        gateway=gateway,
        mirror=mirror,
        plan=plan,
        task=lambda *, item, **_kwargs: {"journeyId": item.metadata["journeyId"]},
    )

    assert recorded == [
        {
            "trace_name": "evaluate-cross-chapter-journey",
            "tags": [
                "golden-evaluation",
                "cross-chapter-journey",
                "experiment-arm:baseline",
            ],
            "environment": "evaluation",
        }
    ]


def test_run_journey_experiment_passes_hosted_items_without_implicit_sync() -> None:
    snapshot = _snapshot()
    arms = _arms(snapshot)
    mirror = build_journey_dataset_mirror(snapshot)
    client = FakeLangfuseJourneyClient()
    gateway = LangfuseEvaluationGateway(client)
    R5JourneyDatasetGateway(client).sync(mirror)
    plan = build_journey_experiment_plan(snapshot=snapshot, arms=arms, arm="candidate")
    created_before = len(client.created_datasets)

    def task(*, item, **_kwargs):
        return {"journeyId": item.metadata["journeyId"]}

    run_journey_experiment(gateway=gateway, mirror=mirror, plan=plan, task=task)

    assert len(client.experiments) == 1
    call = client.experiments[0]
    assert call["max_concurrency"] == 1
    assert call["metadata"] == dict(plan.metadata)
    assert call["run_name"] == plan.run_name
    assert [item.id for item in call["data"]] == [item.item_id for item in mirror.items]
    assert all(any(item is remote for remote in client.items) for item in call["data"])
    assert call["evaluators"] == [journey_deterministic_evaluator]
    assert len(client.created_datasets) == created_before


def test_run_journey_experiment_can_restrict_execution_to_named_journeys() -> None:
    snapshot = _snapshot()
    arms = _arms(snapshot)
    mirror = build_journey_dataset_mirror(snapshot)
    client = FakeLangfuseJourneyClient()
    gateway = LangfuseEvaluationGateway(client)
    R5JourneyDatasetGateway(client).sync(mirror)
    plan = build_journey_experiment_plan(snapshot=snapshot, arms=arms, arm="candidate")

    run_journey_experiment(
        gateway=gateway,
        mirror=mirror,
        plan=plan,
        task=lambda *, item, **_kwargs: {"journeyId": item.metadata["journeyId"]},
        journey_ids=(CONTINUOUS_JOURNEY_ID,),
    )

    data = client.experiments[0]["data"]
    assert [item.metadata["journeyId"] for item in data] == [CONTINUOUS_JOURNEY_ID]
    assert data[0] is next(
        item for item in client.items if item.metadata["journeyId"] == CONTINUOUS_JOURNEY_ID
    )


def test_run_journey_experiment_rejects_an_unknown_journey_filter() -> None:
    snapshot = _snapshot()
    arms = _arms(snapshot)
    mirror = build_journey_dataset_mirror(snapshot)
    client = FakeLangfuseJourneyClient()
    gateway = LangfuseEvaluationGateway(client)
    R5JourneyDatasetGateway(client).sync(mirror)
    plan = build_journey_experiment_plan(snapshot=snapshot, arms=arms, arm="candidate")

    with pytest.raises(R5LangfuseGatewayError, match="unknown journeyId"):
        run_journey_experiment(
            gateway=gateway,
            mirror=mirror,
            plan=plan,
            task=lambda **_kwargs: None,
            journey_ids=("r5_not_a_journey",),
        )

    assert client.experiments == []
