"""Langfuse mirror for the chapter-2 (`FIRST_DATE_MUSICAL`) split prompts.

Same repository-is-source-of-truth discipline as `langfuse_split_prompt`: the three
first-date prompts are mirrored as chat templates whose compiled output must equal the
`SplitPromptCompiler` ch2 wire byte-for-byte. The one structural difference from ch1 is
the dialogue turn block: ch2's per-turn system block varies (`[NORMAL_DIALOGUE_TURN]`
for each turn), so the template holds a
`{{dialogue_turn_block}}` variable and verification sources the block from the locally
compiled prompt itself.
"""

from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
)
from relationship_quest_chat.domain.chapter.contract import first_date_contract
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_SCHEMA_VERSION,
    FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
    TURN_ASSESSMENT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.content.resolvers import resolve_prompt_frame
from relationship_quest_chat.domain.prompting.bundles import LEGACY_IMPLICIT_FRAME_REVISION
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
    DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    FIRST_DATE_DIALOGUE_PROMPT_VERSION,
    FIRST_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
    _first_date_assessor_contract,
    _service_contract_for,
    legacy_assessment_current_turn_text,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    DEFAULT_SPLIT_PROMPT_LABEL,
    LANGFUSE_SPLIT_PROMPT_CONFIG_SCHEMA_VERSION,
    SPLIT_PERSONA_REVISION,
    LangfuseSplitPromptBinding,
    LangfuseSplitPromptError,
    LangfuseSplitPromptGateway,
    LangfuseSplitPromptSyncResult,
    RepositorySplitPromptDefinition,
    SplitPromptKind,
    _digest,
)

LANGFUSE_FIRST_DATE_PROMPT_TEMPLATE_VERSION = "first-date-chat-template-v1"

LANGFUSE_FIRST_DATE_PROMPT_NAMES = {
    SplitPromptKind.DIALOGUE: "relationship-quest/first-date-dialogue",
    SplitPromptKind.ASSESSOR: "relationship-quest/first-date-assessor",
    SplitPromptKind.FINAL_DIALOGUE: "relationship-quest/first-date-final-dialogue",
}


class FirstDatePromptBinding(LangfuseSplitPromptBinding):
    """Ch2 binding: no meeting-context variables, beat-aware dialogue turn block."""

    def verify_dialogue(
        self,
        *,
        prompt_input: DialoguePromptInput,
        compiled_prompt: SplitCompiledPrompt,
    ) -> None:
        # The compiled prompt's second-to-last message is the per-turn system block
        # ([NORMAL_DIALOGUE_TURN]) the compiler chose;
        # feeding it back into the template proves the template reproduces exactly
        # that wire for every variant without the verifier re-deriving beat state.
        self._verify(
            expected_kind=SplitPromptKind.DIALOGUE,
            compiled_prompt=compiled_prompt,
            compile_values={
                **_first_date_common_values(prompt_input),
                "dialogue_turn_block": compiled_prompt.messages[-2].content,
                "current_user_message": prompt_input.current_user_message.strip(),
            },
        )

    def verify_assessment(
        self,
        *,
        prompt_input: AssessmentPromptInput,
        compiled_prompt: SplitCompiledPrompt,
    ) -> None:
        import json as _json

        current_pair = _json.dumps(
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
                **_first_date_common_values(prompt_input),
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
                **_first_date_common_values(prompt_input),
                "outcome": prompt_input.outcome.value,
                "required_character_act": prompt_input.required_character_act.value,
                "response_context": prompt_input.response_context.strip(),
                "user_proposal": prompt_input.user_proposal.strip(),
            },
        )


class LangfuseFirstDatePromptGateway(LangfuseSplitPromptGateway):
    """Sync/resolve the three first-date prompts under their own prompt names."""

    def sync_all(  # type: ignore[override]
        self,
        *,
        project_root: Path,
        label: str = DEFAULT_SPLIT_PROMPT_LABEL,
        assessor_prompt_version: str = DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    ) -> tuple[LangfuseSplitPromptSyncResult, ...]:
        definitions = build_repository_first_date_prompt_definitions(
            project_root=project_root,
            primary_label=label,
            assessor_prompt_version=assessor_prompt_version,
        )
        return self._sync_definitions(definitions, label=label)

    def resolve_all(  # type: ignore[override]
        self,
        *,
        project_root: Path,
        label: str = DEFAULT_SPLIT_PROMPT_LABEL,
        assessor_prompt_version: str = DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    ) -> dict[SplitPromptKind, LangfuseSplitPromptBinding]:
        definitions = build_repository_first_date_prompt_definitions(
            project_root=project_root,
            primary_label=label,
            assessor_prompt_version=assessor_prompt_version,
        )
        return self._resolve_definitions(
            definitions, label=label, binding_factory=FirstDatePromptBinding
        )


