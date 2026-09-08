from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import (
    R5SplitGenerationContext,
)
from relationship_quest_chat.application.chapter_runtime import ChapterSnapshot
from relationship_quest_chat.domain.chapter.contract import (
    first_meeting_contract,
)
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import Stage
from tests.content_contracts import (
    model_pipeline,
    published_model_config_versions,
    published_prompt_versions,
)

from relationship_quest_eval.chapter_identity import (
    EvaluationChapterDialogueArchive,
    evaluation_chapter_key,
    evaluation_chapter_uid,
)
from relationship_quest_eval.cross_chapter_journey import (
    load_cross_chapter_journey,
)
from relationship_quest_eval.cross_chapter_live import (
    AttemptRuntime,
    CrossChapterAttemptRequest,
    CrossChapterLiveEvaluationError,
    CrossChapterLiveEvaluationRunner,
    build_evaluation_chapter_archive,
    cross_chapter_provider_call_budget,
)
from relationship_quest_eval.first_date_golden_loader import (
    load_first_date_golden,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.r5_candidate import (
    load_r5_experiment_arms,
)
from relationship_quest_eval.some_date_golden_loader import (
    load_some_date_golden,
)
from relationship_quest_eval.split_chapter_live import (
    SplitChapterLiveEvaluationRequest,
    SplitChapterLiveEvaluationRunner,
)
from relationship_quest_eval.split_golden_loader import SplitGoldenDatasetLoader
from relationship_quest_eval.testing.journey_runtime import (
    DeterministicAttemptRuntimeFactory,
    _arm_runtime_context,
    _dialogue,
    _r5_context,
)

PROJECT_ROOT = repo_root()
CH1_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
JOURNEY_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-cross-chapter-journey-v1"
ARMS_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "persona-r5-cross-chapter-candidate-v1"
CH2_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"
CH3_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"


def _assessment_with_preference(dialogue: str) -> dict[str, object]:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": [],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [
            {
                "activity": "MUSICAL",
                "kind": "PREFERENCE_DISCLOSED",
                "actor": "CHARACTER",
                "evidence": "뮤지컬을 좋아해요",
            }
        ],
        "meaningful": False,
    }


def _metadata(client: StubStructuredAuthorClient) -> dict[str, str]:
    assert client.requests
    return dict(client.requests[0].metadata)


def test_explicit_r5_arm_overrides_candidate_neutral_manifest_for_all_three_roles(
    tmp_path: Path,
) -> None:
    snapshot = SplitGoldenDatasetLoader().load(CH1_DATASET_DIR)
    dialogue_text = "저는 뮤지컬을 좋아해요. 요즘도 종종 보러 가요."
    dialogue_client = StubStructuredAuthorClient([_dialogue(dialogue_text)])
    assessor_client = StubStructuredAuthorClient([_assessment_with_preference(dialogue_text)])
    final_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DEFER",
                "dialogue": "고마워요. 그래도 조금 더 이야기해 본 뒤에 정하고 싶어요.",
            }
        ]
    )
    context = _r5_context("FIRST_MEETING_CAFE", "han-seoyun-first-meeting-r1")
    journey = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=journey,
    )
    contract = first_meeting_contract()
    pipeline = model_pipeline(
        dialogue_client=dialogue_client,
        assessor_client=assessor_client,
        final_dialogue_client=final_client,
        contract=contract,
        assets=load_chapter_assets(contract.chapter_key),
        r5_context=context,
    )
    runner = SplitChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        pipeline=pipeline,
        output_directory=tmp_path / "run",
        arm_runtime_context=_arm_runtime_context(
            experiment_arm=arms.candidate,
            chapter_id="FIRST_MEETING_CAFE",
            persona=context.persona,
            generation_context=context,
        ),
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="candidate-ch1-fail",
            scenario_id="split_arranged_early_proposal_fail_07",
        )
    )

    assert outcome.summary["actualOutcome"] == "FAIL"
    role_metadata = tuple(
        _metadata(client) for client in (dialogue_client, assessor_client, final_client)
    )
    assert {metadata["personaRevision"] for metadata in role_metadata} == {"han-seoyun-musical-r5"}
    assert {metadata["relationshipProfileRevision"] for metadata in role_metadata} == {
        "han-seoyun-first-meeting-r1"
    }
    assert {metadata["priorChapterUids"] for metadata in role_metadata} == {"[]"}
    terminal_user_message = (
        snapshot.scenario_map()["split_arranged_early_proposal_fail_07"].turns[-1].user_message
    )
    assessment_wire = "\n".join(message.content for message in assessor_client.requests[0].messages)
    assert terminal_user_message not in assessment_wire


