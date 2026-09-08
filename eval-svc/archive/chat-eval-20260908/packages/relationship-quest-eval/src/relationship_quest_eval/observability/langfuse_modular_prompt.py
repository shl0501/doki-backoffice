"""Repository-owned managed prompt mirrors for the r5 modular split runtime.

This module is deliberately client-agnostic.  It turns the pure local prompt
blueprints into Langfuse-compatible definitions, and it verifies a resolved fake or
remote prompt against the exact ``SplitPromptCompiler`` provider wire before any
author client is allowed to run.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.application.chapter_runtime import (
    SPLIT_RUNTIME_CONTRACT_VERSION,
)
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.transcript import (
    CARRYOVER_POLICIES,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
    FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
    TURN_ASSESSMENT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import ChatRole
from relationship_quest_chat.domain.prompting.modular_frames import (
    render_prior_chapter_messages,
)
from relationship_quest_chat.domain.prompting.policy import meeting_context_fact
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitCompiledPrompt,
)

from relationship_quest_eval.local_prompt_blueprint import (
    ArmPromptKey,
    LocalChatPromptBlueprint,
    build_missing_local_prompt_blueprints,
)
from relationship_quest_eval.observability.langfuse_first_date_prompt import (
    LANGFUSE_FIRST_DATE_PROMPT_NAMES,
)
from relationship_quest_eval.observability.langfuse_some_date_prompt import (
    LANGFUSE_SOME_DATE_PROMPT_NAMES,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    LANGFUSE_SPLIT_PROMPT_CONFIG_SCHEMA_VERSION,
    LANGFUSE_SPLIT_PROMPT_NAMES,
    LangfuseSplitPromptBinding,
    LangfuseSplitPromptError,
    LangfuseSplitPromptGateway,
    LangfuseSplitPromptSyncResult,
    RepositorySplitPromptDefinition,
    SplitPromptKind,
    _assert_remote_matches,
)

LANGFUSE_MODULAR_PROMPT_TEMPLATE_VERSION = "modular-split-chat-template-v1"
DEFAULT_MODULAR_PROMPT_LABEL = "persona-r5-evaluation-candidate"

_CHAPTER_CONTRACTS = {
    contract.chapter_key: contract
    for contract in (
        first_meeting_contract(),
        first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
    )
}
_PROFILE_REVISIONS = {
    "FIRST_MEETING_CAFE": "han-seoyun-first-meeting-r1",
    "FIRST_DATE_MUSICAL": "han-seoyun-first-date-r1",
    "SOME_DATE_YAJANG": "han-seoyun-some-date-r1",
}
_RESPONSE_SCHEMA_VERSIONS = {
    SplitPromptKind.DIALOGUE: CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
    SplitPromptKind.ASSESSOR: TURN_ASSESSMENT_SCHEMA_VERSION,
    SplitPromptKind.FINAL_DIALOGUE: FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
}
_BASELINE_PROMPT_NAMES = {
    "FIRST_MEETING_CAFE": LANGFUSE_SPLIT_PROMPT_NAMES,
    "FIRST_DATE_MUSICAL": LANGFUSE_FIRST_DATE_PROMPT_NAMES,
    "SOME_DATE_YAJANG": LANGFUSE_SOME_DATE_PROMPT_NAMES,
}


@dataclass(frozen=True, slots=True)
class ModularPromptBinding(LangfuseSplitPromptBinding):
    """One candidate arm/chapter/role binding with immutable local pins."""

    key: ArmPromptKey
    blueprint: LocalChatPromptBlueprint
    response_schema_version: str
    persona_revision: str
    persona_digest: str
    relationship_profile_revision: str
    relationship_profile_digest: str
    transcript_policy_version: str

    def metadata(self) -> dict[str, object]:
        # Explicit base call, not zero-arg super(): @dataclass(slots=True) rebuilds the
        # class, so the __class__ cell super() closes over points at the pre-decoration
        # class and raises TypeError at runtime.
        return {
            **LangfuseSplitPromptBinding.metadata(self),
            "arm": self.key.arm,
            "chapterId": self.key.chapter_id,
            "responseSchemaVersion": self.response_schema_version,
            "personaRevision": self.persona_revision,
            "personaDigest": self.persona_digest,
            "relationshipProfileRevision": self.relationship_profile_revision,
            "relationshipProfileDigest": self.relationship_profile_digest,
            "transcriptPolicyVersion": self.transcript_policy_version,
        }

    def verify_dialogue(
        self,
        *,
        prompt_input: DialoguePromptInput,
        compiled_prompt: SplitCompiledPrompt,
    ) -> None:
        values = {
            **self._common_values(prompt_input, compiled_prompt),
            "current_user_message": prompt_input.current_user_message.strip(),
        }
        if "dialogue_turn_block" in self.blueprint.placeholder_names:
            if (
                len(compiled_prompt.messages) < 2
                or compiled_prompt.messages[-2].role is not ChatRole.SYSTEM
                or not compiled_prompt.messages[-2].content.startswith(
                    "[CURRENT_BEAT / WRITE_CURRENT_TURN]\n"
                )
            ):
                raise LangfuseSplitPromptError("managed and local dialogue turn blocks differ")
            values["dialogue_turn_block"] = compiled_prompt.messages[-2].content
        self._verify_candidate(
            expected_kind=SplitPromptKind.DIALOGUE,
            prompt_input=prompt_input,
            compiled_prompt=compiled_prompt,
            values=values,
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
        self._verify_candidate(
            expected_kind=SplitPromptKind.ASSESSOR,
            prompt_input=prompt_input,
            compiled_prompt=compiled_prompt,
            values={
                **self._common_values(prompt_input, compiled_prompt),
                "current_pair": current_pair,
            },
        )

    def verify_final_dialogue(
        self,
        *,
        prompt_input: FinalDialoguePromptInput,
        compiled_prompt: SplitCompiledPrompt,
    ) -> None:
        self._verify_candidate(
            expected_kind=SplitPromptKind.FINAL_DIALOGUE,
            prompt_input=prompt_input,
            compiled_prompt=compiled_prompt,
            values={
                **self._common_values(prompt_input, compiled_prompt),
                "outcome": prompt_input.outcome.value,
                "required_character_act": prompt_input.required_character_act.value,
                "response_context": prompt_input.response_context.strip(),
                "user_proposal": prompt_input.user_proposal.strip(),
            },
        )

    def _common_values(
        self,
        prompt_input: (DialoguePromptInput | AssessmentPromptInput | FinalDialoguePromptInput),
        compiled_prompt: SplitCompiledPrompt,
    ) -> dict[str, object]:
        self._assert_static_and_dynamic_pins(prompt_input, compiled_prompt)
        values: dict[str, object] = {
            "prior_chapter_transcripts": render_prior_chapter_messages(
                prompt_input.prior_chapter_transcripts
            ),
            "current_history": prompt_input.history,
        }
        if "meeting_context" in self.blueprint.placeholder_names:
            if prompt_input.meeting_context is None:
                raise LangfuseSplitPromptError(
                    "managed first-meeting prompt requires meeting context"
                )
            values.update(
                {
                    "meeting_context": prompt_input.meeting_context.value,
                    "meeting_context_fact": meeting_context_fact(prompt_input.meeting_context),
                }
            )
        return values

    def _assert_static_and_dynamic_pins(
        self,
        prompt_input: (DialoguePromptInput | AssessmentPromptInput | FinalDialoguePromptInput),
        compiled_prompt: SplitCompiledPrompt,
    ) -> None:
        if self.key.arm != "candidate":
            raise LangfuseSplitPromptError("modular prompt binding arm differs")
        if prompt_input.chapter_key != self.key.chapter_id:
            raise LangfuseSplitPromptError("managed prompt chapter differs from invocation")
        if self.kind is not self.key.prompt_kind:
            raise LangfuseSplitPromptError("managed prompt kind differs from binding key")
        expected_scalars = (
            (compiled_prompt.response_schema_version, self.response_schema_version),
            (compiled_prompt.persona_revision, self.persona_revision),
            (compiled_prompt.persona_digest, self.persona_digest),
            (
                compiled_prompt.relationship_profile_revision,
                self.relationship_profile_revision,
            ),
            (
                compiled_prompt.relationship_profile_digest,
                self.relationship_profile_digest,
            ),
            (compiled_prompt.transcript_policy_version, self.transcript_policy_version),
        )
        if any(actual != expected for actual, expected in expected_scalars):
            raise LangfuseSplitPromptError(
                "managed persona, profile, schema, or transcript pin differs"
            )
        prior = prompt_input.prior_chapter_transcripts
        expected_prior_uids = tuple(str(archive.chapter_uid) for archive in prior)
        expected_prior_digests = tuple(archive.digest for archive in prior)
        expected_prior_message_count = sum(len(archive.messages) for archive in prior)
        if (
            compiled_prompt.prior_chapter_uids != expected_prior_uids
            or compiled_prompt.prior_archive_digests != expected_prior_digests
            or compiled_prompt.prior_transcript_message_count != expected_prior_message_count
            or compiled_prompt.current_history_message_count != len(prompt_input.history)
        ):
            raise LangfuseSplitPromptError("managed and local transcript metadata differs")
        if compiled_prompt.prompt_hash != hash_messages(compiled_prompt.messages):
            raise LangfuseSplitPromptError("local compiled prompt hash differs from its wire")

    def _verify_candidate(
        self,
        *,
        expected_kind: SplitPromptKind,
        prompt_input: (DialoguePromptInput | AssessmentPromptInput | FinalDialoguePromptInput),
        compiled_prompt: SplitCompiledPrompt,
        values: dict[str, object],
    ) -> None:
        if self.kind is not expected_kind:
            raise LangfuseSplitPromptError("managed prompt kind differs from invocation")
        try:
            local_messages = self.blueprint.expand(values)
        except ValueError as error:
            raise LangfuseSplitPromptError(
                "managed prompt compile values differ from repository blueprint"
            ) from error
        if local_messages != compiled_prompt.messages:
            raise LangfuseSplitPromptError(
                "managed prompt blueprint differs from the local provider wire"
            )
        wire_values = {
            name: [message.as_dict() for message in value]
            if name in {"prior_chapter_transcripts", "current_history"} and isinstance(value, tuple)
            else value
            for name, value in values.items()
        }
        self._verify(
            expected_kind=expected_kind,
            compiled_prompt=compiled_prompt,
            compile_values=wire_values,
        )


class LangfuseModularPromptGateway(LangfuseSplitPromptGateway):
    """Sync and resolve the nine r5 prompts without flattening chapter identity."""

    def sync_all(  # type: ignore[override]
        self,
        *,
        project_root: Path,
        label: str = DEFAULT_MODULAR_PROMPT_LABEL,
        vocabulary: str = "v2",
        writer_register: str = "v2",
    ) -> tuple[LangfuseSplitPromptSyncResult, ...]:
        definitions = build_repository_modular_prompt_definitions(
            project_root=project_root,
            primary_label=label,
            vocabulary=vocabulary,
            writer_register=writer_register,
        )
        return self._sync_definitions(definitions, label=label)

    def resolve_all(  # type: ignore[override]
        self,
        *,
        project_root: Path,
        label: str = DEFAULT_MODULAR_PROMPT_LABEL,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        vocabulary: str = "v2",
        writer_register: str = "v2",
    ) -> dict[ArmPromptKey, ModularPromptBinding]:
        """Resolve the nine candidate bindings for the policy this run will use.

        The template bytes do not depend on the carryover policy — the prior
        placeholder simply expands to nothing when there is no memory — so a
        controlled memory-free arm verifies against the same managed prompt. Prompt
        content stays pinned by the prior-archive id/digest/count comparison.

        `vocabulary` and `writer_register` must each match whatever `sync_all` synced
        for this label — they re-derive the same candidate blueprint index (Task 5's
        `_r5_assessor_contract(vocabulary=...)` knob and the writer-spoken-register
        design's `writer_register` knob respectively) so `_key_for_definition` below
        matches definitions against blueprints built with the identical assessor and
        writer bodies. The two knobs are independent (ASSESSOR reads `vocabulary`
        only; DIALOGUE/FINAL_DIALOGUE read `writer_register` only).
        """

        if carryover_policy not in CARRYOVER_POLICIES:
            raise LangfuseSplitPromptError(
                f"unsupported carryover policy: {carryover_policy}"
            )
        definitions = build_repository_modular_prompt_definitions(
            project_root=project_root,
            primary_label=label,
            vocabulary=vocabulary,
            writer_register=writer_register,
        )
        blueprints = _candidate_blueprint_index(
            project_root, vocabulary=vocabulary, writer_register=writer_register
        )
        personas = LocalPersonaRegistry(project_root / "data" / "personas")
        profiles = LocalRelationshipProfileRegistry(project_root / "data" / "relationship_profiles")
        persona = personas.resolve("han-seoyun-musical-r5")
        bindings: dict[ArmPromptKey, ModularPromptBinding] = {}
        for definition in definitions:
            key = _key_for_definition(definition, blueprints)
            try:
                remote = self.client.get_prompt(
                    definition.name,
                    label=label,
                    type="chat",
                    cache_ttl_seconds=0,
                )
            except Exception as error:
                raise LangfuseSplitPromptError(
                    f"missing {key.chapter_id} {key.prompt_kind.value} candidate prompt; "
                    "sync it first"
                ) from error
            _assert_remote_matches(remote, definition)
            profile = profiles.resolve(_PROFILE_REVISIONS[key.chapter_id])
            binding = ModularPromptBinding(
                kind=definition.kind,
                name=remote.name,
                version=remote.version,
                label=label,
                prompt_version=definition.prompt_version,
                model_config_version=definition.model_config_version,
                template_digest=definition.template_digest,
                prompt_client=remote,
                key=key,
                blueprint=blueprints[key],
                response_schema_version=_RESPONSE_SCHEMA_VERSIONS[key.prompt_kind],
                persona_revision=persona.revision,
                persona_digest=persona.source_digest,
                relationship_profile_revision=profile.revision,
                relationship_profile_digest=profile.source_digest,
                transcript_policy_version=carryover_policy,
            )
            if key in bindings:
                raise LangfuseSplitPromptError("duplicate modular prompt binding key")
            bindings[key] = binding
        expected = _candidate_key_set()
        if set(bindings) != expected:
            raise LangfuseSplitPromptError("modular prompt binding coverage differs")
        return bindings


def build_repository_modular_prompt_definitions(
    *,
    project_root: Path,
    primary_label: str = DEFAULT_MODULAR_PROMPT_LABEL,
    vocabulary: str = "v2",
    writer_register: str = "v2",
) -> tuple[RepositorySplitPromptDefinition, ...]:
    """Build the nine r5 candidate definitions from published chapter bundles.

    Defaults match the authored split prompt bundles (`writer_register="v2"`,
    `vocabulary="v2"`). `vocabulary="v3"` still A/B's the assessor body; 
    `writer_register="v1"` still A/B's the spoken-register writer off. The two
    knobs are independent.
    """

    if not primary_label.strip() or primary_label.strip() == "production":
        raise LangfuseSplitPromptError("modular prompts require a non-production candidate label")
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    profiles = LocalRelationshipProfileRegistry(project_root / "data" / "relationship_profiles")
    models = LocalModelConfigRegistry(project_root / "data" / "models")
    definitions: list[RepositorySplitPromptDefinition] = []
    blueprint_index = _candidate_blueprint_index(
        project_root, vocabulary=vocabulary, writer_register=writer_register
    )
    for key, blueprint in blueprint_index.items():
        contract = _CHAPTER_CONTRACTS[key.chapter_id]
        profile = profiles.resolve(_PROFILE_REVISIONS[key.chapter_id])
        model = models.resolve(blueprint.model_config_version)
        config = {
            "schemaVersion": LANGFUSE_SPLIT_PROMPT_CONFIG_SCHEMA_VERSION,
            "sourceOfTruth": "repository",
            "templateVersion": LANGFUSE_MODULAR_PROMPT_TEMPLATE_VERSION,
            "templateDigest": blueprint.template_digest,
            "kind": key.prompt_kind.value,
            "chapterId": key.chapter_id,
            "promptVersion": blueprint.prompt_version,
            "personaRevision": persona.revision,
            "personaDigest": persona.source_digest,
            "relationshipProfileRevision": profile.revision,
            "relationshipProfileDigest": profile.source_digest,
            "responseSchemaVersion": _RESPONSE_SCHEMA_VERSIONS[key.prompt_kind],
            "modelConfigVersion": model.config_version,
            "modelConfigDigest": model.source_digest,
            "model": model.model,
            "reasoningEffort": model.reasoning_effort,
            "maxOutputTokens": model.max_output_tokens,
            "transcriptPolicyVersion": SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
            "runtimeContractVersion": SPLIT_RUNTIME_CONTRACT_VERSION,
            "chapterSettlementRuleSetVersion": contract.settlement_rule_set_version,
        }
        definitions.append(
            RepositorySplitPromptDefinition(
                kind=key.prompt_kind,
                name=blueprint.name,
                prompt=blueprint.as_wire(),
                config=config,
                labels=(primary_label,),
                template_digest=blueprint.template_digest,
                prompt_version=blueprint.prompt_version,
                model_config_version=blueprint.model_config_version,
            )
        )
    if len(definitions) != 9 or len({item.name for item in definitions}) != 9:
        raise LangfuseSplitPromptError("modular prompt definition coverage differs")
    return tuple(definitions)


def build_arm_prompt_binding_index(
    *,
    baseline_first_meeting: Mapping[SplitPromptKind, LangfuseSplitPromptBinding],
    baseline_first_date: Mapping[SplitPromptKind, LangfuseSplitPromptBinding],
    baseline_some_date: Mapping[SplitPromptKind, LangfuseSplitPromptBinding],
    candidate: Mapping[ArmPromptKey, ModularPromptBinding],
) -> dict[ArmPromptKey, LangfuseSplitPromptBinding]:
    """Join baseline 9 and candidate 9 without silent dict-key overwrite."""

    result: dict[ArmPromptKey, LangfuseSplitPromptBinding] = {}
    baseline_groups = (
        ("FIRST_MEETING_CAFE", baseline_first_meeting),
        ("FIRST_DATE_MUSICAL", baseline_first_date),
        ("SOME_DATE_YAJANG", baseline_some_date),
    )
    for chapter_id, group in baseline_groups:
        if set(group) != set(SplitPromptKind):
            raise LangfuseSplitPromptError(
                f"baseline prompt binding coverage differs for {chapter_id}"
            )
        for kind, binding in group.items():
            if binding.name != _BASELINE_PROMPT_NAMES[chapter_id][kind]:
                raise LangfuseSplitPromptError("baseline prompt name differs from chapter")
            _insert_binding(
                result,
                ArmPromptKey("baseline", chapter_id, kind),
                binding,
            )
    if set(candidate) != _candidate_key_set():
        raise LangfuseSplitPromptError("candidate prompt binding coverage differs")
    for key, binding in candidate.items():
        _insert_binding(result, key, binding)
    expected = {
        ArmPromptKey(arm, chapter_id, kind)
        for arm in ("baseline", "candidate")
        for chapter_id in _CHAPTER_CONTRACTS
        for kind in SplitPromptKind
    }
    if set(result) != expected or len(result) != 18:
        raise LangfuseSplitPromptError("experiment prompt binding coverage differs")
    if len({binding.name for binding in result.values()}) != 18:
        raise LangfuseSplitPromptError("experiment prompt names collide")
    return result


def _candidate_blueprint_index(
    project_root: Path,
    *,
    vocabulary: str = "v2",
    writer_register: str = "v2",
) -> dict[ArmPromptKey, LocalChatPromptBlueprint]:
    candidates = tuple(
        blueprint
        for blueprint in build_missing_local_prompt_blueprints(
            project_root, vocabulary=vocabulary, writer_register=writer_register
        )
        if blueprint.key.arm == "candidate"
    )
    if len(candidates) != 9:
        raise LangfuseSplitPromptError("candidate prompt blueprint coverage differs")
    blueprints = {blueprint.key: blueprint for blueprint in candidates}
    if set(blueprints) != _candidate_key_set():
        raise LangfuseSplitPromptError("candidate prompt blueprint coverage differs")
    return blueprints


def _candidate_key_set() -> set[ArmPromptKey]:
    return {
        ArmPromptKey("candidate", chapter_id, kind)
        for chapter_id in _CHAPTER_CONTRACTS
        for kind in SplitPromptKind
    }


def _key_for_definition(
    definition: RepositorySplitPromptDefinition,
    blueprints: Mapping[ArmPromptKey, LocalChatPromptBlueprint],
) -> ArmPromptKey:
    matches = [
        key
        for key, blueprint in blueprints.items()
        if blueprint.name == definition.name
        and key.prompt_kind is definition.kind
        and blueprint.template_digest == definition.template_digest
    ]
    if len(matches) != 1:
        raise LangfuseSplitPromptError("modular prompt definition identity differs")
    return matches[0]


def _insert_binding(
    result: dict[ArmPromptKey, LangfuseSplitPromptBinding],
    key: ArmPromptKey,
    binding: LangfuseSplitPromptBinding,
) -> None:
    if key in result:
        raise LangfuseSplitPromptError(f"duplicate experiment prompt key: {key}")
    if binding.kind is not key.prompt_kind:
        raise LangfuseSplitPromptError("experiment prompt binding kind differs")
    if isinstance(binding, ModularPromptBinding) and binding.key != key:
        raise LangfuseSplitPromptError("candidate binding key differs")
    result[key] = binding


__all__ = [
    "DEFAULT_MODULAR_PROMPT_LABEL",
    "LANGFUSE_MODULAR_PROMPT_TEMPLATE_VERSION",
    "LangfuseModularPromptGateway",
    "ModularPromptBinding",
    "build_arm_prompt_binding_index",
    "build_repository_modular_prompt_definitions",
]
