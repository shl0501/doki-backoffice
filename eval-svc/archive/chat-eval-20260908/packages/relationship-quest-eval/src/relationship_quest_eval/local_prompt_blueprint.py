from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import UUID

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_frames import (
    render_fixed_persona_v5,
    render_prior_chapter_messages,
)
from relationship_quest_chat.domain.prompting.policy import meeting_context_fact
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitCompiledPrompt,
)
from relationship_quest_chat.domain.relationship.models import Stage

from relationship_quest_eval.chapter_identity import (
    EvaluationChapterDialogueArchive,
    evaluation_chapter_uid,
)
from relationship_quest_eval.donor_quest import (
    ARCHIVED_HAN_SEOYUN_QUEST_REVISION,
    donor_chapter,
    donor_predecessor_uids,
)
from relationship_quest_eval.legacy.split_compiler import (
    SOME_DATE_ASSESSOR_PROMPT_VERSION,
    LegacySplitPromptCompiler,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    SplitPromptKind,
)

_SCALAR_PLACEHOLDER = re.compile(r"{{([a-z][a-z0-9_]*)}}")
_CURRENT_HISTORY = (
    ChatMessage(ChatRole.USER, "__BLUEPRINT_CURRENT_HISTORY_USER__"),
    ChatMessage(ChatRole.ASSISTANT, "__BLUEPRINT_CURRENT_HISTORY_ASSISTANT__"),
)
_CURRENT_USER_MESSAGE = "__BLUEPRINT_CURRENT_USER_MESSAGE__"
_CURRENT_CHARACTER_DIALOGUE = "__BLUEPRINT_CURRENT_CHARACTER_DIALOGUE__"
_USER_PROPOSAL = "__BLUEPRINT_USER_PROPOSAL__"
_RESPONSE_CONTEXT = "__BLUEPRINT_RESPONSE_CONTEXT__"
_CHAPTERS = (
    "FIRST_MEETING_CAFE",
    "FIRST_DATE_MUSICAL",
    "SOME_DATE_YAJANG",
)
_PROFILE_REVISIONS = {
    "FIRST_MEETING_CAFE": "han-seoyun-first-meeting-r1",
    "FIRST_DATE_MUSICAL": "han-seoyun-first-date-r1",
    "SOME_DATE_YAJANG": "han-seoyun-some-date-r1",
}
_CONTRACT_BUILDERS = {
    "FIRST_MEETING_CAFE": first_meeting_contract,
    "FIRST_DATE_MUSICAL": first_date_contract,
    "SOME_DATE_YAJANG": some_date_contract,
}


@dataclass(frozen=True, slots=True)
class ArmPromptKey:
    arm: str
    chapter_id: str
    prompt_kind: SplitPromptKind

    def __post_init__(self) -> None:
        if self.arm not in {"baseline", "candidate"}:
            raise ValueError("prompt blueprint arm must be baseline or candidate")
        if self.chapter_id not in _CHAPTERS:
            raise ValueError("prompt blueprint chapter is unsupported")


@dataclass(frozen=True, slots=True)
class MessageListPlaceholder:
    name: str

    def __post_init__(self) -> None:
        if _SCALAR_PLACEHOLDER.fullmatch("{{" + self.name + "}}") is None:
            raise ValueError("message-list placeholder name is invalid")


PromptPart = ChatMessage | MessageListPlaceholder