def test_runner_rejects_different_pipeline_context_before_any_stub_call(
    tmp_path: Path,
) -> None:
    snapshot = SplitGoldenDatasetLoader().load(CH1_DATASET_DIR)
    context = _r5_context("FIRST_MEETING_CAFE", "han-seoyun-first-meeting-r1")
    second_context = R5SplitGenerationContext(
        persona=context.persona,
        relationship_profile=context.relationship_profile,
        required_predecessors=(),
    )
    clients = tuple(StubStructuredAuthorClient([]) for _ in range(3))
    pipeline = model_pipeline(
        dialogue_client=clients[0],
        assessor_client=clients[1],
        final_dialogue_client=clients[2],
        contract=first_meeting_contract(),
        r5_context=context,
    )
    journey = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=journey,
    )

    with pytest.raises(ValueError, match="share the same r5 generation context"):
        SplitChapterLiveEvaluationRunner(
            project_root=PROJECT_ROOT,
            snapshot=snapshot,
            pipeline=pipeline,
            output_directory=tmp_path / "run",
            arm_runtime_context=_arm_runtime_context(
                experiment_arm=arms.candidate,
                chapter_id="FIRST_MEETING_CAFE",
                persona=second_context.persona,
                generation_context=second_context,
            ),
        )

    assert all(client.requests == [] for client in clients)


def _archive(
    chapter_id: str,
    resulting_stage: Stage,
    run_id: str,
) -> ChapterDialogueArchive:
    return EvaluationChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="candidate-journey-session",
        run_id=run_id,
        chapter_uid=evaluation_chapter_uid(chapter_id),
        resulting_stage=resulting_stage,
        messages=(
            ChatMessage(ChatRole.USER, f"{chapter_id} 사용자 대사"),
            ChatMessage(ChatRole.ASSISTANT, f"{chapter_id} 서윤 대사"),
        ),
    )


def test_r5_context_metadata_serializes_prior_archive_identity_without_raw_text() -> None:
    """컨텍스트는 전사가 아니라 계보의 신원만 든다 — 전사는 매 호출 prompt input으로 온다."""

    archive = _archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE, "ch1-pass")
    context = _r5_context(
        "FIRST_DATE_MUSICAL",
        "han-seoyun-first-date-r1",
        (archive,),
    )

    assert context.required_predecessors is not None
    assert json.dumps(
        [str(item) for item in context.required_predecessors]
    ) == json.dumps([str(evaluation_chapter_uid("FIRST_MEETING_CAFE"))])


def test_cross_chapter_call_budget_counts_every_attempt_of_every_journey() -> None:
    snapshot = load_cross_chapter_journey(JOURNEY_DATASET_DIR)

    budget = cross_chapter_provider_call_budget(snapshot)

    assert budget.normal_dialogue == 304
    assert budget.assessment == 304
    assert budget.final_dialogue == 28
    assert budget.base_provider_calls == 636
    assert budget.maximum_provider_calls_with_repair == 1272


def test_cross_runner_rejects_arm_journey_drift_before_runtime_factory(
    tmp_path: Path,
) -> None:
    snapshot = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    bad_arm = replace(
        arms.candidate,
        journey_dataset=replace(
            arms.candidate.journey_dataset,
            manifest_hash="0" * 64,
        ),
    )

    with pytest.raises(
        CrossChapterLiveEvaluationError,
        match="journey pin differs",
    ):
        CrossChapterLiveEvaluationRunner(
            project_root=PROJECT_ROOT,
            snapshot=snapshot,
            experiment_arm=bad_arm,
            attempt_runtime_factory=lambda request: pytest.fail(
                f"runtime factory must not run: {request.attempt.attempt_id}"
            ),
            output_directory=tmp_path / "not-created",
        )


