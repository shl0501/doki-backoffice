from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.policy import meeting_context_fact

from relationship_quest_eval.legacy import frames
from relationship_quest_eval.legacy.behavior_policy import BehaviorPolicyCompiler
from relationship_quest_eval.legacy.local_prompt_registry import LocalPromptRegistry
from relationship_quest_eval.legacy.prompt_models import CompiledPrompt, PromptBuildInput

LANGFUSE_CHARACTER_TURN_PROMPT_NAME = "relationship-quest/character-turn"
LANGFUSE_PROMPT_CONFIG_SCHEMA_VERSION = "relationship-quest-langfuse-prompt-v1"
LANGFUSE_PROMPT_TEMPLATE_VERSION = "relationship-character-turn-chat-template-v1"


class LangfusePromptError(RuntimeError):
    """Raised when the managed prompt cannot preserve the repository-owned wire."""


@dataclass(frozen=True, slots=True)
class RepositoryChatPromptDefinition:
    name: str
    prompt: tuple[dict[str, str], ...]
    config: dict[str, Any]
    labels: tuple[str, ...]
    template_digest: str
    bundle_version: str


@dataclass(frozen=True, slots=True)
class LangfusePromptSyncResult:
    status: str
    name: str
    version: int
    labels: tuple[str, ...]
    bundle_version: str
    template_digest: str

    def as_dict(self) -> dict[str, object]:
        return {
            "syncStatus": self.status,
            "promptName": self.name,
            "promptVersion": self.version,
            "labels": list(self.labels),
            "promptBundleVersion": self.bundle_version,
            "templateDigest": self.template_digest,
        }


@dataclass(frozen=True, slots=True)
class LangfuseManagedPromptBinding:
    name: str
    version: int
    label: str
    bundle_version: str
    template_digest: str
    objective_offer_enabled: bool
    prompt_client: Any

    def metadata(self) -> dict[str, object]:
        return {
            "name": self.name,
            "version": self.version,
            "label": self.label,
            "bundleVersion": self.bundle_version,
            "templateDigest": self.template_digest,
            "objectiveOfferEnabled": self.objective_offer_enabled,
        }

    def verify(
        self,
        *,
        prompt_input: PromptBuildInput,
        compiled_prompt: CompiledPrompt,
    ) -> None:
        if compiled_prompt.bundle_version != self.bundle_version:
            raise LangfusePromptError("managed prompt and compiled bundle versions differ")
        relationship_facts = BehaviorPolicyCompiler().compile(prompt_input.relationship_state)
        if prompt_input.meeting_context is not None:
            relationship_facts = (
                meeting_context_fact(prompt_input.meeting_context),
                *relationship_facts,
            )
        compile_values = {
            "scene_key": prompt_input.scene_key,
            "chapter_id": prompt_input.chapter_id,
            "relationship_facts": "\n- ".join(relationship_facts),
            "turn_no": str(prompt_input.turn_no),
            "turn_limit": str(prompt_input.turn_limit),
            "remaining_turns": str(prompt_input.turn_limit - prompt_input.turn_no),
            "current_user_message": prompt_input.current_user_message,
            "history": [message.as_dict() for message in prompt_input.recent_history],
        }
        if self.objective_offer_enabled:
            compile_values["objective_offer_instruction"] = (
                frames.render_objective_offer_instruction(
                    prompt_input.objective_offer_directive
                )
            )
        remote_messages = self.prompt_client.compile(
            **compile_values,
        )
        try:
            normalized = tuple(
                ChatMessage(
                    role=ChatRole(message["role"]),
                    content=message["content"],
                )
                for message in remote_messages
            )
        except (KeyError, TypeError, ValueError) as error:
            raise LangfusePromptError("Langfuse prompt did not compile to chat messages") from error
        if normalized != compiled_prompt.messages:
            raise LangfusePromptError(
                "Langfuse prompt compilation differs from the repository provider wire"
            )


