from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry

from relationship_quest_eval.completion_model_identity_policy import (
    COMPLETION_MODEL_IDENTITY_POLICY_SCHEMA,
    CompletionModelIdentityPolicyError,
    load_completion_model_identity_policy,
)
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
POLICY_PATH = (
    PROJECT_ROOT
    / "data"
    / "evaluators"
    / "causal-challenge-completion-model-identity-policy-v1.json"
)
GENERATOR_CONFIG_VERSIONS = {
    "dialogue-gemini-3-6-flash-minimal-v1",
    "assessor-gemini-3-6-flash-low-v1",
    "final-dialogue-gemini-3-6-flash-minimal-v1",
}
JUDGE_CONFIG_VERSION = "response-contract-judge-openai-gpt-5-6-luna-low-defaulttemp-4k-v1"


def _registry() -> LocalModelConfigRegistry:
    return LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models")


def test_policy_is_hashed_and_exactly_covers_causal_generator_and_judge_configs() -> None:
    policy = load_completion_model_identity_policy()

    assert policy.schema_version == COMPLETION_MODEL_IDENTITY_POLICY_SCHEMA
    assert policy.source_digest == hashlib.sha256(POLICY_PATH.read_bytes()).hexdigest()
    assert {binding.model_config_version for binding in policy.bindings} == {
        *GENERATOR_CONFIG_VERSIONS,
        JUDGE_CONFIG_VERSION,
    }
    for binding in policy.bindings:
        assert policy.binding_for(_registry().resolve(binding.model_config_version)) == binding


@pytest.mark.parametrize(
    ("config_version", "snapshot"),
    [
        ("dialogue-gemini-3-6-flash-minimal-v1", "gemini-3.6-flash-2026-07-21"),
        ("assessor-gemini-3-6-flash-low-v1", "gemini-3.6-flash-2026-07-21"),
        ("final-dialogue-gemini-3-6-flash-minimal-v1", "gemini-3.6-flash-2026-07-21"),
        (JUDGE_CONFIG_VERSION, "gpt-5.6-luna-2026-08-01"),
    ],
)
def test_policy_accepts_only_the_explicit_adapter_snapshot_for_each_config(
    config_version: str,
    snapshot: str,
) -> None:
    policy = load_completion_model_identity_policy()
    config = _registry().resolve(config_version)
    binding = policy.binding_for(config)

    binding.validate_completion(
        provider=config.provider,
        model=config.model,
        context="test alias",
    )
    binding.validate_completion(
        provider=config.provider,
        model=snapshot,
        context="test snapshot",
    )

    with pytest.raises(CompletionModelIdentityPolicyError, match="outside the identity allowlist"):
        binding.validate_completion(
            provider=config.provider,
            model=f"{config.model}-2099-01-01",
            context="test unlisted snapshot",
        )


def test_policy_rejects_model_config_digest_drift() -> None:
    policy = load_completion_model_identity_policy()
    config = _registry().resolve("dialogue-gemini-3-6-flash-minimal-v1")

    with pytest.raises(
        CompletionModelIdentityPolicyError,
        match="policy/model config binding differs",
    ):
        policy.binding_for(replace(config, source_digest="0" * 64))


@pytest.mark.parametrize("mutation", ["schema", "unknown_field", "missing_alias"])
def test_loader_fails_closed_on_policy_schema_drift(
    tmp_path: Path,
    mutation: str,
) -> None:
    payload = json.loads(POLICY_PATH.read_text())
    if mutation == "schema":
        payload["schemaVersion"] = "completion-model-identity-policy-v2"
    elif mutation == "unknown_field":
        payload["unexpected"] = True
    else:
        payload["bindings"][0]["allowedCompletionModels"] = ["gemini-3.6-flash-2026-07-21"]
    path = tmp_path / f"{payload['policyName']}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(CompletionModelIdentityPolicyError):
        load_completion_model_identity_policy(path)
