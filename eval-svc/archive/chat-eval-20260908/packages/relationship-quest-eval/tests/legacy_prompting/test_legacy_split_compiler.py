"""Tests for `relationship_quest_eval.legacy.split_compiler.LegacySplitPromptCompiler`.

Task 6 of the legacy-prompting-extraction plan (design spec
`docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md` §4) copies the
r3/r4 (flat `PersonaSpec`) split-runtime compile branches out of serving
`domain/prompting/split.py` into this eval-only module, alongside a drop-in
`LegacySplitPromptCompiler` that delegates any `PersonaSpecV5` compile call unchanged to
a real serving `SplitPromptCompiler` held internally. Nothing is deleted from serving
yet (that is Task 7) — these tests prove the eval copy is byte-identical to the serving
source it was copied from, both for the legacy branch (a) and the delegated r5 branch (b).
"""

from __future__ import annotations

import inspect
import json
import typing
from dataclasses import replace

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.content.resolvers import (
    resolve_persona_v5,
    resolve_quest,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    OpeningPromptInput,
    compiler_for_bundle,
)
from relationship_quest_chat.ports.prompt_compiler import SplitPromptCompilerPort
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
)

from relationship_quest_eval.cli import _split_compiler_for
from relationship_quest_eval.donor_quest import (
    donor_chapter,
    donor_predecessor_uids,
    han_seoyun_quest,
)
from relationship_quest_eval.legacy import split_compiler as split_compiler_module
from relationship_quest_eval.legacy.split_compiler import (
    LegacySplitPromptCompiler,
    compiler_for_bundle_legacy,
)
from relationship_quest_eval.paths import eval_package_root, repo_root

PROJECT_ROOT = repo_root()


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve("han-seoyun-musical-r4")


def _legacy_compiler(character_id: str, chapter_id: str) -> LegacySplitPromptCompiler:
    assert character_id == "han-seoyun"
    content = archived_chapter_content("han-seoyun-quest-v6", chapter_id)
    return compiler_for_bundle_legacy(
        content.prompt_bundle,
        content.prompt_frame,
        chapter_definition=content.definition,
    )


def test_real_cli_baseline_compiler_uses_matching_structured_bundle_and_frame() -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    compiled = _split_compiler_for(PROJECT_ROOT, "FIRST_MEETING_CAFE").compile_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_key=content.contract.chapter_key,
            scene_key=content.contract.scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="오늘 만나서 반가워요.",
        ),
        contract=content.contract,
        assets=content.assets,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.response_schema_version == "character-dialogue-v1"
    assert compiled.response_schema is not None
    assert compiled.prompt_frame_revision == "split-frame-r5-v7"
    assert "[STRUCTURED_OUTPUT_CONTRACT: character-dialogue-v1]" in wire
    assert "[TEXT_OUTPUT_CONTRACT:" not in wire


def _legacy_r4_prompt_hash_fixture() -> dict[str, object]:
    path = eval_package_root() / "tests" / "fixtures" / "prompt_hashes" / "legacy-r4.json"
    return json.loads(path.read_text())


# --- (a) legacy (flat r4 persona) compile hashes match the frozen serving fixture ---


def test_legacy_r4_empty_history_prompt_hashes_match_frozen_fixture() -> None:
    fixture = _legacy_r4_prompt_hash_fixture()
    chapters = (
        (
            first_meeting_contract(),
            MeetingContext.ARRANGED_INTRODUCTION,
            "다음에 같이 뮤지컬 보러 가실래요?",
            ObjectiveAct.ACCEPT_WITH_CONDITION,
        ),
        (
            first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
            None,
            "저도 서윤 씨가 좋아졌어요. 앞으로도 계속 만나고 싶어요.",
            ObjectiveAct.ACCEPT,
        ),
        (
            some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
            None,
            "저는 서윤 씨를 좋아해요. 우리 사귈래요?",
            ObjectiveAct.ACCEPT,
        ),
    )

    for contract, meeting_context, proposal, required_act in chapters:
        assets = load_chapter_assets(contract.chapter_key)
        compiler = _legacy_compiler("han-seoyun", contract.chapter_key)
        prompts = {
            "dialogue": compiler.compile_dialogue(
                persona=_persona(),
                prompt_input=DialoguePromptInput(
                    chapter_key=contract.chapter_key,
                    scene_key=contract.scene_key,
                    meeting_context=meeting_context,
                    history=(),
                    current_user_message="오늘 만나서 반가워요.",
                ),
                contract=contract,
                assets=assets,
            ),
            "assessment": compiler.compile_assessment(
                persona=_persona(),
                prompt_input=AssessmentPromptInput(
                    chapter_key=contract.chapter_key,
                    scene_key=contract.scene_key,
                    meeting_context=meeting_context,
                    history=(),
                    current_user_message="오늘 만나서 반가워요.",
                    character_dialogue="저도 반가워요.",
                ),
                contract=contract,
                assets=assets,
            ),
            "final": compiler.compile_final_dialogue(
                persona=_persona(),
                prompt_input=FinalDialoguePromptInput(
                    chapter_key=contract.chapter_key,
                    scene_key=contract.scene_key,
                    meeting_context=meeting_context,
                    history=(),
                    user_proposal=proposal,
                    outcome=ChapterOutcome.PASS,
                    required_character_act=required_act,
                    response_context="엔진이 확정한 수락 행동을 자연스럽게 표현한다.",
                ),
                contract=contract,
                assets=assets,
            ),
        }
        expected = fixture["promptHashes"][contract.chapter_key]
        assert {name: prompt.prompt_hash for name, prompt in prompts.items()} == expected


