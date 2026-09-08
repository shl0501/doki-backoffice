from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import sys
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    R5SplitGenerationContext,
)
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.chapter_output_contracts import TurnAssessmentValidator
from relationship_quest_chat.domain.content.resolvers import (
    resolve_prompt_frame,
    resolve_split_prompt_bundle,
)
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION,
    R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2,
    R5_FIRST_DATE_FINAL_PROMPT_VERSION,
    R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2,
    R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2,
    R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION,
    R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION_V2,
    R5_FIRST_MEETING_FINAL_PROMPT_VERSION,
    R5_FIRST_MEETING_FINAL_PROMPT_VERSION_V2,
    R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
    R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    R5_SOME_DATE_DIALOGUE_PROMPT_VERSION,
    R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2,
    R5_SOME_DATE_FINAL_PROMPT_VERSION,
    R5_SOME_DATE_FINAL_PROMPT_VERSION_V2,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

from relationship_quest_eval.ab import (
    build_ab_comparison,
    write_ab_artifacts,
)
from relationship_quest_eval.annotation_queue import (
    DEFAULT_OBJECT_TYPE,
    TRANSCRIPT_REVIEW_QUEUE_NAME,
    AnnotationQueueError,
    TranscriptReviewQueue,
    review_items_from_run_directories,
)
from relationship_quest_eval.causal_challenge_execution import (
    execute_causal_challenge_suite,
)
from relationship_quest_eval.causal_challenge_langfuse import (
    CAUSAL_CHALLENGE_TASK_OUTPUT_SCHEMA_VERSION,
    CausalChallengeLangfuseError,
    CausalChallengeLangfuseGateway,
    build_causal_challenge_dataset_mirror,
    run_causal_challenge_experiment,
    task_output_digest,
)
from relationship_quest_eval.causal_challenge_live import (
    causal_challenge_provider_call_budget,
    diagnose_causal_challenge_routes,
)
from relationship_quest_eval.causal_challenge_loader import (
    CausalChallengeDatasetError,
    CausalChallengeDatasetLoader,
)
from relationship_quest_eval.causal_challenge_report import (
    build_causal_challenge_report,
)
from relationship_quest_eval.chapter_draft import (
    DEFAULT_CHAPTER_DRAFT_DATASET_NAME,
    LangfuseChapterDraftService,
    default_import_directory,
)
from relationship_quest_eval.chapter_live import (
    ChapterLiveEvaluationRequest,
    ChapterLiveEvaluationRunner,
)
from relationship_quest_eval.chapter_loader import (
    GoldenChapterDatasetError,
    GoldenChapterDatasetLoader,
)
from relationship_quest_eval.cross_chapter_journey import (
    load_cross_chapter_journey,
)
from relationship_quest_eval.cross_chapter_live import (
    AttemptRuntime,
    CrossChapterLiveEvaluationRunner,
    cross_chapter_provider_call_budget,
)
from relationship_quest_eval.donor_quest import donor_chapter
from relationship_quest_eval.evaluator import DeterministicTurnEvaluator
from relationship_quest_eval.first_date_chapter_live import (
    FIRST_DATE_MODEL_CONFIG_VERSIONS,
    FIRST_DATE_PROMPT_VERSIONS,
    FirstDateChapterLiveEvaluationRunner,
    first_date_provider_call_budget,
)
from relationship_quest_eval.first_date_golden_loader import (
    load_first_date_golden,
)
from relationship_quest_eval.judge_evaluators import (
    JudgeEvaluatorError,
    load_judge_evaluators,
    verify_judge_evaluators,
)
from relationship_quest_eval.judge_report import (
    JudgeDimension,
    JudgeReportError,
    build_versioned_run_verdict,
    read_scorable_turns,
)
from relationship_quest_eval.judge_scores import (
    JudgeScoreError,
    read_observation_scores,
)
from relationship_quest_eval.langfuse_gateway import (
    LangfuseEvaluationError,
    LangfuseEvaluationGateway,
)
from relationship_quest_eval.legacy.local_prompt_registry import LocalPromptRegistry
from relationship_quest_eval.legacy.split_compiler import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    ASSESSOR_PROMPT_VERSION_V3,
    DEFAULT_ASSESSOR_PROMPT_VERSION,
    DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    SOME_DATE_ASSESSOR_PROMPT_VERSION,
    SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    LegacySplitPromptCompiler,
    compiler_for_bundle_legacy,
)
from relationship_quest_eval.live import (
    LiveEvaluationRequest,
    LiveEvaluationRunner,
)
from relationship_quest_eval.live_play_reference_gateway import (
    DEFAULT_DATASET_NAME,
    DEFAULT_SOURCE_DIR,
    LangfuseLivePlayReferenceGateway,
    build_reference_dry_run_plan,
    build_reference_mirror,
)
from relationship_quest_eval.loader import GoldenDatasetError, GoldenDatasetLoader
from relationship_quest_eval.local_prompt_blueprint import ArmPromptKey
from relationship_quest_eval.model_ab import (
    build_model_ab_comparison,
    write_model_ab_artifacts,
)
from relationship_quest_eval.models import DeterministicStatus, GoldenSplit
from relationship_quest_eval.observability.langfuse_first_date_prompt import (
    LangfuseFirstDatePromptGateway,
)
from relationship_quest_eval.observability.langfuse_modular_prompt import (
    DEFAULT_MODULAR_PROMPT_LABEL,
    LangfuseModularPromptGateway,
    build_arm_prompt_binding_index,
    build_repository_modular_prompt_definitions,
)
from relationship_quest_eval.observability.langfuse_prompt import (
    LangfusePromptError,
    LangfusePromptGateway,
    build_repository_prompt_definition,
)
from relationship_quest_eval.observability.langfuse_some_date_prompt import (
    DEFAULT_SOME_DATE_PROMPT_LABEL,
    LangfuseSomeDatePromptGateway,
    build_repository_some_date_prompt_definitions,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    DEFAULT_SPLIT_PROMPT_LABEL,
    LangfuseSplitPromptError,
    LangfuseSplitPromptGateway,
    SplitPromptKind,
)
from relationship_quest_eval.paths import load_evaluation_env, repo_root
from relationship_quest_eval.r5_candidate import load_r5_experiment_arms
from relationship_quest_eval.r5_langfuse_gateway import (
    R5JourneyDatasetGateway,
    R5LangfuseGatewayError,
    build_journey_dataset_mirror,
    build_journey_experiment_plan,
    build_journey_task_output,
    run_journey_experiment,
)
from relationship_quest_eval.score_catalog import (
    JUDGE_TO_HUMAN_SCORE,
    LangfuseScoreConfigCatalog,
)
from relationship_quest_eval.some_date_chapter_live import (
    SOME_DATE_PROMPT_VERSIONS,
    SomeDateChapterLiveEvaluationRunner,
    some_date_provider_call_budget,
)
from relationship_quest_eval.some_date_golden_loader import (
    load_some_date_golden,
)
from relationship_quest_eval.split_chapter_live import (
    EvaluationArmRuntimeContext,
    SplitChapterLiveEvaluationRequest,
    SplitChapterLiveEvaluationRunner,
    split_provider_call_budget,
)
from relationship_quest_eval.split_golden_loader import (
    SplitGoldenDatasetError,
    SplitGoldenDatasetLoader,
)
from relationship_quest_eval.split_langfuse_gateway import (
    LangfuseSplitDatasetError,
    LangfuseSplitDatasetGateway,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="relationship-quest-eval")
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser("validate-dataset")
    validate.add_argument("--dataset", type=Path, required=True)
    validate_chapter = subparsers.add_parser("validate-chapter-dataset")
    validate_chapter.add_argument("--dataset", type=Path, required=True)
    validate_split_chapter = subparsers.add_parser("validate-split-chapter-dataset")
    validate_split_chapter.add_argument("--dataset", type=Path, required=True)
    validate_causal_challenge = subparsers.add_parser("validate-causal-challenge")
    validate_causal_challenge.add_argument("--dataset", type=Path, required=True)
    run_causal_challenge = subparsers.add_parser("run-causal-challenge")
    run_causal_challenge.add_argument("--dataset", type=Path, required=True)
    selection = run_causal_challenge.add_mutually_exclusive_group()
    selection.add_argument("--family-id", action="append", default=[])
    selection.add_argument("--scenario-id", action="append", default=[])
    run_causal_challenge.add_argument("--repetitions", type=int, default=3)
    run_causal_challenge.add_argument(
        "--judge-model-config",
        default="response-contract-judge-openai-gpt-5-6-luna-low-defaulttemp-4k-v1",
    )
    run_causal_challenge.add_argument("--output", type=Path)
    run_causal_challenge.add_argument(
        "--langfuse",
        action="store_true",
        help=(
            "Mirror the repository dataset to Langfuse and execute each repetition "
            "as a hosted Dataset Run with nested provider traces and scores."
        ),
    )
    run_causal_challenge.add_argument(
        "--allow-mutable-model-alias",
        action="store_true",
        help=(
            "DEV-only escape hatch when a provider reports only its configured model "
            "alias instead of an immutable snapshot. This is never release evidence."
        ),
    )
    run_causal_challenge.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Authorize generator and blinded judge provider calls. Without this flag "
            "the command only prints the controlled run plan."
        ),
    )
    chapter_draft_sync = subparsers.add_parser("sync-langfuse-chapter-draft")
    chapter_draft_sync.add_argument("--dataset", type=Path, required=True)
    chapter_draft_sync.add_argument(
        "--draft-name",
        default=DEFAULT_CHAPTER_DRAFT_DATASET_NAME,
    )
    chapter_draft_import = subparsers.add_parser("import-langfuse-chapter-draft")
    chapter_draft_import.add_argument("--base-dataset", type=Path, required=True)
    chapter_draft_import.add_argument("--new-version", required=True)
    chapter_draft_import.add_argument("--output", type=Path)
    chapter_draft_import.add_argument(
        "--draft-name",
        default=DEFAULT_CHAPTER_DRAFT_DATASET_NAME,
    )
    evaluate = subparsers.add_parser("evaluate")
    evaluate.add_argument("--dataset", type=Path, required=True)
    evaluate.add_argument("--candidates", type=Path, required=True)
    evaluate.add_argument("--split", choices=("ALL", "DEV", "HOLDOUT"), default="ALL")
    live = subparsers.add_parser("run-live")
    live.add_argument("--dataset", type=Path, required=True)
    live.add_argument("--split", choices=("DEV", "HOLDOUT"), default="DEV")
    live.add_argument("--repetitions", type=int, default=1)
    live.add_argument("--bundle", default="core-dating-product-combined-v2")
    live.add_argument("--model-config", default="writer-gemini-3-6-flash-low-v1")
    live.add_argument("--case-id", action="append", default=[])
    live.add_argument("--limit", type=int)
    live.add_argument("--order-seed", type=int, default=1)
    live.add_argument("--run-id")
    live.add_argument("--output", type=Path)
    live.add_argument("--allow-holdout", action="store_true")
    live.add_argument(
        "--execute",
        action="store_true",
        help="Authorize provider calls. Without this flag the command is a dry run.",
    )
    chapter_live = subparsers.add_parser("run-chapter-live")
    chapter_live.add_argument("--dataset", type=Path, required=True)
    chapter_live.add_argument("--scenario-id", required=True)
    chapter_live.add_argument("--bundle", default="core-dating-product-combined-v2")
    chapter_live.add_argument("--prompt-label", default="production")
    chapter_live.add_argument("--model-config", default="writer-gemini-3-6-flash-low-v1")
    chapter_live.add_argument("--run-id")
    chapter_live.add_argument("--output", type=Path)
    chapter_live.add_argument(
        "--execute",
        action="store_true",
        help="Authorize the 15-turn provider run. Without this flag the command is a dry run.",
    )
    split_chapter_live = subparsers.add_parser("run-split-chapter-live")
    split_chapter_live.add_argument("--dataset", type=Path, required=True)
    split_chapter_live.add_argument("--scenario-id", required=True)
    split_chapter_live.add_argument("--prompt-label", default=DEFAULT_SPLIT_PROMPT_LABEL)
    split_chapter_live.add_argument(
        "--assessor-prompt-version", default=DEFAULT_ASSESSOR_PROMPT_VERSION
    )
    split_chapter_live.add_argument("--arm", choices=("baseline", "candidate"))
    split_chapter_live.add_argument("--assessor-vocabulary", choices=("v2", "v3"), default="v2")
    split_chapter_live.add_argument("--writer-register", choices=("v1", "v2"), default="v1")
    split_chapter_live.add_argument(
        "--assessor-model-config",
        default=None,
        help=(
            "assessor 모델 config 오버라이드(실험용). Override the ASSESSOR role's "
            "model config (registry configVersion, e.g. "
            "assessor-openai-gpt-5-6-luna-low-v1) for a per-vendor A/B run. "
            "DIALOGUE/FINAL_DIALOGUE stay on their pinned config. Default None leaves "
            "today's behavior unchanged. ASSESSOR의 Langfuse managed prompt 검증·링크는 "
            "생략되지만, --execute 시 라벨의 ASSESSOR mirror는 여전히 resolve되므로 "
            "mirror가 동기화된 라벨이 필요하다 (its byte-pinned modelConfigVersion "
            "cannot verify an overridden vendor, but the ASSESSOR mirror for "
            "--prompt-label must still exist and resolve, or --execute aborts before "
            "any provider call)."
        ),
    )
    split_chapter_live.add_argument("--run-id")
    split_chapter_live.add_argument("--output", type=Path)
    split_chapter_live.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Authorize split dialogue, assessment, and final provider calls. "
            "Without this flag the command is a dry run."
        ),
    )
    first_date_live = subparsers.add_parser("run-first-date-live")
    first_date_live.add_argument("--dataset", type=Path, required=True)
    first_date_live.add_argument("--scenario-id", required=True)
    first_date_live.add_argument("--prompt-label", default=DEFAULT_SPLIT_PROMPT_LABEL)
    first_date_live.add_argument(
        "--assessor-prompt-version", default=DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION
    )
    first_date_live.add_argument("--arm", choices=("baseline", "candidate"))
    first_date_live.add_argument("--assessor-vocabulary", choices=("v2", "v3"), default="v2")
    first_date_live.add_argument("--writer-register", choices=("v1", "v2"), default="v1")
    first_date_live.add_argument("--run-id")
    first_date_live.add_argument("--output", type=Path)
    first_date_live.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Authorize first-date dialogue, assessment, and final provider calls. "
            "Without this flag the command is a dry run."
        ),
    )
    some_date_live = subparsers.add_parser("run-some-date-live")
    some_date_live.add_argument("--dataset", type=Path, required=True)
    some_date_live.add_argument("--scenario-id", required=True)
    some_date_live.add_argument("--prompt-label", default=DEFAULT_SOME_DATE_PROMPT_LABEL)
    some_date_live.add_argument("--arm", choices=("baseline", "candidate"))
    some_date_live.add_argument("--assessor-vocabulary", choices=("v2", "v3"), default="v2")
    some_date_live.add_argument("--writer-register", choices=("v1", "v2"), default="v1")
    some_date_live.add_argument("--run-id")
    some_date_live.add_argument("--output", type=Path)
    some_date_live.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Authorize some-date dialogue, assessment, and final provider calls. "
            "Without this flag the command is a dry run."
        ),
    )
    first_date_prompt_sync = subparsers.add_parser("sync-langfuse-first-date-prompts")
    first_date_prompt_sync.add_argument("--label", default=DEFAULT_SPLIT_PROMPT_LABEL)
    first_date_prompt_sync.add_argument(
        "--assessor-prompt-version", default=DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION
    )
    first_date_dataset_sync = subparsers.add_parser("sync-langfuse-first-date-dataset")
    first_date_dataset_sync.add_argument("--dataset", type=Path, required=True)
    sync = subparsers.add_parser("sync-langfuse-dataset")
    sync.add_argument("--dataset", type=Path, required=True)
    prompt_sync = subparsers.add_parser("sync-langfuse-prompts")
    prompt_sync.add_argument("--bundle", default="core-dating-product-combined-v2")
    prompt_sync.add_argument("--label", default="production")
    split_prompt_sync = subparsers.add_parser("sync-langfuse-split-prompts")
    split_prompt_sync.add_argument("--label", default=DEFAULT_SPLIT_PROMPT_LABEL)
    split_prompt_sync.add_argument(
        "--assessor-prompt-version", default=DEFAULT_ASSESSOR_PROMPT_VERSION
    )
    split_dataset_sync = subparsers.add_parser("sync-langfuse-split-dataset")
    split_dataset_sync.add_argument("--dataset", type=Path, required=True)
    live_play_reference_sync = subparsers.add_parser("sync-langfuse-live-play-reference")
    live_play_reference_sync.add_argument(
        "--source-dir",
        type=Path,
        default=DEFAULT_SOURCE_DIR,
    )
    live_play_reference_sync.add_argument(
        "--dataset-name",
        default=DEFAULT_DATASET_NAME,
    )
    live_play_reference_sync.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Authorize creating the hosted live-play REFERENCE dataset mirror. "
            "Without this flag the command is a dry run."
        ),
    )
    subparsers.add_parser("sync-langfuse-score-configs")
    queue_sync = subparsers.add_parser("sync-langfuse-annotation-queue")
    queue_sync.add_argument("--queue-name", default=TRANSCRIPT_REVIEW_QUEUE_NAME)
    queue_push = subparsers.add_parser("push-annotation-queue")
    queue_push.add_argument("--run", type=Path, action="append", required=True)
    queue_push.add_argument("--queue-name", default=TRANSCRIPT_REVIEW_QUEUE_NAME)
    queue_push.add_argument(
        "--object-type",
        choices=("TRACE", "OBSERVATION", "SESSION"),
        default=DEFAULT_OBJECT_TYPE,
    )
    # --- persona r5 cross-chapter journey (Phase 2 local readiness) -----------------
    # `plan-...` is deliberately execute-less: it is the review surface that has to be
    # safe to run with real credentials in the environment. Prompt sync, dataset sync,
    # and the hosted experiment are three separate `--execute` gates so approving one
    # never authorizes the next.
    r5_plan = subparsers.add_parser("plan-r5-langfuse-evaluation")
    r5_plan.add_argument("--journey-dataset", type=Path, required=True)
    r5_plan.add_argument("--arms", type=Path, required=True)
    r5_plan.add_argument("--output", type=Path)
    r5_plan.add_argument("--candidate-label", default=DEFAULT_MODULAR_PROMPT_LABEL)
    r5_plan.add_argument("--baseline-label", default=DEFAULT_SOME_DATE_PROMPT_LABEL)
    r5_prompt_sync = subparsers.add_parser("sync-r5-langfuse-prompts")
    r5_prompt_sync.add_argument("--candidate-label", default=DEFAULT_MODULAR_PROMPT_LABEL)
    r5_prompt_sync.add_argument("--baseline-label", default=DEFAULT_SOME_DATE_PROMPT_LABEL)
    # A/B-stage binding-wiring prerequisite (final review Important #1, parked in
    # docs/superpowers/plans/2026-08-10-assessor-v3-reason-rebalance.md "계획 밖" #0):
    # --assessor-vocabulary selects the candidate (r5 modular) side's body — "v2" is
    # the current r5-v1 wire, "v3" is the rebalanced r5-v2 wire (see
    # `_r5_assessor_contract`'s vocabulary naming note). --assessor-prompt-version
    # selects the baseline (ch3-only r4 mirror) side, mirroring the flag
    # `sync-langfuse-split-prompts` / `sync-langfuse-first-date-prompts` already expose
    # for their own chapters.
    r5_prompt_sync.add_argument("--assessor-vocabulary", choices=("v2", "v3"), default="v2")
    r5_prompt_sync.add_argument(
        "--assessor-prompt-version", default=SOME_DATE_ASSESSOR_PROMPT_VERSION
    )
    # Task W3 requirement 2, same shape as --assessor-vocabulary above: "v1" is the
    # current r5-v1 DIALOGUE/FINAL_DIALOGUE wire, "v2" is the spoken-register writer
    # wire (writer-spoken-register-username design, Task W1). Candidate (r5 modular)
    # side only — the baseline (ch3-only r4 mirror) side has no writer_register
    # parameter at all, mirroring how it has no vocabulary parameter either.
    r5_prompt_sync.add_argument("--writer-register", choices=("v1", "v2"), default="v1")
    r5_prompt_sync.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Authorize creating the 12 new managed prompt definitions. Without this "
            "flag the command is a dry run."
        ),
    )
    r5_dataset_sync = subparsers.add_parser("sync-r5-journey-dataset")
    r5_dataset_sync.add_argument("--journey-dataset", type=Path, required=True)
    r5_dataset_sync.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Authorize creating the hosted journey dataset mirror. Without this flag "
            "the command is a dry run."
        ),
    )
    r5_experiment = subparsers.add_parser("run-r5-journey-experiment")
    r5_experiment.add_argument("--journey-dataset", type=Path, required=True)
    r5_experiment.add_argument("--arms", type=Path, required=True)
    r5_experiment.add_argument("--arm", choices=("baseline", "candidate"), required=True)
    r5_experiment.add_argument("--journey-id", action="append", default=[])
    r5_experiment.add_argument("--output", type=Path)
    r5_experiment.add_argument("--candidate-label", default=DEFAULT_MODULAR_PROMPT_LABEL)
    r5_experiment.add_argument("--baseline-label", default=DEFAULT_SOME_DATE_PROMPT_LABEL)
    r5_experiment.add_argument("--baseline-existing-label", default=DEFAULT_SPLIT_PROMPT_LABEL)
    r5_experiment.add_argument(
        "--execute",
        action="store_true",
        help=(
            "Authorize the hosted dataset experiment and its provider calls. Without "
            "this flag the command is a dry run."
        ),
    )
    judge_report = subparsers.add_parser("judge-report")
    judge_report.add_argument("--run", type=Path, action="append", required=True)
    subparsers.add_parser("verify-judge-evaluators")
    ab = subparsers.add_parser("run-ab")
    ab.add_argument("--dataset", type=Path, required=True)
    ab.add_argument("--split", choices=("DEV", "HOLDOUT"), default="DEV")
    ab.add_argument("--repetitions", type=int, default=1)
    ab.add_argument("--baseline-bundle", default="core-dating-product-combined-v2")
    ab.add_argument("--candidate-bundle", default="core-dating-product-combined-v3")
    ab.add_argument("--baseline-label", default="production")
    ab.add_argument("--candidate-label")
    ab.add_argument("--model-config", default="writer-gemini-3-6-flash-low-v1")
    ab.add_argument("--case-id", action="append", default=[])
    ab.add_argument("--limit", type=int, default=5)
    ab.add_argument("--order-seed", type=int, default=1)
    ab.add_argument("--blind-seed", type=int, default=1)
    ab.add_argument("--experiment-id")
    ab.add_argument("--hypothesis", required=True)
    ab.add_argument("--output", type=Path)
    ab.add_argument("--allow-holdout", action="store_true")
    ab.add_argument(
        "--allow-experimental-baseline",
        action="store_true",
        help=(
            "Allow a repository bundle other than the Golden manifest bundle as the "
            "baseline for a chained, non-promotional experiment."
        ),
    )
    ab.add_argument(
        "--execute",
        action="store_true",
        help="Authorize both A/B arms. Without this flag the command is a dry run.",
    )
    model_ab = subparsers.add_parser("run-model-ab")
    model_ab.add_argument("--dataset", type=Path, required=True)
    model_ab.add_argument("--split", choices=("DEV", "HOLDOUT"), default="DEV")
    model_ab.add_argument("--repetitions", type=int, default=20)
    model_ab.add_argument("--baseline-bundle", default="core-dating-product-combined-v2")
    model_ab.add_argument(
        "--candidate-bundle",
        default="core-dating-product-v2-minimal-v1",
    )
    model_ab.add_argument(
        "--baseline-model-config",
        default="writer-gemini-3-6-flash-low-v1",
    )
    model_ab.add_argument(
        "--candidate-model-config",
        default="writer-gemini-3-6-flash-minimal-v1",
    )
    model_ab.add_argument("--baseline-label")
    model_ab.add_argument("--candidate-label")
    model_ab.add_argument("--case-id", action="append", default=[])
    model_ab.add_argument("--limit", type=int, default=1)
    model_ab.add_argument("--order-seed", type=int, default=1)
    model_ab.add_argument("--experiment-id")
    model_ab.add_argument("--hypothesis", required=True)
    model_ab.add_argument("--output", type=Path)
    model_ab.add_argument("--allow-holdout", action="store_true")
    model_ab.add_argument(
        "--execute",
        action="store_true",
        help="Authorize both model A/B arms. Without this flag the command is a dry run.",
    )
    return parser


