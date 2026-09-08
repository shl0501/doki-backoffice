from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_eval.chapter_models import (
    GoldenAssumptionSource,
    GoldenResponseContract,
)
from relationship_quest_eval.golden_conversation import response_contract_dict
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.response_contract_scoring import (
    response_contract_digest,
    response_digest,
)

RESPONSE_CONTRACT_JUDGE_DEFINITION_SCHEMA = "response-contract-judge-definition-v2"
RESPONSE_CONTRACT_JUDGMENT_SCHEMA = "response-contract-judgment-v2"

_DEFINITION_PATH = (
    repo_root() / "data" / "evaluators" / "response-contract-judge-v2.json"
)
_EFFECTIVE_EVALUATOR_COMPONENTS = (
    ("evaluation", "response_contract_judge.py"),
    ("evaluation", "response_contract_worker.py"),
    ("evaluation", "response_contract_scoring.py"),
    ("evaluation", "causal_challenge_report.py"),
    ("evaluation", "causal_challenge_sources.py"),
    ("evaluation", "causal_challenge_models.py"),
    ("evaluation", "golden_conversation.py"),
    ("evaluation", "chapter_models.py"),
    ("domain/prompting", "models.py"),
    ("domain/chapter", "transcript.py"),
    ("domain/chapter", "template_assets.py"),
)
_DEFINITION_FIELDS = frozenset(
    {
        "evaluatorName",
        "schemaVersion",
        "type",
        "prompt",
        "outputSchemaVersion",
        "modelPolicy",
    }
)
_MODEL_POLICY_FIELDS = frozenset({"blindFields", "temperature", "maximumAttempts"})


class ResponseContractJudgeError(ValueError):
    """Raised when the structured response-contract judge cannot be run safely."""


@dataclass(frozen=True, slots=True)
class ResponseContractJudgeDefinition:
    name: str
    source_digest: str
    prompt: str
    output_schema_version: str
    blind_fields: tuple[str, ...]
    temperature: float | None
    maximum_attempts: int


@dataclass(frozen=True, slots=True)
class CanonicalScoringSource:
    source_id: str
    source_type: GoldenAssumptionSource
    text: str
    digest: str

    @classmethod
    def from_text(
        cls,
        *,
        source_id: str,
        source_type: GoldenAssumptionSource,
        text: str,
    ) -> CanonicalScoringSource:
        if not source_id.strip() or not text.strip():
            raise ResponseContractJudgeError("canonical source id and text must not be blank")
        return cls(
            source_id=source_id,
            source_type=source_type,
            text=text,
            digest=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "sourceId": self.source_id,
            "sourceType": self.source_type.value,
            "digest": self.digest,
            "text": self.text,
        }


def load_response_contract_judge_definition(
    path: Path | None = None,
) -> ResponseContractJudgeDefinition:
    definition_path = path or _DEFINITION_PATH
    try:
        raw = definition_path.read_bytes()
        payload = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ResponseContractJudgeError(
            f"failed to read response-contract judge definition: {error}"
        ) from error
    root = _object(payload, "definition")
    _exact_fields(root, _DEFINITION_FIELDS, "definition")
    if root["schemaVersion"] != RESPONSE_CONTRACT_JUDGE_DEFINITION_SCHEMA:
        raise ResponseContractJudgeError("unsupported response-contract judge definition")
    if root["type"] != "offline_structured_judge":
        raise ResponseContractJudgeError("response-contract judge must be offline structured")
    if root["outputSchemaVersion"] != RESPONSE_CONTRACT_JUDGMENT_SCHEMA:
        raise ResponseContractJudgeError("unexpected response-contract judgment schema")
    policy = _object(root["modelPolicy"], "definition.modelPolicy")
    _exact_fields(policy, _MODEL_POLICY_FIELDS, "definition.modelPolicy")
    blind_fields = _text_tuple(policy["blindFields"], "definition.modelPolicy.blindFields")
    required_blind = {
        "model",
        "provider",
        "arm",
        "referenceMessage",
        "nextUserMessage",
        "expectedOutcome",
        "outcomeLabel",
    }
    if not required_blind <= set(blind_fields):
        raise ResponseContractJudgeError("judge definition exposes a biasing blind field")
    temperature = policy["temperature"]
    attempts = policy["maximumAttempts"]
    if temperature is not None:
        raise ResponseContractJudgeError(
            "response-contract judge temperature must be null for the pinned reasoning model"
        )
    if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts not in {1, 2}:
        raise ResponseContractJudgeError("response-contract judge retry cap must be one or two")
    return ResponseContractJudgeDefinition(
        name=_text(root["evaluatorName"], "definition.evaluatorName"),
        source_digest=_effective_evaluator_digest(raw),
        prompt=_text(root["prompt"], "definition.prompt"),
        output_schema_version=str(root["outputSchemaVersion"]),
        blind_fields=blind_fields,
        temperature=None,
        maximum_attempts=attempts,
    )