def build_repository_first_date_prompt_definitions(
    *,
    project_root: Path,
    primary_label: str = DEFAULT_SPLIT_PROMPT_LABEL,
    assessor_prompt_version: str = DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
) -> tuple[RepositorySplitPromptDefinition, ...]:
    if not primary_label.strip() or primary_label == "production":
        raise LangfuseSplitPromptError(
            "first-date prompt definitions require a non-production candidate label"
        )
    if assessor_prompt_version not in {
        FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
        FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    }:
        raise LangfuseSplitPromptError(
            f"unsupported first-date assessor prompt version: {assessor_prompt_version}"
        )
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assets = load_chapter_assets(
        contract.chapter_key, directory=project_root / "data" / "chapters"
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
    stage = contract.entry_stage.value
    character_and_scene = "\n\n".join(
        (
            render_persona(persona, stage=stage, frame_version=PROMPT_FRAME_VERSION_V3),
            _first_date_scene_template(assets, stage=stage),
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
        {"role": "user", "content": _service_contract_for("first-date-v1")},
        {"role": "assistant", "content": service_acceptance},
        {
            "role": "user",
            "content": dialogue_output_contract(
                frame, schema_version=CHARACTER_DIALOGUE_SCHEMA_VERSION
            ),
        },
        {"role": "assistant", "content": output_acceptance},
        history,
        {"role": "system", "content": "{{dialogue_turn_block}}"},
        {"role": "user", "content": "{{current_user_message}}"},
    )
    matrix_rules = (
        RelationshipRuleSet.v2()
        if assessor_prompt_version == FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3
        else RelationshipRuleSet.bootstrap()
    )
    assessor_prompt = (
        {
            "role": "system",
            "content": "\n\n".join(
                (
                    _first_date_assessor_contract(
                        assets, version=assessor_prompt_version
                    ),
                    render_persona(
                        persona, stage=stage, frame_version=PROMPT_FRAME_VERSION_V3
                    ),
                    _first_date_scene_template(assets, stage=stage),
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
        "이 대사는 첫 데이트의 관계 확인에 대한 응답이다.\n"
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
        f"행동을 {persona.display_name}의 자연스러운 존댓말로 표현한다."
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
            FIRST_DATE_DIALOGUE_PROMPT_VERSION,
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
            FIRST_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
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
            "templateVersion": LANGFUSE_FIRST_DATE_PROMPT_TEMPLATE_VERSION,
            "templateDigest": template_digest,
            "kind": kind.value,
            "chapterId": contract.chapter_key,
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
                name=LANGFUSE_FIRST_DATE_PROMPT_NAMES[kind],
                prompt=prompt,
                config=config,
                labels=(primary_label,),
                template_digest=template_digest,
                prompt_version=prompt_version,
                model_config_version=config_version,
            )
        )
    return tuple(definitions)


def _first_date_common_values(
    prompt_input: DialoguePromptInput | AssessmentPromptInput | FinalDialoguePromptInput,
) -> dict[str, object]:
    return {
        "chapter_id": prompt_input.chapter_key,
        "scene_key": prompt_input.scene_key,
        "history": [message.as_dict() for message in prompt_input.history],
    }


def _first_date_scene_template(assets: ChapterPromptAssets, *, stage: str) -> str:
    # Parity mirror of domain.prompting.split._scene_contract for the ch2
    # contract/assets: no meeting-context lines, plus the authored
    # CURRENT_RELATIONSHIP_FACTS and ACTIVITY_CANDIDATES sections.
    scene_fact_lines = "\n".join(f"- {fact}" for fact in assets.scene_facts)
    parts = [
        "[SCENE_CANON]\n"
        "chapter_id={{chapter_id}}\n"
        "scene_key={{scene_key}}\n"
        f"relationship_stage={stage}\n"
        f"{scene_fact_lines}"
    ]
    if assets.scene_boundaries:
        boundary_lines = "\n".join(f"- {rule}" for rule in assets.scene_boundaries)
        parts.append(f"[SCENE_BOUNDARIES]\n{boundary_lines}")
    if assets.relationship_canon:
        relationship_facts = "\n".join(f"- {fact}" for fact in assets.relationship_canon)
        parts.append(f"[CURRENT_RELATIONSHIP_FACTS]\n{relationship_facts}")
    if assets.activity_candidates:
        candidate_lines = "\n".join(
            f"- {candidate.title}: {candidate.canon}"
            for candidate in assets.activity_candidates
        )
        parts.append(f"[ACTIVITY_CANDIDATES]\n{candidate_lines}")
    return "\n\n".join(parts)


__all__ = [
    "LANGFUSE_FIRST_DATE_PROMPT_NAMES",
    "LANGFUSE_FIRST_DATE_PROMPT_TEMPLATE_VERSION",
    "FirstDatePromptBinding",
    "LangfuseFirstDatePromptGateway",
    "build_repository_first_date_prompt_definitions",
]