def _load_candidates(path: Path) -> dict[str, object]:
    candidates: dict[str, object] = {}
    for line_no, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict) or set(value) != {"caseId", "payload"}:
            raise ValueError(f"candidate line {line_no} must contain caseId and payload")
        case_id = value["caseId"]
        if not isinstance(case_id, str) or not case_id:
            raise ValueError(f"candidate line {line_no} has invalid caseId")
        if case_id in candidates:
            raise ValueError(f"duplicate candidate caseId: {case_id}")
        candidates[case_id] = value["payload"]
    return candidates


def _dataset_summary(snapshot) -> dict[str, Any]:
    counts = Counter(case.case_type.value for case in snapshot.cases)
    holdout = sum(case.split is GoldenSplit.HOLDOUT for case in snapshot.cases)
    return {
        "datasetId": snapshot.manifest.dataset_id,
        "version": snapshot.manifest.version,
        "status": snapshot.manifest.status,
        "manifestHash": snapshot.manifest_hash,
        "caseCount": len(snapshot.cases),
        "caseCounts": dict(sorted(counts.items())),
        "holdoutCount": holdout,
        "holdoutRatio": holdout / len(snapshot.cases),
        "deterministicEvaluatorVersion": snapshot.manifest.deterministic_evaluator_version,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command in {"run-live", "run-chapter-live"}:
        print(
            "retired: combined core-dating live runners are archive-only. "
            "Use the split live commands.",
            file=sys.stderr,
        )
        return 2
    try:
        project_root = repo_root()
        if args.command == "plan-r5-langfuse-evaluation":
            return _plan_r5_langfuse_evaluation(args, project_root)

        if args.command == "sync-r5-langfuse-prompts":
            return _sync_r5_langfuse_prompts(args, project_root)

        if args.command == "sync-r5-journey-dataset":
            return _sync_r5_journey_dataset(args, project_root)

        if args.command == "run-r5-journey-experiment":
            return _run_r5_journey_experiment(args, project_root)

        if args.command == "validate-causal-challenge":
            challenge = CausalChallengeDatasetLoader().load(args.dataset)
            outcome_counts = Counter(
                scenario.expectation.outcome.value for scenario in challenge.scenarios
            )
            chapter_counts = Counter(scenario.chapter_id for scenario in challenge.scenarios)
            design_counts = Counter(
                scenario.controls.family_design.value for scenario in challenge.scenarios
            )
            contracted_turns = sum(
                turn.response_contract is not None
                for scenario in challenge.scenarios
                for turn in scenario.turns
            )
            turn_count = sum(len(scenario.turns) for scenario in challenge.scenarios)
            route_mismatches = [
                {
                    "scenarioId": scenario.scenario_id,
                    **diagnostic.as_dict(),
                }
                for scenario in challenge.scenarios
                for diagnostic in diagnose_causal_challenge_routes(scenario)
                if not diagnostic.matches
            ]
            print(
                json.dumps(
                    {
                        "datasetId": challenge.manifest.dataset_id,
                        "version": challenge.manifest.version,
                        "status": challenge.manifest.status,
                        "suiteKind": challenge.manifest.suite_kind,
                        "manifestHash": challenge.manifest_hash,
                        "familyCount": len(challenge.family_map()),
                        "scenarioCount": len(challenge.scenarios),
                        "turnCount": turn_count,
                        "responseContractCount": contracted_turns,
                        "chapterCounts": dict(sorted(chapter_counts.items())),
                        "outcomeCounts": dict(sorted(outcome_counts.items())),
                        "familyDesignCounts": dict(sorted(design_counts.items())),
                        "contextFixtureCount": len(challenge.context_fixtures),
                        "currentRouterMismatchCount": len(route_mismatches),
                        "currentRouterMismatches": route_mismatches,
                        "familyIds": sorted(challenge.family_map()),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "run-causal-challenge":
            return _run_causal_challenge(args, project_root)

        if args.command == "sync-langfuse-split-prompts":
            load_evaluation_env(project_root)
            results = LangfuseSplitPromptGateway.from_environment().sync_all(
                assessor_prompt_version=args.assessor_prompt_version,
                project_root=project_root,
                label=args.label,
            )
            print(
                json.dumps(
                    {
                        "syncStatus": "COMPLETED",
                        "label": args.label,
                        "prompts": [result.as_dict() for result in results],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "sync-langfuse-first-date-prompts":
            load_evaluation_env(project_root)
            results = LangfuseFirstDatePromptGateway.from_environment().sync_all(
                project_root=project_root,
                label=args.label,
                assessor_prompt_version=args.assessor_prompt_version,
            )
            print(
                json.dumps(
                    {
                        "syncStatus": "COMPLETED",
                        "label": args.label,
                        "prompts": [result.as_dict() for result in results],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "run-some-date-live":
            return _run_some_date_live(args, load_some_date_golden(args.dataset))

        if args.command in {"run-first-date-live", "sync-langfuse-first-date-dataset"}:
            first_date_snapshot = load_first_date_golden(args.dataset)
            if args.command == "run-first-date-live":
                return _run_first_date_live(args, first_date_snapshot)
            load_evaluation_env(project_root)
            langfuse = LangfuseEvaluationGateway.from_environment()
            result = LangfuseSplitDatasetGateway(langfuse.client).sync_first_date_dev_dataset(
                first_date_snapshot
            )
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command in {
            "validate-split-chapter-dataset",
            "sync-langfuse-split-dataset",
            "run-split-chapter-live",
        }:
            split_snapshot = SplitGoldenDatasetLoader().load(args.dataset)
            if args.command == "validate-split-chapter-dataset":
                outcome_counts = Counter(
                    scenario.expectation.outcome.value for scenario in split_snapshot.scenarios
                )
                print(
                    json.dumps(
                        {
                            "datasetId": split_snapshot.manifest.dataset_id,
                            "version": split_snapshot.manifest.version,
                            "status": split_snapshot.manifest.status,
                            "manifestHash": split_snapshot.manifest_hash,
                            "scenarioCount": len(split_snapshot.scenarios),
                            "outcomeCounts": dict(sorted(outcome_counts.items())),
                            "promptVersions": dict(split_snapshot.manifest.prompt_versions),
                            "modelConfigVersions": dict(
                                split_snapshot.manifest.model_config_versions
                            ),
                            "scenarioIds": [
                                scenario.scenario_id for scenario in split_snapshot.scenarios
                            ],
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0
            if args.command == "run-split-chapter-live":
                return _run_split_chapter_live(args, split_snapshot)
            load_evaluation_env(project_root)
            langfuse = LangfuseEvaluationGateway.from_environment()
            result = LangfuseSplitDatasetGateway(langfuse.client).sync_dev_dataset(split_snapshot)
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "sync-langfuse-live-play-reference":
            return _sync_live_play_reference_dataset(args, project_root)

        if args.command == "sync-langfuse-prompts":
            load_evaluation_env(project_root)
            result = LangfusePromptGateway.from_environment().sync_bundle(
                project_root=project_root,
                bundle_version=args.bundle,
                label=args.label,
            )
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "sync-langfuse-score-configs":
            load_evaluation_env(project_root)
            gateway = LangfuseEvaluationGateway.from_environment()
            result = LangfuseScoreConfigCatalog(gateway.client).sync()
            gateway.flush()
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "sync-langfuse-annotation-queue":
            load_evaluation_env(project_root)
            gateway = LangfuseEvaluationGateway.from_environment()
            # The queue is created with the rubric attached, so the score configs have
            # to exist first; syncing them here keeps the two from drifting apart.
            catalog = LangfuseScoreConfigCatalog(gateway.client).sync()
            result = TranscriptReviewQueue(gateway.client, queue_name=args.queue_name).ensure(
                score_config_ids=dict(catalog.config_ids)
            )
            gateway.flush()
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "push-annotation-queue":
            items = review_items_from_run_directories(args.run)
            load_evaluation_env(project_root)
            gateway = LangfuseEvaluationGateway.from_environment()
            catalog = LangfuseScoreConfigCatalog(gateway.client).sync()
            queue = TranscriptReviewQueue(gateway.client, queue_name=args.queue_name)
            ensured = queue.ensure(score_config_ids=dict(catalog.config_ids))
            result = queue.enqueue(
                queue_id=ensured.queue_id,
                items=items,
                object_type=args.object_type,
            )
            gateway.flush()
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "judge-report":
            definitions = load_judge_evaluators()
            judge_score_names = tuple(d.score_name for d in definitions)
            dimensions = tuple(
                JudgeDimension(score_name=judge, human_dimension=human)
                for judge, human in JUDGE_TO_HUMAN_SCORE
            )
            # Read every artifact before touching the network so a bad path fails without
            # credentials, the same ordering push-annotation-queue uses.
            runs = []
            for run_dir in args.run:
                summary_path = Path(run_dir) / "summary.json"
                if not summary_path.is_file():
                    raise JudgeReportError(f"run summary not found: {summary_path}")
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
                runs.append((summary, read_scorable_turns(Path(run_dir))))

            load_evaluation_env(project_root)
            gateway = LangfuseEvaluationGateway.from_environment()
            verdicts = []
            for summary, turns in runs:
                trace_ids = list(summary.get("traceIds") or ())
                scores = read_observation_scores(
                    gateway.client,
                    trace_ids=trace_ids,
                    dimensions=frozenset(judge_score_names),
                )
                verdicts.append(
                    build_versioned_run_verdict(
                        run_id=str(summary.get("runId", "")),
                        scenario_id=str(summary.get("scenarioId", "")),
                        turns=turns,
                        scores=scores,
                        dimensions=dimensions,
                    )
                )
            gateway.flush()
            incomplete = sum(1 for v in verdicts for d in v.dimensions if d.status == "INCOMPLETE")
            print(
                json.dumps(
                    {
                        "runs": [v.as_dict() for v in verdicts],
                        "incompleteDimensions": incomplete,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "verify-judge-evaluators":
            definitions = load_judge_evaluators()
            load_evaluation_env(project_root)
            gateway = LangfuseEvaluationGateway.from_environment()
            results = verify_judge_evaluators(gateway.client, definitions=definitions)
            drifted = [r for r in results if r.status != "MATCH"]
            print(
                json.dumps(
                    {
                        "evaluators": [r.as_dict() for r in results],
                        "status": "MATCH" if not drifted else "DRIFTED",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1 if drifted else 0

        if args.command == "sync-langfuse-chapter-draft":
            snapshot = GoldenChapterDatasetLoader().load(args.dataset)
            load_evaluation_env(project_root)
            gateway = LangfuseEvaluationGateway.from_environment()
            result = LangfuseChapterDraftService(gateway.client).publish(
                snapshot=snapshot,
                dataset_name=args.draft_name,
            )
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "import-langfuse-chapter-draft":
            snapshot = GoldenChapterDatasetLoader().load(args.base_dataset)
            output = args.output or default_import_directory(
                args.base_dataset,
                args.new_version,
            )
            load_evaluation_env(project_root)
            gateway = LangfuseEvaluationGateway.from_environment()
            result = LangfuseChapterDraftService(gateway.client).import_as_new_version(
                base_snapshot=snapshot,
                output_directory=output,
                new_version=args.new_version,
                dataset_name=args.draft_name,
            )
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command in {"validate-chapter-dataset", "run-chapter-live"}:
            chapter_snapshot = GoldenChapterDatasetLoader().load(args.dataset)
            if args.command == "validate-chapter-dataset":
                outcome_counts = Counter(
                    scenario.expectation.outcome.value for scenario in chapter_snapshot.scenarios
                )
                print(
                    json.dumps(
                        {
                            "datasetId": chapter_snapshot.manifest.dataset_id,
                            "version": chapter_snapshot.manifest.version,
                            "status": chapter_snapshot.manifest.status,
                            "manifestHash": chapter_snapshot.manifest_hash,
                            "scenarioCount": len(chapter_snapshot.scenarios),
                            "outcomeCounts": dict(sorted(outcome_counts.items())),
                            "scenarioIds": [
                                scenario.scenario_id for scenario in chapter_snapshot.scenarios
                            ],
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0
            return _run_chapter_live(args, chapter_snapshot)

        snapshot = GoldenDatasetLoader().load(args.dataset)
        if args.command == "validate-dataset":
            print(json.dumps(_dataset_summary(snapshot), ensure_ascii=False, indent=2))
            return 0

        if args.command == "sync-langfuse-dataset":
            load_evaluation_env(repo_root())
            result = LangfuseEvaluationGateway.from_environment().sync_dev_dataset(snapshot)
            print(
                json.dumps(
                    {"syncStatus": "COMPLETED", **result.as_dict()},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "run-live":
            return _run_live(args, snapshot)

        if args.command == "run-ab":
            return _run_ab(args, snapshot)

        if args.command == "run-model-ab":
            return _run_model_ab(args, snapshot)

        split = None if args.split == "ALL" else GoldenSplit(args.split)
        target_cases = snapshot.cases_for_split(split)
        candidates = _load_candidates(args.candidates)
        target_ids = {case.case_id for case in target_cases}
        if set(candidates) != target_ids:
            missing = sorted(target_ids - set(candidates))
            unknown = sorted(set(candidates) - target_ids)
            raise ValueError(f"candidate coverage mismatch; missing={missing}, unknown={unknown}")
        evaluator = DeterministicTurnEvaluator(
            version=snapshot.manifest.deterministic_evaluator_version
        )
        results = [evaluator.evaluate(case, candidates[case.case_id]) for case in target_cases]
        failure_count = sum(
            result.deterministic_status is DeterministicStatus.FAIL for result in results
        )
        violation_taxonomy = Counter(
            violation.split(":", 1)[0]
            for result in results
            for violation in (*result.blocking_violations, *result.quality_violations)
        )
        report = {
            **_dataset_summary(snapshot),
            "split": args.split,
            "evaluatedCases": len(results),
            "deterministicPassed": len(results) - failure_count,
            "deterministicFailed": failure_count,
            "violationTaxonomy": dict(sorted(violation_taxonomy.items())),
            "results": [result.as_dict() for result in results],
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1 if failure_count else 0
    except (
        AnnotationQueueError,
        JudgeEvaluatorError,
        JudgeReportError,
        JudgeScoreError,
        CausalChallengeDatasetError,
        CausalChallengeLangfuseError,
        GoldenDatasetError,
        GoldenChapterDatasetError,
        LangfuseEvaluationError,
        LangfusePromptError,
        LangfuseSplitDatasetError,
        LangfuseSplitPromptError,
        R5LangfuseGatewayError,
        SplitGoldenDatasetError,
        ValueError,
        OSError,
        json.JSONDecodeError,
    ) as error:
        print(json.dumps({"runStatus": "INVALID", "error": str(error)}, ensure_ascii=False))
        return 2


_SHARED_MODEL_CONFIG_VERSIONS: tuple[tuple[str, str], ...] = (
    ("DIALOGUE", DIALOGUE_MODEL_CONFIG_VERSION),
    ("ASSESSOR", ASSESSOR_MODEL_CONFIG_VERSION),
    ("FINAL_DIALOGUE", FINAL_DIALOGUE_MODEL_CONFIG_VERSION),
)
_CHAPTER_MODEL_CONFIG_VERSIONS = {
    "FIRST_MEETING_CAFE": _SHARED_MODEL_CONFIG_VERSIONS,
    "FIRST_DATE_MUSICAL": _SHARED_MODEL_CONFIG_VERSIONS,
    "SOME_DATE_YAJANG": _SHARED_MODEL_CONFIG_VERSIONS,
}
_R5_CHAPTER_PROFILE_REVISIONS = {
    "FIRST_MEETING_CAFE": "han-seoyun-first-meeting-r2",
    "FIRST_DATE_MUSICAL": "han-seoyun-first-date-r2",
    "SOME_DATE_YAJANG": "han-seoyun-some-date-r2",
}
_R5_CHAPTER_PROMPT_VERSIONS = {
    "FIRST_MEETING_CAFE": {
        "DIALOGUE": R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION,
        "ASSESSOR": R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
        "FINAL_DIALOGUE": R5_FIRST_MEETING_FINAL_PROMPT_VERSION,
    },
    "FIRST_DATE_MUSICAL": {
        "DIALOGUE": R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION,
        "ASSESSOR": R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        "FINAL_DIALOGUE": R5_FIRST_DATE_FINAL_PROMPT_VERSION,
    },
    "SOME_DATE_YAJANG": {
        "DIALOGUE": R5_SOME_DATE_DIALOGUE_PROMPT_VERSION,
        "ASSESSOR": R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
        "FINAL_DIALOGUE": R5_SOME_DATE_FINAL_PROMPT_VERSION,
    },
}

# 2026-08-10 vocabulary knob (assessor-v3-reason-axis-rebalance): `--assessor-vocabulary
# v3` pairs a v3-vocabulary assessor body with `RelationshipRuleSet.v2()` end to end,
# on either arm. r5-v2 names (candidate) are the rebalanced r5 assessor bodies (Task 5).
# `_BASELINE_ASSESSOR_VERSION_PLAN` below covers the baseline (legacy, non-r5) side —
# `SplitPromptCompiler`'s existing per-chapter v3 ctor knobs (Tasks 3-4). Dialogue and
# final have no vocabulary variant, so neither table touches those two roles.
_R5_CHAPTER_ASSESSOR_PROMPT_VERSIONS_V2 = {
    "FIRST_MEETING_CAFE": R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2,
    "FIRST_DATE_MUSICAL": R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    "SOME_DATE_YAJANG": R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
}
# writer-lineage counterpart (Task W3, 2026-08-12): `--writer-register v2` swaps in the
# spoken-register writer body (writer-spoken-register-username design, Task W1) for the
# candidate arm's DIALOGUE/FINAL_DIALOGUE roles only — ASSESSOR has no writer_register
# variant, so this table (unlike the one above) never touches that role. Disjoint from
# `_R5_CHAPTER_ASSESSOR_PROMPT_VERSIONS_V2`: a run can select v3 assessor vocabulary and
# v2 writer register independently, or either alone.
_R5_CHAPTER_WRITER_PROMPT_VERSIONS_V2 = {
    "FIRST_MEETING_CAFE": {
        "DIALOGUE": R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION_V2,
        "FINAL_DIALOGUE": R5_FIRST_MEETING_FINAL_PROMPT_VERSION_V2,
    },
    "FIRST_DATE_MUSICAL": {
        "DIALOGUE": R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2,
        "FINAL_DIALOGUE": R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2,
    },
    "SOME_DATE_YAJANG": {
        "DIALOGUE": R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2,
        "FINAL_DIALOGUE": R5_SOME_DATE_FINAL_PROMPT_VERSION_V2,
    },
}


def _han_chapter_content(project_root: Path, chapter_id: str):
    source = FileContentSource(project_root / "data")
    return donor_chapter(source, chapter_id)


def _split_compiler_for(
    project_root: Path, chapter_id: str, **kwargs
) -> LegacySplitPromptCompiler:
    legacy_bundle_revisions = {
        "FIRST_MEETING_CAFE": "first-meeting-generic-r5-v7",
        "FIRST_DATE_MUSICAL": "first-date-musical-r5-v6",
        "SOME_DATE_YAJANG": "some-date-yajang-r5-v6",
    }
    source = FileContentSource(project_root / "data")
    content = _han_chapter_content(project_root, chapter_id)
    return compiler_for_bundle_legacy(
        content.prompt_bundle,
        content.prompt_frame,
        legacy_dialogue_bundle=resolve_split_prompt_bundle(
            source, legacy_bundle_revisions[chapter_id]
        ),
        legacy_dialogue_frame=resolve_prompt_frame(source, "split-frame-r5-v7"),
        chapter_definition=content.definition,
        **kwargs,
    )


# chapter_id -> (LegacySplitPromptCompiler ctor kwarg that selects this chapter's
# legacy assessor body, that kwarg's own vocabulary-independent default, the version
# string --assessor-vocabulary v3 resolves to on the baseline arm, and the argparse
# attribute carrying the operator's explicit choice for that kwarg — `None` where the
# live command exposes no such flag at all, which is `run-some-date-live` today).
_BASELINE_ASSESSOR_VERSION_PLAN: dict[str, tuple[str, str, str, str | None]] = {
    "FIRST_MEETING_CAFE": (
        "assessor_prompt_version",
        DEFAULT_ASSESSOR_PROMPT_VERSION,
        ASSESSOR_PROMPT_VERSION_V3,
        "assessor_prompt_version",
    ),
    "FIRST_DATE_MUSICAL": (
        "first_date_assessor_prompt_version",
        DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
        "assessor_prompt_version",
    ),
    "SOME_DATE_YAJANG": (
        "some_date_assessor_prompt_version",
        SOME_DATE_ASSESSOR_PROMPT_VERSION,
        SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
        None,
    ),
}


@dataclass(frozen=True, slots=True)
class _AssessorVocabularyPlan:
    """One resolution of --assessor-vocabulary, shared by display and execution.

    `_resolve_assessor_vocabulary` is the single place that turns
    `(args, chapter_id, arm_context)` into "what does the compiler get / what
    validates the assessor's output / what does the relationship engine use / what
    should the dry-run summary show" for one live-command invocation. Every consumer
    reads its answer from here instead of re-deriving it, so the four cannot drift
    apart — the bug this type exists to make structurally impossible was exactly that:
    dry-run display and the --execute pipeline computed the baseline+v3 assessor
    version independently and disagreed.
    """

    vocabulary: str
    display_assessor_version: str
    compiler_kwargs: dict[str, str]
    assessment_validator: TurnAssessmentValidator | None
    relationship_rules: RelationshipRuleSet | None


def _resolve_assessor_vocabulary(
    args: argparse.Namespace,
    *,
    chapter_id: str,
    arm_context: EvaluationArmRuntimeContext | None,
) -> _AssessorVocabularyPlan:
    """Resolve --assessor-vocabulary once for this arm.

    v3 always pairs `RelationshipRuleSet.v2()` into both the assessment validator and
    the relationship engine — arm-independently, gated on `vocabulary == "v3"` alone.
    Which reason codes an assessor can emit depends on which assessor body it was
    compiled against, not on whether that body came from the r5/modular compile path
    (candidate) or the legacy one (baseline), so the engine/validator pairing must not
    be conditioned on `arm_context is not None`.

    What *does* differ by arm is how the v3 body itself gets selected: the candidate's
    `SplitPromptCompiler(assessor_vocabulary=...)` knob routes through the modular
    path (active because `r5_context` is set, so the legacy per-chapter kwargs below
    are simply never read — an explicit --assessor-prompt-version therefore has no
    effect there and is rejected rather than silently dropped); the baseline's legacy
    path reads this chapter's own per-chapter ctor knob instead (Tasks 3-4), so this
    function resolves that kwarg here and rejects a conflicting explicit
    --assessor-prompt-version in *either* direction — vocabulary=v3 paired with an
    explicit non-v3 value, or vocabulary=v2 (the default) paired with an explicit
    v3-family value — rather than silently overriding or silently pairing a
    13-code v3 assessor body with the 8-code default validator/rules.
    """

    vocabulary = getattr(args, "assessor_vocabulary", "v2")
    relationship_rules = RelationshipRuleSet.v2() if vocabulary == "v3" else None
    assessment_validator = (
        TurnAssessmentValidator(relationship_rules) if relationship_rules is not None else None
    )
    kwarg_name, default_value, v3_value, args_attr = _BASELINE_ASSESSOR_VERSION_PLAN[chapter_id]
    if arm_context is not None:
        # Finding B (2026-08-11 review): the candidate's assessor version comes from
        # --assessor-vocabulary alone (the modular compile path never reads this
        # per-chapter kwarg at all), so an explicit --assessor-prompt-version can only
        # ever be a no-op there. Reject it instead of silently discarding an operator's
        # explicit choice.
        if args_attr is not None:
            explicit_value = getattr(args, args_attr, default_value)
            if explicit_value != default_value:
                raise ValueError(
                    f"--assessor-prompt-version={explicit_value!r} has no effect on "
                    f"the candidate arm for {chapter_id} — the candidate's assessor "
                    "body is selected by --assessor-vocabulary alone; drop "
                    "--assessor-prompt-version or switch to --arm baseline"
                )
        return _AssessorVocabularyPlan(
            vocabulary=vocabulary,
            display_assessor_version=dict(arm_context.prompt_versions)["ASSESSOR"],
            compiler_kwargs={"assessor_vocabulary": vocabulary},
            assessment_validator=assessment_validator,
            relationship_rules=relationship_rules,
        )
    explicit_value = getattr(args, args_attr, default_value) if args_attr else default_value
    if vocabulary == "v3":
        if explicit_value not in (default_value, v3_value):
            raise ValueError(
                f"--assessor-prompt-version={explicit_value!r} conflicts with "
                f"--assessor-vocabulary v3 for {chapter_id} (expected {v3_value!r} or "
                f"the default {default_value!r} — pass a matching "
                "--assessor-prompt-version or drop --assessor-vocabulary v3)"
            )
        resolved_value = v3_value
    elif explicit_value == v3_value:
        # Finding A (2026-08-11 review), the reverse-direction hole: an explicit
        # v3-family --assessor-prompt-version with --assessor-vocabulary left at the
        # v2 default would compile the 13-code VOCAB_V2 schema/body while pairing it
        # with the 8-code default validator/rules — any new-code assessment gets
        # rejected, repaired, and can abort. Only reachable on this branch, because the
        # compiler ctor now accepts v3-family strings at all (Tasks 3-4).
        raise ValueError(
            f"--assessor-prompt-version={explicit_value!r} conflicts with "
            f"--assessor-vocabulary {vocabulary!r} for {chapter_id} (that prompt "
            "version is the v3-vocabulary assessor body — pass --assessor-vocabulary "
            "v3 so the validator and relationship engine pair with it, or choose a "
            "v2-vocabulary --assessor-prompt-version)"
        )
    else:
        resolved_value = explicit_value
    return _AssessorVocabularyPlan(
        vocabulary=vocabulary,
        display_assessor_version=resolved_value,
        compiler_kwargs={"assessor_vocabulary": vocabulary, kwarg_name: resolved_value},
        assessment_validator=assessment_validator,
        relationship_rules=relationship_rules,
    )


def _resolve_writer_register(args: argparse.Namespace) -> str:
    """Resolve --writer-register once — the writer-lineage counterpart to
    `_resolve_assessor_vocabulary`, kept as its own minimal function rather than a
    field folded into `_AssessorVocabularyPlan` because the two knobs are genuinely
    independent axes (writer-spoken-register-username design spec vs
    assessor-v3-reason-axis-rebalance design spec) with no shared branching: only the
    r5/modular compile path (`_compile_modular_dialogue`/`_compile_modular_final_dialogue`
    in domain/prompting/split.py) ever reads `SplitPromptCompiler`'s `writer_register`
    ctor kwarg.

    Unlike assessor vocabulary, writer register has no baseline-arm legacy body at
    all — Task W1 deliberately left the legacy (non-r5) dialogue/final compile
    branches and `render_author_frame` untouched, so `writer_register="v2"` would be
    a *silent* no-op on the baseline arm (always the legacy r4 persona), not a
    harmless one: dry-run/provenance would claim "v2" while the compiled wire stayed
    v1 byte-for-byte. Task W3 requirement 4 closes that the same way
    `_resolve_assessor_vocabulary`'s own reverse-direction guard (Finding A,
    2026-08-11 review) closed its class of bug — reject the combination outright,
    naming both flags, rather than silently keeping the v1 body under a v2 label.

    A single named function — not an inline `getattr` repeated at each call site —
    is what keeps dry-run display (`_chapter_arm_summary`) and `--execute`
    construction (every `_run_*_live`) reading the same value (and the same reject
    decision): the exact display/execution drift `_resolve_assessor_vocabulary`'s own
    docstring warns against re-introducing.
    """

    register = getattr(args, "writer_register", "v1")
    arm = getattr(args, "arm", "baseline")
    if register == "v2" and arm != "candidate":
        raise ValueError(
            f"--writer-register=v2 has no legacy body to pair with --arm {arm!r} — "
            "the non-r5 dialogue/final compile path never reads the writer register "
            "knob at all, so this combination would silently keep compiling the v1 "
            "wire while claiming v2; drop --writer-register or switch to --arm "
            "candidate"
        )
    return register


def _baseline_binding_resolve_kwargs(plan: _AssessorVocabularyPlan) -> dict[str, str]:
    """The kwargs `_chapter_prompt_bindings`'s baseline branch passes to
    `gateway.resolve_all(...)` / `gateway.sync_all(...)`.

    A/B-stage binding-wiring prerequisite (final review Important #1, parked in
    docs/superpowers/plans/2026-08-10-assessor-v3-reason-rebalance.md "계획 밖" #0):
    every baseline gateway (`LangfuseSplitPromptGateway`, `LangfuseFirstDatePromptGateway`,
    `LangfuseSomeDatePromptGateway`) accepts the same `assessor_prompt_version`
    keyword, so one plan-derived dict covers all three chapters uniformly — including
    ch3, whose `run-some-date-live` exposes no `--assessor-prompt-version` flag at all
    and previously passed `{}` unconditionally. Always deriving this from
    `plan.display_assessor_version` (never from raw `args.assessor_prompt_version`)
    means the managed-prompt binding `_chapter_prompt_bindings` fetches can only ever
    be the same version `SplitPromptCompiler` just compiled locally — otherwise
    `verify_assessment` rejects the mismatch with "managed and local prompt versions
    differ" before a single provider call is made.
    """

    return {"assessor_prompt_version": plan.display_assessor_version}


def _r5_chapter_arm_context(
    *,
    project_root: Path,
    chapter_id: str,
    model_config_versions: tuple[tuple[str, str], ...],
    assessor_vocabulary: str = "v2",
    writer_register: str = "v1",
) -> EvaluationArmRuntimeContext:
    """Build the controlled per-chapter r5 arm with memory pinned off.

    Every chapter is evaluated standalone here, so carryover is not merely absent —
    `NO_CARRYOVER_EVALUATION_POLICY` makes a prior archive an error. That keeps the
    single variable under test the prompt structure, not the memory.
    """

    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        "han-seoyun-musical-r6"
    )
    profile = LocalRelationshipProfileRegistry(
        project_root / "data" / "relationship_profiles"
    ).resolve(_R5_CHAPTER_PROFILE_REVISIONS[chapter_id])
    generation_context = R5SplitGenerationContext(
        persona=persona,
        relationship_profile=profile,
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )
    definitions = build_repository_modular_prompt_definitions(
        project_root=project_root,
        vocabulary=assessor_vocabulary,
        writer_register=writer_register,
    )
    versions_by_role = {
        definition.kind.value: definition.prompt_version
        for definition in definitions
        if definition.config["chapterId"] == chapter_id
    }
    expected_roles = {role for role, _ in model_config_versions}
    if set(versions_by_role) != expected_roles:
        raise ValueError("repository prompt definition coverage differs from evaluation roles")
    prompt_versions = tuple(
        (role, versions_by_role[role]) for role, _ in model_config_versions
    )
    return EvaluationArmRuntimeContext(
        arm="candidate",
        chapter_id=chapter_id,
        persona=persona,
        prompt_versions=prompt_versions,
        model_config_versions=model_config_versions,
        r5_generation_context=generation_context,
        assessor_vocabulary=assessor_vocabulary,
        writer_register=writer_register,
    )


def _chapter_arm_summary(
    args: argparse.Namespace,
    *,
    chapter_id: str,
    baseline_persona_revision: str,
    baseline_prompt_versions: dict[str, str],
    baseline_label: str,
) -> tuple[dict[str, object], EvaluationArmRuntimeContext | None]:
    """Return the dry-run/report fields plus the runtime override for this arm.

    Both branches delegate the vocabulary question to `_resolve_assessor_vocabulary` —
    the same function each `_run_*_live` calls again for its --execute pipeline — so
    this summary can never show a different assessor version than the one that
    actually gets compiled against. `writerRegister` mirrors that same discipline for
    `--writer-register` via `_resolve_writer_register`.
    """

    arm = getattr(args, "arm", "baseline")
    writer_register = _resolve_writer_register(args)
    if arm != "candidate":
        plan = _resolve_assessor_vocabulary(args, chapter_id=chapter_id, arm_context=None)
        prompt_versions = dict(baseline_prompt_versions)
        if plan.vocabulary == "v3":
            prompt_versions["ASSESSOR"] = plan.display_assessor_version
        return (
            {
                "experimentArm": "baseline",
                "personaRevision": baseline_persona_revision,
                "transcriptPolicyVersion": "legacy-relationship-canon-v1",
                "relationshipProfileRevision": None,
                "priorChapterTranscriptCount": 0,
                "promptVersions": prompt_versions,
                "promptLabel": baseline_label,
                "assessorVocabulary": plan.vocabulary,
                "writerRegister": writer_register,
            },
            None,
        )
    label = args.prompt_label
    if label in (DEFAULT_SPLIT_PROMPT_LABEL, DEFAULT_SOME_DATE_PROMPT_LABEL):
        # The r4 defaults cannot resolve r5 prompt names; use the candidate namespace
        # unless the operator named a label explicitly.
        label = DEFAULT_MODULAR_PROMPT_LABEL
    _assert_non_production_label(label, flag="--prompt-label")
    context = _r5_chapter_arm_context(
        project_root=repo_root(),
        chapter_id=chapter_id,
        model_config_versions=_CHAPTER_MODEL_CONFIG_VERSIONS[chapter_id],
        assessor_vocabulary=getattr(args, "assessor_vocabulary", "v2"),
        writer_register=writer_register,
    )
    assert context.r5_generation_context is not None
    plan = _resolve_assessor_vocabulary(args, chapter_id=chapter_id, arm_context=context)
    return (
        {
            "experimentArm": "candidate",
            "personaRevision": context.persona.revision,
            "transcriptPolicyVersion": NO_CARRYOVER_EVALUATION_POLICY,
            "relationshipProfileRevision": (
                context.r5_generation_context.relationship_profile.revision
            ),
            "priorChapterTranscriptCount": 0,
            "promptVersions": dict(context.prompt_versions),
            "promptLabel": label,
            "assessorVocabulary": plan.vocabulary,
            "writerRegister": writer_register,
        },
        context,
    )


def _r5_langfuse_gateway(project_root: Path) -> LangfuseEvaluationGateway:
    """Single entry point to credentials for every r5 command.

    Every remote edge goes through here, so a command that never calls it provably
    performs no dotenv load, no client construction, and no network I/O.
    """

    load_evaluation_env(project_root)
    return LangfuseEvaluationGateway.from_environment()


def _r5_prompt_definitions(
    args: argparse.Namespace,
    project_root: Path,
) -> tuple[dict[str, object], ...]:
    """Build the 12 new local definitions, rejecting bad labels before any client.

    `getattr(..., default)` for the vocabulary/writer-register flags below (req 4,
    A/B-stage binding-wiring park item; Task W3 requirement 2 for writer_register):
    `plan-r5-langfuse-evaluation` shares this function for its dry-run preview but
    exposes none of these three flags on its own subparser, so it must keep resolving
    every builder's byte-identical default rather than raising AttributeError.
    """

    baseline = build_repository_some_date_prompt_definitions(
        project_root=project_root,
        primary_label=args.baseline_label,
        assessor_prompt_version=getattr(
            args, "assessor_prompt_version", SOME_DATE_ASSESSOR_PROMPT_VERSION
        ),
    )
    candidate = build_repository_modular_prompt_definitions(
        project_root=project_root,
        primary_label=args.candidate_label,
        vocabulary=getattr(args, "assessor_vocabulary", "v2"),
        writer_register=getattr(args, "writer_register", "v1"),
    )
    return (
        *(
            _r5_planned_prompt(args.baseline_label, "managed-r4-ch3-mirror-v1", definition)
            for definition in baseline
        ),
        *(
            _r5_planned_prompt(args.candidate_label, "managed-r5-candidate-v1", definition)
            for definition in candidate
        ),
    )


def _r5_planned_prompt(label: str, binding_mode: str, definition) -> dict[str, object]:
    return {
        "label": label,
        "bindingMode": binding_mode,
        "chapterId": definition.config["chapterId"],
        "promptKind": definition.kind.value,
        "name": definition.name,
        "repositoryPromptVersion": definition.prompt_version,
        "templateDigest": definition.template_digest,
        "modelConfigVersion": definition.model_config_version,
    }


def _r5_arm_summary(arm, *, run_name: str, manifest_hash: str, label: str) -> dict[str, object]:
    return {
        "arm": arm.arm,
        "personaRevision": arm.persona_revision,
        "personaDigest": arm.persona_digest,
        "transcriptPolicyVersion": arm.transcript_policy_version,
        "manifestHash": manifest_hash,
        "managedPromptLabel": label,
        "promptBindingCount": len(arm.prompt_definitions),
        "relationshipProfileCount": len(arm.relationship_profiles),
        "runName": run_name,
    }


def _plan_r5_langfuse_evaluation(args: argparse.Namespace, project_root: Path) -> int:
    planned_prompts = _r5_prompt_definitions(args, project_root)
    journey = load_cross_chapter_journey(args.journey_dataset)
    arms = load_r5_experiment_arms(
        args.arms,
        project_root=project_root,
        journey_snapshot=journey,
    )
    mirror = build_journey_dataset_mirror(journey)
    labels = {"baseline": args.baseline_label, "candidate": args.candidate_label}
    plans = {
        arm: build_journey_experiment_plan(
            snapshot=journey,
            arms=arms,
            arm=arm,
            managed_prompt_label=labels[arm],
        )
        for arm in ("baseline", "candidate")
    }
    budget = cross_chapter_provider_call_budget(journey, arm_count=len(plans))
    output = args.output or (
        project_root / "evaluation-runs" / f"{arms.manifest_id}-v{arms.version}"
    )
    print(
        json.dumps(
            {
                "runStatus": "DRY_RUN",
                "readinessStatus": "READY_LOCAL",
                "executionAuthorized": False,
                "remoteAccessAttempted": False,
                "candidateId": arms.candidate_id,
                "journeyDataset": {
                    "datasetId": journey.manifest.dataset_id,
                    "version": journey.manifest.version,
                    "status": journey.manifest.status,
                    "manifestHash": journey.manifest_hash,
                    "sourceDatasets": [
                        {
                            "chapterId": source.chapter_id,
                            "datasetId": source.dataset_id,
                            "version": source.version,
                            "manifestHash": source.manifest_hash,
                        }
                        for source in journey.manifest.source_datasets
                    ],
                },
                "journeyCount": len(journey.journeys),
                "journeyIds": [item.journey_id for item in journey.journeys],
                "armCount": len(plans),
                "arms": {
                    name: _r5_arm_summary(
                        getattr(arms, name),
                        run_name=plans[name].run_name,
                        manifest_hash=arms.manifest_hash,
                        label=labels[name],
                    )
                    for name in plans
                },
                "promptBindingCount": sum(
                    len(getattr(arms, name).prompt_definitions) for name in plans
                ),
                "newPromptDefinitionCount": len(planned_prompts),
                "plannedPromptNames": [prompt["name"] for prompt in planned_prompts],
                "plannedPrompts": list(planned_prompts),
                "plannedDatasetName": mirror.dataset_name,
                "plannedDatasetItemCount": len(mirror.items),
                "plannedExperimentName": plans["candidate"].experiment_name,
                "plannedRunNames": {name: plans[name].run_name for name in plans},
                "callBudgetByRole": {
                    "dialogue": budget.normal_dialogue,
                    "assessor": budget.assessment,
                    "finalDialogue": budget.final_dialogue,
                },
                "totalCallBudget": budget.base_provider_calls,
                "maximumProviderCallsWithRepair": (budget.maximum_provider_calls_with_repair),
                # Phase 2 never syncs or executes; Phase 3 read-back fills these in.
                "remotePromptVersions": None,
                "remoteDatasetRunId": None,
                "remoteDatasetRunUrl": None,
                "remoteLinkVerified": False,
                "artifactOutput": str(output),
                "nextGate": "APPROVE_REMOTE_SYNC",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _sync_r5_langfuse_prompts(args: argparse.Namespace, project_root: Path) -> int:
    planned_prompts = _r5_prompt_definitions(args, project_root)
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "remoteAccessAttempted": False,
                    "newPromptDefinitionCount": len(planned_prompts),
                    "prompts": list(planned_prompts),
                    "nextAction": (
                        "Add --execute after approving the 12 new non-production "
                        "managed prompt definitions."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    client = _r5_langfuse_gateway(project_root).client
    results = (
        *LangfuseSomeDatePromptGateway(client).sync_all(
            project_root=project_root,
            label=args.baseline_label,
            assessor_prompt_version=args.assessor_prompt_version,
        ),
        *LangfuseModularPromptGateway(client).sync_all(
            project_root=project_root,
            label=args.candidate_label,
            vocabulary=args.assessor_vocabulary,
            writer_register=args.writer_register,
        ),
    )
    print(
        json.dumps(
            {
                "runStatus": "COMPLETED",
                "baselineLabel": args.baseline_label,
                "candidateLabel": args.candidate_label,
                "prompts": [result.as_dict() for result in results],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _sync_r5_journey_dataset(args: argparse.Namespace, project_root: Path) -> int:
    journey = load_cross_chapter_journey(args.journey_dataset)
    mirror = build_journey_dataset_mirror(journey)
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "remoteAccessAttempted": False,
                    "datasetName": mirror.dataset_name,
                    "itemCount": len(mirror.items),
                    "manifestHash": mirror.manifest_hash,
                    "journeyIds": [item.journey_id for item in journey.journeys],
                    "nextAction": (
                        "Add --execute after approving the hosted journey dataset mirror."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    gateway = _r5_langfuse_gateway(project_root)
    result = R5JourneyDatasetGateway(gateway.client).sync(mirror)
    print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
    return 0


def _sync_live_play_reference_dataset(args: argparse.Namespace, project_root: Path) -> int:
    """Preserved live-play run dumps -> a Langfuse REFERENCE dataset (never Golden).

    Building the mirror is local file I/O only (`build_reference_mirror` reads
    `--source-dir`/run_*.json); a dry run stops there and never loads dotenv or
    constructs a client. `--execute` is the only branch that touches the network.
    """

    mirror = build_reference_mirror(args.source_dir, args.dataset_name)
    if not args.execute:
        print(
            json.dumps(
                build_reference_dry_run_plan(mirror),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    load_evaluation_env(project_root)
    langfuse = LangfuseEvaluationGateway.from_environment()
    result = LangfuseLivePlayReferenceGateway(langfuse.client).sync(mirror)
    print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
    return 0


def _r5_attempt_runtime_factory(
    *,
    project_root: Path,
    client: Any,
    experiment_arm,
    candidate_label: str,
    baseline_label: str,
    baseline_existing_label: str,
):
    """Bind managed prompts and provider clients for one experiment arm.

    Prompt resolution lives here rather than at command start so the experiment
    command reaches Langfuse only after an authorized `--execute`, and so local tests
    can substitute a deterministic factory without any prompt or provider edge.
    """

    bindings = build_arm_prompt_binding_index(
        baseline_first_meeting=LangfuseSplitPromptGateway(client).resolve_all(
            project_root=project_root,
            label=baseline_existing_label,
        ),
        baseline_first_date=LangfuseFirstDatePromptGateway(client).resolve_all(
            project_root=project_root,
            label=baseline_existing_label,
        ),
        baseline_some_date=LangfuseSomeDatePromptGateway(client).resolve_all(
            project_root=project_root,
            label=baseline_label,
        ),
        candidate=LangfuseModularPromptGateway(client).resolve_all(
            project_root=project_root,
            label=candidate_label,
        ),
    )
    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    model_configs = {
        pin.prompt_kind: model_registry.resolve(pin.version) for pin in experiment_arm.model_configs
    }
    api_keys: dict[SplitPromptKind, str] = {}
    for kind, config in model_configs.items():
        api_key = os.environ.get(config.api_key_env)
        if not api_key:
            raise ValueError(f"{config.api_key_env} is required for the r5 journey experiment")
        api_keys[kind] = api_key
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        experiment_arm.persona_revision
    )
    profiles = LocalRelationshipProfileRegistry(project_root / "data" / "relationship_profiles")
    contracts = {
        contract.chapter_key: contract
        for contract in (
            first_meeting_contract(),
            first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
            some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
        )
    }

    def factory(request) -> AttemptRuntime:
        chapter_id = request.chapter.chapter_id
        chapter_bindings = {
            kind: bindings[ArmPromptKey(request.arm, chapter_id, kind)] for kind in SplitPromptKind
        }
        clients = {
            kind: build_author_client(
                config=model_configs[kind],
                api_key=api_keys[kind],
                langfuse_tracing=True,
                langfuse_prompt=chapter_bindings[kind].prompt_client,
            )
            for kind in SplitPromptKind
        }
        r5_context = None
        if request.arm == "candidate":
            profile_pin = next(
                pin for pin in experiment_arm.relationship_profiles if pin.chapter_id == chapter_id
            )
            r5_context = R5SplitGenerationContext(
                persona=persona,
                relationship_profile=profiles.resolve(profile_pin.revision),
                required_predecessors=tuple(
                    archive.chapter_uid for archive in request.prior_chapter_transcripts
                ),
            )
        contract = contracts[chapter_id]
        return AttemptRuntime(
            pipeline=ChapterModelPipeline(
                dialogue_client=clients[SplitPromptKind.DIALOGUE],
                assessor_client=clients[SplitPromptKind.ASSESSOR],
                final_dialogue_client=clients[SplitPromptKind.FINAL_DIALOGUE],
                contract=contract,
                assets=load_chapter_assets(chapter_id),
                prompt_compiler=_split_compiler_for(project_root, chapter_id),
                r5_context=r5_context,
                dialogue_prompt_verifier=chapter_bindings[SplitPromptKind.DIALOGUE],
                assessment_prompt_verifier=chapter_bindings[SplitPromptKind.ASSESSOR],
                final_dialogue_prompt_verifier=(chapter_bindings[SplitPromptKind.FINAL_DIALOGUE]),
            ),
            arm_runtime_context=EvaluationArmRuntimeContext(
                arm=request.arm,
                chapter_id=chapter_id,
                persona=persona,
                prompt_versions=tuple(
                    (pin.prompt_kind.value, pin.prompt_version)
                    for pin in experiment_arm.prompt_definitions
                    if pin.chapter_id == chapter_id
                ),
                model_config_versions=tuple(
                    (pin.prompt_kind.value, pin.version) for pin in experiment_arm.model_configs
                ),
                r5_generation_context=r5_context,
                prior_chapter_transcripts=(
                    request.prior_chapter_transcripts if r5_context is not None else ()
                ),
            ),
        )

    return factory


def _assert_non_production_label(label: str, *, flag: str) -> None:
    if not label.strip() or label.strip() == "production":
        raise ValueError(f"{flag} requires a non-production label")


def _run_r5_journey_experiment(args: argparse.Namespace, project_root: Path) -> int:
    # Validate every label the run will touch — including the read-only selector for the
    # pre-existing r4 Ch1/Ch2 bindings — before anything can construct a client.
    _r5_prompt_definitions(args, project_root)
    _assert_non_production_label(args.baseline_existing_label, flag="--baseline-existing-label")
    journey = load_cross_chapter_journey(args.journey_dataset)
    arms = load_r5_experiment_arms(
        args.arms,
        project_root=project_root,
        journey_snapshot=journey,
    )
    experiment_arm = getattr(arms, args.arm)
    mirror = build_journey_dataset_mirror(journey)
    plan = build_journey_experiment_plan(
        snapshot=journey,
        arms=arms,
        arm=args.arm,
        managed_prompt_label=(
            args.candidate_label if args.arm == "candidate" else args.baseline_label
        ),
    )
    journey_ids = tuple(dict.fromkeys(args.journey_id)) or None
    selected = list(journey_ids) if journey_ids else [item.journey_id for item in journey.journeys]
    output = args.output or project_root / "evaluation-runs" / plan.run_name
    # Scope the budget to the selection: a one-journey smoke must not be approved
    # against the whole suite's number.
    budget = cross_chapter_provider_call_budget(
        journey,
        arm_count=1,
        journey_ids=journey_ids,
    )
    if not args.execute:
        print(
            json.dumps(
                {
                    **plan.as_dict(),
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "remoteAccessAttempted": False,
                    "journeyIds": selected,
                    "journeyCount": len(selected),
                    "callBudgetByRole": {
                        "dialogue": budget.normal_dialogue,
                        "assessor": budget.assessment,
                        "finalDialogue": budget.final_dialogue,
                    },
                    "totalCallBudget": budget.base_provider_calls,
                    "maximumProviderCallsWithRepair": (budget.maximum_provider_calls_with_repair),
                    "artifactOutput": str(output),
                    "nextAction": (
                        "Sync the prompts and the journey dataset first, then add "
                        "--execute to authorize this arm."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    gateway = _r5_langfuse_gateway(project_root)
    factory = _r5_attempt_runtime_factory(
        project_root=project_root,
        client=gateway.client,
        experiment_arm=experiment_arm,
        candidate_label=args.candidate_label,
        baseline_label=args.baseline_label,
        baseline_existing_label=args.baseline_existing_label,
    )

    def task(*, item, **_kwargs) -> dict[str, Any]:
        outcome = CrossChapterLiveEvaluationRunner(
            project_root=project_root,
            snapshot=journey,
            experiment_arm=experiment_arm,
            attempt_runtime_factory=factory,
            output_directory=output,
        ).run(item.metadata["journeyId"])
        return build_journey_task_output(
            outcome=outcome,
            experiment_arm=experiment_arm,
            output_root=output,
        )

    result = run_journey_experiment(
        gateway=gateway,
        mirror=mirror,
        plan=plan,
        task=task,
        journey_ids=journey_ids,
    )
    # `result` is the langfuse SDK's ExperimentResult (langfuse 4.14.2,
    # langfuse/experiment.py). Its `item_results` only contains items whose task
    # completed without raising — a failed item's task exception is caught by the
    # SDK's own asyncio.gather(..., return_exceptions=True) and the item is dropped
    # silently (langfuse/_client/client.py Langfuse._run_experiment_async), so a
    # failure never stops the loop and never shows up as an exception here. Read
    # completion back from the item count instead of assuming success.
    item_success_count = len(result.item_results)
    item_failed_count = len(selected) - item_success_count
    print(
        json.dumps(
            {
                "runStatus": ("COMPLETED" if item_failed_count == 0 else "COMPLETED_WITH_ERRORS"),
                "experimentArm": plan.arm,
                "experimentName": plan.experiment_name,
                "runName": plan.run_name,
                "datasetName": plan.dataset_name,
                "journeyIds": selected,
                "journeyCount": len(selected),
                "itemSuccessCount": item_success_count,
                "itemFailedCount": item_failed_count,
                "artifactOutput": str(output),
                # Direct attribute access, not getattr(..., None): ExperimentResult
                # always carries these two fields (default None), and a defensive
                # getattr only hides a test double or future SDK shape drift instead
                # of failing loudly.
                "remoteDatasetRunId": result.dataset_run_id,
                "remoteDatasetRunUrl": result.dataset_run_url,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if item_failed_count == 0 else 1


def _chapter_prompt_bindings(
    *,
    project_root: Path,
    chapter_id: str,
    arm_context: EvaluationArmRuntimeContext | None,
    label: str,
    baseline_gateway_factory,
    baseline_resolve_kwargs: dict[str, Any],
):
    """Resolve one chapter's three managed prompts for the selected arm."""

    if arm_context is None:
        gateway = baseline_gateway_factory()
        return gateway.client, gateway.resolve_all(
            project_root=project_root,
            label=label,
            **baseline_resolve_kwargs,
        )
    client = _r5_langfuse_gateway(project_root).client
    modular = LangfuseModularPromptGateway(client).resolve_all(
        project_root=project_root,
        label=label,
        carryover_policy=arm_context.r5_generation_context.carryover_policy
        if arm_context.r5_generation_context is not None
        else SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        # Req 2 (A/B-stage binding-wiring park item): Task 8 added this parameter so
        # candidate+v3 resolves the r5-v2 mirror bindings — without it, this call
        # always resolved vocabulary="v2" (the parameter's own default), silently
        # keeping candidate+v3 on the r5-v1 mirror regardless of --assessor-vocabulary.
        vocabulary=arm_context.assessor_vocabulary,
        # Task W3 requirement 1, same class of gap as the vocabulary parameter right
        # above: `LangfuseModularPromptGateway.resolve_all` has accepted
        # `writer_register` since Task W1's mirror commit, but nothing here passed it,
        # so candidate+`--writer-register v2` would silently resolve the r5-v1
        # (writer_register="v1" default) mirror bindings while the compiler compiled
        # the r5-v2 body locally — `verify_dialogue`/`verify_final_dialogue` would
        # reject that mismatch against a real managed prompt.
        writer_register=arm_context.writer_register,
    )
    return client, {
        kind: modular[ArmPromptKey("candidate", chapter_id, kind)] for kind in SplitPromptKind
    }


def _run_causal_challenge(args: argparse.Namespace, project_root: Path) -> int:
    snapshot = CausalChallengeDatasetLoader().load(args.dataset)
    scenarios = _selected_causal_challenge_scenarios(
        snapshot,
        family_ids=tuple(args.family_id),
        scenario_ids=tuple(args.scenario_id),
    )
    if args.repetitions < 1:
        raise ValueError("--repetitions must be positive")
    if args.allow_mutable_model_alias and (
        snapshot.manifest.status != "DRAFT_EVALUATION_CANDIDATE"
        or any(scenario.split.value != "DEV" for scenario in scenarios)
    ):
        raise ValueError("--allow-mutable-model-alias is restricted to DRAFT DEV evaluation")
    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    judge_config = model_registry.resolve(args.judge_model_config)
    runtime_configs = {
        version: model_registry.resolve(version)
        for scenario in scenarios
        for _, version in snapshot.runtime_pin_for(scenario.chapter_id).model_config_versions
    }
    output = args.output or (
        project_root
        / "evaluation-runs"
        / f"causal-challenge-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
    )
    budgets = [causal_challenge_provider_call_budget(scenario) for scenario in scenarios]
    route_mismatches = [
        {
            "scenarioId": scenario.scenario_id,
            **diagnostic.as_dict(),
        }
        for scenario in scenarios
        for diagnostic in diagnose_causal_challenge_routes(scenario)
        if not diagnostic.matches
    ]
    plan = {
        "runStatus": "DRY_RUN" if not args.execute else "AUTHORIZED",
        "executionAuthorized": bool(args.execute),
        "datasetId": snapshot.manifest.dataset_id,
        "datasetVersion": snapshot.manifest.version,
        "manifestHash": snapshot.manifest_hash,
        "familyIds": sorted({scenario.family_id for scenario in scenarios}),
        "scenarioIds": [scenario.scenario_id for scenario in scenarios],
        "scenarioCount": len(scenarios),
        "repetitions": args.repetitions,
        "requiredRepetitions": list(snapshot.manifest.required_repetitions),
        "generatorCallsPerRepetition": sum(budget.base_provider_calls for budget in budgets),
        "maximumGeneratorCallsWithRepairPerRepetition": sum(
            budget.maximum_provider_calls_with_repair for budget in budgets
        ),
        "judgeCallsPerRepetition": sum(len(scenario.turns) for scenario in scenarios),
        "maximumJudgeCallsWithRepairPerRepetition": 2
        * sum(len(scenario.turns) for scenario in scenarios),
        "judgeModel": {
            "configVersion": judge_config.config_version,
            "provider": judge_config.provider,
            "configuredModel": judge_config.model,
        },
        "generatorModels": {
            version: {
                "provider": config.provider,
                "configuredModel": config.model,
                "reasoningEffort": config.reasoning_effort,
                "maxOutputTokens": config.max_output_tokens,
            }
            for version, config in sorted(runtime_configs.items())
        },
        "productionRouterMismatchCount": len(route_mismatches),
        "productionRouterMismatches": route_mismatches,
        "langfuseEnabled": bool(args.langfuse),
        "mutableModelAliasAllowed": bool(args.allow_mutable_model_alias),
        "output": str(output),
    }
    if not args.execute:
        plan["nextAction"] = "Review the call budget, then add --execute."
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    load_evaluation_env(project_root)
    required_configs = (*runtime_configs.values(), judge_config)
    missing_env = sorted(
        {
            config.api_key_env
            for config in required_configs
            if not os.environ.get(config.api_key_env)
        }
    )
    if missing_env:
        raise ValueError(f"causal challenge provider credentials are missing: {missing_env}")
    judge_client = build_author_client(
        config=judge_config,
        api_key=os.environ[judge_config.api_key_env],
        langfuse_tracing=bool(args.langfuse),
    )

    def pipeline_factory(scenario, arm_context):
        versions = dict(arm_context.model_config_versions)
        configs = {role: model_registry.resolve(version) for role, version in versions.items()}
        clients = {
            role: build_author_client(
                config=config,
                api_key=os.environ[config.api_key_env],
                langfuse_tracing=bool(args.langfuse),
            )
            for role, config in configs.items()
        }
        contract = {
            "FIRST_MEETING_CAFE": first_meeting_contract,
            "FIRST_DATE_MUSICAL": first_date_contract,
            "SOME_DATE_YAJANG": some_date_contract,
        }[scenario.chapter_id]()
        return ChapterModelPipeline(
            dialogue_client=clients["DIALOGUE"],
            assessor_client=clients["ASSESSOR"],
            final_dialogue_client=clients["FINAL_DIALOGUE"],
            contract=contract,
            assets=load_chapter_assets(
                scenario.chapter_id,
                directory=project_root / "data" / "chapters",
            ),
            r5_context=arm_context.r5_generation_context,
            prompt_compiler=_split_compiler_for(
                project_root,
                scenario.chapter_id,
                assessor_model_config_version=versions["ASSESSOR"],
            ),
        )

    if args.langfuse:
        return _execute_causal_challenge_with_langfuse(
            snapshot=snapshot,
            scenarios=scenarios,
            project_root=project_root,
            output=output,
            pipeline_factory=pipeline_factory,
            judge_client=judge_client,
            judge_config=judge_config,
            repetitions=tuple(range(1, args.repetitions + 1)),
            allow_mutable_model_alias=bool(args.allow_mutable_model_alias),
        )

    execution = execute_causal_challenge_suite(
        snapshot=snapshot,
        project_root=project_root,
        output_directory=output,
        pipeline_factory=pipeline_factory,
        judge_client=judge_client,
        judge_model_config_version=judge_config.config_version,
        judge_model_config_digest=judge_config.source_digest,
        repetitions=tuple(range(1, args.repetitions + 1)),
        scenario_ids=tuple(scenario.scenario_id for scenario in scenarios),
        allow_mutable_model_alias=bool(args.allow_mutable_model_alias),
    )
    print(
        json.dumps(
            {
                **execution.report.as_dict(),
                "runStatus": "COMPLETED",
                "outputDirectory": str(execution.output_directory),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if execution.report.status.value == "PASS" else 1


def _execute_causal_challenge_with_langfuse(
    *,
    snapshot,
    scenarios,
    project_root: Path,
    output: Path,
    pipeline_factory,
    judge_client,
    judge_config,
    repetitions: tuple[int, ...],
    allow_mutable_model_alias: bool,
) -> int:
    """Run the exact local evaluator inside hosted Langfuse Dataset item traces."""

    if output.exists():
        raise ValueError(f"causal challenge output already exists: {output}")
    gateway = LangfuseEvaluationGateway.from_environment()
    mirror = build_causal_challenge_dataset_mirror(snapshot)
    sync = CausalChallengeLangfuseGateway(gateway.client).sync(mirror)
    output.mkdir(parents=True, exist_ok=False)
    selected_ids = tuple(scenario.scenario_id for scenario in scenarios)
    all_results = []
    remote_runs: list[dict[str, object]] = []
    remote_items: list[dict[str, object]] = []
    run_prefix = (
        f"causal-challenge-{snapshot.manifest.version.replace('.', '-')}-"
        f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
    )

    for repetition in repetitions:
        run_name = f"{run_prefix}-r{repetition:02d}"

        def task_sync(item, *, _repetition: int) -> dict[str, object]:
            metadata = item.metadata if isinstance(item.metadata, dict) else {}
            scenario_id = metadata.get("scenarioId")
            if not isinstance(scenario_id, str) or scenario_id not in selected_ids:
                raise CausalChallengeLangfuseError(
                    "Langfuse item has no selected repository scenario identity"
                )
            item_output = output / "items" / f"repetition-{_repetition:02d}" / scenario_id
            execution = execute_causal_challenge_suite(
                snapshot=snapshot,
                project_root=project_root,
                output_directory=item_output,
                pipeline_factory=pipeline_factory,
                judge_client=judge_client,
                judge_model_config_version=judge_config.config_version,
                judge_model_config_digest=judge_config.source_digest,
                repetitions=(_repetition,),
                scenario_ids=(scenario_id,),
                require_complete_families=False,
                allow_mutable_model_alias=allow_mutable_model_alias,
            )
            if len(execution.results) != 1 or len(execution.report.scenario_evaluations) != 1:
                raise CausalChallengeLangfuseError(
                    "one Langfuse item did not produce exactly one bound scenario result"
                )
            result = execution.results[0]
            evaluation = execution.report.scenario_evaluations[0]
            all_results.append(result)
            execution_manifest = item_output / "execution-manifest.json"
            payload: dict[str, object] = {
                "schemaVersion": CAUSAL_CHALLENGE_TASK_OUTPUT_SCHEMA_VERSION,
                "scenarioId": scenario_id,
                "repetition": _repetition,
                "datasetManifestHash": snapshot.manifest_hash,
                "scenarioEvaluation": evaluation.as_dict(),
                "hasDeterministicFailure": evaluation.has_deterministic_failure,
                "hasJudgeFailure": evaluation.has_judge_failure,
                "localArtifactDirectory": str(item_output.relative_to(output)),
                "localExecutionManifestDigest": hashlib.sha256(
                    execution_manifest.read_bytes()
                ).hexdigest(),
                "judgeEvaluatorDigest": execution.judge_evaluator_digest,
                "judgeModelConfigDigest": execution.judge_model_config_digest,
                "completionModelPolicyDigest": execution.completion_model_policy_digest,
                "mutableConfiguredModelAliasAllowed": allow_mutable_model_alias,
            }
            return payload

        async def task(*, item, _repetition=repetition, **_kwargs) -> dict[str, object]:
            return await asyncio.to_thread(task_sync, item, _repetition=_repetition)

        experiment = run_causal_challenge_experiment(
            gateway=gateway,
            mirror=mirror,
            repetition=repetition,
            run_name=run_name,
            task=task,
            scenario_ids=selected_ids,
        )
        if len(experiment.item_results) != len(selected_ids):
            raise CausalChallengeLangfuseError(
                "Langfuse Dataset Run did not return every selected scenario; "
                f"repetition={repetition}, expected={len(selected_ids)}, "
                f"actual={len(experiment.item_results)}"
            )
        if not experiment.dataset_run_id or not experiment.dataset_run_url:
            raise CausalChallengeLangfuseError(
                "Langfuse hosted experiment returned no Dataset Run identity"
            )
        remote_runs.append(
            {
                "repetition": repetition,
                "runName": run_name,
                "datasetRunId": experiment.dataset_run_id,
                "datasetRunUrl": experiment.dataset_run_url,
            }
        )
        for item_result in experiment.item_results:
            item_output = item_result.output
            if not isinstance(item_output, dict):
                raise CausalChallengeLangfuseError(
                    "Langfuse experiment item returned no structured task output"
                )
            scenario_id = item_output.get("scenarioId")
            if not isinstance(scenario_id, str):
                raise CausalChallengeLangfuseError(
                    "Langfuse experiment output lost its scenario identity"
                )
            remote_items.append(
                {
                    "scenarioId": scenario_id,
                    "repetition": repetition,
                    "traceId": item_result.trace_id,
                    "datasetRunId": item_result.dataset_run_id,
                    "taskOutputDigest": task_output_digest(item_output),
                    "localArtifactDirectory": item_output["localArtifactDirectory"],
                    "localExecutionManifestDigest": item_output["localExecutionManifestDigest"],
                }
            )
        gateway.client.flush()
        _write_causal_langfuse_progress(
            output=output,
            sync=sync,
            remote_runs=remote_runs,
            remote_items=remote_items,
        )

    expected_count = len(selected_ids) * len(repetitions)
    if len(all_results) != expected_count or len(remote_items) != expected_count:
        raise CausalChallengeLangfuseError(
            "causal Langfuse execution coverage is incomplete; "
            f"expected={expected_count}, local={len(all_results)}, remote={len(remote_items)}"
        )
    report_snapshot = replace(snapshot, scenarios=tuple(scenarios))
    report = build_causal_challenge_report(
        report_snapshot,
        all_results,
        repetitions=repetitions,
    )
    report_path = output / "causal-challenge-report.json"
    report_path.write_text(
        json.dumps(report.as_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    langfuse_manifest = {
        "schemaVersion": "causal-challenge-langfuse-execution-manifest-v1",
        "dataset": sync.as_dict(),
        "datasetManifestHash": snapshot.manifest_hash,
        "selectedScenarioIds": list(selected_ids),
        "repetitions": list(repetitions),
        "mutableConfiguredModelAliasAllowed": allow_mutable_model_alias,
        "datasetRuns": remote_runs,
        "items": remote_items,
        "localReport": {
            "path": report_path.name,
            "digest": hashlib.sha256(report_path.read_bytes()).hexdigest(),
            "status": report.status.value,
        },
    }
    manifest_path = output / "langfuse-execution-manifest.json"
    manifest_path.write_text(
        json.dumps(langfuse_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    gateway.client.flush()
    print(
        json.dumps(
            {
                **report.as_dict(),
                "runStatus": "COMPLETED",
                "langfuseDataset": sync.as_dict(),
                "langfuseDatasetRuns": remote_runs,
                "langfuseTraceCount": len(remote_items),
                "outputDirectory": str(output),
                "langfuseManifest": str(manifest_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report.status.value == "PASS" else 1


def _write_causal_langfuse_progress(
    *,
    output: Path,
    sync,
    remote_runs: list[dict[str, object]],
    remote_items: list[dict[str, object]],
) -> None:
    (output / "langfuse-progress.json").write_text(
        json.dumps(
            {
                "schemaVersion": "causal-challenge-langfuse-progress-v1",
                "dataset": sync.as_dict(),
                "completedDatasetRuns": remote_runs,
                "completedItems": remote_items,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _selected_causal_challenge_scenarios(
    snapshot,
    *,
    family_ids: tuple[str, ...],
    scenario_ids: tuple[str, ...],
):
    if len(family_ids) != len(set(family_ids)) or len(scenario_ids) != len(set(scenario_ids)):
        raise ValueError("causal challenge selectors must be unique")
    family_map = snapshot.family_map()
    scenario_map = snapshot.scenario_map()
    if family_ids:
        unknown = sorted(set(family_ids) - set(family_map))
        if unknown:
            raise ValueError(f"unknown causal challenge families: {unknown}")
        scenarios = tuple(
            scenario for family_id in family_ids for scenario in family_map[family_id]
        )
    elif scenario_ids:
        unknown = sorted(set(scenario_ids) - set(scenario_map))
        if unknown:
            raise ValueError(f"unknown causal challenge scenarios: {unknown}")
        selected = set(scenario_ids)
        partial = sorted(
            family_id
            for family_id, members in family_map.items()
            if selected.intersection(item.scenario_id for item in members)
            and not {item.scenario_id for item in members} <= selected
        )
        if partial:
            raise ValueError(f"--scenario-id selection must include complete families: {partial}")
        scenarios = tuple(scenario_map[scenario_id] for scenario_id in scenario_ids)
    else:
        scenarios = snapshot.scenarios
    return tuple(sorted(scenarios, key=lambda item: item.scenario_id))


def _resolve_live_arm(args: argparse.Namespace, persona: object) -> argparse.Namespace:
    """Resolve an omitted live-evaluation arm from the dataset persona generation."""

    values = vars(args).copy()
    if values.get("arm") is None:
        values["arm"] = "candidate" if isinstance(persona, PersonaSpecV5) else "baseline"
    return argparse.Namespace(**values)


def _run_some_date_live(args: argparse.Namespace, snapshot) -> int:
    project_root = repo_root()
    scenario = snapshot.scenario_map().get(args.scenario_id)
    if scenario is None:
        raise ValueError(f"unknown some-date Golden scenario: {args.scenario_id}")
    run_id = args.run_id or _new_chapter_run_id().replace("chapter", "some-date", 1)
    output = args.output or project_root / "evaluation-runs" / run_id
    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    model_configs = {
        role: model_registry.resolve(version)
        for role, version in _CHAPTER_MODEL_CONFIG_VERSIONS["SOME_DATE_YAJANG"]
    }
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        snapshot.manifest.persona_revision
    )
    args = _resolve_live_arm(args, persona)
    budget = some_date_provider_call_budget(scenario)
    arm_summary, arm_context = _chapter_arm_summary(
        args,
        chapter_id="SOME_DATE_YAJANG",
        baseline_persona_revision=persona.revision,
        baseline_prompt_versions=dict(SOME_DATE_PROMPT_VERSIONS),
        baseline_label=args.prompt_label,
    )
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "runId": run_id,
                    "datasetId": snapshot.manifest.dataset_id,
                    "datasetVersion": snapshot.manifest.version,
                    "manifestHash": snapshot.manifest_hash,
                    "chapterId": snapshot.manifest.chapter_id,
                    "scenarioId": scenario.scenario_id,
                    "expectedOutcome": scenario.expectation.outcome.value,
                    "terminalTurn": scenario.expectation.terminal_turn,
                    "callBudget": budget.as_dict(),
                    **arm_summary,
                    "models": {
                        role: {
                            "configVersion": config.config_version,
                            "provider": config.provider,
                            "configuredModel": config.model,
                            "reasoningEffort": config.reasoning_effort,
                            "maxOutputTokens": config.max_output_tokens,
                        }
                        for role, config in model_configs.items()
                    },
                    "assessmentExecution": "ASYNC_ONE_TURN_LAG_WITH_FINAL_BARRIER",
                    "tracePlan": "ONE_TRACE_PER_USER_TURN_SHARED_SESSION",
                    "output": str(output),
                    "nextAction": ("Add --execute after reviewing the role-specific call budget."),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    load_evaluation_env(project_root)
    for config in model_configs.values():
        if not os.environ.get(config.api_key_env):
            raise ValueError(f"{config.api_key_env} is required for some-date live evaluation")
    # Computed once, before binding resolution, so both the managed-prompt binding
    # fetch below and the compiler/validator/rules construction read the same answer
    # (req 1/single source of truth — see `_baseline_binding_resolve_kwargs`).
    plan = _resolve_assessor_vocabulary(
        args, chapter_id="SOME_DATE_YAJANG", arm_context=arm_context
    )
    client, bindings = _chapter_prompt_bindings(
        project_root=project_root,
        chapter_id="SOME_DATE_YAJANG",
        arm_context=arm_context,
        label=str(arm_summary["promptLabel"]),
        baseline_gateway_factory=LangfuseSomeDatePromptGateway.from_environment,
        baseline_resolve_kwargs=_baseline_binding_resolve_kwargs(plan),
    )
    clients = {
        kind: build_author_client(
            config=model_configs[kind.value],
            api_key=os.environ[model_configs[kind.value].api_key_env],
            langfuse_tracing=True,
            langfuse_prompt=bindings[kind].prompt_client,
        )
        for kind in SplitPromptKind
    }
    assets = load_chapter_assets(
        "SOME_DATE_YAJANG", directory=project_root / "data" / "chapters"
    )
    contract = some_date_contract(assets=assets)
    outcome = SomeDateChapterLiveEvaluationRunner(
        project_root=project_root,
        snapshot=snapshot,
        pipeline=ChapterModelPipeline(
            dialogue_client=clients[SplitPromptKind.DIALOGUE],
            assessor_client=clients[SplitPromptKind.ASSESSOR],
            final_dialogue_client=clients[SplitPromptKind.FINAL_DIALOGUE],
            contract=contract,
            assets=assets,
            prompt_compiler=_split_compiler_for(
                project_root,
                contract.chapter_key,
                **plan.compiler_kwargs,
                writer_register=_resolve_writer_register(args),
            ),
            r5_context=(arm_context.r5_generation_context if arm_context is not None else None),
            assessment_validator=plan.assessment_validator,
            dialogue_prompt_verifier=bindings[SplitPromptKind.DIALOGUE],
            assessment_prompt_verifier=bindings[SplitPromptKind.ASSESSOR],
            final_dialogue_prompt_verifier=bindings[SplitPromptKind.FINAL_DIALOGUE],
        ),
        output_directory=output,
        langfuse_gateway=LangfuseEvaluationGateway(client),
        managed_prompt_bindings=bindings,
        arm_runtime_context=arm_context,
        relationship_rules=plan.relationship_rules,
        resolved_assessor_prompt_version=plan.display_assessor_version,
        contract=contract,
        assets=assets,
    ).run(SplitChapterLiveEvaluationRequest(run_id=run_id, scenario_id=scenario.scenario_id))
    print(
        json.dumps(
            {**outcome.summary, "outputDirectory": str(outcome.output_directory)},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if outcome.summary["goldenStatus"] == "PASS" else 1


def _run_chapter_live(args: argparse.Namespace, snapshot) -> int:
    project_root = repo_root()
    scenario = snapshot.scenario_map().get(args.scenario_id)
    if scenario is None:
        raise ValueError(f"unknown chapter Golden scenario: {args.scenario_id}")
    run_id = args.run_id or _new_chapter_run_id()
    request = ChapterLiveEvaluationRequest(
        run_id=run_id,
        scenario_id=args.scenario_id,
        bundle_version=args.bundle,
    )
    model_config = LocalModelConfigRegistry(project_root / "data" / "models").resolve(
        args.model_config
    )
    bundle = LocalPromptRegistry(project_root / "data" / "prompts").resolve(args.bundle)
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        bundle.persona_revision
    )
    manifest = snapshot.manifest
    if bundle.bundle_version != manifest.prompt_bundle_version:
        raise ValueError("prompt bundle differs from the chapter Golden manifest")
    if bundle.persona_revision != manifest.persona_revision:
        raise ValueError("prompt bundle persona differs from the chapter Golden manifest")
    if persona.revision != manifest.persona_revision:
        raise ValueError("resolved persona differs from the chapter Golden manifest")
    if bundle.rule_set_version != manifest.relationship_rule_set_version:
        raise ValueError("prompt rule set differs from the chapter Golden manifest")
    if model_config.config_version != manifest.model_config_version:
        raise ValueError("writer model config differs from the chapter Golden manifest")
    if bundle.model_config_version != model_config.config_version:
        raise ValueError("prompt bundle and writer model config versions differ")
    output = args.output or project_root / "evaluation-runs" / run_id
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "runId": run_id,
                    "datasetId": manifest.dataset_id,
                    "datasetVersion": manifest.version,
                    "manifestHash": snapshot.manifest_hash,
                    "scenarioId": scenario.scenario_id,
                    "expectedOutcome": scenario.expectation.outcome.value,
                    "expectedPassTurnRange": (
                        {
                            "min": scenario.expectation.expected_pass_turn_range[0],
                            "max": scenario.expectation.expected_pass_turn_range[1],
                        }
                        if scenario.expectation.expected_pass_turn_range is not None
                        else None
                    ),
                    "plannedTurns": len(scenario.turns),
                    "maximumProviderCallsWithRepair": len(scenario.turns) * 2,
                    "promptBundleVersion": bundle.bundle_version,
                    "promptBundleDigest": bundle.source_digest,
                    "langfusePromptLabel": args.prompt_label,
                    "personaRevision": persona.revision,
                    "personaDigest": persona.source_digest,
                    "modelConfigVersion": model_config.config_version,
                    "provider": model_config.provider,
                    "configuredModel": model_config.model,
                    "reasoningEffort": model_config.reasoning_effort,
                    "langfuseTracePlanned": True,
                    "output": str(output),
                    "nextAction": (
                        "Add --execute after reviewing this up-to-15-turn early-clear plan."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    load_evaluation_env(project_root)
    api_key = os.environ.get(model_config.api_key_env)
    if not api_key:
        raise ValueError(f"{model_config.api_key_env} is required for chapter live evaluation")
    prompt_gateway = LangfusePromptGateway.from_environment()
    managed_prompt = prompt_gateway.resolve_bundle(
        project_root=project_root,
        bundle_version=request.bundle_version,
        label=args.prompt_label,
    )
    langfuse_gateway = LangfuseEvaluationGateway(prompt_gateway.client)
    client = build_author_client(
        config=model_config,
        api_key=api_key,
        langfuse_tracing=True,
        langfuse_prompt=managed_prompt.prompt_client,
    )
    outcome = ChapterLiveEvaluationRunner(
        project_root=project_root,
        snapshot=snapshot,
        client=client,
        model_config=model_config,
        output_directory=output,
        langfuse_gateway=langfuse_gateway,
        managed_prompt_binding=managed_prompt,
    ).run(request)
    print(
        json.dumps(
            {**outcome.summary, "outputDirectory": str(outcome.output_directory)},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if outcome.summary["goldenStatus"] == "PASS" else 1


def _run_split_chapter_live(args: argparse.Namespace, snapshot) -> int:
    project_root = repo_root()
    scenario = snapshot.scenario_map().get(args.scenario_id)
    if scenario is None:
        raise ValueError(f"unknown split Golden scenario: {args.scenario_id}")
    run_id = args.run_id or _new_chapter_run_id().replace("chapter", "split-chapter", 1)
    output = args.output or project_root / "evaluation-runs" / run_id
    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    model_configs = {
        role: model_registry.resolve(version)
        for role, version in snapshot.manifest.model_config_versions
    }
    # 2026-08-12 assessor vendor A/B seam (Task 3): swapping ASSESSOR here — before
    # the dry-run block, the env pre-check loop, and compiler/client construction
    # below — is what the dry-run "models" block, the api-key pre-check, and the
    # provider client all read from, so none of them need their own override branch.
    # `run-config.json`'s own "models" block is NOT fed by this dict, though (final
    # review finding I1) — the runner builds that independently from
    # `_model_config_versions()` (the arm context's or dataset manifest's pinned
    # versions), so the override must also be handed to the runner explicitly below
    # via `model_config_version_overrides={"ASSESSOR": assessor_model_override}`.
    assessor_model_override = getattr(args, "assessor_model_config", None)
    if assessor_model_override is not None:
        model_configs["ASSESSOR"] = model_registry.resolve(assessor_model_override)
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        snapshot.manifest.persona_revision
    )
    args = _resolve_live_arm(args, persona)
    budget = split_provider_call_budget(scenario)
    arm_summary, arm_context = _chapter_arm_summary(
        args,
        chapter_id="FIRST_MEETING_CAFE",
        baseline_persona_revision=persona.revision,
        baseline_prompt_versions=dict(snapshot.manifest.prompt_versions),
        baseline_label=args.prompt_label,
    )
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "runId": run_id,
                    "datasetId": snapshot.manifest.dataset_id,
                    "datasetVersion": snapshot.manifest.version,
                    "manifestHash": snapshot.manifest_hash,
                    "scenarioId": scenario.scenario_id,
                    "expectedOutcome": scenario.expectation.outcome.value,
                    "terminalTurn": scenario.expectation.terminal_turn,
                    "callBudget": budget.as_dict(),
                    **arm_summary,
                    "models": {
                        role: {
                            "configVersion": config.config_version,
                            "provider": config.provider,
                            "configuredModel": config.model,
                            "reasoningEffort": config.reasoning_effort,
                            "maxOutputTokens": config.max_output_tokens,
                        }
                        for role, config in model_configs.items()
                    },
                    "assessmentExecution": ("ASYNC_ONE_TURN_LAG_WITH_FINAL_BARRIER"),
                    "tracePlan": "ONE_TRACE_PER_USER_TURN_SHARED_SESSION",
                    "output": str(output),
                    "nextAction": ("Add --execute after reviewing the role-specific call budget."),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    load_evaluation_env(project_root)
    for config in model_configs.values():
        if not os.environ.get(config.api_key_env):
            raise ValueError(f"{config.api_key_env} is required for split chapter live evaluation")
    # Computed once, before binding resolution, so both the managed-prompt binding
    # fetch below and the compiler/validator/rules construction read the same answer
    # (req 1/single source of truth — see `_baseline_binding_resolve_kwargs`).
    plan = _resolve_assessor_vocabulary(
        args, chapter_id="FIRST_MEETING_CAFE", arm_context=arm_context
    )
    client, bindings = _chapter_prompt_bindings(
        project_root=project_root,
        chapter_id="FIRST_MEETING_CAFE",
        arm_context=arm_context,
        label=str(arm_summary["promptLabel"]),
        baseline_gateway_factory=LangfuseSplitPromptGateway.from_environment,
        baseline_resolve_kwargs=_baseline_binding_resolve_kwargs(plan),
    )
    # The ASSESSOR managed prompt is byte-pinned to the default (Gemini) model config
    # (see `LangfuseSplitPromptBinding._verify`), so it can never verify a compiled
    # prompt stamped with an overridden vendor's config version. Drop it from the
    # bindings the assessor client/pipeline/run-config see — `ChapterModelPipeline`
    # already tolerates `assessment_prompt_verifier=None` (assess_turn skips
    # verification when it is), and `_run_config` records the omission as an explicit
    # null plus reason when `assessor_binding_skip_reason` is set below.
    assessor_binding = (
        None if assessor_model_override is not None else bindings[SplitPromptKind.ASSESSOR]
    )
    runner_bindings = (
        {kind: binding for kind, binding in bindings.items() if kind != SplitPromptKind.ASSESSOR}
        if assessor_model_override is not None
        else bindings
    )
    compiler_kwargs = dict(plan.compiler_kwargs)
    if assessor_model_override is not None:
        compiler_kwargs["assessor_model_config_version"] = assessor_model_override
    clients = {
        SplitPromptKind.DIALOGUE: build_author_client(
            config=model_configs["DIALOGUE"],
            api_key=os.environ[model_configs["DIALOGUE"].api_key_env],
            langfuse_tracing=True,
            langfuse_prompt=bindings[SplitPromptKind.DIALOGUE].prompt_client,
        ),
        SplitPromptKind.ASSESSOR: build_author_client(
            config=model_configs["ASSESSOR"],
            api_key=os.environ[model_configs["ASSESSOR"].api_key_env],
            langfuse_tracing=True,
            langfuse_prompt=(
                assessor_binding.prompt_client if assessor_binding is not None else None
            ),
        ),
        SplitPromptKind.FINAL_DIALOGUE: build_author_client(
            config=model_configs["FINAL_DIALOGUE"],
            api_key=os.environ[model_configs["FINAL_DIALOGUE"].api_key_env],
            langfuse_tracing=True,
            langfuse_prompt=bindings[SplitPromptKind.FINAL_DIALOGUE].prompt_client,
        ),
    }
    han_ch1 = _han_chapter_content(project_root, "FIRST_MEETING_CAFE")
    pipeline = ChapterModelPipeline(
        dialogue_client=clients[SplitPromptKind.DIALOGUE],
        assessor_client=clients[SplitPromptKind.ASSESSOR],
        final_dialogue_client=clients[SplitPromptKind.FINAL_DIALOGUE],
        contract=han_ch1.contract,
        assets=han_ch1.assets,
        prompt_compiler=_split_compiler_for(
            project_root,
            "FIRST_MEETING_CAFE",
            **compiler_kwargs,
            writer_register=_resolve_writer_register(args),
        ),
        r5_context=(arm_context.r5_generation_context if arm_context is not None else None),
        assessment_validator=plan.assessment_validator,
        dialogue_prompt_verifier=bindings[SplitPromptKind.DIALOGUE],
        assessment_prompt_verifier=assessor_binding,
        final_dialogue_prompt_verifier=bindings[SplitPromptKind.FINAL_DIALOGUE],
    )
    outcome = SplitChapterLiveEvaluationRunner(
        project_root=project_root,
        snapshot=snapshot,
        pipeline=pipeline,
        output_directory=output,
        langfuse_gateway=LangfuseEvaluationGateway(client),
        managed_prompt_bindings=runner_bindings,
        arm_runtime_context=arm_context,
        relationship_rules=plan.relationship_rules,
        resolved_assessor_prompt_version=plan.display_assessor_version,
        assessor_binding_skip_reason=(
            f"--assessor-model-config={assessor_model_override} overrides the ASSESSOR "
            "vendor; the Langfuse mirror is pinned to the default model config and "
            "cannot verify an overridden compile"
            if assessor_model_override is not None
            else None
        ),
        # Final review finding I1: without this, run-config.json's "models" block
        # kept reporting the dataset-pinned Gemini ASSESSOR config even in an
        # override run, since the runner resolves it independently of the
        # `model_configs` dict swapped above.
        model_config_version_overrides=(
            {"ASSESSOR": assessor_model_override} if assessor_model_override is not None else None
        ),
    ).run(
        SplitChapterLiveEvaluationRequest(
            run_id=run_id,
            scenario_id=scenario.scenario_id,
        )
    )
    print(
        json.dumps(
            {**outcome.summary, "outputDirectory": str(outcome.output_directory)},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if outcome.summary["goldenStatus"] == "PASS" else 1


def _run_first_date_live(args: argparse.Namespace, snapshot) -> int:
    project_root = repo_root()
    scenario = snapshot.scenario_map().get(args.scenario_id)
    if scenario is None:
        raise ValueError(f"unknown first-date Golden scenario: {args.scenario_id}")
    run_id = args.run_id or _new_chapter_run_id().replace("chapter", "first-date", 1)
    output = args.output or project_root / "evaluation-runs" / run_id
    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    model_configs = {
        role: model_registry.resolve(version) for role, version in FIRST_DATE_MODEL_CONFIG_VERSIONS
    }
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        snapshot.manifest.persona_revision
    )
    args = _resolve_live_arm(args, persona)
    budget = first_date_provider_call_budget(scenario)
    arm_summary, arm_context = _chapter_arm_summary(
        args,
        chapter_id="FIRST_DATE_MUSICAL",
        baseline_persona_revision=persona.revision,
        baseline_prompt_versions={
            **FIRST_DATE_PROMPT_VERSIONS,
            "ASSESSOR": args.assessor_prompt_version,
        },
        baseline_label=args.prompt_label,
    )
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "runId": run_id,
                    "datasetId": snapshot.manifest.dataset_id,
                    "datasetVersion": snapshot.manifest.version,
                    "manifestHash": snapshot.manifest_hash,
                    "chapterId": snapshot.manifest.chapter_id,
                    "scenarioId": scenario.scenario_id,
                    "expectedOutcome": scenario.expectation.outcome.value,
                    "terminalTurn": scenario.expectation.terminal_turn,
                    "callBudget": budget.as_dict(),
                    **arm_summary,
                    "models": {
                        role: {
                            "configVersion": config.config_version,
                            "provider": config.provider,
                            "configuredModel": config.model,
                            "reasoningEffort": config.reasoning_effort,
                            "maxOutputTokens": config.max_output_tokens,
                        }
                        for role, config in model_configs.items()
                    },
                    "assessmentExecution": ("ASYNC_ONE_TURN_LAG_WITH_FINAL_BARRIER"),
                    "tracePlan": "ONE_TRACE_PER_USER_TURN_SHARED_SESSION",
                    "output": str(output),
                    "nextAction": ("Add --execute after reviewing the role-specific call budget."),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    load_evaluation_env(project_root)
    for config in model_configs.values():
        if not os.environ.get(config.api_key_env):
            raise ValueError(f"{config.api_key_env} is required for first-date live evaluation")
    # Computed once, before binding resolution, so both the managed-prompt binding
    # fetch below and the compiler/validator/rules construction read the same answer
    # (req 1/single source of truth — see `_baseline_binding_resolve_kwargs`).
    plan = _resolve_assessor_vocabulary(
        args, chapter_id="FIRST_DATE_MUSICAL", arm_context=arm_context
    )
    client, bindings = _chapter_prompt_bindings(
        project_root=project_root,
        chapter_id="FIRST_DATE_MUSICAL",
        arm_context=arm_context,
        label=str(arm_summary["promptLabel"]),
        baseline_gateway_factory=LangfuseFirstDatePromptGateway.from_environment,
        baseline_resolve_kwargs=_baseline_binding_resolve_kwargs(plan),
    )
    clients = {
        kind: build_author_client(
            config=model_configs[kind.value],
            api_key=os.environ[model_configs[kind.value].api_key_env],
            langfuse_tracing=True,
            langfuse_prompt=bindings[kind].prompt_client,
        )
        for kind in SplitPromptKind
    }
    assets = load_chapter_assets(
        "FIRST_DATE_MUSICAL", directory=project_root / "data" / "chapters"
    )
    contract = first_date_contract(assets=assets)
    pipeline = ChapterModelPipeline(
        dialogue_client=clients[SplitPromptKind.DIALOGUE],
        assessor_client=clients[SplitPromptKind.ASSESSOR],
        final_dialogue_client=clients[SplitPromptKind.FINAL_DIALOGUE],
        contract=contract,
        assets=assets,
        prompt_compiler=_split_compiler_for(
            project_root,
            contract.chapter_key,
            **plan.compiler_kwargs,
            writer_register=_resolve_writer_register(args),
        ),
        r5_context=(arm_context.r5_generation_context if arm_context is not None else None),
        assessment_validator=plan.assessment_validator,
        dialogue_prompt_verifier=bindings[SplitPromptKind.DIALOGUE],
        assessment_prompt_verifier=bindings[SplitPromptKind.ASSESSOR],
        final_dialogue_prompt_verifier=bindings[SplitPromptKind.FINAL_DIALOGUE],
    )
    outcome = FirstDateChapterLiveEvaluationRunner(
        project_root=project_root,
        snapshot=snapshot,
        pipeline=pipeline,
        output_directory=output,
        langfuse_gateway=LangfuseEvaluationGateway(client),
        managed_prompt_bindings=bindings,
        arm_runtime_context=arm_context,
        relationship_rules=plan.relationship_rules,
        resolved_assessor_prompt_version=plan.display_assessor_version,
        contract=contract,
        assets=assets,
    ).run(
        SplitChapterLiveEvaluationRequest(
            run_id=run_id,
            scenario_id=scenario.scenario_id,
        )
    )
    print(
        json.dumps(
            {**outcome.summary, "outputDirectory": str(outcome.output_directory)},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if outcome.summary["goldenStatus"] == "PASS" else 1


def _run_live(args: argparse.Namespace, snapshot) -> int:
    project_root = repo_root()
    run_id = args.run_id or _new_run_id()
    request = LiveEvaluationRequest(
        run_id=run_id,
        split=GoldenSplit(args.split),
        repetitions=args.repetitions,
        bundle_version=args.bundle,
        case_ids=tuple(args.case_id),
        limit=args.limit,
        order_seed=args.order_seed,
        allow_holdout=args.allow_holdout,
    )
    model_config = LocalModelConfigRegistry(project_root / "data" / "models").resolve(
        args.model_config
    )
    bundle = LocalPromptRegistry(project_root / "data" / "prompts").resolve(request.bundle_version)
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        bundle.persona_revision
    )
    if bundle.model_config_version != model_config.config_version:
        raise ValueError("prompt bundle and writer model config versions differ")
    if bundle.persona_revision != snapshot.manifest.persona_revision:
        raise ValueError("prompt bundle persona differs from Golden dataset persona")
    if persona.revision != snapshot.manifest.persona_revision:
        raise ValueError("resolved persona differs from Golden dataset persona")
    if bundle.rule_set_version != snapshot.manifest.relationship_rule_set_version:
        raise ValueError("prompt bundle rule set differs from Golden dataset rule set")
    split_cases = snapshot.cases_for_split(request.split)
    available_ids = {case.case_id for case in split_cases}
    if request.case_ids:
        unknown = sorted(set(request.case_ids) - available_ids)
        if unknown:
            raise ValueError(f"case IDs are not in the selected split: {unknown}")
        selected_count = len(request.case_ids)
    else:
        selected_count = len(split_cases)
    if request.limit is not None:
        selected_count = min(selected_count, request.limit)
    output = args.output or project_root / "evaluation-runs" / run_id
    if not args.execute:
        print(
            json.dumps(
                {
                    "runStatus": "DRY_RUN",
                    "executionAuthorized": False,
                    "runId": run_id,
                    "datasetId": snapshot.manifest.dataset_id,
                    "datasetVersion": snapshot.manifest.version,
                    "manifestHash": snapshot.manifest_hash,
                    "split": request.split.value,
                    "selectedCases": selected_count,
                    "repetitions": request.repetitions,
                    "plannedExecutions": selected_count * request.repetitions,
                    "maximumProviderCallsWithRepair": (selected_count * request.repetitions * 2),
                    "promptBundleVersion": request.bundle_version,
                    "promptBundleDigest": bundle.source_digest,
                    "personaRevision": persona.revision,
                    "personaDigest": persona.source_digest,
                    "modelConfigVersion": model_config.config_version,
                    "provider": model_config.provider,
                    "configuredModel": model_config.model,
                    "reasoningEffort": model_config.reasoning_effort,
                    "output": str(output),
                    "nextAction": "Add --execute after reviewing this plan.",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    load_evaluation_env(project_root)
    key_name = model_config.api_key_env
    api_key = os.environ.get(key_name)
    if not api_key:
        raise ValueError(f"{key_name} is required; copy .env.example to .env and set the key")
    prompt_gateway = LangfusePromptGateway.from_environment()
    managed_prompt = prompt_gateway.resolve_bundle(
        project_root=project_root,
        bundle_version=request.bundle_version,
    )
    langfuse_gateway = LangfuseEvaluationGateway(prompt_gateway.client)
    client = build_author_client(
        config=model_config,
        api_key=api_key,
        langfuse_tracing=True,
        langfuse_prompt=managed_prompt.prompt_client,
    )
    outcome = LiveEvaluationRunner(
        project_root=project_root,
        snapshot=snapshot,
        client=client,
        model_config=model_config,
        output_directory=output,
        langfuse_gateway=langfuse_gateway,
        managed_prompt_binding=managed_prompt,
    ).run(request)
    print(
        json.dumps(
            {**outcome.summary, "outputDirectory": str(outcome.output_directory)},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if outcome.summary["runStatus"] == "COMPLETED" else 1


def _run_ab(args: argparse.Namespace, snapshot) -> int:
    project_root = repo_root()
    experiment_id = args.experiment_id or _new_ab_experiment_id()
    split = GoldenSplit(args.split)
    if split is GoldenSplit.HOLDOUT and not args.allow_holdout:
        raise ValueError("HOLDOUT execution requires --allow-holdout")
    if args.repetitions < 1:
        raise ValueError("repetitions must be positive")
    if args.limit is not None and args.limit < 1:
        raise ValueError("limit must be positive")
    if len(args.case_id) != len(set(args.case_id)):
        raise ValueError("case IDs must be unique")
    if args.baseline_bundle == args.candidate_bundle:
        raise ValueError("baseline and candidate bundle versions must differ")

    model_config = LocalModelConfigRegistry(project_root / "data" / "models").resolve(
        args.model_config
    )
    prompt_registry = LocalPromptRegistry(project_root / "data" / "prompts")
    persona_registry = LocalPersonaRegistry(project_root / "data" / "personas")
    baseline_bundle = prompt_registry.resolve(args.baseline_bundle)
    candidate_bundle = prompt_registry.resolve(args.candidate_bundle)
    baseline_persona = persona_registry.resolve(baseline_bundle.persona_revision)
    candidate_persona = persona_registry.resolve(candidate_bundle.persona_revision)
    experimental_baseline = (
        baseline_bundle.bundle_version != snapshot.manifest.prompt_bundle_version
    )
    changed_components = _validate_ab_pins(
        snapshot=snapshot,
        model_config=model_config,
        baseline_bundle=baseline_bundle,
        candidate_bundle=candidate_bundle,
        baseline_persona=baseline_persona,
        candidate_persona=candidate_persona,
        allow_experimental_baseline=args.allow_experimental_baseline,
    )
    selected_ids = _selected_case_ids(
        snapshot=snapshot,
        split=split,
        case_ids=tuple(args.case_id),
        limit=args.limit,
    )
    output = args.output or project_root / "evaluation-runs" / experiment_id
    if output.exists():
        raise ValueError(f"A/B evaluation output already exists: {output}")
    candidate_label = args.candidate_label or args.candidate_bundle
    arm_order = ["baseline", "candidate"]
    random.Random(args.order_seed).shuffle(arm_order)
    planned_per_arm = len(selected_ids) * args.repetitions
    dry_run = {
        "runStatus": "DRY_RUN",
        "executionAuthorized": False,
        "experimentId": experiment_id,
        "hypothesis": args.hypothesis,
        "datasetId": snapshot.manifest.dataset_id,
        "datasetVersion": snapshot.manifest.version,
        "manifestHash": snapshot.manifest_hash,
        "split": split.value,
        "caseIds": list(selected_ids),
        "repetitions": args.repetitions,
        "armOrder": arm_order,
        "plannedExecutionsPerArm": planned_per_arm,
        "plannedExecutionsTotal": planned_per_arm * 2,
        "maximumProviderCallsWithRepair": planned_per_arm * 4,
        "changedPromptComponents": changed_components,
        "experimentalBaseline": experimental_baseline,
        "baseline": {
            "bundle": baseline_bundle.bundle_version,
            "bundleDigest": baseline_bundle.source_digest,
            "langfuseLabel": args.baseline_label,
        },
        "candidate": {
            "bundle": candidate_bundle.bundle_version,
            "bundleDigest": candidate_bundle.source_digest,
            "langfuseLabel": candidate_label,
        },
        "modelConfigVersion": model_config.config_version,
        "provider": model_config.provider,
        "configuredModel": model_config.model,
        "reasoningEffort": model_config.reasoning_effort,
        "output": str(output),
        "promotionEligible": False,
        "nextAction": "Add --execute after reviewing this paired plan.",
    }
    if not args.execute:
        print(json.dumps(dry_run, ensure_ascii=False, indent=2))
        return 0

    load_evaluation_env(project_root)
    api_key = os.environ.get(model_config.api_key_env)
    if not api_key:
        raise ValueError(
            f"{model_config.api_key_env} is required; copy .env.example to .env and set the key"
        )
    prompt_gateway = LangfusePromptGateway.from_environment()
    bindings = {
        "baseline": prompt_gateway.resolve_bundle(
            project_root=project_root,
            bundle_version=baseline_bundle.bundle_version,
            label=args.baseline_label,
        ),
        "candidate": prompt_gateway.resolve_bundle(
            project_root=project_root,
            bundle_version=candidate_bundle.bundle_version,
            label=candidate_label,
        ),
    }
    bundles = {"baseline": baseline_bundle, "candidate": candidate_bundle}
    langfuse_gateway = LangfuseEvaluationGateway(prompt_gateway.client)
    outcomes = {}
    for arm in arm_order:
        binding = bindings[arm]
        client = build_author_client(
            config=model_config,
            api_key=api_key,
            langfuse_tracing=True,
            langfuse_prompt=binding.prompt_client,
        )
        request = LiveEvaluationRequest(
            run_id=f"{experiment_id}-{arm}",
            split=split,
            repetitions=args.repetitions,
            bundle_version=bundles[arm].bundle_version,
            case_ids=selected_ids,
            limit=None,
            order_seed=args.order_seed,
            allow_holdout=args.allow_holdout,
            experiment_id=experiment_id,
            arm=arm,
        )
        outcomes[arm] = LiveEvaluationRunner(
            project_root=project_root,
            snapshot=snapshot,
            client=client,
            model_config=model_config,
            output_directory=output / arm,
            langfuse_gateway=langfuse_gateway,
            managed_prompt_binding=binding,
        ).run(request)

    comparison = build_ab_comparison(
        experiment_id=experiment_id,
        hypothesis=args.hypothesis,
        baseline=outcomes["baseline"],
        candidate=outcomes["candidate"],
    )
    comparison["armExecutionOrder"] = arm_order
    comparison["changedPromptComponents"] = changed_components
    comparison["experimentalBaseline"] = experimental_baseline
    write_ab_artifacts(
        output_directory=output,
        comparison=comparison,
        snapshot=snapshot,
        baseline=outcomes["baseline"],
        candidate=outcomes["candidate"],
        blind_seed=args.blind_seed,
    )
    print(
        json.dumps(
            {
                "runStatus": "COMPLETED",
                "experimentId": experiment_id,
                "automaticRecommendation": comparison["automaticRecommendation"],
                "promotionEligible": comparison["promotionEligible"],
                "pairedOutcomeCounts": comparison["pairedOutcomeCounts"],
                "baseline": comparison["arms"]["baseline"]["summary"],
                "candidate": comparison["arms"]["candidate"]["summary"],
                "outputDirectory": str(output),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    successful_recommendations = {
        "ADVANCE_TO_FULL_DEV",
        "ADVANCE_TO_DEV_X3",
        "READY_FOR_QUALITY_REVIEW",
    }
    return 0 if comparison["automaticRecommendation"] in successful_recommendations else 1


def _run_model_ab(args: argparse.Namespace, snapshot) -> int:
    project_root = repo_root()
    experiment_id = args.experiment_id or _new_model_ab_experiment_id()
    split = GoldenSplit(args.split)
    if split is GoldenSplit.HOLDOUT and not args.allow_holdout:
        raise ValueError("HOLDOUT execution requires --allow-holdout")
    if args.repetitions < 1:
        raise ValueError("repetitions must be positive")
    if args.limit is not None and args.limit < 1:
        raise ValueError("limit must be positive")
    if len(args.case_id) != len(set(args.case_id)):
        raise ValueError("case IDs must be unique")

    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    configs = {
        "baseline": model_registry.resolve(args.baseline_model_config),
        "candidate": model_registry.resolve(args.candidate_model_config),
    }
    prompt_registry = LocalPromptRegistry(project_root / "data" / "prompts")
    persona_registry = LocalPersonaRegistry(project_root / "data" / "personas")
    bundles = {
        "baseline": prompt_registry.resolve(args.baseline_bundle),
        "candidate": prompt_registry.resolve(args.candidate_bundle),
    }
    personas = {
        arm: persona_registry.resolve(bundle.persona_revision) for arm, bundle in bundles.items()
    }
    prompt_control = _validate_model_ab_pins(
        project_root=project_root,
        snapshot=snapshot,
        configs=configs,
        bundles=bundles,
        personas=personas,
    )
    selected_ids = _selected_case_ids(
        snapshot=snapshot,
        split=split,
        case_ids=tuple(args.case_id),
        limit=args.limit,
    )
    output = args.output or project_root / "evaluation-runs" / experiment_id
    if output.exists():
        raise ValueError(f"model A/B evaluation output already exists: {output}")

    arm_order = ["baseline", "candidate"]
    random.Random(args.order_seed).shuffle(arm_order)
    labels = {
        "baseline": _model_ab_langfuse_label(
            requested=args.baseline_label,
            experiment_id=experiment_id,
            arm="baseline",
        ),
        "candidate": _model_ab_langfuse_label(
            requested=args.candidate_label,
            experiment_id=experiment_id,
            arm="candidate",
        ),
    }
    planned_per_arm = len(selected_ids) * args.repetitions
    dry_run = {
        "runStatus": "DRY_RUN",
        "executionAuthorized": False,
        "experimentId": experiment_id,
        "hypothesis": args.hypothesis,
        "datasetId": snapshot.manifest.dataset_id,
        "datasetVersion": snapshot.manifest.version,
        "manifestHash": snapshot.manifest_hash,
        "split": split.value,
        "caseIds": list(selected_ids),
        "repetitions": args.repetitions,
        "armOrder": arm_order,
        "plannedExecutionsPerArm": planned_per_arm,
        "plannedExecutionsTotal": planned_per_arm * 2,
        "maximumProviderCallsWithRepair": planned_per_arm * 4,
        "controlledVariable": "reasoningEffort",
        "promptControl": prompt_control,
        "baseline": {
            "bundle": bundles["baseline"].bundle_version,
            "modelConfigVersion": configs["baseline"].config_version,
            "reasoningEffort": configs["baseline"].reasoning_effort,
            "langfuseLabel": labels["baseline"],
        },
        "candidate": {
            "bundle": bundles["candidate"].bundle_version,
            "modelConfigVersion": configs["candidate"].config_version,
            "reasoningEffort": configs["candidate"].reasoning_effort,
            "langfuseLabel": labels["candidate"],
        },
        "output": str(output),
        "promotionEligible": False,
        "nextAction": "Add --execute after reviewing this controlled model A/B plan.",
    }
    if not args.execute:
        print(json.dumps(dry_run, ensure_ascii=False, indent=2))
        return 0

    load_evaluation_env(project_root)
    api_keys: dict[str, str] = {}
    for arm, config in configs.items():
        api_key = os.environ.get(config.api_key_env)
        if not api_key:
            raise ValueError(
                f"{config.api_key_env} is required; copy .env.example to .env and set the key"
            )
        api_keys[arm] = api_key

    prompt_gateway = LangfusePromptGateway.from_environment()
    sync_results = {
        arm: prompt_gateway.sync_bundle(
            project_root=project_root,
            bundle_version=bundles[arm].bundle_version,
            label=labels[arm],
        )
        for arm in ("baseline", "candidate")
    }
    bindings = {
        arm: prompt_gateway.resolve_bundle(
            project_root=project_root,
            bundle_version=bundles[arm].bundle_version,
            label=labels[arm],
        )
        for arm in ("baseline", "candidate")
    }
    langfuse_gateway = LangfuseEvaluationGateway(prompt_gateway.client)
    outcomes = {}
    for arm in arm_order:
        config = configs[arm]
        client = build_author_client(
            config=config,
            api_key=api_keys[arm],
            langfuse_tracing=True,
            langfuse_prompt=bindings[arm].prompt_client,
        )
        request = LiveEvaluationRequest(
            run_id=f"{experiment_id}-{arm}",
            split=split,
            repetitions=args.repetitions,
            bundle_version=bundles[arm].bundle_version,
            case_ids=selected_ids,
            limit=None,
            order_seed=args.order_seed,
            allow_holdout=args.allow_holdout,
            experiment_id=experiment_id,
            arm=arm,
        )
        outcomes[arm] = LiveEvaluationRunner(
            project_root=project_root,
            snapshot=snapshot,
            client=client,
            model_config=config,
            output_directory=output / arm,
            langfuse_gateway=langfuse_gateway,
            managed_prompt_binding=bindings[arm],
        ).run(request)

    comparison = build_model_ab_comparison(
        experiment_id=experiment_id,
        hypothesis=args.hypothesis,
        baseline=outcomes["baseline"],
        candidate=outcomes["candidate"],
    )
    comparison["armExecutionOrder"] = arm_order
    comparison["langfusePromptSync"] = {
        arm: sync_result.as_dict() for arm, sync_result in sync_results.items()
    }
    write_model_ab_artifacts(
        output_directory=output,
        comparison=comparison,
        snapshot=snapshot,
        baseline=outcomes["baseline"],
        candidate=outcomes["candidate"],
    )
    print(
        json.dumps(
            {
                "runStatus": "COMPLETED",
                "experimentId": experiment_id,
                "automaticRecommendation": comparison["automaticRecommendation"],
                "promotionEligible": comparison["promotionEligible"],
                "promptControl": comparison["promptControl"],
                "gates": comparison["gates"],
                "baseline": comparison["arms"]["baseline"]["summary"],
                "candidate": comparison["arms"]["candidate"]["summary"],
                "outputDirectory": str(output),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if comparison["automaticRecommendation"] == "READY_FOR_HUMAN_QUALITY_REVIEW" else 1


def _selected_case_ids(
    *, snapshot, split: GoldenSplit, case_ids: tuple[str, ...], limit: int | None
) -> tuple[str, ...]:
    available = snapshot.cases_for_split(split)
    available_by_id = {case.case_id: case for case in available}
    if case_ids:
        unknown = sorted(set(case_ids) - set(available_by_id))
        if unknown:
            raise ValueError(f"case IDs are not in the selected split: {unknown}")
        selected = case_ids
    else:
        selected = tuple(sorted(available_by_id))
    if limit is not None:
        selected = selected[:limit]
    if not selected:
        raise ValueError("A/B evaluation selection contains no cases")
    return selected


def _validate_ab_pins(
    *,
    snapshot,
    model_config,
    baseline_bundle,
    candidate_bundle,
    baseline_persona,
    candidate_persona,
    allow_experimental_baseline: bool,
) -> list[str]:
    manifest = snapshot.manifest
    if (
        baseline_bundle.bundle_version != manifest.prompt_bundle_version
        and not allow_experimental_baseline
    ):
        raise ValueError("A/B baseline must equal the Golden dataset prompt bundle")
    if baseline_bundle.persona_revision != manifest.persona_revision:
        raise ValueError("A/B baseline persona differs from the Golden dataset")
    if baseline_persona.revision != manifest.persona_revision:
        raise ValueError("resolved A/B baseline persona differs from the Golden dataset")
    compared_fields = {
        "authorFrameVersion": "author_frame_version",
        "serviceContractVersion": "service_contract_version",
        "personaRevision": "persona_revision",
        "relationshipPolicyVersion": "relationship_policy_version",
        "responseSchemaVersion": "response_schema_version",
        "compilerVersion": "compiler_version",
        "modelConfigVersion": "model_config_version",
        "ruleSetVersion": "rule_set_version",
    }
    changed = [
        public_name
        for public_name, attribute in compared_fields.items()
        if getattr(baseline_bundle, attribute) != getattr(candidate_bundle, attribute)
    ]
    if len(changed) != 1:
        raise ValueError(
            f"A/B candidate must change exactly one prompt component; changed={changed}"
        )
    if candidate_bundle.persona_revision != manifest.persona_revision:
        raise ValueError("A/B candidate persona differs from the Golden dataset")
    if candidate_persona.revision != manifest.persona_revision:
        raise ValueError("resolved A/B candidate persona differs from the Golden dataset")
    for bundle in (baseline_bundle, candidate_bundle):
        if bundle.rule_set_version != manifest.relationship_rule_set_version:
            raise ValueError("A/B bundle rule set differs from the Golden dataset")
        if bundle.model_config_version != model_config.config_version:
            raise ValueError("A/B bundle and writer model config versions differ")
    return changed


def _validate_model_ab_pins(
    *,
    project_root: Path,
    snapshot,
    configs,
    bundles,
    personas,
) -> dict[str, Any]:
    manifest = snapshot.manifest
    baseline_bundle = bundles["baseline"]
    if baseline_bundle.bundle_version != manifest.prompt_bundle_version:
        raise ValueError("model A/B baseline must equal the Golden dataset prompt bundle")

    prompt_fields = (
        "author_frame_version",
        "service_contract_version",
        "persona_revision",
        "relationship_policy_version",
        "response_schema_version",
        "compiler_version",
        "rule_set_version",
    )
    for arm in ("baseline", "candidate"):
        bundle = bundles[arm]
        if bundle.model_config_version != configs[arm].config_version:
            raise ValueError(f"model A/B {arm} bundle and model config versions differ")
        if bundle.persona_revision != manifest.persona_revision:
            raise ValueError(f"model A/B {arm} persona differs from the Golden dataset")
        if personas[arm].revision != manifest.persona_revision:
            raise ValueError(f"resolved model A/B {arm} persona differs from the Golden dataset")
        if bundle.rule_set_version != manifest.relationship_rule_set_version:
            raise ValueError(f"model A/B {arm} rule set differs from the Golden dataset")
    for field in prompt_fields:
        if getattr(bundles["baseline"], field) != getattr(bundles["candidate"], field):
            raise ValueError(f"model A/B prompt component differs: {field}")

    model_fields = (
        "provider",
        "endpoint",
        "base_url",
        "api_key_env",
        "model",
        "temperature",
        "max_output_tokens",
        "timeout_seconds",
        "max_retries",
        "store",
    )
    for field in model_fields:
        if getattr(configs["baseline"], field) != getattr(configs["candidate"], field):
            raise ValueError(f"model A/B non-effort model setting differs: {field}")
    if configs["baseline"].reasoning_effort == configs["candidate"].reasoning_effort:
        raise ValueError("model A/B reasoning efforts must differ")

    definitions = {
        arm: build_repository_prompt_definition(
            project_root=project_root,
            bundle_version=bundles[arm].bundle_version,
            primary_label=f"validation-{arm}",
        )
        for arm in ("baseline", "candidate")
    }
    if definitions["baseline"].prompt != definitions["candidate"].prompt:
        raise ValueError("model A/B repository prompt templates differ")
    if definitions["baseline"].template_digest != definitions["candidate"].template_digest:
        raise ValueError("model A/B repository prompt template digests differ")
    return {
        "repositoryTemplatesEqual": True,
        "templateDigest": definitions["baseline"].template_digest,
        "controlledPromptFields": list(prompt_fields),
        "controlledModelFields": list(model_fields),
    }


def _new_run_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"eval-{timestamp}-{uuid4().hex[:8]}"


def _new_chapter_run_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"chapter-eval-{timestamp}-{uuid4().hex[:8]}"


def _new_ab_experiment_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"ab-{timestamp}-{uuid4().hex[:8]}"


def _new_model_ab_experiment_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"model-ab-{timestamp}-{uuid4().hex[:8]}"


def _model_ab_langfuse_label(
    *,
    requested: str | None,
    experiment_id: str,
    arm: str,
) -> str:
    if arm not in {"baseline", "candidate"}:
        raise ValueError("model A/B Langfuse label arm is invalid")
    if requested is not None:
        if not requested.strip():
            raise ValueError("model A/B Langfuse label must not be empty")
        if len(requested) > 36:
            raise ValueError("model A/B Langfuse label must contain at most 36 characters")
        return requested
    suffix = "-base" if arm == "baseline" else "-cand"
    return f"{experiment_id[: 36 - len(suffix)]}{suffix}"


if __name__ == "__main__":
    sys.exit(main())
