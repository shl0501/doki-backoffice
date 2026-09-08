"""Pure repository mirror for the legacy r4 chapter-3 split prompt wire."""

from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
)
from relationship_quest_chat.application.chapter_runtime import (
    SPLIT_RUNTIME_CONTRACT_VERSION,
)
from relationship_quest_chat.domain.chapter.contract import some_date_contract
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_SCHEMA_VERSION,
    FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
    TURN_ASSESSMENT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitCompiledPrompt,
)

from relationship_quest_eval.legacy.split_compiler import (
    SOME_DATE_ASSESSOR_PROMPT_VERSION,
    SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
)
from relationship_quest_eval.local_prompt_blueprint import (
    build_missing_local_prompt_blueprints,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    LANGFUSE_SPLIT_PROMPT_CONFIG_SCHEMA_VERSION,
    LangfuseSplitPromptBinding,
    LangfuseSplitPromptError,
    LangfuseSplitPromptGateway,
    LangfuseSplitPromptSyncResult,
    RepositorySplitPromptDefinition,
    SplitPromptKind,
)

LANGFUSE_SOME_DATE_PROMPT_TEMPLATE_VERSION = "some-date-chat-template-v1"
DEFAULT_SOME_DATE_PROMPT_LABEL = "persona-r5-evaluation-baseline"
LANGFUSE_SOME_DATE_PROMPT_NAMES = {
    SplitPromptKind.DIALOGUE: "relationship-quest/some-date-dialogue",
    SplitPromptKind.ASSESSOR: "relationship-quest/some-date-assessor",
    SplitPromptKind.FINAL_DIALOGUE: "relationship-quest/some-date-final-dialogue",
}

_RESPONSE_SCHEMA_VERSIONS = {
    SplitPromptKind.DIALOGUE: CHARACTER_DIALOGUE_SCHEMA_VERSION,
    SplitPromptKind.ASSESSOR: TURN_ASSESSMENT_SCHEMA_VERSION,
    SplitPromptKind.FINAL_DIALOGUE: FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
}


class SomeDatePromptBinding(LangfuseSplitPromptBinding):
    def _verify(
        self,
        *,
        expected_kind: SplitPromptKind,
        compiled_prompt: SplitCompiledPrompt,
        compile_values: dict[str, object],
    ) -> None:
        if compiled_prompt.response_schema_version != _RESPONSE_SCHEMA_VERSIONS[expected_kind]:
            raise LangfuseSplitPromptError("managed and local response schema version differs")
        if compiled_prompt.prompt_hash != hash_messages(compiled_prompt.messages):
            raise LangfuseSplitPromptError("local compiled prompt hash differs from its wire")
        super()._verify(
            expected_kind=expected_kind,
            compiled_prompt=compiled_prompt,
            compile_values=compile_values,
        )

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
                **_common_values(prompt_input),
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
            compile_values={**_common_values(prompt_input), "current_pair": current_pair},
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
                **_common_values(prompt_input),
                "outcome": prompt_input.outcome.value,
                "required_character_act": prompt_input.required_character_act.value,
                "response_context": prompt_input.response_context.strip(),
                "user_proposal": prompt_input.user_proposal.strip(),
            },
        )


class LangfuseSomeDatePromptGateway(LangfuseSplitPromptGateway):
    def sync_all(  # type: ignore[override]
        self,
        *,
        project_root: Path,
        label: str = DEFAULT_SOME_DATE_PROMPT_LABEL,
        assessor_prompt_version: str = SOME_DATE_ASSESSOR_PROMPT_VERSION,
    ) -> tuple[LangfuseSplitPromptSyncResult, ...]:
        definitions = build_repository_some_date_prompt_definitions(
            project_root=project_root,
            primary_label=label,
            assessor_prompt_version=assessor_prompt_version,
        )
        return self._sync_definitions(definitions, label=label)

    def resolve_all(  # type: ignore[override]
        self,
        *,
        project_root: Path,
        label: str = DEFAULT_SOME_DATE_PROMPT_LABEL,
        assessor_prompt_version: str = SOME_DATE_ASSESSOR_PROMPT_VERSION,
    ) -> dict[SplitPromptKind, LangfuseSplitPromptBinding]:
        definitions = build_repository_some_date_prompt_definitions(
            project_root=project_root,
            primary_label=label,
            assessor_prompt_version=assessor_prompt_version,
        )
        return self._resolve_definitions(
            definitions,
            label=label,
            binding_factory=SomeDatePromptBinding,
        )


