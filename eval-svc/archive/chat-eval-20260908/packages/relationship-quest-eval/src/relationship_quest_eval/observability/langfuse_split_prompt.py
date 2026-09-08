from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_SCHEMA_VERSION,
    FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
    TURN_ASSESSMENT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.content.resolvers import resolve_prompt_frame
from relationship_quest_chat.domain.prompting.bundles import LEGACY_IMPLICIT_FRAME_REVISION
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.policy import meeting_context_fact
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitCompiledPrompt,
    dialogue_output_contract,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

from relationship_quest_eval.legacy.frames import (
    PROMPT_FRAME_VERSION_V3,
    acceptance_prefills,
    render_author_frame,
    render_persona,
)
from relationship_quest_eval.legacy.split_compiler import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    ASSESSOR_PROMPT_VERSION,
    ASSESSOR_PROMPT_VERSION_V2,
    ASSESSOR_PROMPT_VERSION_V3,
    DEFAULT_ASSESSOR_PROMPT_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    DIALOGUE_PROMPT_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_PROMPT_VERSION,
    _assessor_contract,
    _assessor_contract_v3,
    _dialogue_service_contract,
    legacy_assessment_current_turn_text,
)

LANGFUSE_SPLIT_PROMPT_CONFIG_SCHEMA_VERSION = "relationship-quest-split-prompt-v1"
LANGFUSE_SPLIT_PROMPT_TEMPLATE_VERSION = "split-runtime-chat-template-v1"
DEFAULT_SPLIT_PROMPT_LABEL = "split-runtime-v2"
SPLIT_PERSONA_REVISION = "han-seoyun-musical-r4"


class SplitPromptKind(StrEnum):
    DIALOGUE = "DIALOGUE"
    ASSESSOR = "ASSESSOR"
    FINAL_DIALOGUE = "FINAL_DIALOGUE"


LANGFUSE_SPLIT_PROMPT_NAMES = {
    SplitPromptKind.DIALOGUE: "relationship-quest/first-meeting-dialogue",
    SplitPromptKind.ASSESSOR: "relationship-quest/first-meeting-assessor",
    SplitPromptKind.FINAL_DIALOGUE: "relationship-quest/first-meeting-final-dialogue",
}


@dataclass(frozen=True, slots=True)
class RepositorySplitPromptDefinition:
    kind: SplitPromptKind
    name: str
    prompt: tuple[dict[str, str], ...]
    config: dict[str, Any]
    labels: tuple[str, ...]
    template_digest: str
    prompt_version: str
    model_config_version: str


@dataclass(frozen=True, slots=True)
class LangfuseSplitPromptSyncResult:
    status: str
    kind: SplitPromptKind
    name: str
    version: int
    labels: tuple[str, ...]
    prompt_version: str
    model_config_version: str
    template_digest: str

    def as_dict(self) -> dict[str, object]:
        return {
            "syncStatus": self.status,
            "kind": self.kind.value,
            "promptName": self.name,
            "promptVersion": self.version,
            "labels": list(self.labels),
            "repositoryPromptVersion": self.prompt_version,
            "modelConfigVersion": self.model_config_version,
            "templateDigest": self.template_digest,
        }