# --- (b) r5 persona delegates unchanged to a real serving SplitPromptCompiler ---


def _r5_delegation_prompt_input(method_name: str, *, chapter_id: str, scene_key: str):
    """Build the prompt input `method_name` needs — one shape per compile
    responsibility, otherwise identical scene/history content across the three."""

    if method_name == "compile_dialogue":
        return DialoguePromptInput(
            chapter_key=chapter_id,
            scene_key=scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="오늘 만나서 반가워요.",
        )
    if method_name == "compile_assessment":
        return AssessmentPromptInput(
            chapter_key=chapter_id,
            scene_key=scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="오늘 만나서 반가워요.",
            character_dialogue="저도 반가워요.",
        )
    return FinalDialoguePromptInput(
        chapter_key=chapter_id,
        scene_key=scene_key,
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        history=(),
        user_proposal="다음에 같이 뮤지컬 보러 가실래요?",
        outcome=ChapterOutcome.PASS,
        required_character_act=ObjectiveAct.ACCEPT_WITH_CONDITION,
        response_context="관람 의사는 받아들이고 세부 선택은 열어 둔다.",
    )


@pytest.mark.parametrize(
    "method_name", ["compile_dialogue", "compile_assessment", "compile_final_dialogue"]
)
def test_legacy_compiler_delegates_r5_persona_byte_identically_to_serving_compiler(
    method_name: str,
) -> None:
    source = FileContentSource(PROJECT_ROOT / "data")
    quest = han_seoyun_quest(source)
    content = donor_chapter(source, "FIRST_MEETING_CAFE")
    persona = resolve_persona_v5(source, quest.persona_revision)
    profile = resolve_relationship_profile(source, content.binding.profile_revision)
    contract = content.contract
    prompt_input = _r5_delegation_prompt_input(
        method_name, chapter_id=contract.chapter_key, scene_key=contract.scene_key
    )
    r5_compiler = compiler_for_bundle(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )
    legacy_compiler = compiler_for_bundle_legacy(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )

    required_predecessors = donor_predecessor_uids(source, "FIRST_MEETING_CAFE")
    call_kwargs = {
        "persona": persona,
        "relationship_profile": profile,
        "prompt_input": prompt_input,
        "contract": contract,
        "assets": content.assets,
        "required_predecessors": required_predecessors,
    }
    r5_compiled = getattr(r5_compiler, method_name)(**call_kwargs)
    legacy_compiled = getattr(legacy_compiler, method_name)(**call_kwargs)

    assert legacy_compiled.prompt_hash == r5_compiled.prompt_hash


def _v9_opening_bundle_and_frame():
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    payload = json.loads(
        (PROJECT_ROOT / "data" / "prompt_frames" / "split-frame-r5-v9.json").read_text(
            encoding="utf-8"
        )
    )
    frame = parse_prompt_frame("split-frame-r5-v9", payload, "digest")
    bundle = replace(content.prompt_bundle, frame_revision="split-frame-r5-v9")
    return content, bundle, frame


def test_legacy_compiler_delegates_r5_opening_byte_identically_to_serving_compiler() -> None:
    source = FileContentSource(PROJECT_ROOT / "data")
    content, bundle, frame = _v9_opening_bundle_and_frame()
    quest = resolve_quest(source, "han-seoyun-quest-v10")
    persona = resolve_persona_v5(source, quest.persona_revision)
    profile = resolve_relationship_profile(source, content.binding.profile_revision)
    prompt_input = OpeningPromptInput(
        chapter_key=content.contract.chapter_key,
        scene_key=content.contract.scene_key,
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        prior_chapter_transcripts=(),
        user_display_name="민준",
    )
    call_kwargs = {
        "persona": persona,
        "relationship_profile": profile,
        "prompt_input": prompt_input,
        "contract": content.contract,
        "assets": content.assets,
        "required_predecessors": (),
    }
    r5_compiled = compiler_for_bundle(
        bundle, frame, chapter_definition=content.definition
    ).compile_opening(**call_kwargs)
    legacy_compiled = compiler_for_bundle_legacy(
        bundle, frame, chapter_definition=content.definition
    ).compile_opening(**call_kwargs)
    assert legacy_compiled.prompt_hash == r5_compiled.prompt_hash
    assert legacy_compiled.prompt_version == r5_compiled.prompt_version
    assert "+session-opening-v1+split-frame-r5-v9" in legacy_compiled.prompt_version