def build_repository_some_date_prompt_definitions(
    *,
    project_root: Path,
    primary_label: str = DEFAULT_SOME_DATE_PROMPT_LABEL,
    assessor_prompt_version: str = SOME_DATE_ASSESSOR_PROMPT_VERSION,
) -> tuple[RepositorySplitPromptDefinition, ...]:
    if not primary_label.strip() or primary_label.strip() == "production":
        raise LangfuseSplitPromptError("some-date prompts require a non-production baseline label")
    if assessor_prompt_version not in {
        SOME_DATE_ASSESSOR_PROMPT_VERSION,
        SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    }:
        raise LangfuseSplitPromptError(
            f"unsupported some-date assessor prompt version: {assessor_prompt_version}"
        )
    contract = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )
    model_registry = LocalModelConfigRegistry(project_root / "data" / "models")
    blueprints = tuple(
        blueprint
        for blueprint in build_missing_local_prompt_blueprints(
            project_root,
            some_date_assessor_prompt_version=assessor_prompt_version,
            quest_revision="han-seoyun-quest-v6",
        )
        if blueprint.key.arm == "baseline"
    )
    if len(blueprints) != 3:
        raise LangfuseSplitPromptError("legacy Ch3 blueprint coverage differs")

    definitions: list[RepositorySplitPromptDefinition] = []
    for blueprint in blueprints:
        model_config = model_registry.resolve(blueprint.model_config_version)
        kind = blueprint.key.prompt_kind
        config = {
            "schemaVersion": LANGFUSE_SPLIT_PROMPT_CONFIG_SCHEMA_VERSION,
            "sourceOfTruth": "repository",
            "templateVersion": LANGFUSE_SOME_DATE_PROMPT_TEMPLATE_VERSION,
            "templateDigest": blueprint.template_digest,
            "kind": kind.value,
            "chapterId": contract.chapter_key,
            "promptVersion": blueprint.prompt_version,
            "personaRevision": persona.revision,
            "personaDigest": persona.source_digest,
            "responseSchemaVersion": _RESPONSE_SCHEMA_VERSIONS[kind],
            "modelConfigVersion": model_config.config_version,
            "modelConfigDigest": model_config.source_digest,
            "model": model_config.model,
            "reasoningEffort": model_config.reasoning_effort,
            "maxOutputTokens": model_config.max_output_tokens,
            "transcriptPolicyVersion": "legacy-relationship-canon-v1",
            "runtimeContractVersion": SPLIT_RUNTIME_CONTRACT_VERSION,
            "chapterSettlementRuleSetVersion": contract.settlement_rule_set_version,
        }
        definitions.append(
            RepositorySplitPromptDefinition(
                kind=kind,
                name=blueprint.name,
                prompt=blueprint.as_wire(),
                config=config,
                labels=(primary_label,),
                template_digest=blueprint.template_digest,
                prompt_version=blueprint.prompt_version,
                model_config_version=blueprint.model_config_version,
            )
        )
    return tuple(definitions)


def _common_values(
    prompt_input: DialoguePromptInput | AssessmentPromptInput | FinalDialoguePromptInput,
) -> dict[str, object]:
    return {
        "chapter_id": prompt_input.chapter_key,
        "scene_key": prompt_input.scene_key,
        "history": [message.as_dict() for message in prompt_input.history],
    }


__all__ = [
    "DEFAULT_SOME_DATE_PROMPT_LABEL",
    "LANGFUSE_SOME_DATE_PROMPT_NAMES",
    "LANGFUSE_SOME_DATE_PROMPT_TEMPLATE_VERSION",
    "LangfuseSomeDatePromptGateway",
    "SomeDatePromptBinding",
    "build_repository_some_date_prompt_definitions",
]
