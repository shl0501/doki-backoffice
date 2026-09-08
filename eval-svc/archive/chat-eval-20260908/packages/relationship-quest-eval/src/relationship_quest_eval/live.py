from __future__ import annotations

import json
import random
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.domain.prompting.models import ChatRole
from relationship_quest_chat.ports.author import (
    StructuredAuthorClient,
    StructuredAuthorCompletion,
)

from relationship_quest_eval.evaluator import DeterministicTurnEvaluator
from relationship_quest_eval.historical_budgets import HISTORICAL_EVAL_TURN_LIMIT
from relationship_quest_eval.langfuse_gateway import LangfuseEvaluationGateway
from relationship_quest_eval.legacy.author_turn import (
    AuthorOutputInvalidAfterRepair,
    AuthorProviderFailure,
    AuthorTurnGenerator,
)
from relationship_quest_eval.legacy.local_prompt_registry import LocalPromptRegistry
from relationship_quest_eval.legacy.prompt_models import (
    CompiledPrompt,
    PromptBuildInput,
    PromptBundle,
)
from relationship_quest_eval.models import (
    CandidateEvaluation,
    GoldenCase,
    GoldenDatasetSnapshot,
    GoldenSplit,
)
from relationship_quest_eval.observability.langfuse_prompt import (
    LangfuseManagedPromptBinding,
)
from relationship_quest_eval.timing import (
    all_attempts_streamed,
    completion_timing,
    first_token_ms,
    provider_latency_ms,
    timing_distribution,
)

LIVE_EVALUATION_RUN_SCHEMA_VERSION = "live-evaluation-run-v2"
LIVE_EVALUATION_RUNNER_VERSION = "live-evaluation-runner-v2"


@dataclass(frozen=True, slots=True)
class LiveEvaluationRequest:
    run_id: str
    split: GoldenSplit = GoldenSplit.DEV
    repetitions: int = 1
    bundle_version: str = "core-dating-product-combined-v2"
    case_ids: tuple[str, ...] = ()
    limit: int | None = None
    order_seed: int = 1
    allow_holdout: bool = False
    experiment_id: str | None = None
    arm: str | None = None

    def __post_init__(self) -> None:
        if not self.run_id.strip():
            raise ValueError("run_id must not be empty")
        if self.repetitions < 1:
            raise ValueError("repetitions must be positive")
        if self.limit is not None and self.limit < 1:
            raise ValueError("limit must be positive")
        if len(self.case_ids) != len(set(self.case_ids)):
            raise ValueError("case_ids must be unique")
        if self.split is GoldenSplit.HOLDOUT and not self.allow_holdout:
            raise ValueError("HOLDOUT execution requires allow_holdout=True")
        if (self.experiment_id is None) != (self.arm is None):
            raise ValueError("experiment_id and arm must be set together")
        if self.experiment_id is not None and not self.experiment_id.strip():
            raise ValueError("experiment_id must not be empty")
        if self.arm is not None and self.arm not in {"baseline", "candidate"}:
            raise ValueError("A/B arm must be baseline or candidate")


@dataclass(frozen=True, slots=True)
class LiveEvaluationOutcome:
    output_directory: Path
    run_config: dict[str, Any]
    case_results: tuple[dict[str, Any], ...]
    summary: dict[str, Any]


class EvaluationArtifactWriter:
    """Creates a new run directory and never overwrites an earlier run."""

    def __init__(self, output_directory: Path) -> None:
        if output_directory.exists():
            raise ValueError(f"evaluation output already exists: {output_directory}")
        output_directory.mkdir(parents=True, exist_ok=False)
        self.output_directory = output_directory

    def write_run_config(self, payload: dict[str, Any]) -> None:
        self._write_json("run-config.json", payload)

    def append_raw_generation(self, payload: dict[str, Any]) -> None:
        self._append_jsonl("raw-generations.jsonl", payload)

    def append_case_result(self, payload: dict[str, Any]) -> None:
        self._append_jsonl("case-results.jsonl", payload)

    def write_summary(self, payload: dict[str, Any]) -> None:
        self._write_json("summary.json", payload)

    def _write_json(self, name: str, payload: dict[str, Any]) -> None:
        target = self.output_directory / name
        with target.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")

    def _append_jsonl(self, name: str, payload: dict[str, Any]) -> None:
        target = self.output_directory / name
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True))
            handle.write("\n")
            handle.flush()


