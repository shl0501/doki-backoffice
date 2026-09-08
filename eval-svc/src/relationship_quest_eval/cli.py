"""Command-line entry point for the independent evaluation control plane."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from relationship_quest_eval.annotation_queue import (
    DEFAULT_OBJECT_TYPE,
    TRANSCRIPT_REVIEW_QUEUE_NAME,
    TranscriptReviewQueue,
    review_items_from_run_directories,
)
from relationship_quest_eval.judge_evaluators import (
    load_judge_evaluators,
    verify_judge_evaluators,
)
from relationship_quest_eval.judge_report import (
    JudgeDimension,
    JudgeReportError,
    build_versioned_run_verdict,
    read_scorable_turns,
)
from relationship_quest_eval.judge_scores import read_observation_scores
from relationship_quest_eval.langfuse_gateway import LangfuseEvaluationGateway
from relationship_quest_eval.live_play_reference_gateway import (
    DEFAULT_DATASET_NAME,
    LangfuseLivePlayReferenceGateway,
    build_reference_dry_run_plan,
    build_reference_mirror,
)
from relationship_quest_eval.paths import load_evaluation_env
from relationship_quest_eval.runtime_job import run_runtime_job
from relationship_quest_eval.score_catalog import (
    JUDGE_TO_HUMAN_SCORE,
    SCORE_CONFIG_DEFINITIONS,
    LangfuseScoreConfigCatalog,
)

ARCHIVED_COMMANDS = frozenset(
    {
        "evaluate",
        "import-langfuse-chapter-draft",
        "plan-r5-langfuse-evaluation",
        "run-ab",
        "run-causal-challenge",
        "run-chapter-live",
        "run-first-date-live",
        "run-live",
        "run-model-ab",
        "run-r5-journey-experiment",
        "run-some-date-live",
        "run-split-chapter-live",
        "sync-langfuse-chapter-draft",
        "sync-langfuse-dataset",
        "sync-langfuse-first-date-dataset",
        "sync-langfuse-first-date-prompts",
        "sync-langfuse-prompts",
        "sync-langfuse-split-dataset",
        "sync-langfuse-split-prompts",
        "sync-r5-journey-dataset",
        "sync-r5-langfuse-prompts",
        "validate-causal-challenge",
        "validate-chapter-dataset",
        "validate-dataset",
        "validate-split-chapter-dataset",
    }
)


def _add_credentials(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--env-file",
        type=Path,
        help="Explicit evaluation dotenv file. Generic application .env files are ignored.",
    )


def _add_execution_gate(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Authorize Langfuse writes. Without this flag the command is a dry run.",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="relationship-quest-eval")
    subparsers = parser.add_subparsers(dest="command", required=True)

    score_sync = subparsers.add_parser("sync-langfuse-score-configs")
    _add_credentials(score_sync)
    _add_execution_gate(score_sync)

    queue_sync = subparsers.add_parser("sync-langfuse-annotation-queue")
    queue_sync.add_argument("--queue-name", default=TRANSCRIPT_REVIEW_QUEUE_NAME)
    _add_credentials(queue_sync)
    _add_execution_gate(queue_sync)

    queue_push = subparsers.add_parser("push-annotation-queue")
    queue_push.add_argument("--run", type=Path, action="append", required=True)
    queue_push.add_argument("--queue-name", default=TRANSCRIPT_REVIEW_QUEUE_NAME)
    queue_push.add_argument(
        "--object-type",
        choices=("TRACE", "OBSERVATION", "SESSION"),
        default=DEFAULT_OBJECT_TYPE,
    )
    _add_credentials(queue_push)
    _add_execution_gate(queue_push)

    judge_report = subparsers.add_parser("judge-report")
    judge_report.add_argument("--run", type=Path, action="append", required=True)
    _add_credentials(judge_report)

    verify = subparsers.add_parser("verify-judge-evaluators")
    _add_credentials(verify)

    reference_sync = subparsers.add_parser("sync-langfuse-live-play-reference")
    reference_sync.add_argument("--source-dir", type=Path, required=True)
    reference_sync.add_argument("--dataset-name", default=DEFAULT_DATASET_NAME)
    _add_credentials(reference_sync)
    _add_execution_gate(reference_sync)

    runtime = subparsers.add_parser("run-runtime")
    runtime.add_argument("--manifest", type=Path, required=True)
    runtime.add_argument("--output-dir", type=Path, required=True)
    runtime.add_argument(
        "--execute",
        action="store_true",
        help="Execute a previously reviewed frozen runtime plan against an isolated target.",
    )

    return parser


def _gateway(args: argparse.Namespace) -> LangfuseEvaluationGateway:
    env_file = getattr(args, "env_file", None)
    if env_file is not None:
        loaded = load_evaluation_env(env_file=env_file)
        if loaded is None:
            raise ValueError(f"evaluation env file not found: {env_file}")
    return LangfuseEvaluationGateway.from_environment()


def _dry_run(command: str, **details: Any) -> int:
    print(
        json.dumps(
            {
                "command": command,
                "runStatus": "DRY_RUN",
                "executionAuthorized": False,
                "remoteAccessAttempted": False,
                **details,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _sync_score_configs(args: argparse.Namespace) -> int:
    if not args.execute:
        return _dry_run(
            args.command,
            scoreConfigNames=[definition.name for definition in SCORE_CONFIG_DEFINITIONS],
            nextAction="Review the catalog, then add --execute to reconcile Langfuse.",
        )
    gateway = _gateway(args)
    result = LangfuseScoreConfigCatalog(gateway.client).sync()
    gateway.flush()
    print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
    return 0


def _sync_annotation_queue(args: argparse.Namespace) -> int:
    if not args.execute:
        return _dry_run(
            args.command,
            queueName=args.queue_name,
            nextAction="Review the queue name, then add --execute to reconcile Langfuse.",
        )
    gateway = _gateway(args)
    catalog = LangfuseScoreConfigCatalog(gateway.client).sync()
    result = TranscriptReviewQueue(gateway.client, queue_name=args.queue_name).ensure(
        score_config_ids=dict(catalog.config_ids)
    )
    gateway.flush()
    print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
    return 0


def _push_annotation_queue(args: argparse.Namespace) -> int:
    items = review_items_from_run_directories(args.run)
    if not args.execute:
        return _dry_run(
            args.command,
            queueName=args.queue_name,
            objectType=args.object_type,
            itemCount=len(items),
            reviewItems=[
                {
                    "scenarioId": item.scenario_id,
                    "runId": item.run_id,
                    "objectId": item.object_id_for(args.object_type),
                }
                for item in items
            ],
            nextAction="Review the item list, then add --execute to populate Langfuse.",
        )
    gateway = _gateway(args)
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


def _judge_report(args: argparse.Namespace) -> int:
    definitions = load_judge_evaluators()
    dimensions = tuple(
        JudgeDimension(score_name=judge, human_dimension=human)
        for judge, human in JUDGE_TO_HUMAN_SCORE
    )
    runs = []
    for run_dir in args.run:
        summary_path = Path(run_dir) / "summary.json"
        if not summary_path.is_file():
            raise JudgeReportError(f"run summary not found: {summary_path}")
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        runs.append((summary, read_scorable_turns(Path(run_dir))))

    gateway = _gateway(args)
    verdicts = []
    judge_score_names = frozenset(definition.score_name for definition in definitions)
    for summary, turns in runs:
        scores = read_observation_scores(
            gateway.client,
            trace_ids=list(summary.get("traceIds") or ()),
            dimensions=judge_score_names,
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
    incomplete = sum(
        1
        for verdict in verdicts
        for dimension in verdict.dimensions
        if dimension.status == "INCOMPLETE"
    )
    print(
        json.dumps(
            {
                "runs": [verdict.as_dict() for verdict in verdicts],
                "incompleteDimensions": incomplete,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _verify_judges(args: argparse.Namespace) -> int:
    definitions = load_judge_evaluators()
    results = verify_judge_evaluators(_gateway(args).client, definitions=definitions)
    drifted = [result for result in results if result.status != "MATCH"]
    print(
        json.dumps(
            {
                "evaluators": [result.as_dict() for result in results],
                "status": "MATCH" if not drifted else "DRIFTED",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 1 if drifted else 0


def _sync_live_play_reference(args: argparse.Namespace) -> int:
    mirror = build_reference_mirror(args.source_dir, args.dataset_name)
    if not args.execute:
        print(json.dumps(build_reference_dry_run_plan(mirror), ensure_ascii=False, indent=2))
        return 0
    gateway = _gateway(args)
    result = LangfuseLivePlayReferenceGateway(gateway.client).sync(mirror)
    print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
    return 0


def _run_runtime(args: argparse.Namespace) -> int:
    result = run_runtime_job(
        manifest_path=args.manifest,
        output_dir=args.output_dir,
        execute=args.execute,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["runStatus"] in {"DRY_RUN", "COMPLETE"} else 1


_HANDLERS = {
    "judge-report": _judge_report,
    "push-annotation-queue": _push_annotation_queue,
    "run-runtime": _run_runtime,
    "sync-langfuse-annotation-queue": _sync_annotation_queue,
    "sync-langfuse-live-play-reference": _sync_live_play_reference,
    "sync-langfuse-score-configs": _sync_score_configs,
    "verify-judge-evaluators": _verify_judges,
}


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] in ARCHIVED_COMMANDS:
        print(
            json.dumps(
                {
                    "status": "ARCHIVED_COMMAND",
                    "command": arguments[0],
                    "migration": (
                        "This chat-coupled generation command is preserved in the chat archive. "
                        "Use the independent run-runtime adapter when that subcommand "
                        "is available; "
                        "see MIGRATION.md for provenance and limitations."
                    ),
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2
    args = _parser().parse_args(arguments)
    try:
        return _HANDLERS[args.command](args)
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        print(
            json.dumps(
                {"runStatus": "INVALID", "error": str(error)},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["ARCHIVED_COMMANDS", "_parser", "main"]