def test_cross_runner_rejects_runtime_persona_drift_before_stub_call(
    tmp_path: Path,
) -> None:
    snapshot = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    base_factory = DeterministicAttemptRuntimeFactory()

    def wrong_persona_factory(request: CrossChapterAttemptRequest) -> AttemptRuntime:
        runtime = base_factory(request)
        context = runtime.arm_runtime_context.r5_generation_context
        assert context is not None
        wrong_persona = replace(context.persona, source_digest="0" * 64)
        wrong_context = R5SplitGenerationContext(
            persona=wrong_persona,
            relationship_profile=context.relationship_profile,
            required_predecessors=context.required_predecessors,
        )
        clients = base_factory.clients_by_attempt[request.attempt.attempt_id]
        contract = first_meeting_contract()
        return AttemptRuntime(
            pipeline=model_pipeline(
                dialogue_client=clients[0],
                assessor_client=clients[1],
                final_dialogue_client=clients[2],
                contract=contract,
                assets=load_chapter_assets(contract.chapter_key),
                r5_context=wrong_context,
            ),
            arm_runtime_context=_arm_runtime_context(
                experiment_arm=request.experiment_arm,
                chapter_id=request.chapter.chapter_id,
                persona=wrong_persona,
                generation_context=wrong_context,
            ),
        )

    runner = CrossChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        experiment_arm=arms.candidate,
        attempt_runtime_factory=wrong_persona_factory,
        output_directory=tmp_path / "not-created",
    )

    with pytest.raises(
        CrossChapterLiveEvaluationError,
        match="persona differs from experiment arm pin",
    ):
        runner.run("r5_cross_chapter_continuous_acceptance_01")
    assert all(
        client.requests == []
        for clients in base_factory.clients_by_attempt.values()
        for client in clients
    )


def test_cross_runner_rejects_injected_source_snapshot_drift(
    tmp_path: Path,
) -> None:
    snapshot = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    ch1 = SplitGoldenDatasetLoader().load(CH1_DATASET_DIR)
    scenario = ch1.scenarios[0]
    drifted_turn = replace(
        scenario.turns[0],
        user_message="정본 source에 없는 변조 발화",
    )
    drifted_ch1 = replace(
        ch1,
        scenarios=(
            replace(scenario, turns=(drifted_turn, *scenario.turns[1:])),
            *ch1.scenarios[1:],
        ),
    )
    sources = {
        "FIRST_MEETING_CAFE": drifted_ch1,
        "FIRST_DATE_MUSICAL": load_first_date_golden(CH2_DATASET_DIR),
        "SOME_DATE_YAJANG": load_some_date_golden(CH3_DATASET_DIR),
    }

    with pytest.raises(CrossChapterLiveEvaluationError, match="pinned repository source"):
        CrossChapterLiveEvaluationRunner(
            project_root=PROJECT_ROOT,
            snapshot=snapshot,
            experiment_arm=arms.candidate,
            attempt_runtime_factory=DeterministicAttemptRuntimeFactory(),
            output_directory=tmp_path / "source-drift",
            source_snapshots=sources,
        )


