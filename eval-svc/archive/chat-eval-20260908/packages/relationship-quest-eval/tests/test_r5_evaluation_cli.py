from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.content_contracts import published_prompt_versions

from relationship_quest_eval import cli
from relationship_quest_eval.cli import main
from relationship_quest_eval.cross_chapter_live import (
    CrossChapterLiveEvaluationRunner,
)
from relationship_quest_eval.langfuse_gateway import LangfuseEvaluationGateway
from relationship_quest_eval.legacy.split_compiler import (
    SOME_DATE_ASSESSOR_PROMPT_VERSION,
    SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.r5_langfuse_gateway import (
    R5JourneyDatasetGateway,
    build_journey_dataset_mirror,
    build_journey_task_output,
)
from relationship_quest_eval.testing.journey_runtime import DeterministicAttemptRuntimeFactory
from relationship_quest_eval.testing.langfuse_fakes import (
    FakeLangfuseJourneyClient,
    FakeLangfusePromptClient,
)

PROJECT_ROOT = repo_root()
JOURNEY_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-cross-chapter-journey-v1"
ARMS_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "persona-r5-cross-chapter-candidate-v1"
CONTINUOUS_JOURNEY_ID = "r5_cross_chapter_continuous_acceptance_01"

PLAN_ARGV = [
    "plan-r5-langfuse-evaluation",
    "--journey-dataset",
    str(JOURNEY_DATASET_DIR),
    "--arms",
    str(ARMS_DATASET_DIR),
]


@pytest.fixture
def forbid_external_calls(monkeypatch: pytest.MonkeyPatch, external_call_sentinel):
    """Fail loudly if a command reaches dotenv, Langfuse, or a provider client."""

    monkeypatch.setattr(cli, "load_evaluation_env", external_call_sentinel.forbidden("dotenv.load"))
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        external_call_sentinel.forbidden("langfuse.gateway"),
    )
    monkeypatch.setattr(
        LangfuseEvaluationGateway,
        "from_environment",
        external_call_sentinel.forbidden("langfuse.from_environment"),
    )
    # cli.py imported this name at module load, so the factory module alone is not enough.
    monkeypatch.setattr(
        cli, "build_author_client", external_call_sentinel.forbidden("provider.build_author_client")
    )
    monkeypatch.setattr(
        "relationship_quest_chat.adapters.llm.factory.build_author_client",
        external_call_sentinel.forbidden("provider.build_author_client"),
    )
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    return external_call_sentinel