@dataclass(frozen=True, slots=True)
class LangfuseSplitPromptBinding:
    kind: SplitPromptKind
    name: str
    version: int
    label: str
    prompt_version: str
    model_config_version: str
    template_digest: str
    prompt_client: Any

    def metadata(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "name": self.name,
            "version": self.version,
            "label": self.label,
            "promptVersion": self.prompt_version,
            "modelConfigVersion": self.model_config_version,
            "templateDigest": self.template_digest,
        }

    def verify_dialogue(
        self,
        *,
        prompt_input: DialoguePromptInput,
        compiled_prompt: SplitCompiledPrompt,
    ) -> None:
        self._verify(
            expected_kind=SplitPromptKind.DIALOGUE,
            compiled_prompt=compiled_prompt,
            compile_values={
                **_common_compile_values(prompt_input),
                "current_user_message": prompt_input.current_user_message.strip(),
            },
        )

    def verify_assessment(
        self,
        *,
        prompt_input: AssessmentPromptInput,
        compiled_prompt: SplitCompiledPrompt,
    ) -> None:
        current_pair = json.dumps(
            {
                "characterDialogue": prompt_input.character_dialogue.strip(),
                "userMessage": prompt_input.current_user_message.strip(),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        self._verify(
            expected_kind=SplitPromptKind.ASSESSOR,
            compiled_prompt=compiled_prompt,
            compile_values={
                **_common_compile_values(prompt_input),
                "current_pair": current_pair,
            },
        )

    def verify_final_dialogue(
        self,
        *,
        prompt_input: FinalDialoguePromptInput,
        compiled_prompt: SplitCompiledPrompt,
    ) -> None:
        self._verify(
            expected_kind=SplitPromptKind.FINAL_DIALOGUE,
            compiled_prompt=compiled_prompt,
            compile_values={
                **_common_compile_values(prompt_input),
                "outcome": prompt_input.outcome.value,
                "required_character_act": prompt_input.required_character_act.value,
                "response_context": prompt_input.response_context.strip(),
                "user_proposal": prompt_input.user_proposal.strip(),
            },
        )

    def _verify(
        self,
        *,
        expected_kind: SplitPromptKind,
        compiled_prompt: SplitCompiledPrompt,
        compile_values: dict[str, object],
    ) -> None:
        if self.kind is not expected_kind:
            raise LangfuseSplitPromptError("managed prompt kind differs from invocation")
        if compiled_prompt.prompt_version != self.prompt_version:
            raise LangfuseSplitPromptError("managed and local prompt versions differ")
        if compiled_prompt.model_config_version != self.model_config_version:
            raise LangfuseSplitPromptError("managed and local model configurations differ")
        remote_messages = self.prompt_client.compile(**compile_values)
        try:
            normalized = tuple(
                ChatMessage(
                    role=ChatRole(message["role"]),
                    content=message["content"],
                )
                for message in remote_messages
            )
        except (KeyError, TypeError, ValueError) as error:
            raise LangfuseSplitPromptError(
                "Langfuse split prompt did not compile to chat messages"
            ) from error
        if normalized != compiled_prompt.messages:
            raise LangfuseSplitPromptError(
                "Langfuse split prompt differs from the repository provider wire"
            )


class LangfuseSplitPromptError(RuntimeError):
    """Raised when a split managed prompt cannot preserve the repository wire."""


class LangfuseSplitPromptGateway:
    """Mirrors all three split-runtime prompts without moving production labels."""

    def __init__(self, client: Any) -> None:
        self._client = client

    @property
    def client(self) -> Any:
        return self._client

    @classmethod
    def from_environment(cls) -> LangfuseSplitPromptGateway:
        required = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL")
        missing = [name for name in required if not os.getenv(name)]
        if missing:
            raise LangfuseSplitPromptError(
                "Langfuse split prompt management requires environment variables: "
                f"{', '.join(missing)}"
            )
        os.environ.setdefault("OTEL_SERVICE_NAME", "relationship-quest-chat")
        from langfuse import get_client

        client = get_client()
        if not client.auth_check():
            raise LangfuseSplitPromptError("Langfuse authentication failed")
        return cls(client)

    def sync_all(
        self,
        *,
        project_root: Path,
        label: str = DEFAULT_SPLIT_PROMPT_LABEL,
        assessor_prompt_version: str = DEFAULT_ASSESSOR_PROMPT_VERSION,
    ) -> tuple[LangfuseSplitPromptSyncResult, ...]:
        if not label.strip() or label == "production":
            raise LangfuseSplitPromptError(
                "split prompts require a non-production candidate label"
            )
        definitions = build_repository_split_prompt_definitions(
            project_root=project_root,
            primary_label=label,
            assessor_prompt_version=assessor_prompt_version,
        )
        return self._sync_definitions(definitions, label=label)

    def _sync_definitions(
        self,
        definitions: tuple[RepositorySplitPromptDefinition, ...],
        *,
        label: str,
    ) -> tuple[LangfuseSplitPromptSyncResult, ...]:
        results: list[LangfuseSplitPromptSyncResult] = []
        for definition in definitions:
            try:
                remote = self._client.get_prompt(
                    definition.name,
                    label=label,
                    type="chat",
                    cache_ttl_seconds=0,
                )
            except Exception as error:
                if type(error).__name__ != "NotFoundError":
                    raise LangfuseSplitPromptError(
                        f"failed to read {definition.kind.value} Langfuse prompt"
                    ) from error
                remote = self._create_prompt(definition)
                status = "CREATED"
            else:
                _assert_remote_matches(remote, definition)
                status = "UNCHANGED"
            results.append(
                LangfuseSplitPromptSyncResult(
                    status=status,
                    kind=definition.kind,
                    name=remote.name,
                    version=remote.version,
                    labels=tuple(remote.labels),
                    prompt_version=definition.prompt_version,
                    model_config_version=definition.model_config_version,
                    template_digest=definition.template_digest,
                )
            )
        self._client.flush()
        return tuple(results)

    def resolve_all(
        self,
        *,
        project_root: Path,
        label: str = DEFAULT_SPLIT_PROMPT_LABEL,
        assessor_prompt_version: str = DEFAULT_ASSESSOR_PROMPT_VERSION,
    ) -> dict[SplitPromptKind, LangfuseSplitPromptBinding]:
        definitions = build_repository_split_prompt_definitions(
            project_root=project_root,
            primary_label=label,
            assessor_prompt_version=assessor_prompt_version,
        )
        return self._resolve_definitions(definitions, label=label)

    def _resolve_definitions(
        self,
        definitions: tuple[RepositorySplitPromptDefinition, ...],
        *,
        label: str,
        binding_factory: type[LangfuseSplitPromptBinding] | None = None,
    ) -> dict[SplitPromptKind, LangfuseSplitPromptBinding]:
        factory = binding_factory or LangfuseSplitPromptBinding
        bindings: dict[SplitPromptKind, LangfuseSplitPromptBinding] = {}
        for definition in definitions:
            try:
                remote = self._client.get_prompt(
                    definition.name,
                    label=label,
                    type="chat",
                    cache_ttl_seconds=0,
                )
            except Exception as error:
                raise LangfuseSplitPromptError(
                    f"missing {definition.kind.value} candidate prompt; sync it first"
                ) from error
            _assert_remote_matches(remote, definition)
            bindings[definition.kind] = factory(
                kind=definition.kind,
                name=remote.name,
                version=remote.version,
                label=label,
                prompt_version=definition.prompt_version,
                model_config_version=definition.model_config_version,
                template_digest=definition.template_digest,
                prompt_client=remote,
            )
        return bindings

    def _create_prompt(self, definition: RepositorySplitPromptDefinition) -> Any:
        return self._client.create_prompt(
            name=definition.name,
            type="chat",
            prompt=list(definition.prompt),
            labels=list(definition.labels),
            tags=["relationship-quest", "repository-managed", "split-runtime"],
            config=definition.config,
            commit_message=(
                f"Sync {definition.kind.value} {definition.prompt_version}"
            ),
        )


def build_repository_split_prompt_definitions(
    *,
    project_root: Path,
    primary_label: str = DEFAULT_SPLIT_PROMPT_LABEL,
    assessor_prompt_version: str = DEFAULT_ASSESSOR_PROMPT_VERSION,
) -> tuple[RepositorySplitPromptDefinition, ...]:
    if not primary_label.strip() or primary_label == "production":
        raise LangfuseSplitPromptError(
            "split prompt definitions require a non-production candidate label"
        )
    if assessor_prompt_version not in {
        ASSESSOR_PROMPT_VERSION,
        ASSESSOR_PROMPT_VERSION_V2,
        ASSESSOR_PROMPT_VERSION_V3,
    }:
        raise LangfuseSplitPromptError(
            f"unsupported assessor prompt version: {assessor_prompt_version}"
        )
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        SPLIT_PERSONA_REVISION
    )
    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    frame = resolve_prompt_frame(
        FileContentSource(project_root / "data"), LEGACY_IMPLICIT_FRAME_REVISION
    )
    author_acceptance, service_acceptance, output_acceptance = acceptance_prefills(
        PROMPT_FRAME_VERSION_V3
    )
    character_and_scene = "\n\n".join(
        (
            render_persona(persona, stage="STRANGER", frame_version=PROMPT_FRAME_VERSION_V3),
            _scene_contract_template(project_root),
        )
    )
    author_frame = render_author_frame(
        persona.display_name,
        version=PROMPT_FRAME_VERSION_V3,
    )
    history = {"type": "placeholder", "name": "history"}
    dialogue_prompt = (
        {"role": "user", "content": author_frame},
        {"role": "assistant", "content": author_acceptance},
        {"role": "system", "content": character_and_scene},
        {"role": "user", "content": _dialogue_service_contract()},
        {"role": "assistant", "content": service_acceptance},
        {
            "role": "user",
            "content": dialogue_output_contract(
                frame, schema_version=CHARACTER_DIALOGUE_SCHEMA_VERSION
            ),
        },
        {"role": "assistant", "content": output_acceptance},
        history,
        {
            "role": "system",
            "content": (
                "[NORMAL_DIALOGUE_TURN]\n"
                "사용자의 방금 말에 직접 반응해 한서윤이 실제로 할 대사 한 턴만 쓴다. "
                "챕터 결과를 결론내거나 다음 약속을 먼저 제안하지 않는다."
            ),
        },
        {"role": "user", "content": "{{current_user_message}}"},
    )
    if assessor_prompt_version == ASSESSOR_PROMPT_VERSION_V3:
        assessor_contract_text = _assessor_contract_v3()
        matrix_rules = RelationshipRuleSet.v2()
    else:
        assessor_contract_text = _assessor_contract()
        matrix_rules = RelationshipRuleSet.bootstrap()
    assessor_prompt = (
        {
            "role": "system",
            "content": "\n\n".join(
                (
                    assessor_contract_text,
                    render_persona(
                        persona, stage="STRANGER", frame_version=PROMPT_FRAME_VERSION_V3
                    ),
                    _scene_contract_template(project_root),
                )
            ),
        },
        history,
        {
            "role": "user",
            "content": legacy_assessment_current_turn_text(
                "{{current_pair}}",
                frame=frame,
                prompt_version=assessor_prompt_version,
                rules=matrix_rules,
            ),
        },
    )
    final_contract = (
        "[FINAL_SETTLEMENT_CONTRACT]\n"
        "게임 엔진은 이미 결과를 확정했다. 결과를 재판단하거나 더 유리하게 바꾸지 않는다.\n"
        "- outcome={{outcome}}\n"
        "- requiredCharacterAct={{required_character_act}}\n"
        "- responseContext={{response_context}}\n"
        "캐릭터의 대사는 requiredCharacterAct와 모순되면 안 된다. 내부 결과명·수치·규칙은 "
        "대사에서 말하지 않는다. 행동 지문 없이 실제 발화만 쓴다."
    )
    final_output_contract = (
        f"[STRUCTURED_OUTPUT_CONTRACT: {FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION}]\n"
        "schemaVersion, requiredCharacterAct, dialogue만 반환한다. requiredCharacterAct는 "
        "반드시 {{required_character_act}}다. dialogue는 엔진의 확정된 "
        "행동을 한서윤의 자연스러운 존댓말로 표현한다."
    )
    final_prompt = (
        {"role": "user", "content": author_frame},
        {"role": "assistant", "content": author_acceptance},
        {"role": "system", "content": character_and_scene},
        {"role": "user", "content": final_contract},
        {"role": "assistant", "content": service_acceptance},
        {"role": "user", "content": final_output_contract},
        {"role": "assistant", "content": output_acceptance},
        history,
        {"role": "user", "content": "{{user_proposal}}"},
    )
    specifications = (
        (
            SplitPromptKind.DIALOGUE,
            dialogue_prompt,
            DIALOGUE_PROMPT_VERSION,
            CHARACTER_DIALOGUE_SCHEMA_VERSION,
            DIALOGUE_MODEL_CONFIG_VERSION,
        ),
        (
            SplitPromptKind.ASSESSOR,
            assessor_prompt,
            assessor_prompt_version,
            TURN_ASSESSMENT_SCHEMA_VERSION,
            ASSESSOR_MODEL_CONFIG_VERSION,
        ),
        (
            SplitPromptKind.FINAL_DIALOGUE,
            final_prompt,
            FINAL_DIALOGUE_PROMPT_VERSION,
            FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
            FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
        ),
    )
    definitions: list[RepositorySplitPromptDefinition] = []
    for kind, prompt, prompt_version, schema_version, config_version in specifications:
        model_config = model_registry.resolve(config_version)
        template_digest = _digest(prompt)
        config = {
            "schemaVersion": LANGFUSE_SPLIT_PROMPT_CONFIG_SCHEMA_VERSION,
            "sourceOfTruth": "repository",
            "templateVersion": LANGFUSE_SPLIT_PROMPT_TEMPLATE_VERSION,
            "templateDigest": template_digest,
            "kind": kind.value,
            "promptVersion": prompt_version,
            "personaRevision": persona.revision,
            "personaDigest": persona.source_digest,
            "responseSchemaVersion": schema_version,
            "modelConfigVersion": model_config.config_version,
            "modelConfigDigest": model_config.source_digest,
            "model": model_config.model,
            "reasoningEffort": model_config.reasoning_effort,
            "maxOutputTokens": model_config.max_output_tokens,
        }
        definitions.append(
            RepositorySplitPromptDefinition(
                kind=kind,
                name=LANGFUSE_SPLIT_PROMPT_NAMES[kind],
                prompt=prompt,
                config=config,
                labels=(primary_label,),
                template_digest=template_digest,
                prompt_version=prompt_version,
                model_config_version=config_version,
            )
        )
    return tuple(definitions)


def _common_compile_values(
    prompt_input: DialoguePromptInput | AssessmentPromptInput | FinalDialoguePromptInput,
) -> dict[str, object]:
    return {
        "chapter_id": prompt_input.chapter_key,
        "scene_key": prompt_input.scene_key,
        "meeting_context": prompt_input.meeting_context.value,
        "meeting_context_fact": meeting_context_fact(prompt_input.meeting_context),
        "history": [message.as_dict() for message in prompt_input.history],
    }


def _scene_contract_template(project_root: Path) -> str:
    # Ch1-specific mirror kept in parity with domain.prompting.split._scene_contract's
    # rendering for the FIRST_MEETING_CAFE default contract/assets (relationship_stage is
    # STRANGER, relationshipCanon is empty so no CURRENT_RELATIONSHIP_FACTS section renders).
    # Reads from the same project_root as every other repository asset resolved in this
    # module (LocalPersonaRegistry, LocalModelConfigRegistry) instead of falling back to
    # template_assets.py's own package-relative default directory.
    assets = load_chapter_assets(
        "FIRST_MEETING_CAFE", directory=project_root / "data" / "chapters"
    )
    scene_fact_lines = "\n".join(f"- {fact}" for fact in assets.scene_facts)
    boundary_block = (
        "\n\n[SCENE_BOUNDARIES]\n"
        + "\n".join(f"- {rule}" for rule in assets.scene_boundaries)
        if assets.scene_boundaries
        else ""
    )
    return (
        "[SCENE_CANON]\n"
        "chapter_id={{chapter_id}}\n"
        "scene_key={{scene_key}}\n"
        "relationship_stage=STRANGER\n"
        "meeting_context={{meeting_context}}\n"
        "- {{meeting_context_fact}}\n"
        f"{scene_fact_lines}"
        f"{boundary_block}"
    )


def _assert_remote_matches(
    remote: Any,
    definition: RepositorySplitPromptDefinition,
) -> None:
    if (
        _normalize_prompt(remote.prompt) != _normalize_prompt(definition.prompt)
        or remote.config != definition.config
    ):
        raise LangfuseSplitPromptError(
            f"Langfuse {definition.kind.value} prompt differs from repository source"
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


__all__ = [
    "DEFAULT_SPLIT_PROMPT_LABEL",
    "LANGFUSE_SPLIT_PROMPT_NAMES",
    "LangfuseSplitPromptBinding",
    "LangfuseSplitPromptError",
    "LangfuseSplitPromptGateway",
    "RepositorySplitPromptDefinition",
    "SplitPromptKind",
    "build_repository_split_prompt_definitions",
]