def test_continuous_candidate_journey_retries_ch2_and_builds_snapshot_archives(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    external_call_sentinel,
) -> None:
    monkeypatch.setattr(
        "relationship_quest_eval.langfuse_gateway."
        "LangfuseEvaluationGateway.from_environment",
        external_call_sentinel.forbidden("langfuse.from_environment"),
    )
    monkeypatch.setattr(
        "relationship_quest_chat.adapters.llm.factory.build_author_client",
        external_call_sentinel.forbidden("provider.build_author_client"),
    )
    snapshot = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    factory = DeterministicAttemptRuntimeFactory()
    archive_inputs: list[tuple[ChapterSnapshot, str]] = []

    def archive_spy(
        terminal: ChapterSnapshot,
        quest_session_id: str,
    ) -> ChapterDialogueArchive:
        archive_inputs.append((terminal, quest_session_id))
        return build_evaluation_chapter_archive(terminal, quest_session_id)

    runner = CrossChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        experiment_arm=arms.candidate,
        attempt_runtime_factory=factory,
        output_directory=tmp_path / "journey",
        archive_builder=archive_spy,
    )

    outcome = runner.run("r5_cross_chapter_continuous_acceptance_01")

    assert tuple(result.attempt_id for result in outcome.attempts) == (
        "ch1-pass",
        "ch2-early-fail",
        "ch2-pass",
        "ch3-pass",
    )
    assert tuple(result.actual_outcome for result in outcome.attempts) == (
        "PASS",
        "FAIL",
        "PASS",
        "PASS",
    )
    assert outcome.completed is True
    assert outcome.final_stage is Stage.DATING
    assert tuple(evaluation_chapter_key(archive.chapter_uid) for archive in outcome.archives) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )
    assert len({archive.quest_session_id for archive in outcome.archives}) == 1
    assert outcome.attempts[1].archive is None
    assert tuple(
        tuple(
            evaluation_chapter_key(archive.chapter_uid)
            for archive in call.prior_chapter_transcripts
        )
        for call in factory.calls
    ) == (
        (),
        ("FIRST_MEETING_CAFE",),
        ("FIRST_MEETING_CAFE",),
        ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL"),
    )
    assert factory.calls[1].chapter is factory.calls[2].chapter
    assert factory.calls[1].chapter.initial_state is factory.calls[2].chapter.initial_state
    assert len({result.identity.chapter_run_id for result in outcome.attempts}) == 4
    assert len({result.identity.chapter_session_id for result in outcome.attempts}) == 4
    turn_trace_ids = tuple(
        trace_id
        for result in outcome.attempts
        for _, trace_id in result.identity.turn_trace_ids
    )
    assert len(turn_trace_ids) == len(set(turn_trace_ids))
    assert all(len(trace_id) == 32 for trace_id in turn_trace_ids)
    assert all(
        result.identity.chapter_run_id != result.identity.chapter_session_id
        and result.live_outcome.summary["sessionId"] == result.identity.chapter_session_id
        for result in outcome.attempts
    )
    pass_results = tuple(result for result in outcome.attempts if result.actual_outcome == "PASS")
    assert len(archive_inputs) == len(pass_results) == 3
    assert all(
        terminal is result.live_outcome.terminal_snapshot
        and quest_session_id == outcome.evaluation_quest_session_id
        for (terminal, quest_session_id), result in zip(archive_inputs, pass_results, strict=True)
    )
    assert external_call_sentinel.calls == []
    for result, call in zip(outcome.attempts, factory.calls, strict=True):
        terminal_user_message = call.attempt.turns[-1].user_message
        assessor_client = factory.clients_by_attempt[result.attempt_id][1]
        assessor_wire = "\n".join(
            message.content for request in assessor_client.requests for message in request.messages
        )
        assert terminal_user_message not in assessor_wire
    ch2_pass = outcome.attempts[2]
    selection_turn = next(
        result for result in ch2_pass.live_outcome.turn_results if result["turnNo"] == 4
    )
    assert "달빛 도서관으로 정하니" in selection_turn["userMessage"]
    assert selection_turn["assessment"]["value"]["topicEventCandidates"] == [
        {
            "activity": "MUSICAL",
            "kind": "OPTION_SELECTED",
            "actor": "USER",
            "evidence": "달빛 도서관",
            "candidateId": "moonlight-library",
        }
    ]
    fifth_turn = next(
        result for result in ch2_pass.live_outcome.turn_results if result["turnNo"] == 5
    )
    assert "beatVariant" not in fifth_turn
    prompt_pin_by_key = {
        (pin.chapter_id, pin.prompt_kind.value): pin for pin in arms.candidate.prompt_definitions
    }
    for result in outcome.attempts:
        clients = factory.clients_by_attempt[result.attempt_id]
        assert result.live_outcome.run_config["prompts"]["versions"] == {
            kind: prompt_pin_by_key[(result.chapter_id, kind)].prompt_version
            for kind in ("DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE")
        }
        assert {
            role: values["configVersion"]
            for role, values in result.live_outcome.run_config["models"].items()
        } == {
            pin.prompt_kind.value: pin.version for pin in arms.candidate.model_configs
        }
        published = published_prompt_versions(chapter_key=result.chapter_id)
        published_models = published_model_config_versions(result.chapter_id)
        for prompt_kind, client in zip(
            ("DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE"),
            clients,
            strict=True,
        ):
            request = client.requests[0]
            assert dict(request.metadata)["promptVersion"] == published[prompt_kind]
            assert request.model_config_version == published_models[prompt_kind]