class LangfusePromptGateway:
    """Mirrors repository prompts to Langfuse and returns verified trace bindings."""

    def __init__(self, client: Any) -> None:
        self._client = client

    @property
    def client(self) -> Any:
        return self._client

    @classmethod
    def from_environment(cls) -> LangfusePromptGateway:
        required = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL")
        missing = [name for name in required if not os.getenv(name)]
        if missing:
            raise LangfusePromptError(
                f"Langfuse prompt management requires environment variables: {', '.join(missing)}"
            )
        os.environ.setdefault("OTEL_SERVICE_NAME", "relationship-quest-chat")
        from langfuse import get_client

        client = get_client()
        if not client.auth_check():
            raise LangfusePromptError("Langfuse authentication failed")
        return cls(client)

    def sync_bundle(
        self,
        *,
        project_root: Path,
        bundle_version: str,
        label: str = "production",
    ) -> LangfusePromptSyncResult:
        if not label.strip():
            raise LangfusePromptError("Langfuse prompt label must not be empty")
        definition = build_repository_prompt_definition(
            project_root=project_root,
            bundle_version=bundle_version,
            primary_label=label,
        )
        try:
            remote = self._client.get_prompt(
                definition.name,
                label=label,
                type="chat",
                cache_ttl_seconds=0,
            )
        except Exception as error:
            if type(error).__name__ != "NotFoundError":
                raise LangfusePromptError("failed to read Langfuse prompt") from error
            remote = self._create_prompt(definition)
            status = "CREATED"
        else:
            remote_config = remote.config if isinstance(remote.config, dict) else {}
            if remote_config.get("promptBundleVersion") == bundle_version:
                _assert_remote_matches(remote, definition)
                status = "UNCHANGED"
            else:
                remote = self._create_prompt(definition)
                status = "CREATED"
        self._client.flush()
        return LangfusePromptSyncResult(
            status=status,
            name=remote.name,
            version=remote.version,
            labels=tuple(remote.labels),
            bundle_version=bundle_version,
            template_digest=definition.template_digest,
        )

    def _create_prompt(self, definition: RepositoryChatPromptDefinition) -> Any:
        return self._client.create_prompt(
            name=definition.name,
            type="chat",
            prompt=list(definition.prompt),
            labels=list(definition.labels),
            tags=["relationship-quest", "repository-managed"],
            config=definition.config,
            commit_message=f"Sync repository bundle {definition.bundle_version}",
        )

    def resolve_bundle(
        self,
        *,
        project_root: Path,
        bundle_version: str,
        label: str = "production",
    ) -> LangfuseManagedPromptBinding:
        definition = build_repository_prompt_definition(
            project_root=project_root,
            bundle_version=bundle_version,
            primary_label=label,
        )
        try:
            remote = self._client.get_prompt(
                definition.name,
                label=label,
                type="chat",
                cache_ttl_seconds=0,
            )
        except Exception as error:
            raise LangfusePromptError(
                f"Langfuse prompt label {label!r} is missing; run sync-langfuse-prompts first"
            ) from error
        _assert_remote_matches(remote, definition)
        return LangfuseManagedPromptBinding(
            name=remote.name,
            version=remote.version,
            label=label,
            bundle_version=bundle_version,
            template_digest=definition.template_digest,
            objective_offer_enabled=(
                remote.config.get("responseSchemaVersion") == "core-turn-proposal-v2"
            ),
            prompt_client=remote,
        )