def test_legacy_compiler_rejects_flat_persona_opening() -> None:
    content, bundle, frame = _v9_opening_bundle_and_frame()
    compiler = compiler_for_bundle_legacy(bundle, frame, chapter_definition=content.definition)
    with pytest.raises(ValueError, match="r5-only"):
        compiler.compile_opening(
            persona=_persona(),
            prompt_input=OpeningPromptInput(
                chapter_key=content.contract.chapter_key,
                scene_key=content.contract.scene_key,
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            ),
            contract=content.contract,
            assets=content.assets,
            required_predecessors=(),
        )


# --- (b.1) `LegacySplitPromptCompiler` satisfies `SplitPromptCompilerPort` structurally
# — eval twin of `tests/test_split_prompting.py::
# test_split_prompt_compiler_satisfies_the_prompt_compiler_port`. Same member-name
# derivation from the Port, same assertions, against the legacy compiler instead of the
# serving-only one. ---


def _protocol_member_names(port: type) -> frozenset[str]:
    """Derive a `Protocol`'s member names instead of hardcoding a list. See the serving
    twin (`tests/test_split_prompting.py::protocol_member_names`) for why
    `__protocol_attrs__` is the exact (not approximate) fallback on this repo's pinned
    Python 3.12 (`typing.get_protocol_members` only exists from 3.13)."""

    get_members = getattr(typing, "get_protocol_members", None)
    if get_members is not None:
        return frozenset(get_members(port))
    protocol_attrs = getattr(port, "__protocol_attrs__", None)
    if protocol_attrs is not None:
        return frozenset(protocol_attrs)
    members: set[str] = set()
    for name, value in vars(port).items():
        if name.startswith("_"):
            continue
        if inspect.isfunction(value) or isinstance(value, property):
            members.add(name)
    return frozenset(members)


def test_legacy_split_prompt_compiler_satisfies_the_prompt_compiler_port() -> None:
    """`LegacySplitPromptCompiler` must satisfy `SplitPromptCompilerPort` structurally
    (no inheritance) so `ChapterModelPipeline` accepts it exactly like the serving-only
    `SplitPromptCompiler` — same member set, callable methods, matching parameter
    names."""

    members = _protocol_member_names(SplitPromptCompilerPort)
    assert members, "protocol member derivation found nothing — derivation is broken"

    compiler = _legacy_compiler("han-seoyun", "FIRST_MEETING_CAFE")

    for name in sorted(members):
        assert hasattr(compiler, name), f"compiler is missing port member {name!r}"
        protocol_attr = inspect.getattr_static(SplitPromptCompilerPort, name)
        instance_attr = getattr(compiler, name)
        if isinstance(protocol_attr, property):
            continue
        assert callable(instance_attr), f"{name} should be callable"
        protocol_params = list(inspect.signature(protocol_attr).parameters)[1:]
        instance_params = list(inspect.signature(instance_attr).parameters)
        assert instance_params == protocol_params, (
            f"{name} parameter names differ from the port: {instance_params} != {protocol_params}"
        )


# --- (c) knob validation errors ---


@pytest.mark.parametrize(
    "knob",
    (
        "assessor_prompt_version",
        "first_date_assessor_prompt_version",
        "some_date_assessor_prompt_version",
    ),
)
def test_legacy_compiler_rejects_unsupported_knob_versions(knob: str) -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    with pytest.raises(ValueError):
        LegacySplitPromptCompiler(
            bundle=content.prompt_bundle,
            frame=content.prompt_frame,
            chapter_definition=content.definition,
            **{knob: "bogus-version"},
        )


# --- (d) drives the real generation pipeline for a flat r4 persona ---


def test_legacy_compiler_drives_generation_pipeline_for_flat_persona() -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    compiler = compiler_for_bundle_legacy(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )
    dialogue_text = "저는 배우마다 같은 장면이 달라지는 게 재미있더라고요."
    client = StubStructuredAuthorClient(
        [{"schemaVersion": "character-dialogue-v1", "dialogue": dialogue_text}]
    )
    pipeline = ChapterModelPipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=content.contract,
        assets=content.assets,
        prompt_compiler=compiler,
    )

    generated = pipeline.generate_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_key="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="취미가 뭐예요?",
        ),
    )

    assert generated.dialogue == dialogue_text
    assert generated.repaired is False


# --- source hygiene: eval twin of the serving
# `tests/test_split_prompting.py::test_split_module_source_does_not_hardcode_the_character_name`
# regression (spec §11 완료 기준, Task 8 polish item) ---


def test_legacy_split_compiler_source_does_not_hardcode_the_character_name() -> None:
    """Regression: the legacy (r3/r4) compile branches must read the display name off
    `PersonaSpec`, not a literal — this module was copied byte-for-byte out of serving
    `split.py` (Task 6), which the serving-side twin of this test already guards."""

    source = inspect.getfile(split_compiler_module)
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    assert "한서윤" not in text