def _component_path(parent: str, name: str) -> Path:
    if parent == "evaluation":
        return Path(__file__).resolve().parent / name
    import relationship_quest_chat

    return Path(relationship_quest_chat.__file__).resolve().parent / parent / name


def _effective_evaluator_digest(
    definition_raw: bytes,
    *,
    package_directory: Path | None = None,
    component_bytes: Mapping[str, bytes] | None = None,
) -> str:
    """Hash every local component that can change effective judging behavior.

    Byte-level invalidation is deliberately conservative: prompt construction,
    anti-injection text, repair behavior, schema/scoring, and source assembly all
    invalidate prior human calibration even when their public versions do not move.
    """

    component_names = tuple(f"{parent}/{name}" for parent, name in _EFFECTIVE_EVALUATOR_COMPONENTS)
    components = component_bytes or {
        f"{parent}/{name}": (
            (package_directory / parent / name) if package_directory is not None
            else _component_path(parent, name)
        ).read_bytes()
        for parent, name in _EFFECTIVE_EVALUATOR_COMPONENTS
    }
    if set(components) != set(component_names):
        raise ResponseContractJudgeError(
            "effective evaluator component coverage differs from the policy"
        )
    digest = hashlib.sha256()
    inputs = (("response-contract-judge-definition.json", definition_raw),)
    for name, raw in (
        *inputs,
        *((name, components[name]) for name in component_names),
    ):
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(raw)
        digest.update(b"\0")
    return digest.hexdigest()


def build_response_contract_judge_input(
    *,
    contract: GoldenResponseContract,
    response_text: str,
    sources: Sequence[CanonicalScoringSource],
) -> dict[str, object]:
    """Build a blinded input; the reference answer and next user utterance never enter it."""
    if not response_text.strip():
        raise ResponseContractJudgeError("evaluated response must not be blank")
    by_id = {source.source_id: source for source in sources}
    if len(by_id) != len(sources):
        raise ResponseContractJudgeError("canonical scoring source ids must be unique")
    permitted = contract.assumptions.allowed_sources
    unexpected = [source.source_id for source in sources if source.source_type not in permitted]
    if unexpected:
        raise ResponseContractJudgeError(
            f"scoring sources are outside contract.allowedSources: {sorted(unexpected)}"
        )
    contract_payload = response_contract_dict(contract)
    contract_payload.pop("referenceMessage")
    connection = dict(contract_payload.pop("nextUserConnection"))
    # The semantic judge may know which meanings feed a bridge, but not the authored next
    # utterance or its evidence. Bridge validity is synthesized after semantic judgment.
    connection.pop("evidence")
    contract_payload["bridge"] = connection
    return {
        "schemaVersion": "response-contract-judge-input-v2",
        "contractDigest": response_contract_digest(contract),
        "responseDigest": response_digest(response_text),
        "contextDigest": scoring_context_digest(sources),
        "contract": contract_payload,
        "actualResponse": response_text,
        "canonicalSources": [source.as_dict() for source in sources],
    }


def scoring_context_digest(sources: Sequence[CanonicalScoringSource]) -> str:
    payload = [source.as_dict() for source in sorted(sources, key=lambda item: item.source_id)]
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _object(value: object, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ResponseContractJudgeError(f"expected object at {path}")
    return value


def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(value)
    if actual != expected:
        raise ResponseContractJudgeError(
            f"fields differ at {path}; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ResponseContractJudgeError(f"expected non-empty text at {path}")
    return value.strip()


def _text_tuple(value: object, path: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ResponseContractJudgeError(f"expected array at {path}")
    result = tuple(_text(item, f"{path}[{index}]") for index, item in enumerate(value))
    if len(result) != len(set(result)):
        raise ResponseContractJudgeError(f"duplicate text at {path}")
    return result


__all__ = [
    "CanonicalScoringSource",
    "RESPONSE_CONTRACT_JUDGE_DEFINITION_SCHEMA",
    "RESPONSE_CONTRACT_JUDGMENT_SCHEMA",
    "ResponseContractJudgeDefinition",
    "ResponseContractJudgeError",
    "build_response_contract_judge_input",
    "load_response_contract_judge_definition",
    "scoring_context_digest",
]