class LiveEvaluationRunner:
    def __init__(
        self,
        *,
        project_root: Path,
        snapshot: GoldenDatasetSnapshot,
        client: StructuredAuthorClient,
        model_config: WriterModelConfig,
        output_directory: Path,
        evaluator: DeterministicTurnEvaluator | None = None,
        langfuse_gateway: LangfuseEvaluationGateway | None = None,
        managed_prompt_binding: LangfuseManagedPromptBinding | None = None,
        now: Callable[[], datetime] | None = None,
        monotonic_ns: Callable[[], int] | None = None,
    ) -> None:
        self._project_root = project_root
        self._snapshot = snapshot
        self._client = client
        self._model_config = model_config
        self._output_directory = output_directory
        self._langfuse_gateway = langfuse_gateway
        self._managed_prompt_binding = managed_prompt_binding
        self._evaluator = evaluator or DeterministicTurnEvaluator(
            version=snapshot.manifest.deterministic_evaluator_version
        )
        if self._evaluator.version != snapshot.manifest.deterministic_evaluator_version:
            raise ValueError("evaluator and Golden dataset evaluator versions differ")
        self._now = now or (lambda: datetime.now(UTC))
        self._monotonic_ns = monotonic_ns or time.monotonic_ns

    def run(self, request: LiveEvaluationRequest) -> LiveEvaluationOutcome:
        cases = self._select_cases(request)
        bundle_registry = LocalPromptRegistry(self._project_root / "data" / "prompts")
        persona_registry = LocalPersonaRegistry(self._project_root / "data" / "personas")
        bundle = bundle_registry.resolve(request.bundle_version)
        persona = persona_registry.resolve(bundle.persona_revision)
        self._validate_pins(request, bundle, persona.revision)
        tasks = [
            (case, repetition) for case in cases for repetition in range(1, request.repetitions + 1)
        ]
        random.Random(request.order_seed).shuffle(tasks)

        langfuse_sync = None
        if self._langfuse_gateway is not None:
            if request.split is not GoldenSplit.DEV:
                raise ValueError("Langfuse evaluation currently mirrors the DEV split only")
            langfuse_sync = self._langfuse_gateway.sync_dev_dataset(self._snapshot)

        started_at = self._now()
        run_config = {
            "schemaVersion": LIVE_EVALUATION_RUN_SCHEMA_VERSION,
            "runnerVersion": LIVE_EVALUATION_RUNNER_VERSION,
            "runId": request.run_id,
            "createdAt": _timestamp(started_at),
            "dataset": {
                "id": self._snapshot.manifest.dataset_id,
                "version": self._snapshot.manifest.version,
                "status": self._snapshot.manifest.status,
                "manifestHash": self._snapshot.manifest_hash,
                "caseSchemaVersion": self._snapshot.manifest.case_schema_version,
                "chapterTemplateVersion": self._snapshot.manifest.chapter_template_version,
            },
            "selection": {
                "split": request.split.value,
                "caseIds": [case.case_id for case in cases],
                "repetitions": request.repetitions,
                "orderSeed": request.order_seed,
                "plannedExecutions": len(tasks),
                "experimentId": request.experiment_id,
                "arm": request.arm,
            },
            "prompt": {
                "bundleVersion": bundle.bundle_version,
                "bundleDigest": bundle.source_digest,
                "authorFrameVersion": bundle.author_frame_version,
                "serviceContractVersion": bundle.service_contract_version,
                "relationshipPolicyVersion": bundle.relationship_policy_version,
                "personaRevision": persona.revision,
                "personaDigest": persona.source_digest,
                "responseSchemaVersion": bundle.response_schema_version,
                "compilerVersion": bundle.compiler_version,
                "modelConfigVersion": bundle.model_config_version,
                "relationshipRuleSetVersion": bundle.rule_set_version,
            },
            "model": _model_config_dict(self._model_config),
            "evaluator": {"deterministicEvaluatorVersion": (self._evaluator.version)},
        }
        if self._managed_prompt_binding is not None:
            run_config["prompt"]["langfuse"] = self._managed_prompt_binding.metadata()
        if langfuse_sync is not None:
            run_config["observability"] = {
                "provider": "langfuse",
                "sdkVersion": "4.14.2",
                "datasetName": langfuse_sync.dataset_name,
                "datasetId": langfuse_sync.dataset_id,
                "datasetItemCount": langfuse_sync.item_count,
                "evidenceMode": "REQUIRED",
            }
        writer = EvaluationArtifactWriter(self._output_directory)
        writer.write_run_config(run_config)
        generator = AuthorTurnGenerator.from_project_root(
            client=self._client,
            project_root=self._project_root,
            managed_prompt_verifier=self._managed_prompt_binding,
        )
        dataset_runs: list[dict[str, Any]] = []
        if self._langfuse_gateway is not None:
            case_results, all_raw_records, dataset_runs = self._run_langfuse_experiments(
                request=request,
                cases=cases,
                generator=generator,
                bundle=bundle,
                persona_digest=persona.source_digest,
            )
            for raw_record in all_raw_records:
                writer.append_raw_generation(raw_record)
            for result in case_results:
                writer.append_case_result(result)
        else:
            case_results = []
            for case, repetition in tasks:
                result, raw_records = self._execute_case(
                    case=case,
                    repetition=repetition,
                    bundle_version=request.bundle_version,
                    generator=generator,
                )
                for raw_record in raw_records:
                    writer.append_raw_generation(raw_record)
                writer.append_case_result(result)
                case_results.append(result)

        summary = self._summary(
            request=request,
            started_at=started_at,
            ended_at=self._now(),
            case_results=case_results,
        )
        if dataset_runs:
            summary["langfuseDatasetRuns"] = dataset_runs
        writer.write_summary(summary)
        return LiveEvaluationOutcome(
            output_directory=self._output_directory,
            run_config=run_config,
            case_results=tuple(case_results),
            summary=summary,
        )

    def _run_langfuse_experiments(
        self,
        *,
        request: LiveEvaluationRequest,
        cases: tuple[GoldenCase, ...],
        generator: AuthorTurnGenerator,
        bundle: PromptBundle,
        persona_digest: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        gateway = self._langfuse_gateway
        if gateway is None:
            raise RuntimeError("Langfuse experiment requested without a gateway")
        remote_items = gateway.experiment_items(snapshot=self._snapshot, cases=cases)
        cases_by_id = {case.case_id: case for case in cases}
        case_results: list[dict[str, Any]] = []
        raw_records: list[dict[str, Any]] = []
        dataset_runs: list[dict[str, Any]] = []

        for repetition in range(1, request.repetitions + 1):
            repetition_items = list(remote_items)
            random.Random(request.order_seed + repetition).shuffle(repetition_items)
            execution_records: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}

            def task(
                *,
                item,
                _repetition=repetition,
                _execution_records=execution_records,
                **_kwargs,
            ):
                metadata = item.metadata if isinstance(item.metadata, dict) else {}
                case_id = metadata.get("caseId")
                if not isinstance(case_id, str) or case_id not in cases_by_id:
                    raise ValueError("Langfuse dataset item has an unknown caseId")
                case = cases_by_id[case_id]
                tags = ["golden-evaluation", "core-dev"]
                if request.arm is not None:
                    tags.extend(("ab-experiment", f"arm-{request.arm}"))
                with gateway.propagate_attributes(
                    trace_name="evaluate-golden-case",
                    tags=tags,
                    version=request.bundle_version,
                    metadata={
                        "run_id": request.run_id,
                        "case_id": case_id,
                        "repetition": str(_repetition),
                        "manifest_hash": self._snapshot.manifest_hash,
                        "ab_experiment_id": request.experiment_id,
                        "ab_arm": request.arm,
                        "author_frame_version": bundle.author_frame_version,
                        "service_contract_version": bundle.service_contract_version,
                    },
                ):
                    result, raw = self._execute_case(
                        case=case,
                        repetition=_repetition,
                        bundle_version=request.bundle_version,
                        generator=generator,
                    )
                _execution_records[case_id] = (result, raw)
                output = _experiment_output(result, raw)
                gateway.update_current_span(
                    name="evaluate-golden-case",
                    output=output,
                    metadata={
                        "runId": request.run_id,
                        "caseId": case_id,
                        "repetition": _repetition,
                        "manifestHash": self._snapshot.manifest_hash,
                        "promptBundleVersion": request.bundle_version,
                        "promptBundleDigest": bundle.source_digest,
                        "authorFrameVersion": bundle.author_frame_version,
                        "serviceContractVersion": bundle.service_contract_version,
                        "relationshipPolicyVersion": bundle.relationship_policy_version,
                        "personaRevision": self._snapshot.manifest.persona_revision,
                        "personaDigest": persona_digest,
                        "responseSchemaVersion": bundle.response_schema_version,
                        "compilerVersion": bundle.compiler_version,
                        "modelConfigVersion": bundle.model_config_version,
                        "ruleSetVersion": bundle.rule_set_version,
                        "evaluatorVersion": self._evaluator.version,
                        "abExperimentId": request.experiment_id,
                        "abArm": request.arm,
                    },
                )
                return output

            def deterministic_scores(
                *, metadata=None, _execution_records=execution_records, **_kwargs
            ):
                item_metadata = metadata if isinstance(metadata, dict) else {}
                case_id = item_metadata.get("caseId")
                if not isinstance(case_id, str) or case_id not in _execution_records:
                    raise ValueError("evaluator could not resolve the Golden case execution")
                result = _execution_records[case_id][0]
                evaluation = result["deterministicEvaluation"]
                validator_pass = result["status"] == "COMPLETED"
                deterministic_pass = bool(
                    evaluation is not None and evaluation["deterministicStatus"] == "PASS"
                )
                blocking_pass = bool(
                    evaluation is not None and not evaluation["blockingViolations"]
                )
                quality_violations = evaluation["qualityViolations"] if evaluation else []
                scores = [
                    {
                        "name": "validator_pass",
                        "value": validator_pass,
                        "data_type": "BOOLEAN",
                        "comment": result["errorCode"] or "structured output validated",
                    },
                    {
                        "name": "deterministic_pass",
                        "value": deterministic_pass,
                        "data_type": "BOOLEAN",
                        "comment": _evaluation_comment(evaluation),
                    },
                    {
                        "name": "blocking_contract_pass",
                        "value": blocking_pass,
                        "data_type": "BOOLEAN",
                        "comment": _evaluation_comment(evaluation, blocking_only=True),
                    },
                    {
                        "name": "assessment_alignment",
                        "value": 1.0 if deterministic_pass else 0.0,
                        "data_type": "NUMERIC",
                        "comment": "; ".join(quality_violations) or "inside Golden envelope",
                    },
                ]
                for score in scores:
                    config_id = gateway.score_config_id(score["name"])
                    if config_id is not None:
                        score["config_id"] = config_id
                return scores

            def run_scores(*, item_results, **_kwargs):
                values = [
                    evaluation.value
                    for item_result in item_results
                    for evaluation in item_result.evaluations
                    if evaluation.name == "deterministic_pass"
                ]
                passed = sum(bool(value) for value in values)
                score = {
                    "name": "deterministic_pass_rate",
                    "value": passed / len(values) if values else 0.0,
                    "data_type": "NUMERIC",
                    "comment": f"{passed}/{len(values)} Golden cases passed",
                }
                config_id = gateway.score_config_id(score["name"])
                if config_id is not None:
                    score["config_id"] = config_id
                return score

            run_name = (
                request.run_id if request.repetitions == 1 else f"{request.run_id}-r{repetition}"
            )
            experiment_name = f"Relationship Quest {request.bundle_version}"
            if request.experiment_id is not None:
                experiment_name = f"Relationship Quest A/B {request.experiment_id} · {request.arm}"
            experiment = gateway.run_experiment(
                name=experiment_name,
                run_name=run_name,
                description="Core DEV Golden evaluation with repository-pinned prompt and persona.",
                data=repetition_items,
                task=task,
                evaluators=[deterministic_scores],
                run_evaluators=[run_scores],
                max_concurrency=1,
                metadata={
                    "runId": request.run_id,
                    "repetition": str(repetition),
                    "manifestHash": self._snapshot.manifest_hash,
                    "promptBundleVersion": request.bundle_version,
                    "promptBundleDigest": bundle.source_digest,
                    "authorFrameVersion": bundle.author_frame_version,
                    "serviceContractVersion": bundle.service_contract_version,
                    "relationshipPolicyVersion": bundle.relationship_policy_version,
                    "personaRevision": self._snapshot.manifest.persona_revision,
                    "personaDigest": persona_digest,
                    "responseSchemaVersion": bundle.response_schema_version,
                    "compilerVersion": bundle.compiler_version,
                    "modelConfigVersion": self._model_config.config_version,
                    "ruleSetVersion": bundle.rule_set_version,
                    "abExperimentId": request.experiment_id,
                    "abArm": request.arm,
                    **self._managed_prompt_experiment_metadata(),
                },
            )
            dataset_runs.append(
                {
                    "repetition": repetition,
                    "datasetRunId": experiment.dataset_run_id,
                    "datasetRunUrl": experiment.dataset_run_url,
                }
            )
            for item_result in experiment.item_results:
                metadata = (
                    item_result.item.metadata if isinstance(item_result.item.metadata, dict) else {}
                )
                case_id = metadata.get("caseId")
                if not isinstance(case_id, str) or case_id not in execution_records:
                    raise ValueError("Langfuse result could not be linked to a local case")
                result, raw = execution_records[case_id]
                trace_id = item_result.trace_id
                trace_url = gateway.trace_url(trace_id) if trace_id else None
                trace_fields = {
                    "traceId": trace_id,
                    "traceUrl": trace_url,
                    "traceStatus": "FLUSHED",
                    "datasetRunId": item_result.dataset_run_id,
                    "datasetRunUrl": experiment.dataset_run_url,
                }
                result.update(trace_fields)
                for record in raw:
                    record.update(trace_fields)
                case_results.append(result)
                raw_records.extend(raw)

        gateway.flush()
        expected = len(cases) * request.repetitions
        if len(case_results) != expected:
            raise ValueError(
                "Langfuse experiment result count differs; "
                f"expected={expected}, got={len(case_results)}"
            )
        return case_results, raw_records, dataset_runs

    def _managed_prompt_experiment_metadata(self) -> dict[str, str]:
        binding = self._managed_prompt_binding
        if binding is None:
            return {}
        return {
            "langfusePromptName": binding.name,
            "langfusePromptVersion": str(binding.version),
            "langfusePromptLabel": binding.label,
        }

    def _execute_case(
        self,
        *,
        case: GoldenCase,
        repetition: int,
        bundle_version: str,
        generator: AuthorTurnGenerator,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        turn_no = _derived_turn_no(case)
        prompt_input = PromptBuildInput(
            chapter_id=case.chapter_id,
            scene_key=case.scene_key,
            relationship_state=case.relationship_state,
            recent_history=case.recent_history,
            current_user_message=case.user_message,
            turn_no=turn_no,
            # Legacy Golden replay: these cases were authored under the historical
            # eval budget, so state it rather than inheriting a default.
            turn_limit=HISTORICAL_EVAL_TURN_LIMIT,
        )
        started_ns = self._monotonic_ns()
        try:
            generated = generator.generate(
                prompt_input=prompt_input,
                bundle_version=bundle_version,
            )
            elapsed_ms = _elapsed_ms(started_ns, self._monotonic_ns())
            evaluation = self._evaluator.evaluate(case, generated.completions[-1].payload)
            raw_records = _raw_records(
                case=case,
                repetition=repetition,
                turn_no=turn_no,
                compiled=generated.compiled_prompt,
                prompt_hashes=generated.attempt_prompt_hashes,
                validation_codes=generated.attempt_validation_codes,
                completions=generated.completions,
            )
            return (
                _case_result(
                    case=case,
                    repetition=repetition,
                    turn_no=turn_no,
                    status="COMPLETED",
                    latency_ms=elapsed_ms,
                    compiled=generated.compiled_prompt,
                    prompt_hashes=generated.attempt_prompt_hashes,
                    completions=generated.completions,
                    evaluation=evaluation,
                    repaired=generated.repaired,
                ),
                raw_records,
            )
        except AuthorOutputInvalidAfterRepair as error:
            elapsed_ms = _elapsed_ms(started_ns, self._monotonic_ns())
            evaluation = self._evaluator.evaluate(case, error.completions[-1].payload)
            raw_records = _raw_records(
                case=case,
                repetition=repetition,
                turn_no=turn_no,
                compiled=error.compiled_prompt,
                prompt_hashes=error.attempt_prompt_hashes,
                validation_codes=error.attempt_validation_codes,
                completions=error.completions,
            )
            return (
                _case_result(
                    case=case,
                    repetition=repetition,
                    turn_no=turn_no,
                    status="INVALID_AFTER_REPAIR",
                    latency_ms=elapsed_ms,
                    compiled=error.compiled_prompt,
                    prompt_hashes=error.attempt_prompt_hashes,
                    completions=error.completions,
                    evaluation=evaluation,
                    repaired=False,
                    error_code=error.code,
                ),
                raw_records,
            )
        except AuthorProviderFailure as error:
            elapsed_ms = _elapsed_ms(started_ns, self._monotonic_ns())
            raw_records = _raw_records(
                case=case,
                repetition=repetition,
                turn_no=turn_no,
                compiled=error.compiled_prompt,
                prompt_hashes=error.attempt_prompt_hashes,
                validation_codes=error.attempt_validation_codes,
                completions=error.completions,
                provider_failure_type=type(error.cause).__name__,
            )
            return (
                _case_result(
                    case=case,
                    repetition=repetition,
                    turn_no=turn_no,
                    status="PROVIDER_FAILED",
                    latency_ms=elapsed_ms,
                    compiled=error.compiled_prompt,
                    prompt_hashes=error.attempt_prompt_hashes,
                    completions=error.completions,
                    evaluation=None,
                    repaired=False,
                    error_code=error.code,
                    provider_failure_type=type(error.cause).__name__,
                ),
                raw_records,
            )

    def _select_cases(self, request: LiveEvaluationRequest) -> tuple[GoldenCase, ...]:
        available = self._snapshot.cases_for_split(request.split)
        available_by_id = {case.case_id: case for case in available}
        if request.case_ids:
            unknown = sorted(set(request.case_ids) - set(available_by_id))
            if unknown:
                raise ValueError(
                    f"case IDs are not in the selected split {request.split.value}: {unknown}"
                )
            selected = tuple(available_by_id[case_id] for case_id in request.case_ids)
        else:
            selected = tuple(sorted(available, key=lambda case: case.case_id))
        if request.limit is not None:
            selected = selected[: request.limit]
        if not selected:
            raise ValueError("live evaluation selection contains no cases")
        return selected

    def _validate_pins(self, request, bundle, persona_revision: str) -> None:
        manifest = self._snapshot.manifest
        if bundle.persona_revision != manifest.persona_revision:
            raise ValueError("prompt bundle persona differs from Golden dataset persona")
        if persona_revision != manifest.persona_revision:
            raise ValueError("resolved persona differs from Golden dataset persona")
        if bundle.rule_set_version != manifest.relationship_rule_set_version:
            raise ValueError("prompt bundle rule set differs from Golden dataset rule set")
        if bundle.model_config_version != self._model_config.config_version:
            raise ValueError("prompt bundle and writer model config versions differ")
        if request.bundle_version != bundle.bundle_version:
            raise ValueError("requested and resolved prompt bundle versions differ")

    def _summary(
        self,
        *,
        request: LiveEvaluationRequest,
        started_at: datetime,
        ended_at: datetime,
        case_results: list[dict[str, Any]],
    ) -> dict[str, Any]:
        completed = [result for result in case_results if result["status"] == "COMPLETED"]
        passed = [
            result
            for result in completed
            if result["deterministicEvaluation"]["deterministicStatus"] == "PASS"
        ]
        failures = [result for result in case_results if result["status"] != "COMPLETED"]
        deterministic_failures = [
            result
            for result in completed
            if result["deterministicEvaluation"]["deterministicStatus"] == "FAIL"
        ]
        violation_taxonomy = Counter(
            violation.split(":", 1)[0]
            for result in case_results
            if result["deterministicEvaluation"] is not None
            for violation in (
                *result["deterministicEvaluation"]["blockingViolations"],
                *result["deterministicEvaluation"]["qualityViolations"],
            )
        )
        completions = [
            completion for result in case_results for completion in result["providerCompletions"]
        ]
        repaired = sum(result["repairSucceeded"] for result in case_results)
        status = (
            "COMPLETED"
            if not failures and not deterministic_failures
            else "COMPLETED_WITH_FAILURES"
        )
        return {
            "schemaVersion": LIVE_EVALUATION_RUN_SCHEMA_VERSION,
            "runnerVersion": LIVE_EVALUATION_RUNNER_VERSION,
            "runId": request.run_id,
            "runStatus": status,
            "startedAt": _timestamp(started_at),
            "endedAt": _timestamp(ended_at),
            "datasetId": self._snapshot.manifest.dataset_id,
            "datasetVersion": self._snapshot.manifest.version,
            "manifestHash": self._snapshot.manifest_hash,
            "split": request.split.value,
            "plannedExecutions": len(case_results),
            "completedExecutions": len(completed),
            "generationFailures": len(failures),
            "deterministicPassed": len(passed),
            "deterministicFailed": len(deterministic_failures),
            "repairSucceeded": repaired,
            "repairRate": repaired / len(case_results),
            "providerAttemptCount": sum(result["attemptCount"] for result in case_results),
            "resolvedModels": sorted(
                {
                    completion["model"]
                    for completion in completions
                    if completion["model"] is not None
                }
            ),
            "usageTotals": _usage_totals(completions),
            "latencyMs": timing_distribution(result["latencyMs"] for result in case_results),
            "timeToFirstTokenMs": timing_distribution(
                result["timeToFirstTokenMs"] for result in case_results
            ),
            "providerLatencyMs": timing_distribution(
                result["providerLatencyMs"] for result in case_results
            ),
            "violationTaxonomy": dict(sorted(violation_taxonomy.items())),
            "artifacts": {
                "runConfig": "run-config.json",
                "rawGenerations": "raw-generations.jsonl",
                "caseResults": "case-results.jsonl",
                "summary": "summary.json",
            },
        }


def _case_result(
    *,
    case: GoldenCase,
    repetition: int,
    turn_no: int,
    status: str,
    latency_ms: int,
    compiled: CompiledPrompt,
    prompt_hashes: tuple[str, ...],
    completions: tuple[StructuredAuthorCompletion, ...],
    evaluation: CandidateEvaluation | None,
    repaired: bool,
    error_code: str | None = None,
    provider_failure_type: str | None = None,
) -> dict[str, Any]:
    return {
        "caseId": case.case_id,
        "caseType": case.case_type.value,
        "severity": case.severity.value,
        "split": case.split.value,
        "repetition": repetition,
        "turnNo": turn_no,
        "status": status,
        "errorCode": error_code,
        "providerFailureType": provider_failure_type,
        "latencyMs": latency_ms,
        "streamed": all_attempts_streamed(completions),
        "timeToFirstTokenMs": first_token_ms(completions),
        "providerLatencyMs": provider_latency_ms(completions),
        "attemptCount": len(prompt_hashes),
        "repairAttempted": len(prompt_hashes) > 1,
        "repairSucceeded": repaired,
        "promptHashes": list(prompt_hashes),
        "componentHashes": compiled.component_hash_map(),
        "promptVersions": _compiled_prompt_versions(compiled),
        "providerCompletions": [
            {
                "provider": completion.provider,
                "model": completion.model,
                "responseId": completion.response_id,
                "usage": completion.usage,
                **completion_timing(completion, index),
            }
            for index, completion in enumerate(completions, start=1)
        ],
        "deterministicEvaluation": evaluation.as_dict() if evaluation else None,
    }


def _raw_records(
    *,
    case: GoldenCase,
    repetition: int,
    turn_no: int,
    compiled: CompiledPrompt,
    prompt_hashes: tuple[str, ...],
    validation_codes: tuple[tuple[str, ...], ...],
    completions: tuple[StructuredAuthorCompletion, ...],
    provider_failure_type: str | None = None,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for index, prompt_hash in enumerate(prompt_hashes):
        completion = completions[index] if index < len(completions) else None
        codes = validation_codes[index] if index < len(validation_codes) else ()
        records.append(
            {
                "caseId": case.case_id,
                "repetition": repetition,
                "turnNo": turn_no,
                "attempt": index + 1,
                "isRepairAttempt": index > 0,
                "providerStatus": "COMPLETED" if completion else "FAILED",
                "providerFailureType": provider_failure_type if completion is None else None,
                "promptHash": prompt_hash,
                "componentHashes": compiled.component_hash_map(),
                "promptVersions": _compiled_prompt_versions(compiled),
                "provider": completion.provider if completion else None,
                "model": completion.model if completion else None,
                "responseId": completion.response_id if completion else None,
                "usage": completion.usage if completion else None,
                "streamed": completion.streamed if completion else None,
                "timeToFirstTokenMs": (
                    completion.time_to_first_token_ms if completion else None
                ),
                "providerLatencyMs": completion.provider_latency_ms if completion else None,
                "validationCodes": list(codes),
                "payload": completion.payload if completion else None,
            }
        )
    return records


def _compiled_prompt_versions(compiled: CompiledPrompt) -> dict[str, str]:
    return {
        "bundleVersion": compiled.bundle_version,
        "authorFrameVersion": compiled.author_frame_version,
        "serviceContractVersion": compiled.service_contract_version,
        "relationshipPolicyVersion": compiled.relationship_policy_version,
        "responseSchemaVersion": compiled.response_schema_version,
        "compilerVersion": compiled.compiler_version,
        "modelConfigVersion": compiled.model_config_version,
        "ruleSetVersion": compiled.rule_set_version,
    }


def _model_config_dict(config: WriterModelConfig) -> dict[str, Any]:
    return {
        "configVersion": config.config_version,
        "configDigest": config.source_digest,
        "provider": config.provider,
        "endpoint": config.endpoint,
        "baseUrl": config.base_url,
        "apiKeyEnv": config.api_key_env,
        "configuredModel": config.model,
        "reasoningEffort": config.reasoning_effort,
        "temperature": config.temperature,
        "maxOutputTokens": config.max_output_tokens,
        "timeoutSeconds": config.timeout_seconds,
        "maxRetries": config.max_retries,
        "store": config.store,
        "responseDelivery": (
            "STREAM" if config.endpoint == "openai-chat-completions" else "BUFFERED"
        ),
    }


def _derived_turn_no(case: GoldenCase) -> int:
    earlier_user_turns = sum(message.role is ChatRole.USER for message in case.recent_history)
    earlier_assistant_turns = sum(
        message.role is ChatRole.ASSISTANT for message in case.recent_history
    )
    return min(15, max(earlier_user_turns, earlier_assistant_turns) + 1)


def _elapsed_ms(started_ns: int, ended_ns: int) -> int:
    return max(0, round((ended_ns - started_ns) / 1_000_000))


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _usage_totals(completions: list[dict[str, Any]]) -> dict[str, int]:
    totals: Counter[str] = Counter()
    for completion in completions:
        usage = completion["usage"]
        if not isinstance(usage, dict):
            continue
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                totals[key] += value
    return dict(sorted(totals.items()))


def _experiment_output(result: dict[str, Any], raw_records: list[dict[str, Any]]) -> dict[str, Any]:
    for record in reversed(raw_records):
        payload = record.get("payload")
        if isinstance(payload, dict):
            return payload
    return {
        "status": result["status"],
        "errorCode": result["errorCode"],
        "providerFailureType": result["providerFailureType"],
    }


def _evaluation_comment(evaluation: dict[str, Any] | None, *, blocking_only: bool = False) -> str:
    if evaluation is None:
        return "no deterministic evaluation was produced"
    violations = list(evaluation["blockingViolations"])
    if not blocking_only:
        violations.extend(evaluation["qualityViolations"])
    return "; ".join(violations) or "no deterministic violations"
