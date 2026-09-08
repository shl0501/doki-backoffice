from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_chat.domain.model_config import WriterModelConfig

from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.response_contract_judge import (
    ResponseContractJudgeError,
)

COMPLETION_MODEL_IDENTITY_POLICY_SCHEMA = "completion-model-identity-policy-v1"
DEFAULT_COMPLETION_MODEL_IDENTITY_POLICY_NAME = (
    "causal-challenge-completion-model-identity-policy-v1"
)

_DEFAULT_POLICY_PATH = (
    repo_root()
    / "data"
    / "evaluators"
    / f"{DEFAULT_COMPLETION_MODEL_IDENTITY_POLICY_NAME}.json"
)
_ROOT_FIELDS = frozenset({"schemaVersion", "policyName", "bindings"})
_BINDING_FIELDS = frozenset(
    {
        "modelConfigVersion",
        "modelConfigDigest",
        "provider",
        "configuredModel",
        "allowedCompletionModels",
    }
)


class CompletionModelIdentityPolicyError(ResponseContractJudgeError):
    """Raised when a completion identity or its policy is not exactly pinned."""


@dataclass(frozen=True, slots=True)
class CompletionModelIdentityBinding:
    model_config_version: str
    model_config_digest: str
    provider: str
    configured_model: str
    allowed_completion_models: tuple[str, ...]

    @property
    def allowed_completion_identities(self) -> tuple[tuple[str, str], ...]:
        return tuple((self.provider, model) for model in self.allowed_completion_models)

    def validate_completion(
        self,
        *,
        provider: object,
        model: object,
        context: str,
    ) -> None:
        if provider != self.provider:
            raise CompletionModelIdentityPolicyError(
                f"{context} completion provider differs from identity policy; "
                f"expected={self.provider!r}, actual={provider!r}"
            )
        if model not in self.allowed_completion_models:
            raise CompletionModelIdentityPolicyError(
                f"{context} completion model is outside the identity allowlist; "
                f"actual={model!r}, allowed={list(self.allowed_completion_models)!r}"
            )

    def as_manifest_dict(self) -> dict[str, object]:
        return {
            "modelConfigVersion": self.model_config_version,
            "modelConfigDigest": self.model_config_digest,
            "configuredIdentity": {
                "provider": self.provider,
                "model": self.configured_model,
            },
            "allowedCompletionIdentities": [
                {"provider": provider, "model": model}
                for provider, model in self.allowed_completion_identities
            ],
        }


@dataclass(frozen=True, slots=True)
class CompletionModelIdentityPolicy:
    schema_version: str
    name: str
    source_digest: str
    bindings: tuple[CompletionModelIdentityBinding, ...]

    def binding_for(self, config: WriterModelConfig) -> CompletionModelIdentityBinding:
        matches = tuple(
            binding
            for binding in self.bindings
            if binding.model_config_version == config.config_version
        )
        if len(matches) != 1:
            raise CompletionModelIdentityPolicyError(
                "completion identity policy has no unique binding for model config "
                f"{config.config_version!r}"
            )
        binding = matches[0]
        expected = (
            binding.model_config_digest,
            binding.provider,
            binding.configured_model,
        )
        actual = (config.source_digest, config.provider, config.model)
        if actual != expected:
            raise CompletionModelIdentityPolicyError(
                "completion identity policy/model config binding differs; "
                f"configVersion={config.config_version!r}, expected={expected!r}, "
                f"actual={actual!r}"
            )
        return binding


def load_completion_model_identity_policy(
    path: Path | None = None,
) -> CompletionModelIdentityPolicy:
    policy_path = path or _DEFAULT_POLICY_PATH
    try:
        raw = policy_path.read_bytes()
        payload = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CompletionModelIdentityPolicyError(
            f"failed to read completion model identity policy: {error}"
        ) from error
    root = _object(payload, "policy")
    _exact_fields(root, _ROOT_FIELDS, "policy")
    schema_version = _text(root["schemaVersion"], "policy.schemaVersion")
    if schema_version != COMPLETION_MODEL_IDENTITY_POLICY_SCHEMA:
        raise CompletionModelIdentityPolicyError(
            "unsupported completion model identity policy schema"
        )
    name = _text(root["policyName"], "policy.policyName")
    if name != policy_path.stem:
        raise CompletionModelIdentityPolicyError(
            "completion model identity policy file name and policyName differ"
        )
    raw_bindings = root["bindings"]
    if not isinstance(raw_bindings, list) or not raw_bindings:
        raise CompletionModelIdentityPolicyError("policy.bindings must be a non-empty array")
    bindings = tuple(
        _parse_binding(item, path=f"policy.bindings[{index}]")
        for index, item in enumerate(raw_bindings)
    )
    versions = tuple(binding.model_config_version for binding in bindings)
    if len(versions) != len(set(versions)):
        raise CompletionModelIdentityPolicyError(
            "completion model identity policy config versions must be unique"
        )
    return CompletionModelIdentityPolicy(
        schema_version=schema_version,
        name=name,
        source_digest=hashlib.sha256(raw).hexdigest(),
        bindings=bindings,
    )


def _parse_binding(value: object, *, path: str) -> CompletionModelIdentityBinding:
    binding = _object(value, path)
    _exact_fields(binding, _BINDING_FIELDS, path)
    config_version = _text(binding["modelConfigVersion"], f"{path}.modelConfigVersion")
    config_digest = _text(binding["modelConfigDigest"], f"{path}.modelConfigDigest")
    if not _is_sha256(config_digest):
        raise CompletionModelIdentityPolicyError(
            f"{path}.modelConfigDigest must be a lowercase SHA-256"
        )
    provider = _text(binding["provider"], f"{path}.provider")
    configured_model = _text(binding["configuredModel"], f"{path}.configuredModel")
    allowed = _text_tuple(
        binding["allowedCompletionModels"],
        f"{path}.allowedCompletionModels",
    )
    if configured_model not in allowed:
        raise CompletionModelIdentityPolicyError(
            f"{path}.allowedCompletionModels must include configuredModel"
        )
    return CompletionModelIdentityBinding(
        model_config_version=config_version,
        model_config_digest=config_digest,
        provider=provider,
        configured_model=configured_model,
        allowed_completion_models=allowed,
    )


def _object(value: object, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CompletionModelIdentityPolicyError(f"expected object at {path}")
    return value


def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(value)
    if actual != expected:
        raise CompletionModelIdentityPolicyError(
            f"fields differ at {path}; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise CompletionModelIdentityPolicyError(f"expected canonical non-empty text at {path}")
    return value


def _text_tuple(value: object, path: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise CompletionModelIdentityPolicyError(f"expected non-empty array at {path}")
    result = tuple(_text(item, f"{path}[{index}]") for index, item in enumerate(value))
    if len(result) != len(set(result)):
        raise CompletionModelIdentityPolicyError(f"duplicate text at {path}")
    return result


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


__all__ = [
    "COMPLETION_MODEL_IDENTITY_POLICY_SCHEMA",
    "DEFAULT_COMPLETION_MODEL_IDENTITY_POLICY_NAME",
    "CompletionModelIdentityBinding",
    "CompletionModelIdentityPolicy",
    "CompletionModelIdentityPolicyError",
    "load_completion_model_identity_policy",
]
