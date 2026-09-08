from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_eval.paths import package_resource_path

EVALUATOR_FILENAMES = (
    "persona-consistency-judge-v2.json",
    "response-grounding-judge-v2.json",
)

_DEFAULT_ROOT = package_resource_path("evaluators")

_PAGE_LIMIT = 100


class JudgeEvaluatorError(RuntimeError):
    """Raised when a judge definition is unusable or cannot be compared."""


@dataclass(frozen=True, slots=True)
class JudgeEvaluatorDefinition:
    name: str
    score_name: str
    prompt: str
    output_definition: dict[str, Any]
    model_config: dict[str, Any]


@dataclass(frozen=True, slots=True)
class EvaluatorDriftResult:
    name: str
    status: str
    differences: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "status": self.status,
            "differences": list(self.differences),
        }


def load_judge_evaluators(root: Path | None = None) -> tuple[JudgeEvaluatorDefinition, ...]:
    """Read the repository-owned judge definitions.

    Langfuse evaluators carry their prompt inline and have no managed-prompt reference,
    so the repository copy is the only version-controlled form of this text. The loader
    fails on an incomplete definition rather than shipping a half-specified judge: a
    missing modelConfig would make `verify-judge-evaluators` compare against nothing.
    """
    directory = root or _DEFAULT_ROOT
    definitions: list[JudgeEvaluatorDefinition] = []
    for filename in EVALUATOR_FILENAMES:
        path = directory / filename
        if not path.is_file():
            raise JudgeEvaluatorError(f"judge evaluator definition not found: {path}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        for required in ("evaluatorName", "scoreName", "prompt", "outputDefinition", "modelConfig"):
            if not payload.get(required):
                raise JudgeEvaluatorError(f"{filename} is missing {required}")
        definitions.append(
            JudgeEvaluatorDefinition(
                name=str(payload["evaluatorName"]),
                score_name=str(payload["scoreName"]),
                prompt=str(payload["prompt"]),
                output_definition=dict(payload["outputDefinition"]),
                model_config=dict(payload["modelConfig"]),
            )
        )
    return tuple(definitions)


def verify_judge_evaluators(
    client: Any,
    *,
    definitions: Sequence[JudgeEvaluatorDefinition],
) -> tuple[EvaluatorDriftResult, ...]:
    """Compare each repository definition against the newest remote version.

    The remote evaluator is created by hand in the Langfuse UI, so the copy that actually
    scores can drift from the reviewed text without anything failing. This is the only
    thing that notices.
    """
    remote_by_name = _remote_by_name(client)
    results: list[EvaluatorDriftResult] = []
    for definition in definitions:
        remote = remote_by_name.get(definition.name)
        if remote is None:
            results.append(EvaluatorDriftResult(definition.name, "MISSING", ()))
            continue
        differences: list[str] = []
        if getattr(remote, "prompt", None) != definition.prompt:
            differences.append("prompt")
        # NOT `remote.model_config` — that name is taken by pydantic's own ConfigDict and
        # returns {'protected_namespaces': (), ...}, which would compare unequal forever.
        # The API field is aliased to `model_config_` on the SDK model.
        remote_model = getattr(remote, "model_config_", None) or {}
        if _canonical(remote_model) != _canonical(definition.model_config):
            differences.append("modelConfig")
        # The 1-3 range is declared here, not in the prompt, and nothing downstream can
        # detect that it moved: judge_report flags a regression on `value <= 1.0`, so a
        # remote widening to 1-5 makes the judge emit 4s while every run still reports OK.
        # Comparing the prompt alone would leave that edit invisible to the one command
        # whose job is to notice a hand-edited evaluator drifting from the reviewed copy.
        remote_output = getattr(remote, "output_definition", None) or {}
        if _canonical(remote_output) != _canonical(definition.output_definition):
            differences.append("outputDefinition")
        results.append(
            EvaluatorDriftResult(
                definition.name,
                "MATCH" if not differences else "DRIFTED",
                tuple(differences),
            )
        )
    return tuple(results)


def _as_plain_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    dump = getattr(value, "model_dump", None)
    return dict(dump()) if callable(dump) else {}


def _snake(key: str) -> str:
    return "".join(f"_{c.lower()}" if c.isupper() else c for c in key)


def _canonical(value: Any) -> Any:
    """Both sides of the comparison, reduced to one key convention.

    The repository files use the API's wire names (`dataType`) while the SDK hands back
    the same payload under Python names (`data_type`). Comparing them raw reports drift on
    every run, and a drift check that always cries wolf is worth no more than none at all.
    """
    if hasattr(value, "model_dump") and callable(value.model_dump):
        value = value.model_dump()
    if isinstance(value, dict):
        return {_snake(str(k)): _canonical(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    return value


def _remote_by_name(client: Any) -> dict[str, Any]:
    collected: dict[str, Any] = {}
    page = 1
    while True:
        # `client.api.unstable.evaluators`, not `client.api.unstable_evaluators`.
        response = client.api.unstable.evaluators.list(page=page, limit=_PAGE_LIMIT)
        batch = list(getattr(response, "data", ()) or ())
        for evaluator in batch:
            # Re-creating an evaluator under the same name produces a newer version and
            # the list may return several; the highest version wins, matching what a rule
            # is auto-migrated to.
            previous = collected.get(evaluator.name)
            if previous is None or int(getattr(evaluator, "version", 0) or 0) >= int(
                getattr(previous, "version", 0) or 0
            ):
                collected[evaluator.name] = evaluator
        if len(batch) < _PAGE_LIMIT:
            return collected
        page += 1


__all__ = [
    "EVALUATOR_FILENAMES",
    "EvaluatorDriftResult",
    "JudgeEvaluatorDefinition",
    "JudgeEvaluatorError",
    "load_judge_evaluators",
    "verify_judge_evaluators",
]