def test_plan_r5_langfuse_evaluation_reports_exact_suite_arm_and_binding_counts(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(PLAN_ARGV)
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["readinessStatus"] == "READY_LOCAL"
    assert output["executionAuthorized"] is False
    assert output["remoteAccessAttempted"] is False
    assert output["journeyCount"] == 14
    assert len(output["journeyIds"]) == 14
    assert output["armCount"] == 2
    assert output["promptBindingCount"] == 18
    assert output["newPromptDefinitionCount"] == 12
    assert len(output["plannedPromptNames"]) == 12
    assert len(set(output["plannedPromptNames"])) == 12
    assert forbid_external_calls.calls == []


def test_plan_r5_langfuse_evaluation_reports_the_exact_two_arm_call_budget(
    capsys, forbid_external_calls
) -> None:
    main(PLAN_ARGV)
    output = json.loads(capsys.readouterr().out)

    assert output["callBudgetByRole"] == {
        "dialogue": 608,
        "assessor": 608,
        "finalDialogue": 56,
    }
    assert output["totalCallBudget"] == 1272
    assert output["maximumProviderCallsWithRepair"] == 2544


def test_plan_r5_langfuse_evaluation_pins_names_hashes_and_remote_null_state(
    capsys, forbid_external_calls
) -> None:
    main(PLAN_ARGV)
    output = json.loads(capsys.readouterr().out)

    assert output["candidateId"] == "han-seoyun-persona-r5-carryover-v1"
    assert output["journeyDataset"]["manifestHash"] == (
        "f2834bf43b09c6afa2c6e5cdbbdeae35a2c243cbc1db495c398b720bbdaf6326"
    )
    assert len(output["arms"]["candidate"]["manifestHash"]) == 64
    assert output["arms"]["baseline"]["personaRevision"] == "han-seoyun-musical-r4"
    assert output["arms"]["candidate"]["personaRevision"] == "han-seoyun-musical-r5"
    assert output["plannedDatasetName"] == "core-cross-chapter-journey-v1-dev"
    assert output["plannedExperimentName"]
    assert set(output["plannedRunNames"]) == {"baseline", "candidate"}
    assert output["remotePromptVersions"] is None
    assert output["remoteDatasetRunId"] is None
    assert output["remoteDatasetRunUrl"] is None
    assert output["remoteLinkVerified"] is False
    assert output["nextGate"] == "APPROVE_REMOTE_SYNC"


def test_plan_r5_langfuse_evaluation_shows_the_output_path_without_creating_it(
    tmp_path: Path, capsys, forbid_external_calls
) -> None:
    output_dir = tmp_path / "not-created"

    main([*PLAN_ARGV, "--output", str(output_dir)])
    output = json.loads(capsys.readouterr().out)

    assert output["artifactOutput"] == str(output_dir)
    assert not output_dir.exists()
    assert list(tmp_path.iterdir()) == []


def test_dry_run_sentinel_covers_the_provider_factory_that_cli_actually_calls(
    forbid_external_calls,
) -> None:
    """The no-provider guard is only real if it patches cli's own module binding.

    cli.py does `from ...factory import build_author_client` at import time, so patching
    the factory module alone leaves cli.build_author_client pointing at the real builder
    and every "zero provider calls" assertion below becomes vacuous.
    """

    with pytest.raises(AssertionError, match="external call forbidden"):
        cli.build_author_client()


def test_plan_r5_langfuse_evaluation_has_no_execute_flag(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main([*PLAN_ARGV, "--execute"])

    assert error.value.code == 2
    assert "unrecognized arguments: --execute" in capsys.readouterr().err


def test_plan_r5_langfuse_evaluation_rejects_a_production_label_without_a_client(
    capsys, forbid_external_calls
) -> None:
    exit_code = main([*PLAN_ARGV, "--candidate-label", "production"])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert output["runStatus"] == "INVALID"
    assert "non-production" in output["error"]
    assert forbid_external_calls.calls == []


def test_plan_r5_langfuse_evaluation_rejects_a_blank_label_without_a_client(
    capsys, forbid_external_calls
) -> None:
    exit_code = main([*PLAN_ARGV, "--baseline-label", "   "])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert output["runStatus"] == "INVALID"
    assert forbid_external_calls.calls == []


def test_r5_prompt_sync_without_execute_lists_twelve_definitions_and_calls_nothing(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(["sync-r5-langfuse-prompts"])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["executionAuthorized"] is False
    assert output["newPromptDefinitionCount"] == 12
    assert len(output["prompts"]) == 12
    assert {prompt["label"] for prompt in output["prompts"]} == {
        "persona-r5-evaluation-baseline",
        "persona-r5-evaluation-candidate",
    }
    assert forbid_external_calls.calls == []


def test_r5_prompt_sync_rejects_a_production_label_before_building_a_client(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(
        ["sync-r5-langfuse-prompts", "--candidate-label", "production", "--execute"]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert "non-production" in output["error"]
    assert forbid_external_calls.calls == []


def test_r5_prompt_sync_execute_creates_twelve_prompts_with_an_injected_client(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    client = FakeLangfusePromptClient()
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        lambda project_root: LangfuseEvaluationGateway(client),
    )

    exit_code = main(["sync-r5-langfuse-prompts", "--execute"])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "COMPLETED"
    assert len(client.create_calls) == 12
    assert {result["syncStatus"] for result in output["prompts"]} == {"CREATED"}


# ---------------------------------------------------------------------------------
# Req 4 (A/B-stage binding-wiring park item): `sync-r5-langfuse-prompts` must be able
# to publish the new v3-vocabulary versions — an `--assessor-vocabulary {v2,v3}` flag
# for the candidate (r5 modular) side, and an `--assessor-prompt-version` flag for the
# baseline (ch3-only r4 mirror) side, both threaded through `_r5_prompt_definitions`
# (the dry-path builder shared with `--execute`). Remote execution stays out of scope.
# ---------------------------------------------------------------------------------


def _assessor_prompt_versions_by_binding(output: dict) -> dict[tuple[str, str], str]:
    return {
        (prompt["bindingMode"], prompt["chapterId"]): prompt["repositoryPromptVersion"]
        for prompt in output["prompts"]
        if prompt["promptKind"] == "ASSESSOR"
    }


def test_r5_prompt_sync_dry_run_default_vocabulary_assessor_versions_are_unchanged(
    capsys, forbid_external_calls
) -> None:
    """Invariance pin: no new flags -> published-bundle ASSESSOR versions."""

    exit_code = main(["sync-r5-langfuse-prompts"])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    by_binding = _assessor_prompt_versions_by_binding(output)
    assert by_binding[("managed-r4-ch3-mirror-v1", "SOME_DATE_YAJANG")] == (
        SOME_DATE_ASSESSOR_PROMPT_VERSION
    )
    assert by_binding[("managed-r5-candidate-v1", "FIRST_MEETING_CAFE")] == (
        published_prompt_versions(chapter_key="FIRST_MEETING_CAFE")["ASSESSOR"]
    )
    assert by_binding[("managed-r5-candidate-v1", "FIRST_DATE_MUSICAL")] == (
        published_prompt_versions(chapter_key="FIRST_DATE_MUSICAL")["ASSESSOR"]
    )
    assert by_binding[("managed-r5-candidate-v1", "SOME_DATE_YAJANG")] == (
        published_prompt_versions(chapter_key="SOME_DATE_YAJANG")["ASSESSOR"]
    )
    assert forbid_external_calls.calls == []


def test_r5_prompt_sync_dry_run_reaches_v3_vocabulary_and_ch3_v2_assessor(
    capsys, forbid_external_calls
) -> None:
    """Req 4(b)/(c): both new flags reach `_r5_prompt_definitions` with no network."""

    exit_code = main(
        [
            "sync-r5-langfuse-prompts",
            "--assessor-vocabulary",
            "v3",
            "--assessor-prompt-version",
            SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["newPromptDefinitionCount"] == 12
    by_binding = _assessor_prompt_versions_by_binding(output)
    assert by_binding[("managed-r4-ch3-mirror-v1", "SOME_DATE_YAJANG")] == (
        SOME_DATE_ASSESSOR_PROMPT_VERSION_V2
    )
    # Product compiler stamps published bundle versions, not generated r5-v2 names.
    assert by_binding[("managed-r5-candidate-v1", "FIRST_MEETING_CAFE")] == (
        published_prompt_versions(chapter_key="FIRST_MEETING_CAFE")["ASSESSOR"]
    )
    assert by_binding[("managed-r5-candidate-v1", "FIRST_DATE_MUSICAL")] == (
        published_prompt_versions(chapter_key="FIRST_DATE_MUSICAL")["ASSESSOR"]
    )
    assert by_binding[("managed-r5-candidate-v1", "SOME_DATE_YAJANG")] == (
        published_prompt_versions(chapter_key="SOME_DATE_YAJANG")["ASSESSOR"]
    )
    assert forbid_external_calls.calls == []


def test_r5_prompt_sync_assessor_vocabulary_flag_rejects_an_unknown_choice(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main(["sync-r5-langfuse-prompts", "--assessor-vocabulary", "v9"])

    assert error.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_r5_prompt_sync_execute_uses_v3_vocabulary_and_ch3_v2_assessor(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Req 4: the flags must also reach the actual `--execute` `sync_all(...)` calls,
    not only the dry-run display — the exact display/execution gap this whole park
    item exists to close, now guarded here for the sync command too."""

    client = FakeLangfusePromptClient()
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        lambda project_root: LangfuseEvaluationGateway(client),
    )

    exit_code = main(
        [
            "sync-r5-langfuse-prompts",
            "--execute",
            "--assessor-vocabulary",
            "v3",
            "--assessor-prompt-version",
            SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert len(client.create_calls) == 12
    versions = {result["repositoryPromptVersion"] for result in output["prompts"]}
    assert published_prompt_versions(chapter_key="FIRST_MEETING_CAFE")["ASSESSOR"] in versions
    assert published_prompt_versions(chapter_key="FIRST_DATE_MUSICAL")["ASSESSOR"] in versions
    assert published_prompt_versions(chapter_key="SOME_DATE_YAJANG")["ASSESSOR"] in versions
    assert SOME_DATE_ASSESSOR_PROMPT_VERSION_V2 in versions


# ---------------------------------------------------------------------------------
# Task W3 requirement 2: `sync-r5-langfuse-prompts` gains `--writer-register {v1,v2}`
# (default v1), threaded through `_r5_prompt_definitions` into
# `build_repository_modular_prompt_definitions(...)`/`LangfuseModularPromptGateway.
# sync_all(...)` — the writer-lineage counterpart of the `--assessor-vocabulary` block
# directly above, following the exact same flag/dry-run/execute shape. Only the
# candidate (r5 modular) side's DIALOGUE/FINAL_DIALOGUE definitions vary; the baseline
# (ch3-only r4 mirror) side has no writer_register parameter at all (Task W1 left the
# legacy compile path untouched), so its own DIALOGUE/FINAL_DIALOGUE versions are not
# asserted here — they are exercised by the untouched, still-passing existing tests.
# ---------------------------------------------------------------------------------


def _writer_prompt_versions_by_binding(output: dict) -> dict[tuple[str, str, str], str]:
    return {
        (prompt["bindingMode"], prompt["chapterId"], prompt["promptKind"]): (
            prompt["repositoryPromptVersion"]
        )
        for prompt in output["prompts"]
        if prompt["promptKind"] in {"DIALOGUE", "FINAL_DIALOGUE"}
    }


def _published_writer_versions() -> dict[tuple[str, str], str]:
    return {
        (chapter_id, kind): published_prompt_versions(chapter_key=chapter_id)[kind]
        for chapter_id in (
            "FIRST_MEETING_CAFE",
            "FIRST_DATE_MUSICAL",
            "SOME_DATE_YAJANG",
        )
        for kind in ("DIALOGUE", "FINAL_DIALOGUE")
    }


def test_r5_prompt_sync_dry_run_default_writer_register_versions_are_unchanged(
    capsys, forbid_external_calls
) -> None:
    """Default flag path stamps published split_prompt_bundle writer versions."""

    exit_code = main(["sync-r5-langfuse-prompts"])
    output = json.loads(capsys.readouterr().out)
    published = _published_writer_versions()

    assert exit_code == 0
    by_binding = _writer_prompt_versions_by_binding(output)
    assert by_binding[("managed-r5-candidate-v1", "FIRST_MEETING_CAFE", "DIALOGUE")] == (
        published[("FIRST_MEETING_CAFE", "DIALOGUE")]
    )
    assert by_binding[("managed-r5-candidate-v1", "FIRST_MEETING_CAFE", "FINAL_DIALOGUE")] == (
        published[("FIRST_MEETING_CAFE", "FINAL_DIALOGUE")]
    )
    assert by_binding[("managed-r5-candidate-v1", "FIRST_DATE_MUSICAL", "DIALOGUE")] == (
        published[("FIRST_DATE_MUSICAL", "DIALOGUE")]
    )
    assert by_binding[("managed-r5-candidate-v1", "FIRST_DATE_MUSICAL", "FINAL_DIALOGUE")] == (
        published[("FIRST_DATE_MUSICAL", "FINAL_DIALOGUE")]
    )
    assert by_binding[("managed-r5-candidate-v1", "SOME_DATE_YAJANG", "DIALOGUE")] == (
        published[("SOME_DATE_YAJANG", "DIALOGUE")]
    )
    assert by_binding[("managed-r5-candidate-v1", "SOME_DATE_YAJANG", "FINAL_DIALOGUE")] == (
        published[("SOME_DATE_YAJANG", "FINAL_DIALOGUE")]
    )
    assert forbid_external_calls.calls == []


def test_r5_prompt_sync_dry_run_reaches_writer_register_v2(capsys, forbid_external_calls) -> None:
    """Req 2(b): the flag reaches `_r5_prompt_definitions` with no network."""

    exit_code = main(["sync-r5-langfuse-prompts", "--writer-register", "v2"])
    output = json.loads(capsys.readouterr().out)
    published = _published_writer_versions()

    assert exit_code == 0
    assert output["newPromptDefinitionCount"] == 12
    by_binding = _writer_prompt_versions_by_binding(output)
    # Product compiler stamps published bundle versions, not generated r5-v2 names.
    assert by_binding[("managed-r5-candidate-v1", "FIRST_MEETING_CAFE", "DIALOGUE")] == (
        published[("FIRST_MEETING_CAFE", "DIALOGUE")]
    )
    assert by_binding[("managed-r5-candidate-v1", "FIRST_MEETING_CAFE", "FINAL_DIALOGUE")] == (
        published[("FIRST_MEETING_CAFE", "FINAL_DIALOGUE")]
    )
    assert by_binding[("managed-r5-candidate-v1", "FIRST_DATE_MUSICAL", "DIALOGUE")] == (
        published[("FIRST_DATE_MUSICAL", "DIALOGUE")]
    )
    assert by_binding[("managed-r5-candidate-v1", "FIRST_DATE_MUSICAL", "FINAL_DIALOGUE")] == (
        published[("FIRST_DATE_MUSICAL", "FINAL_DIALOGUE")]
    )
    assert by_binding[("managed-r5-candidate-v1", "SOME_DATE_YAJANG", "DIALOGUE")] == (
        published[("SOME_DATE_YAJANG", "DIALOGUE")]
    )
    assert by_binding[("managed-r5-candidate-v1", "SOME_DATE_YAJANG", "FINAL_DIALOGUE")] == (
        published[("SOME_DATE_YAJANG", "FINAL_DIALOGUE")]
    )
    assert forbid_external_calls.calls == []


def test_r5_prompt_sync_writer_register_flag_rejects_an_unknown_choice(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main(["sync-r5-langfuse-prompts", "--writer-register", "v9"])

    assert error.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_r5_prompt_sync_execute_uses_writer_register_v2(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Req 2: the flag must also reach the actual `--execute` `sync_all(...)` call,
    not only the dry-run display."""

    client = FakeLangfusePromptClient()
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        lambda project_root: LangfuseEvaluationGateway(client),
    )

    exit_code = main(["sync-r5-langfuse-prompts", "--execute", "--writer-register", "v2"])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert len(client.create_calls) == 12
    versions = {result["repositoryPromptVersion"] for result in output["prompts"]}
    published = _published_writer_versions()
    assert published[("FIRST_MEETING_CAFE", "DIALOGUE")] in versions
    assert published[("FIRST_MEETING_CAFE", "FINAL_DIALOGUE")] in versions
    assert published[("FIRST_DATE_MUSICAL", "DIALOGUE")] in versions
    assert published[("FIRST_DATE_MUSICAL", "FINAL_DIALOGUE")] in versions
    assert published[("SOME_DATE_YAJANG", "DIALOGUE")] in versions
    assert published[("SOME_DATE_YAJANG", "FINAL_DIALOGUE")] in versions


def test_r5_journey_dataset_sync_without_execute_reports_the_mirror_only(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(
        [
            "sync-r5-journey-dataset",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["datasetName"] == "core-cross-chapter-journey-v1-dev"
    assert output["itemCount"] == 14
    assert forbid_external_calls.calls == []


def test_r5_journey_dataset_sync_execute_is_created_then_unchanged(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    client = FakeLangfuseJourneyClient()
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        lambda project_root: LangfuseEvaluationGateway(client),
    )
    argv = [
        "sync-r5-journey-dataset",
        "--journey-dataset",
        str(JOURNEY_DATASET_DIR),
        "--execute",
    ]

    assert main(argv) == 0
    created = json.loads(capsys.readouterr().out)
    assert main(argv) == 0
    unchanged = json.loads(capsys.readouterr().out)

    assert created["syncStatus"] == "CREATED"
    assert unchanged["syncStatus"] == "UNCHANGED"
    assert created["itemCount"] == unchanged["itemCount"] == 14


def test_run_r5_journey_experiment_without_execute_reports_the_arm_plan(
    tmp_path: Path, capsys, forbid_external_calls
) -> None:
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "candidate",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["executionAuthorized"] is False
    assert output["experimentArm"] == "candidate"
    assert output["traceName"] == "evaluate-cross-chapter-journey"
    assert output["environment"] == "evaluation"
    assert output["maxConcurrency"] == 1
    assert output["remoteDatasetRunId"] is None
    assert not output_dir.exists()
    assert forbid_external_calls.calls == []


def test_run_r5_journey_experiment_rejects_a_production_existing_label_without_a_client(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "baseline",
            "--baseline-existing-label",
            "production",
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert "non-production" in output["error"]
    assert forbid_external_calls.calls == []


def test_run_r5_journey_experiment_dry_run_budget_is_scoped_to_the_selection(
    capsys, forbid_external_calls
) -> None:
    main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "candidate",
            "--journey-id",
            CONTINUOUS_JOURNEY_ID,
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert output["journeyCount"] == 1
    assert output["callBudgetByRole"] == {
        "dialogue": 35,
        "assessor": 35,
        "finalDialogue": 4,
    }
    assert output["totalCallBudget"] == 74
    assert output["maximumProviderCallsWithRepair"] == 148


def test_run_r5_journey_experiment_execute_never_syncs_prompts_or_datasets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    client = FakeLangfuseJourneyClient()
    gateway = LangfuseEvaluationGateway(client)
    snapshot = cli.load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    R5JourneyDatasetGateway(client).sync(build_journey_dataset_mirror(snapshot))
    created_datasets_before = len(client.created_datasets)
    task_outputs: list[dict[str, object]] = []

    def fake_run_experiment(**kwargs):
        # Execute exactly one journey through the task so the CLI wiring is proven
        # without re-running the deterministic 14-journey matrix owned by
        # tests/test_cross_chapter_live.py. This builds the SDK-shaped result
        # directly instead of delegating to the base FakeLangfuseJourneyClient
        # fake: that base fake now also invokes `task` per item (to mirror the
        # real langfuse.experiment.ExperimentResult contract elsewhere), and
        # calling the deterministic live runner a second time for the same
        # journey would collide on its output directory
        # (SplitChapterLiveEvaluationRunner.run uses `mkdir(exist_ok=False)` /
        # `open(..., "x")`, so a second run raises FileExistsError).
        item = next(
            value
            for value in kwargs["data"]
            if value.metadata["journeyId"] == CONTINUOUS_JOURNEY_ID
        )
        output = kwargs["task"](item=item)
        task_outputs.append(output)
        client.experiments.append(dict(kwargs))
        # Shape matches langfuse 4.14.2's real result classes (see
        # .venv/lib/python3.12/site-packages/langfuse/experiment.py
        # ExperimentItemResult.__init__ / ExperimentResult.__init__): this fake
        # dataset never wires a real dataset_run_id, so both stay None, exactly
        # like the SDK does when no item carries one (langfuse/_client/client.py
        # Langfuse._run_experiment_async, lines ~2855-2862).
        return SimpleNamespace(
            run_name=kwargs.get("run_name"),
            item_results=[
                SimpleNamespace(
                    item=item,
                    output=output,
                    evaluations=[],
                    trace_id=None,
                    dataset_run_id=None,
                )
            ],
            dataset_run_id=None,
            dataset_run_url=None,
        )

    monkeypatch.setattr(client, "run_experiment", fake_run_experiment)
    monkeypatch.setattr(cli, "_r5_langfuse_gateway", lambda project_root: gateway)
    monkeypatch.setattr(
        cli,
        "_r5_attempt_runtime_factory",
        lambda **_kwargs: DeterministicAttemptRuntimeFactory(),
    )

    exit_code = main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "candidate",
            "--journey-id",
            CONTINUOUS_JOURNEY_ID,
            "--output",
            str(tmp_path / "runs"),
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "COMPLETED"
    assert output["experimentArm"] == "candidate"
    assert output["itemSuccessCount"] == 1
    assert output["itemFailedCount"] == 0
    assert output["remoteDatasetRunId"] is None
    assert output["remoteDatasetRunUrl"] is None
    assert len(client.created_datasets) == created_datasets_before
    assert task_outputs[0]["journeyId"] == CONTINUOUS_JOURNEY_ID
    assert task_outputs[0]["completed"] is True
    assert task_outputs[0]["finalStage"] == "DATING"
    assert task_outputs[0]["armPinParity"] is True


def test_run_r5_journey_experiment_execute_reports_the_sdk_dataset_run_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """A2 regression: cli.py must read `dataset_run_id`/`dataset_run_url` straight off
    the object `run_journey_experiment` returns, not through a `getattr(result, name,
    None)` that silently accepts a result object missing that attribute entirely.

    SDK contract verified against langfuse 4.14.2
    (.venv/lib/python3.12/site-packages/langfuse/experiment.py,
    class ExperimentResult.__init__, lines 367-398): every ExperimentResult carries
    `dataset_run_id` / `dataset_run_url` attributes (default None), populated by
    `Langfuse._run_experiment_async`
    (.venv/lib/python3.12/site-packages/langfuse/_client/client.py, lines 2855-2910)
    from the first successfully processed item that carries a `dataset_run_id`. This
    fake mirrors that shape directly with a non-None id/url, which the previous fake
    (a bare `SimpleNamespace(run_name=..., item_results=[])`) could never do — it had
    no such attributes at all, so `getattr(..., None)` masked the mismatch.
    """

    def fake_run_journey_experiment(*, gateway, mirror, plan, task, journey_ids=None):
        del gateway, mirror, task, journey_ids
        item_result = SimpleNamespace(
            item=SimpleNamespace(metadata={"journeyId": CONTINUOUS_JOURNEY_ID}),
            output={"journeyId": CONTINUOUS_JOURNEY_ID},
            evaluations=[],
            trace_id="fake-trace-1",
            dataset_run_id="4c991dab-b736-4285-b25f-79facc962377",
        )
        return SimpleNamespace(
            run_name=plan.run_name,
            item_results=[item_result],
            dataset_run_id="4c991dab-b736-4285-b25f-79facc962377",
            dataset_run_url=(
                "https://example.langfuse.com/project/p1/datasets/d1/runs/"
                "4c991dab-b736-4285-b25f-79facc962377"
            ),
        )

    monkeypatch.setattr(cli, "run_journey_experiment", fake_run_journey_experiment)
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        lambda project_root: LangfuseEvaluationGateway(FakeLangfuseJourneyClient()),
    )
    monkeypatch.setattr(
        cli,
        "_r5_attempt_runtime_factory",
        lambda **_kwargs: DeterministicAttemptRuntimeFactory(),
    )

    exit_code = main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "candidate",
            "--journey-id",
            CONTINUOUS_JOURNEY_ID,
            "--output",
            str(tmp_path / "runs"),
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "COMPLETED"
    assert output["itemSuccessCount"] == 1
    assert output["itemFailedCount"] == 0
    assert output["remoteDatasetRunId"] == "4c991dab-b736-4285-b25f-79facc962377"
    assert output["remoteDatasetRunUrl"] == (
        "https://example.langfuse.com/project/p1/datasets/d1/runs/"
        "4c991dab-b736-4285-b25f-79facc962377"
    )


def test_run_r5_journey_experiment_execute_reports_completed_with_errors_on_partial_item_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """A1 regression: SDK item failures are dropped from `ExperimentResult.item_results`
    silently (langfuse 4.14.2
    .venv/lib/python3.12/site-packages/langfuse/_client/client.py,
    `Langfuse._run_experiment_async`, lines 2832-2841: a raising task is caught by
    `asyncio.gather(..., return_exceptions=True)`, logged, and simply excluded from
    `valid_results` — no per-item error field survives into the returned
    `ExperimentResult`). The experiment loop itself still completes, so a fixed
    2-item selection where only one item's task actually produced a result must not
    print `COMPLETED` on stdout.
    """
    second_journey_id = "r5_cross_chapter_recall_repair_scene_boundary_pass_01"

    def fake_run_journey_experiment(*, gateway, mirror, plan, task, journey_ids=None):
        del gateway, mirror, task, journey_ids
        # Two journeys were submitted; only one produced an ExperimentItemResult —
        # the other's task raised and the SDK excluded it (see docstring above).
        item_result = SimpleNamespace(
            item=SimpleNamespace(metadata={"journeyId": CONTINUOUS_JOURNEY_ID}),
            output={"journeyId": CONTINUOUS_JOURNEY_ID},
            evaluations=[],
            trace_id="fake-trace-1",
            dataset_run_id="fake-dataset-run-1",
        )
        return SimpleNamespace(
            run_name=plan.run_name,
            item_results=[item_result],
            dataset_run_id="fake-dataset-run-1",
            dataset_run_url="https://example.langfuse.com/runs/fake-dataset-run-1",
        )

    monkeypatch.setattr(cli, "run_journey_experiment", fake_run_journey_experiment)
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        lambda project_root: LangfuseEvaluationGateway(FakeLangfuseJourneyClient()),
    )
    monkeypatch.setattr(
        cli,
        "_r5_attempt_runtime_factory",
        lambda **_kwargs: DeterministicAttemptRuntimeFactory(),
    )

    exit_code = main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "candidate",
            "--journey-id",
            CONTINUOUS_JOURNEY_ID,
            "--journey-id",
            second_journey_id,
            "--output",
            str(tmp_path / "runs"),
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 1
    assert output["journeyCount"] == 2
    assert output["runStatus"] == "COMPLETED_WITH_ERRORS"
    assert output["itemSuccessCount"] == 1
    assert output["itemFailedCount"] == 1
    assert output["remoteDatasetRunId"] == "fake-dataset-run-1"


def test_run_r5_journey_experiment_execute_reports_null_dataset_run_id_when_every_item_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Pins the exact 2026-08-09 incident shape without inventing a remote read-back.

    That live run created a real remote DatasetRun
    (`4c991dab-b736-4285-b25f-79facc962377`) yet the SDK result's `dataset_run_id`
    was legitimately `None`: langfuse links a dataset run item to the task's trace
    *before* invoking the task
    (.venv/lib/python3.12/site-packages/langfuse/_client/client.py,
    `Langfuse._process_experiment_item`, `dataset_run_items.create(...)` at
    lines 3004-3015), but if the task then raises, the function re-raises out of its
    surrounding `try` (lines 3065-3069) before ever reaching the
    `ExperimentItemResult(...)` construction at lines 3219-3225 that would have
    carried the id forward — so that item never lands in `valid_results`. When every
    submitted item fails this way, `_run_experiment_async`'s
    `next(result.dataset_run_id for result in valid_results if result.dataset_run_id)`
    (lines 2855-2862) has nothing to search, so `ExperimentResult.dataset_run_id` is
    `None` — genuinely unavailable from the result object the SDK hands back, even
    though the remote DatasetRun exists. This is a known SDK limitation, not a caller
    bug: the fix here is only that stdout must say `COMPLETED_WITH_ERRORS`, not a
    lying `COMPLETED`, while still reporting the (honestly null) id.
    """

    def fake_run_journey_experiment(*, gateway, mirror, plan, task, journey_ids=None):
        del gateway, mirror, task, journey_ids
        return SimpleNamespace(
            run_name=plan.run_name,
            item_results=[],
            dataset_run_id=None,
            dataset_run_url=None,
        )

    monkeypatch.setattr(cli, "run_journey_experiment", fake_run_journey_experiment)
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        lambda project_root: LangfuseEvaluationGateway(FakeLangfuseJourneyClient()),
    )
    monkeypatch.setattr(
        cli,
        "_r5_attempt_runtime_factory",
        lambda **_kwargs: DeterministicAttemptRuntimeFactory(),
    )

    exit_code = main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "candidate",
            "--journey-id",
            CONTINUOUS_JOURNEY_ID,
            "--output",
            str(tmp_path / "runs"),
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 1
    assert output["journeyCount"] == 1
    assert output["runStatus"] == "COMPLETED_WITH_ERRORS"
    assert output["itemSuccessCount"] == 0
    assert output["itemFailedCount"] == 1
    assert output["remoteDatasetRunId"] is None
    assert output["remoteDatasetRunUrl"] is None


CH1_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
CH2_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"
CH3_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"

CHAPTER_COMMANDS = {
    "FIRST_MEETING_CAFE": (
        "run-split-chapter-live",
        CH1_DATASET_DIR,
        "split_arranged_early_proposal_fail_07",
        {
            "DIALOGUE": "first-meeting-dialogue-writer-r5-v5",
            "ASSESSOR": "first-meeting-turn-assessor-r5-v4",
            "FINAL_DIALOGUE": "first-meeting-final-dialogue-writer-r5-v4",
        },
    ),
    "FIRST_DATE_MUSICAL": (
        "run-first-date-live",
        CH2_DATASET_DIR,
        "first_date_select_and_confirm_pass_01",
        {
            "DIALOGUE": "first-date-dialogue-writer-r5-v4",
            "ASSESSOR": "first-date-turn-assessor-r5-v4",
            "FINAL_DIALOGUE": "first-date-final-dialogue-writer-r5-v3",
        },
    ),
    "SOME_DATE_YAJANG": (
        "run-some-date-live",
        CH3_DATASET_DIR,
        "yajang_mutual_vulnerability_pass_01",
        {
            "DIALOGUE": "some-date-dialogue-writer-r5-v4",
            "ASSESSOR": "some-date-turn-assessor-r5-v4",
            "FINAL_DIALOGUE": "some-date-final-dialogue-writer-r5-v3",
        },
    ),
}


@pytest.mark.parametrize("chapter_id", sorted(CHAPTER_COMMANDS))
def test_chapter_live_defaults_to_the_r4_baseline_arm(
    chapter_id: str, capsys, forbid_external_calls
) -> None:
    command, dataset, scenario_id, _ = CHAPTER_COMMANDS[chapter_id]

    exit_code = main(
        [command, "--dataset", str(dataset), "--scenario-id", scenario_id]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["experimentArm"] == "baseline"
    assert output["personaRevision"] == "han-seoyun-musical-r4"
    assert output["transcriptPolicyVersion"] == "legacy-relationship-canon-v1"
    assert forbid_external_calls.calls == []


@pytest.mark.parametrize("chapter_id", sorted(CHAPTER_COMMANDS))
def test_chapter_live_candidate_arm_pins_r5_persona_and_pins_memory_off(
    chapter_id: str, capsys, forbid_external_calls
) -> None:
    command, dataset, scenario_id, r5_prompt_versions = CHAPTER_COMMANDS[chapter_id]

    exit_code = main(
        [
            command,
            "--dataset",
            str(dataset),
            "--scenario-id",
            scenario_id,
            "--arm",
            "candidate",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["experimentArm"] == "candidate"
    assert output["personaRevision"] == "han-seoyun-musical-r6"
    assert output["transcriptPolicyVersion"] == "no-carryover-evaluation-v1"
    assert output["priorChapterTranscriptCount"] == 0
    assert output["promptVersions"] == r5_prompt_versions
    assert output["relationshipProfileRevision"].startswith("han-seoyun-")
    assert output["promptLabel"] == "persona-r5-evaluation-candidate"
    assert forbid_external_calls.calls == []


def test_run_some_date_live_reports_the_ch3_call_budget(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(
        [
            "run-some-date-live",
            "--dataset",
            str(CH3_DATASET_DIR),
            "--scenario-id",
            "yajang_mutual_vulnerability_pass_01",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["chapterId"] == "SOME_DATE_YAJANG"
    assert output["callBudget"]["normalDialogue"] > 0
    assert output["callBudget"]["finalDialogue"] == 1
    assert forbid_external_calls.calls == []


@pytest.mark.parametrize("chapter_id", sorted(CHAPTER_COMMANDS))
def test_chapter_live_candidate_execute_uses_the_r5_gateway_not_the_r4_one(
    chapter_id: str, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """A candidate run must never silently fall back to the r4 managed prompts."""

    command, dataset, scenario_id, _ = CHAPTER_COMMANDS[chapter_id]
    for gateway in (
        "LangfuseSplitPromptGateway",
        "LangfuseFirstDatePromptGateway",
        "LangfuseSomeDatePromptGateway",
    ):
        monkeypatch.setattr(
            getattr(cli, gateway),
            "from_environment",
            classmethod(lambda cls: pytest.fail("candidate arm resolved r4 prompts")),
        )
    monkeypatch.setattr(cli, "load_evaluation_env", lambda *a, **k: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def only_r5(project_root):
        raise ValueError("REACHED_R5_GATEWAY")

    monkeypatch.setattr(cli, "_r5_langfuse_gateway", only_r5)

    exit_code = main(
        [
            command,
            "--dataset",
            str(dataset),
            "--scenario-id",
            scenario_id,
            "--arm",
            "candidate",
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert output["error"] == "REACHED_R5_GATEWAY"


def test_chapter_live_candidate_arm_rejects_a_production_label_before_a_client(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(
        [
            "run-first-date-live",
            "--dataset",
            str(CH2_DATASET_DIR),
            "--scenario-id",
            "first_date_select_and_confirm_pass_01",
            "--arm",
            "candidate",
            "--prompt-label",
            "production",
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert "non-production" in output["error"]
    assert forbid_external_calls.calls == []


@pytest.mark.parametrize("chapter_id", sorted(CHAPTER_COMMANDS))
def test_chapter_live_baseline_arm_default_prompt_label_matches_chapter_id(
    chapter_id: str, capsys, forbid_external_calls
) -> None:
    """Verify that each chapter's default prompt label is correct for its own chapter."""
    command, dataset, scenario_id, _ = CHAPTER_COMMANDS[chapter_id]

    exit_code = main(
        [command, "--dataset", str(dataset), "--scenario-id", scenario_id]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    if chapter_id == "SOME_DATE_YAJANG":
        # Chapter 3 should default to persona-r5-evaluation-baseline
        assert output["promptLabel"] == "persona-r5-evaluation-baseline"
    else:
        # Chapters 1 and 2 should default to split-runtime-v2
        assert output["promptLabel"] == "split-runtime-v2"
    assert forbid_external_calls.calls == []


def test_journey_task_output_matches_the_deterministic_cross_runner(
    tmp_path: Path,
) -> None:
    snapshot = cli.load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = cli.load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    output_root = tmp_path / "runs"
    outcome = CrossChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        experiment_arm=arms.candidate,
        attempt_runtime_factory=DeterministicAttemptRuntimeFactory(),
        output_directory=output_root,
    ).run(CONTINUOUS_JOURNEY_ID)

    payload = build_journey_task_output(
        outcome=outcome,
        experiment_arm=arms.candidate,
        output_root=output_root,
    )

    assert payload["attemptCount"] == 4
    assert payload["archiveCount"] == 3