@dataclass(frozen=True, slots=True)
class LocalChatPromptBlueprint:
    key: ArmPromptKey
    name: str
    prompt_version: str
    model_config_version: str
    parts: tuple[PromptPart, ...]

    def __post_init__(self) -> None:
        if any(
            not value.strip()
            for value in (self.name, self.prompt_version, self.model_config_version)
        ):
            raise ValueError("prompt blueprint identity fields must not be empty")
        if not self.parts:
            raise ValueError("prompt blueprint must contain parts")
        placeholder_names = tuple(
            part.name for part in self.parts if isinstance(part, MessageListPlaceholder)
        )
        if len(placeholder_names) != len(set(placeholder_names)):
            raise ValueError("message-list placeholder names must be unique")

    def as_wire(self) -> tuple[dict[str, str], ...]:
        return tuple(
            {"type": "placeholder", "name": part.name}
            if isinstance(part, MessageListPlaceholder)
            else part.as_dict()
            for part in self.parts
        )

    @property
    def template_digest(self) -> str:
        encoded = json.dumps(
            self.as_wire(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @property
    def placeholder_names(self) -> frozenset[str]:
        names = {
            match.group(1)
            for part in self.parts
            if isinstance(part, ChatMessage)
            for match in _SCALAR_PLACEHOLDER.finditer(part.content)
        }
        names.update(
            part.name for part in self.parts if isinstance(part, MessageListPlaceholder)
        )
        return frozenset(names)

    def expand(self, values: Mapping[str, object]) -> tuple[ChatMessage, ...]:
        expected = self.placeholder_names
        if frozenset(values) != expected:
            raise ValueError(
                "prompt blueprint compile values differ; "
                f"missing={sorted(expected - frozenset(values))}, "
                f"unknown={sorted(frozenset(values) - expected)}"
            )
        messages: list[ChatMessage] = []
        for part in self.parts:
            if isinstance(part, MessageListPlaceholder):
                resolved = values[part.name]
                if not isinstance(resolved, tuple) or any(
                    not isinstance(message, ChatMessage) for message in resolved
                ):
                    raise ValueError(
                        f"message-list placeholder {part.name} requires ChatMessage tuple"
                    )
                messages.extend(resolved)
                continue

            def replace(match: re.Match[str]) -> str:
                value = values[match.group(1)]
                if not isinstance(value, str):
                    raise ValueError(
                        f"scalar placeholder {match.group(1)} requires text"
                    )
                return value

            messages.append(
                ChatMessage(
                    part.role,
                    _SCALAR_PLACEHOLDER.sub(replace, part.content),
                )
            )
        return tuple(messages)


_NAMES = {
    ArmPromptKey(
        "baseline", "SOME_DATE_YAJANG", SplitPromptKind.DIALOGUE
    ): "relationship-quest/some-date-dialogue",
    ArmPromptKey(
        "baseline", "SOME_DATE_YAJANG", SplitPromptKind.ASSESSOR
    ): "relationship-quest/some-date-assessor",
    ArmPromptKey(
        "baseline", "SOME_DATE_YAJANG", SplitPromptKind.FINAL_DIALOGUE
    ): "relationship-quest/some-date-final-dialogue",
}
for _chapter_id, _slug in (
    ("FIRST_MEETING_CAFE", "first-meeting"),
    ("FIRST_DATE_MUSICAL", "first-date"),
    ("SOME_DATE_YAJANG", "some-date"),
):
    for _kind, _suffix in (
        (SplitPromptKind.DIALOGUE, "dialogue"),
        (SplitPromptKind.ASSESSOR, "assessor"),
        (SplitPromptKind.FINAL_DIALOGUE, "final-dialogue"),
    ):
        _NAMES[ArmPromptKey("candidate", _chapter_id, _kind)] = (
            f"relationship-quest/candidates/han-seoyun-r5/{_slug}/{_suffix}"
        )


def build_missing_local_prompt_blueprints(
    project_root: Path,
    *,
    some_date_assessor_prompt_version: str = SOME_DATE_ASSESSOR_PROMPT_VERSION,
    vocabulary: str = "v2",
    writer_register: str = "v2",
    quest_revision: str | None = None,
) -> tuple[LocalChatPromptBlueprint, ...]:
    """Build Task-1 template preimages without importing a Langfuse SDK client.

    Defaults follow the published split prompt bundles (`writer_register="v2"`,
    `vocabulary="v2"`). Explicit knobs still A/B a single axis: `writer_register`
    only changes r5 DIALOGUE/FINAL_DIALOGUE, `vocabulary` only changes r5 ASSESSOR,
    and `some_date_assessor_prompt_version` only changes the r4 ch3 baseline.
    """

    personas = LocalPersonaRegistry(project_root / "data" / "personas")
    profiles = LocalRelationshipProfileRegistry(
        project_root / "data" / "relationship_profiles"
    )
    source = FileContentSource(project_root / "data")
    selected_quest_revision = quest_revision or ARCHIVED_HAN_SEOYUN_QUEST_REVISION

    def _compiler_for(chapter_id: str) -> LegacySplitPromptCompiler:
        content = donor_chapter(
            source,
            chapter_id,
            quest_revision=selected_quest_revision,
        )
        bundle = content.prompt_bundle
        if (
            writer_register != bundle.writer_register
            or vocabulary != bundle.assessor_vocabulary
        ):
            bundle = replace(
                bundle,
                writer_register=writer_register,
                assessor_vocabulary=vocabulary,
            )
        return LegacySplitPromptCompiler(
            some_date_assessor_prompt_version=some_date_assessor_prompt_version,
            assessor_vocabulary=vocabulary,
            writer_register=writer_register,
            bundle=bundle,
            frame=content.prompt_frame,
            chapter_definition=content.definition,
        )

    blueprints: list[LocalChatPromptBlueprint] = []

    baseline_persona = personas.resolve("han-seoyun-musical-r4")
    blueprints.extend(
        _build_chapter_blueprints(
            project_root=project_root,
            compiler=_compiler_for("SOME_DATE_YAJANG"),
            arm="baseline",
            chapter_id="SOME_DATE_YAJANG",
            persona=baseline_persona,
            relationship_profile=None,
            prior_archives=(),
            required_predecessors=donor_predecessor_uids(
                source,
                "SOME_DATE_YAJANG",
                quest_revision=selected_quest_revision,
            ),
        )
    )

    candidate_persona = personas.resolve("han-seoyun-musical-r5")
    for chapter_id in _CHAPTERS:
        blueprints.extend(
            _build_chapter_blueprints(
                project_root=project_root,
                compiler=_compiler_for(chapter_id),
                arm="candidate",
                chapter_id=chapter_id,
                persona=candidate_persona,
                relationship_profile=profiles.resolve(_PROFILE_REVISIONS[chapter_id]),
                prior_archives=_synthetic_prior_archives(chapter_id),
                required_predecessors=donor_predecessor_uids(
                    source,
                    chapter_id,
                    quest_revision=selected_quest_revision,
                ),
            )
        )
    return tuple(blueprints)


def _build_chapter_blueprints(
    *,
    project_root: Path,
    compiler: LegacySplitPromptCompiler,
    arm: str,
    chapter_id: str,
    persona: object,
    relationship_profile: object | None,
    prior_archives: tuple[ChapterDialogueArchive, ...],
    required_predecessors: tuple[UUID, ...],
) -> tuple[LocalChatPromptBlueprint, ...]:
    assets = load_chapter_assets(
        chapter_id,
        directory=project_root / "data" / "chapters",
    )
    contract = _CONTRACT_BUILDERS[chapter_id](assets=assets)
    meeting_context = (
        MeetingContext.ARRANGED_INTRODUCTION
        if chapter_id == "FIRST_MEETING_CAFE"
        else None
    )
    common = {
        "chapter_key": chapter_id,
        "scene_key": contract.scene_key,
        "meeting_context": meeting_context,
        "history": _CURRENT_HISTORY,
        "prior_chapter_transcripts": prior_archives,
    }
    dialogue_input = DialoguePromptInput(
        current_user_message=_CURRENT_USER_MESSAGE,
        **common,
    )
    assessment_input = AssessmentPromptInput(
        current_user_message=_CURRENT_USER_MESSAGE,
        character_dialogue=_CURRENT_CHARACTER_DIALOGUE,
        **common,
    )
    final_input = FinalDialoguePromptInput(
        user_proposal=_USER_PROPOSAL,
        outcome=ChapterOutcome.FAIL,
        required_character_act=ObjectiveAct.DEFER,
        response_context=_RESPONSE_CONTEXT,
        **common,
    )
    compiled_by_kind = {
        SplitPromptKind.DIALOGUE: compiler.compile_dialogue(
            persona=persona,  # type: ignore[arg-type]
            relationship_profile=relationship_profile,  # type: ignore[arg-type]
            prompt_input=dialogue_input,
            contract=contract,
            assets=assets,
            required_predecessors=required_predecessors,
        ),
        SplitPromptKind.ASSESSOR: compiler.compile_assessment(
            persona=persona,  # type: ignore[arg-type]
            relationship_profile=relationship_profile,  # type: ignore[arg-type]
            prompt_input=assessment_input,
            contract=contract,
            assets=assets,
            required_predecessors=required_predecessors,
        ),
        SplitPromptKind.FINAL_DIALOGUE: compiler.compile_final_dialogue(
            persona=persona,  # type: ignore[arg-type]
            relationship_profile=relationship_profile,  # type: ignore[arg-type]
            prompt_input=final_input,
            contract=contract,
            assets=assets,
            required_predecessors=required_predecessors,
        ),
    }
    inputs = {
        SplitPromptKind.DIALOGUE: dialogue_input,
        SplitPromptKind.ASSESSOR: assessment_input,
        SplitPromptKind.FINAL_DIALOGUE: final_input,
    }
    return tuple(
        _blueprint_from_compiled(
            key=ArmPromptKey(arm, chapter_id, kind),
            compiled=compiled,
            persona=persona,
            contract=contract,
            assets=assets,
            prompt_input=inputs[kind],
            prior_archives=prior_archives,
        )
        for kind, compiled in compiled_by_kind.items()
    )


def _blueprint_from_compiled(
    *,
    key: ArmPromptKey,
    compiled: SplitCompiledPrompt,
    persona: object,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    prompt_input: DialoguePromptInput | AssessmentPromptInput | FinalDialoguePromptInput,
    prior_archives: tuple[ChapterDialogueArchive, ...],
) -> LocalChatPromptBlueprint:
    parts: list[PromptPart] = list(compiled.messages)
    values: dict[str, object] = {}
    is_candidate = key.arm == "candidate"

    if is_candidate:
        rendered_prior = render_prior_chapter_messages(prior_archives)
        if rendered_prior:
            _replace_message_sequence(
                parts,
                rendered_prior,
                MessageListPlaceholder("prior_chapter_transcripts"),
            )
        else:
            fixed_persona = render_fixed_persona_v5(persona)  # type: ignore[arg-type]
            matches = [
                index
                for index, part in enumerate(parts)
                if isinstance(part, ChatMessage)
                and part.role is ChatRole.SYSTEM
                and part.content == fixed_persona
            ]
            if len(matches) != 1:
                raise ValueError("unable to locate fixed persona insertion point")
            parts.insert(
                matches[0] + 1,
                MessageListPlaceholder("prior_chapter_transcripts"),
            )
        values["prior_chapter_transcripts"] = rendered_prior
        history_placeholder = "current_history"
    else:
        history_placeholder = "history"

    _replace_message_sequence(
        parts,
        _CURRENT_HISTORY,
        MessageListPlaceholder(history_placeholder),
    )
    values[history_placeholder] = _CURRENT_HISTORY

    if isinstance(prompt_input, DialoguePromptInput):
        _replace_scalar(parts, _CURRENT_USER_MESSAGE, "current_user_message", expected=1)
        values["current_user_message"] = _CURRENT_USER_MESSAGE
        if is_candidate and contract.chapter_key == "FIRST_DATE_MUSICAL":
            turn_block = _lift_first_date_turn_block(parts)
            values["dialogue_turn_block"] = turn_block
    elif isinstance(prompt_input, AssessmentPromptInput):
        current_pair = json.dumps(
            {
                "characterDialogue": _CURRENT_CHARACTER_DIALOGUE,
                "userMessage": _CURRENT_USER_MESSAGE,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        _replace_scalar(parts, current_pair, "current_pair", expected=1)
        values["current_pair"] = current_pair
    else:
        _replace_scalar(parts, ChapterOutcome.FAIL.value, "outcome", expected=1)
        _replace_scalar(
            parts,
            ObjectiveAct.DEFER.value,
            "required_character_act",
            expected=2,
        )
        _replace_scalar(parts, _RESPONSE_CONTEXT, "response_context", expected=1)
        _replace_scalar(parts, _USER_PROPOSAL, "user_proposal", expected=1)
        values.update(
            {
                "outcome": ChapterOutcome.FAIL.value,
                "required_character_act": ObjectiveAct.DEFER.value,
                "response_context": _RESPONSE_CONTEXT,
                "user_proposal": _USER_PROPOSAL,
            }
        )

    if is_candidate and contract.chapter_key == "FIRST_MEETING_CAFE":
        meeting_context = MeetingContext.ARRANGED_INTRODUCTION
        _replace_scalar(
            parts,
            meeting_context.value,
            "meeting_context",
            expected=1,
        )
        fact = meeting_context_fact(meeting_context)
        _replace_scalar(parts, fact, "meeting_context_fact", expected=1)
        values.update(
            {
                "meeting_context": meeting_context.value,
                "meeting_context_fact": fact,
            }
        )
    elif not is_candidate:
        _replace_scalar(parts, contract.chapter_key, "chapter_id", expected=1)
        _replace_scalar(parts, contract.scene_key, "scene_key", expected=1)
        values.update(
            {
                "chapter_id": contract.chapter_key,
                "scene_key": contract.scene_key,
            }
        )

    if any(
        "__BLUEPRINT" in part.content
        for part in parts
        if isinstance(part, ChatMessage)
    ):
        raise ValueError(f"sentinel text remains in local prompt blueprint for {key}")

    blueprint = LocalChatPromptBlueprint(
        key=key,
        name=_NAMES[key],
        prompt_version=compiled.prompt_version,
        model_config_version=compiled.model_config_version,
        parts=tuple(parts),
    )
    if blueprint.expand(values) != compiled.messages:
        raise ValueError(f"local prompt blueprint round-trip differs for {key}")
    return blueprint


def _replace_message_sequence(
    parts: list[PromptPart],
    sequence: tuple[ChatMessage, ...],
    replacement: MessageListPlaceholder,
) -> None:
    matches = [
        index
        for index in range(len(parts) - len(sequence) + 1)
        if tuple(parts[index : index + len(sequence)]) == sequence
    ]
    if len(matches) != 1:
        raise ValueError(
            f"message sequence for {replacement.name} must occur exactly once"
        )
    index = matches[0]
    parts[index : index + len(sequence)] = [replacement]


def _replace_scalar(
    parts: list[PromptPart],
    old: str,
    placeholder_name: str,
    *,
    expected: int,
) -> None:
    replacement = "{{" + placeholder_name + "}}"
    count = 0
    for index, part in enumerate(parts):
        if not isinstance(part, ChatMessage):
            continue
        occurrences = part.content.count(old)
        if occurrences:
            count += occurrences
            parts[index] = ChatMessage(part.role, part.content.replace(old, replacement))
    if count != expected:
        raise ValueError(
            f"scalar source for {placeholder_name} occurs {count} times, expected {expected}"
        )


def _lift_first_date_turn_block(parts: list[PromptPart]) -> str:
    prefix = "[CURRENT_BEAT / WRITE_CURRENT_TURN]\n"
    matches = [
        index
        for index, part in enumerate(parts)
        if isinstance(part, ChatMessage)
        and part.role is ChatRole.SYSTEM
        and part.content.startswith(prefix)
    ]
    if len(matches) != 1:
        raise ValueError("first-date dialogue turn block must occur exactly once")
    index = matches[0]
    part = parts[index]
    if not isinstance(part, ChatMessage):  # pragma: no cover - narrowed above
        raise AssertionError("first-date turn block must be a chat message")
    content = part.content
    parts[index] = ChatMessage(part.role, "{{dialogue_turn_block}}")
    return content


def _synthetic_prior_archives(
    chapter_id: str,
) -> tuple[ChapterDialogueArchive, ...]:
    ch1 = EvaluationChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="blueprint-quest-session",
        run_id="blueprint-ch1-run",
        chapter_uid=evaluation_chapter_uid("FIRST_MEETING_CAFE"),
        resulting_stage=Stage.ACQUAINTANCE,
        messages=(
            ChatMessage(ChatRole.USER, "__BLUEPRINT_CH1_PRIOR_USER__"),
            ChatMessage(ChatRole.ASSISTANT, "__BLUEPRINT_CH1_PRIOR_ASSISTANT__"),
        ),
    )
    ch2 = EvaluationChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="blueprint-quest-session",
        run_id="blueprint-ch2-run",
        chapter_uid=evaluation_chapter_uid("FIRST_DATE_MUSICAL"),
        resulting_stage=Stage.FLIRTING,
        messages=(
            ChatMessage(ChatRole.USER, "__BLUEPRINT_CH2_PRIOR_USER__"),
            ChatMessage(ChatRole.ASSISTANT, "__BLUEPRINT_CH2_PRIOR_ASSISTANT__"),
        ),
    )
    return {
        "FIRST_MEETING_CAFE": (),
        "FIRST_DATE_MUSICAL": (ch1,),
        "SOME_DATE_YAJANG": (ch1, ch2),
    }[chapter_id]


__all__ = [
    "ArmPromptKey",
    "LocalChatPromptBlueprint",
    "MessageListPlaceholder",
    "build_missing_local_prompt_blueprints",
]
