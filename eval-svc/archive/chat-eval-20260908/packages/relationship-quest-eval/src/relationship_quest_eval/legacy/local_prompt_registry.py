"""File-backed combined-runtime prompt bundle registry (`data/prompts/<bundleVersion>.json`).

Lives here, not in `relationship_quest_chat.adapters.content.local_registries`, because
serving never resolves `PromptBundle` (the combined PromptIR pipeline) — only the
legacy evaluation runners and Langfuse mirrors do.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from relationship_quest_chat.domain.prompting.registry import ImmutableAssetChanged

from relationship_quest_eval.legacy.prompt_models import PromptBundle


def _load_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError(f"asset root must be an object: {path}")
    return payload, hashlib.sha256(raw).hexdigest()


def _require_exact_fields(payload: dict[str, Any], expected: frozenset[str]) -> None:
    actual = frozenset(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        raise ValueError(f"asset fields differ; missing={missing}, unknown={unknown}")


class LocalPromptRegistry:
    """Combined-runtime prompt bundle files (`data/prompts/<bundleVersion>.json`)."""

    _FIELDS = frozenset(
        {
            "bundleVersion",
            "authorFrameVersion",
            "serviceContractVersion",
            "personaRevision",
            "relationshipPolicyVersion",
            "responseSchemaVersion",
            "compilerVersion",
            "modelConfigVersion",
            "ruleSetVersion",
        }
    )

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._digests: dict[str, str] = {}

    def resolve(self, version: str) -> PromptBundle:
        path = self._directory / f"{version}.json"
        payload, digest = _load_json(path)
        _require_exact_fields(payload, self._FIELDS)
        if payload["bundleVersion"] != version:
            raise ValueError("bundle file name and bundleVersion differ")
        previous_digest = self._digests.setdefault(version, digest)
        if previous_digest != digest:
            raise ImmutableAssetChanged(f"prompt bundle {version} changed after it was pinned")
        return PromptBundle(
            bundle_version=payload["bundleVersion"],
            author_frame_version=payload["authorFrameVersion"],
            service_contract_version=payload["serviceContractVersion"],
            persona_revision=payload["personaRevision"],
            relationship_policy_version=payload["relationshipPolicyVersion"],
            response_schema_version=payload["responseSchemaVersion"],
            compiler_version=payload["compilerVersion"],
            model_config_version=payload["modelConfigVersion"],
            rule_set_version=payload["ruleSetVersion"],
            source_digest=digest,
        )


__all__ = ["LocalPromptRegistry"]