def build_repository_prompt_definition(
    *,
    project_root: Path,
    bundle_version: str,
    primary_label: str = "production",
) -> RepositoryChatPromptDefinition:
    bundle = LocalPromptRegistry(project_root / "data" / "prompts").resolve(bundle_version)
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        bundle.persona_revision
    )
    model_config = LocalModelConfigRegistry(project_root / "data" / "models").resolve(
        bundle.model_config_version
    )
    author_acceptance, service_acceptance, output_acceptance = frames.acceptance_prefills(
        bundle.author_frame_version
    )
    canonical_facts = frames.render_canonical_facts(
        scene_key="{{scene_key}}",
        relationship_facts=("{{relationship_facts}}",),
        frame_version=bundle.author_frame_version,
    )
    character_and_facts = "\n\n".join(
        (
            frames.render_persona(
                persona, stage="STRANGER", frame_version=bundle.author_frame_version
            ),
            canonical_facts,
        )
    )
    prompt: tuple[dict[str, str], ...] = (
        {
            "role": "user",
            "content": frames.render_author_frame(
                persona.display_name,
                version=bundle.author_frame_version,
            ),
        },
        {"role": "assistant", "content": author_acceptance},
        {"role": "system", "content": character_and_facts},
        {
            "role": "user",
            "content": frames.render_service_contract(
                version=bundle.service_contract_version,
                chapter_id="{{chapter_id}}",
                scene_key="{{scene_key}}",
                frame_version=bundle.author_frame_version,
            ),
        },
        {"role": "assistant", "content": service_acceptance},
        {
            "role": "user",
            "content": frames.render_output_contract(
                frame_version=bundle.author_frame_version,
                response_schema_version=bundle.response_schema_version,
            ),
        },
        {"role": "assistant", "content": output_acceptance},
        {"type": "placeholder", "name": "history"},
        {
            "role": "system",
            "content": frames.render_turn_instruction_template(
                frame_version=bundle.author_frame_version,
                include_objective_offer=(
                    bundle.response_schema_version == "core-turn-proposal-v2"
                ),
            ),
        },
        {"role": "user", "content": "{{current_user_message}}"},
    )
    template_digest = _digest(prompt)
    config = {
        "schemaVersion": LANGFUSE_PROMPT_CONFIG_SCHEMA_VERSION,
        "sourceOfTruth": "repository",
        "templateVersion": LANGFUSE_PROMPT_TEMPLATE_VERSION,
        "templateDigest": template_digest,
        "promptBundleVersion": bundle.bundle_version,
        "promptBundleDigest": bundle.source_digest,
        "authorFrameVersion": bundle.author_frame_version,
        "serviceContractVersion": bundle.service_contract_version,
        "personaRevision": persona.revision,
        "personaDigest": persona.source_digest,
        "responseSchemaVersion": bundle.response_schema_version,
        "compilerVersion": bundle.compiler_version,
        "modelConfigVersion": model_config.config_version,
        "modelConfigDigest": model_config.source_digest,
        "model": model_config.model,
        "reasoningEffort": model_config.reasoning_effort,
        "maxOutputTokens": model_config.max_output_tokens,
        "ruleSetVersion": bundle.rule_set_version,
    }
    labels = tuple(dict.fromkeys((primary_label, bundle.bundle_version)))
    return RepositoryChatPromptDefinition(
        name=LANGFUSE_CHARACTER_TURN_PROMPT_NAME,
        prompt=prompt,
        config=config,
        labels=labels,
        template_digest=template_digest,
        bundle_version=bundle.bundle_version,
    )


def _assert_remote_matches(remote: Any, definition: RepositoryChatPromptDefinition) -> None:
    remote_prompt = _normalize_prompt(remote.prompt)
    local_prompt = _normalize_prompt(definition.prompt)
    if remote_prompt != local_prompt or remote.config != definition.config:
        raise LangfusePromptError(
            "Langfuse production prompt differs from the repository-pinned bundle"
        )


def _normalize_prompt(prompt: Any) -> tuple[dict[str, str], ...]:
    normalized: list[dict[str, str]] = []
    for message in prompt:
        if message.get("type") == "placeholder":
            normalized.append({"type": "placeholder", "name": message["name"]})
        else:
            normalized.append({"role": message["role"], "content": message["content"]})
    return tuple(normalized)


def _digest(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()