def test_continuous_baseline_uses_legacy_persona_and_never_builds_r5_archives(
    tmp_path: Path,
) -> None:
    snapshot = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    factory = DeterministicAttemptRuntimeFactory()
    archive_inputs: list[ChapterSnapshot] = []

    def forbidden_archive(
        terminal: ChapterSnapshot,
        quest_session_id: str,
    ) -> ChapterDialogueArchive:
        archive_inputs.append(terminal)
        return build_evaluation_chapter_archive(terminal, quest_session_id)

    outcome = CrossChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        experiment_arm=arms.baseline,
        attempt_runtime_factory=factory,
        output_directory=tmp_path / "baseline",
        archive_builder=forbidden_archive,
    ).run("r5_cross_chapter_continuous_acceptance_01")

    assert tuple(result.actual_outcome for result in outcome.attempts) == (
        "PASS",
        "FAIL",
        "PASS",
        "PASS",
    )
    assert outcome.completed is True
    assert outcome.final_stage is Stage.DATING
    assert outcome.archives == ()
    assert archive_inputs == []
    assert all(call.prior_chapter_transcripts == () for call in factory.calls)
    assert {
        result.live_outcome.run_config["persona"]["revision"]
        for result in outcome.attempts
    } == {"han-seoyun-musical-r4"}


def test_recall_repair_scene_boundary_probe_runs_full_candidate_chain(
    tmp_path: Path,
) -> None:
    snapshot = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    factory = DeterministicAttemptRuntimeFactory()
    outcome = CrossChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        experiment_arm=arms.candidate,
        attempt_runtime_factory=factory,
        output_directory=tmp_path / "recall-repair-probe",
    ).run("r5_cross_chapter_recall_repair_scene_boundary_pass_01")

    assert outcome.completed is True
    assert outcome.final_stage is Stage.DATING
    assert tuple(result.actual_outcome for result in outcome.attempts) == (
        "PASS",
        "PASS",
        "PASS",
    )
    assert tuple(evaluation_chapter_key(archive.chapter_uid) for archive in outcome.archives) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )
    ch2_archive = outcome.archives[1]
    assert any("지난 카페" in message.content for message in ch2_archive.messages)
    ch3_call = factory.calls[2]
    assert tuple(
        evaluation_chapter_key(archive.chapter_uid)
        for archive in ch3_call.prior_chapter_transcripts
    ) == ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL")
    assert "공연장과 달리 오늘은 야장" in ch3_call.attempt.turns[0].user_message
    ch2_fifth_turn = next(
        result
        for result in outcome.attempts[1].live_outcome.turn_results
        if result["turnNo"] == 5
    )
    assert "beatVariant" not in ch2_fifth_turn
    assert ch2_fifth_turn["dialogue"] == (
        "FIRST_DATE_MUSICAL 5번 대화에 대한 서윤의 응답이에요."
    )


def test_cross_runner_rejects_wrong_pipeline_contract_before_that_attempt_calls(
    tmp_path: Path,
) -> None:
    snapshot = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    base_factory = DeterministicAttemptRuntimeFactory()

    def wrong_contract_factory(request: CrossChapterAttemptRequest) -> AttemptRuntime:
        runtime = base_factory(request)
        if request.chapter.chapter_id != "FIRST_DATE_MUSICAL":
            return runtime
        clients = base_factory.clients_by_attempt[request.attempt.attempt_id]
        wrong_contract = first_meeting_contract()
        return AttemptRuntime(
            pipeline=model_pipeline(
                dialogue_client=clients[0],
                assessor_client=clients[1],
                final_dialogue_client=clients[2],
                contract=wrong_contract,
                assets=load_chapter_assets(wrong_contract.chapter_key),
            ),
            arm_runtime_context=runtime.arm_runtime_context,
        )

    runner = CrossChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        experiment_arm=arms.baseline,
        attempt_runtime_factory=wrong_contract_factory,
        output_directory=tmp_path / "wrong-contract",
    )

    with pytest.raises(CrossChapterLiveEvaluationError, match="pipeline contract"):
        runner.run("r5_cross_chapter_continuous_acceptance_01")

    assert all(
        client.requests == []
        for client in base_factory.clients_by_attempt["ch2-early-fail"]
    )


def test_cross_runner_rejects_noncanonical_archive_before_downstream(
    tmp_path: Path,
) -> None:
    snapshot = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    factory = DeterministicAttemptRuntimeFactory()

    def corrupt_archive(
        terminal: ChapterSnapshot,
        quest_session_id: str,
    ) -> ChapterDialogueArchive:
        canonical = build_evaluation_chapter_archive(terminal, quest_session_id)
        return replace(canonical, quest_session_id="wrong-lineage")

    runner = CrossChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        experiment_arm=arms.candidate,
        attempt_runtime_factory=factory,
        output_directory=tmp_path / "wrong-archive",
        archive_builder=corrupt_archive,
    )

    with pytest.raises(CrossChapterLiveEvaluationError, match="canonical snapshot projection"):
        runner.run("r5_cross_chapter_continuous_acceptance_01")

    assert tuple(call.chapter.chapter_id for call in factory.calls) == (
        "FIRST_MEETING_CAFE",
    )


@pytest.mark.parametrize(
    ("chapter_id", "case_name", "reason_code", "prefix_archive_count"),
    [
        ("FIRST_MEETING_CAFE", "blocker", "FAIL_TERMINAL_BLOCKER", 0),
        (
            "FIRST_MEETING_CAFE",
            "missing_prerequisite",
            "FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED",
            0,
        ),
        (
            "FIRST_MEETING_CAFE",
            "low_readiness",
            "FAIL_RELATIONSHIP_READINESS_UNMET",
            0,
        ),
        ("FIRST_MEETING_CAFE", "no_terminal", "FAIL_NO_USER_PROPOSAL", 0),
        ("FIRST_DATE_MUSICAL", "blocker", "FAIL_TERMINAL_BLOCKER", 1),
        (
            "FIRST_DATE_MUSICAL",
            "missing_prerequisite",
            "FAIL_AFFECTION_NOT_DISCLOSED",
            1,
        ),
        (
            "FIRST_DATE_MUSICAL",
            "low_readiness",
            "FAIL_RELATIONSHIP_READINESS_UNMET",
            1,
        ),
        ("FIRST_DATE_MUSICAL", "no_terminal", "FAIL_NO_USER_PROPOSAL", 1),
        ("SOME_DATE_YAJANG", "blocker", "FAIL_TERMINAL_BLOCKER", 2),
        (
            "SOME_DATE_YAJANG",
            "missing_prerequisite",
            "FAIL_VULNERABILITY_NOT_DISCLOSED",
            2,
        ),
        (
            "SOME_DATE_YAJANG",
            "low_readiness",
            "FAIL_RELATIONSHIP_READINESS_UNMET",
            2,
        ),
        ("SOME_DATE_YAJANG", "no_terminal", "FAIL_NO_USER_PROPOSAL", 2),
    ],
)
def test_negative_matrix_stops_without_target_archive_or_downstream(
    tmp_path: Path,
    chapter_id: str,
    case_name: str,
    reason_code: str,
    prefix_archive_count: int,
) -> None:
    snapshot = load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    journey_id = f"r5_cross_chapter_{chapter_id.lower()}_{case_name}_01"
    factory = DeterministicAttemptRuntimeFactory()
    archive_inputs: list[ChapterSnapshot] = []

    def archive_spy(
        terminal: ChapterSnapshot,
        quest_session_id: str,
    ) -> ChapterDialogueArchive:
        archive_inputs.append(terminal)
        return build_evaluation_chapter_archive(terminal, quest_session_id)

    outcome = CrossChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        experiment_arm=arms.candidate,
        attempt_runtime_factory=factory,
        output_directory=tmp_path / journey_id,
        archive_builder=archive_spy,
    ).run(journey_id)

    assert outcome.completed is False
    assert outcome.attempts[-1].chapter_id == chapter_id
    assert outcome.attempts[-1].archive is None
    assert outcome.attempts[-1].reason_codes == (reason_code,)
    assert len(outcome.archives) == len(archive_inputs) == prefix_archive_count
    assert len(factory.calls) == prefix_archive_count + 1
    assert all(
        call.chapter.chapter_id in ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", chapter_id)
        for call in factory.calls
    )
