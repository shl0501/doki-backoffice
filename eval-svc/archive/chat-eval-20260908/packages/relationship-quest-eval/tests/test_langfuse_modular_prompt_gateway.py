from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import (
    R5SplitGenerationContext,
)
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitPromptCompiler,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    model_pipeline,
    split_compiler,
)

from relationship_quest_eval.chapter_identity import (
    EvaluationChapterDialogueArchive,
    evaluation_chapter_uid,
)
from relationship_quest_eval.donor_quest import donor_chapter
from relationship_quest_eval.local_prompt_blueprint import ArmPromptKey
from relationship_quest_eval.observability.langfuse_first_date_prompt import (
    LangfuseFirstDatePromptGateway,
    build_repository_first_date_prompt_definitions,
)
from relationship_quest_eval.observability.langfuse_modular_prompt import (
    LangfuseModularPromptGateway,
    build_arm_prompt_binding_index,
    build_repository_modular_prompt_definitions,
)
from relationship_quest_eval.observability.langfuse_some_date_prompt import (
    LangfuseSomeDatePromptGateway,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    LangfuseSplitPromptError,
    LangfuseSplitPromptGateway,
    SplitPromptKind,
    build_repository_split_prompt_definitions,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.testing.langfuse_fakes import FakeLangfusePromptClient

PROJECT_ROOT = repo_root()
CANDIDATE_LABEL = "persona-r5-evaluation-candidate"
BASELINE_LABEL = "persona-r5-evaluation-baseline"

CONTRACTS = {
    contract.chapter_key: contract
    for contract in (
        first_meeting_contract(),
        first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
    )
}
PROFILE_REVISIONS = {
    "FIRST_MEETING_CAFE": "han-seoyun-first-meeting-r1",
    "FIRST_DATE_MUSICAL": "han-seoyun-first-date-r1",
    "SOME_DATE_YAJANG": "han-seoyun-some-date-r1",
}


def _published_prompt_version(chapter_id: str, kind: SplitPromptKind) -> str:
    source = FileContentSource(PROJECT_ROOT / "data")
    content = donor_chapter(source, chapter_id)
    return {
        SplitPromptKind.DIALOGUE: content.prompt_bundle.dialogue.prompt_version,
        SplitPromptKind.ASSESSOR: content.prompt_bundle.assessment.prompt_version,
        SplitPromptKind.FINAL_DIALOGUE: content.prompt_bundle.final_dialogue.prompt_version,
    }[kind]


class _ProfileDriftCompiler(SplitPromptCompiler):
    def __init__(self) -> None:
        content = archived_chapter_content(
            ARCHIVED_HAN_QUEST_REVISION, "SOME_DATE_YAJANG"
        )
        super().__init__(
            writer_register=content.prompt_bundle.writer_register,
            assessor_vocabulary=content.prompt_bundle.assessor_vocabulary,
            bundle=content.prompt_bundle,
            frame=content.prompt_frame,
            chapter_definition=content.definition,
        )

    def compile_dialogue(self, **kwargs):
        return replace(
            super().compile_dialogue(**kwargs),
            relationship_profile_digest="0" * 64,
        )


def _persona(revision: str = "han-seoyun-musical-r5"):
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(revision)


def _profile(chapter_id: str):
    return LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve(PROFILE_REVISIONS[chapter_id])


def _archive(chapter_id: str, stage: Stage, marker: str) -> ChapterDialogueArchive:
    return EvaluationChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="task3-quest",
        run_id=f"task3-{marker}",
        chapter_uid=evaluation_chapter_uid(chapter_id),
        resulting_stage=stage,
        messages=(
            ChatMessage(ChatRole.USER, f"{marker} 과거 사용자 원문"),
            ChatMessage(ChatRole.ASSISTANT, f"{marker} 과거 서윤 원문"),
        ),
    )


CH1_ARCHIVE = _archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE, "ch1")
CH2_ARCHIVE = _archive("FIRST_DATE_MUSICAL", Stage.FLIRTING, "ch2")


def _prior(chapter_id: str) -> tuple[ChapterDialogueArchive, ...]:
    return {
        "FIRST_MEETING_CAFE": (),
        "FIRST_DATE_MUSICAL": (CH1_ARCHIVE,),
        "SOME_DATE_YAJANG": (CH1_ARCHIVE, CH2_ARCHIVE),
    }[chapter_id]


def _required(chapter_id: str) -> tuple[UUID, ...]:
    return tuple(archive.chapter_uid for archive in _prior(chapter_id))


def _history() -> tuple[ChatMessage, ...]:
    return (
        ChatMessage(ChatRole.USER, "현재 사용자 history"),
        ChatMessage(ChatRole.ASSISTANT, "현재 서윤 history"),
    )


def _bindings():
    client = FakeLangfusePromptClient()
    gateway = LangfuseModularPromptGateway(client)
    gateway.sync_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)
    return client, gateway.resolve_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)


def test_modular_definitions_are_nine_unique_candidate_prompts_with_two_histories() -> None:
    definitions = build_repository_modular_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label=CANDIDATE_LABEL,
    )

    assert len(definitions) == 9
    assert len({definition.name for definition in definitions}) == 9
    assert all("/candidates/han-seoyun-r5/" in definition.name for definition in definitions)
    for definition in definitions:
        placeholders = [
            part["name"] for part in definition.prompt if part.get("type") == "placeholder"
        ]
        assert placeholders.count("prior_chapter_transcripts") == 1
        assert placeholders.count("current_history") == 1
        assert definition.config["transcriptPolicyVersion"] == (
            SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
        )
        assert "priorArchiveDigests" not in definition.config


def test_existing_r4_ch1_and_ch2_definition_digests_are_byte_identical() -> None:
    ch1 = build_repository_split_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label=BASELINE_LABEL,
    )
    ch2 = build_repository_first_date_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label=BASELINE_LABEL,
    )

    assert tuple(item.template_digest for item in ch1) == (
        "20fe43aff2ea366d396779414f63db592809e37d4de508859fb0d9f180d3b933",
        "eeed049b6ccc30321f256751e794f54681030b608cbf027ffeb4ad4d4fe49f03",
        "fb96ea40637a1b1430e7f31406de0847f3fb3cc960f84e940f201dc638e94233",
    )
    assert tuple(item.template_digest for item in ch2) == (
        "b26978e48d71e9fb33f6eb59cdda5b702ced47a12c448cb7a12c479c58a9e91d",
        "743d85e3698967d199eb45b2b0e9fff4777986e9e0609a11aa099db6b6defaf9",
        "a5953d114eb86c242308135aabda6c06947a170fcb0310f205b47025b44a0f15",
    )


def test_modular_fake_sync_is_idempotent_and_nine_roles_match_local_wire() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseModularPromptGateway(client)
    # Content promotion (13-code vocabulary): the published bundles' own
    # `assessorVocabulary` is now "v3", so the mirror built for this "matches the
    # local wire" check must request "v3" too — `sync_all`/`resolve_all`'s own
    # `vocabulary="v2"` default still names the pre-promotion authored body.
    created = gateway.sync_all(
        project_root=PROJECT_ROOT, label=CANDIDATE_LABEL, vocabulary="v3"
    )
    unchanged = gateway.sync_all(
        project_root=PROJECT_ROOT, label=CANDIDATE_LABEL, vocabulary="v3"
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT, label=CANDIDATE_LABEL, vocabulary="v3"
    )

    for chapter_id, contract in CONTRACTS.items():
        compiler = split_compiler(ARCHIVED_HAN_QUEST_REVISION, chapter_id)
        assets = load_chapter_assets(chapter_id)
        profile = _profile(chapter_id)
        common = {
            "chapter_key": chapter_id,
            "scene_key": contract.scene_key,
            "meeting_context": (
                MeetingContext.ARRANGED_INTRODUCTION if chapter_id == "FIRST_MEETING_CAFE" else None
            ),
            "history": _history(),
            "prior_chapter_transcripts": _prior(chapter_id),
        }
        dialogue_input = DialoguePromptInput(
            current_user_message="지금 이 장면에서 어떤 생각이 들어요?",
            **common,
        )
        assessment_input = AssessmentPromptInput(
            current_user_message="그 이야기를 해 줘서 고마워요.",
            character_dialogue="당신이라서 조금 더 솔직해지고 싶었어요.",
            **common,
        )
        final_input = FinalDialoguePromptInput(
            user_proposal="우리 관계를 한 걸음 더 이어 가고 싶어요.",
            outcome=ChapterOutcome.FAIL,
            required_character_act=ObjectiveAct.DEFER,
            response_context="현재 관계 범위에서 따뜻하게 보류한다.",
            **common,
        )
        dialogue_key = ArmPromptKey("candidate", chapter_id, SplitPromptKind.DIALOGUE)
        assessor_key = ArmPromptKey("candidate", chapter_id, SplitPromptKind.ASSESSOR)
        final_key = ArmPromptKey("candidate", chapter_id, SplitPromptKind.FINAL_DIALOGUE)
        bindings[dialogue_key].verify_dialogue(
            prompt_input=dialogue_input,
            compiled_prompt=compiler.compile_dialogue(
                persona=_persona(),
                relationship_profile=profile,
                prompt_input=dialogue_input,
                contract=contract,
                assets=assets,
                required_predecessors=_required(chapter_id),
            ),
        )
        bindings[assessor_key].verify_assessment(
            prompt_input=assessment_input,
            compiled_prompt=compiler.compile_assessment(
                persona=_persona(),
                relationship_profile=profile,
                prompt_input=assessment_input,
                contract=contract,
                assets=assets,
                required_predecessors=_required(chapter_id),
            ),
        )
        bindings[final_key].verify_final_dialogue(
            prompt_input=final_input,
            compiled_prompt=compiler.compile_final_dialogue(
                persona=_persona(),
                relationship_profile=profile,
                prompt_input=final_input,
                contract=contract,
                assets=assets,
                required_predecessors=_required(chapter_id),
            ),
        )

    assert [result.status for result in created] == ["CREATED"] * 9
    assert [result.status for result in unchanged] == ["UNCHANGED"] * 9
    assert len(client.create_calls) == 9


def test_modular_ch2_dialogue_round_trips_as_normal_dialogue() -> None:
    _, bindings = _bindings()
    contract = CONTRACTS["FIRST_DATE_MUSICAL"]
    assets = load_chapter_assets(contract.chapter_key)
    prompt_input = DialoguePromptInput(
        chapter_key=contract.chapter_key,
        scene_key=contract.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="공연이 곧 시작하나 봐요.",
        prior_chapter_transcripts=(CH1_ARCHIVE,),
    )
    compiled = split_compiler(
        ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL"
    ).compile_dialogue(
        persona=_persona(),
        relationship_profile=_profile(contract.chapter_key),
        prompt_input=prompt_input,
        contract=contract,
        assets=assets,
        required_predecessors=_required(contract.chapter_key),
    )

    bindings[
        ArmPromptKey("candidate", contract.chapter_key, SplitPromptKind.DIALOGUE)
    ].verify_dialogue(prompt_input=prompt_input, compiled_prompt=compiled)


@pytest.mark.parametrize("chapter_id", sorted(CONTRACTS))
def test_modular_assessor_v3_vocabulary_candidate_round_trips(chapter_id: str) -> None:
    """r5-v3 (assessor-v3-reason-axis-rebalance) must byte-match the local compiler.

    Same rules= threading trap as the legacy ch1/ch2/ch3 mirrors: `_r5_assessor_contract`
    is vocabulary-aware, but the near-output turn text also needs
    `rules=RelationshipRuleSet.v2()`, sourced from `SplitPromptCompiler`'s own
    `_assessor_vocabulary` — not the ctor's unrelated per-chapter legacy knobs. The
    published bundle version is independent of that vocabulary override, so the body
    assertion below must distinguish v3 from v2 directly.
    """

    definitions = build_repository_modular_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label="persona-r5-assessor-v2-candidate",
        vocabulary="v3",
    )
    assessor_definition = next(
        definition
        for definition in definitions
        if definition.kind is SplitPromptKind.ASSESSOR
        and definition.config["chapterId"] == chapter_id
    )
    assessor_text = "\n".join(
        part.get("content", "") for part in assessor_definition.prompt
    )
    assert (
        "- FLIRTATIOUS_TENSION: UP, 축은 ATTRACTION만 허용, 최대 MEDIUM. "
        "금지 축: FAMILIARITY|TRUST|COMFORT."
    ) in assessor_text
    assert assessor_definition.prompt_version == _published_prompt_version(
        chapter_id, SplitPromptKind.ASSESSOR
    )

    client = FakeLangfusePromptClient()
    gateway = LangfuseModularPromptGateway(client)
    gateway.sync_all(
        project_root=PROJECT_ROOT,
        label="persona-r5-assessor-v2-candidate",
        vocabulary="v3",
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label="persona-r5-assessor-v2-candidate",
        vocabulary="v3",
    )
    contract = CONTRACTS[chapter_id]
    assets = load_chapter_assets(chapter_id)
    profile = _profile(chapter_id)
    common = {
        "chapter_key": chapter_id,
        "scene_key": contract.scene_key,
        "meeting_context": (
            MeetingContext.ARRANGED_INTRODUCTION if chapter_id == "FIRST_MEETING_CAFE" else None
        ),
        "history": _history(),
        "prior_chapter_transcripts": _prior(chapter_id),
    }
    assessment_input = AssessmentPromptInput(
        current_user_message="그렇게 보니까 갑자기 심장이 두근거리네요.",
        character_dialogue="그런 말을 들으니 저도 조금 두근거려요.",
        **common,
    )
    compiled = split_compiler(
        ARCHIVED_HAN_QUEST_REVISION, chapter_id, assessor_vocabulary="v3"
    ).compile_assessment(
        persona=_persona(),
        relationship_profile=profile,
        prompt_input=assessment_input,
        contract=contract,
        assets=assets,
        required_predecessors=_required(chapter_id),
    )

    assert "[REASON_AXIS_MATRIX]" in compiled.messages[-1].content
    assert "FLIRTATIOUS_TENSION" in compiled.messages[-1].content

    key = ArmPromptKey("candidate", chapter_id, SplitPromptKind.ASSESSOR)
    assert bindings[key].prompt_version == compiled.prompt_version
    bindings[key].verify_assessment(prompt_input=assessment_input, compiled_prompt=compiled)


@pytest.mark.parametrize("chapter_id", sorted(CONTRACTS))
def test_modular_writer_register_v2_candidate_round_trips(chapter_id: str) -> None:
    """r5-v2 (writer-spoken-register-username) must byte-match the local compiler.

    Mirrors `test_modular_assessor_v3_vocabulary_candidate_round_trips` above but for
    the disjoint `writer_register` axis: only DIALOGUE and FINAL_DIALOGUE vary (ASSESSOR
    has no writer_register variant), so this parametrizes chapters, not roles, and
    checks both writer roles per chapter.
    """

    definitions = build_repository_modular_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label="persona-r5-writer-v2-candidate",
        writer_register="v2",
    )
    writer_definitions = {
        definition.kind: definition
        for definition in definitions
        if definition.config["chapterId"] == chapter_id
        and definition.kind in {SplitPromptKind.DIALOGUE, SplitPromptKind.FINAL_DIALOGUE}
    }
    for kind, definition in writer_definitions.items():
        text = "\n".join(part.get("content", "") for part in definition.prompt)
        assert "SPOKEN_REGISTER_NORM" in text, kind
        assert definition.prompt_version == _published_prompt_version(chapter_id, kind), kind

    client = FakeLangfusePromptClient()
    gateway = LangfuseModularPromptGateway(client)
    gateway.sync_all(
        project_root=PROJECT_ROOT,
        label="persona-r5-writer-v2-candidate",
        writer_register="v2",
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label="persona-r5-writer-v2-candidate",
        writer_register="v2",
    )
    contract = CONTRACTS[chapter_id]
    assets = load_chapter_assets(chapter_id)
    profile = _profile(chapter_id)
    common = {
        "chapter_key": chapter_id,
        "scene_key": contract.scene_key,
        "meeting_context": (
            MeetingContext.ARRANGED_INTRODUCTION if chapter_id == "FIRST_MEETING_CAFE" else None
        ),
        "history": _history(),
        "prior_chapter_transcripts": _prior(chapter_id),
    }
    dialogue_input = DialoguePromptInput(
        current_user_message="오늘 대화 정말 즐거웠어요.",
        **common,
    )
    final_input = FinalDialoguePromptInput(
        user_proposal="우리 관계를 한 걸음 더 이어 가고 싶어요.",
        outcome=ChapterOutcome.FAIL,
        required_character_act=ObjectiveAct.DEFER,
        response_context="현재 관계 범위에서 따뜻하게 보류한다.",
        **common,
    )
    compiler = split_compiler(
        ARCHIVED_HAN_QUEST_REVISION, chapter_id, writer_register="v2"
    )
    compiled_dialogue = compiler.compile_dialogue(
        persona=_persona(),
        relationship_profile=profile,
        prompt_input=dialogue_input,
        contract=contract,
        assets=assets,
        required_predecessors=_required(chapter_id),
    )
    compiled_final = compiler.compile_final_dialogue(
        persona=_persona(),
        relationship_profile=profile,
        prompt_input=final_input,
        contract=contract,
        assets=assets,
        required_predecessors=_required(chapter_id),
    )

    assert "SPOKEN_REGISTER_NORM" in compiled_dialogue.messages[0].content
    assert "SPOKEN_REGISTER_NORM" in compiled_final.messages[0].content

    dialogue_key = ArmPromptKey("candidate", chapter_id, SplitPromptKind.DIALOGUE)
    final_key = ArmPromptKey("candidate", chapter_id, SplitPromptKind.FINAL_DIALOGUE)
    assert bindings[dialogue_key].prompt_version == compiled_dialogue.prompt_version
    assert bindings[final_key].prompt_version == compiled_final.prompt_version
    bindings[dialogue_key].verify_dialogue(
        prompt_input=dialogue_input, compiled_prompt=compiled_dialogue
    )
    bindings[final_key].verify_final_dialogue(
        prompt_input=final_input, compiled_prompt=compiled_final
    )


def test_modular_binding_rejects_profile_persona_transcript_or_wire_drift() -> None:
    _, bindings = _bindings()
    contract = CONTRACTS["SOME_DATE_YAJANG"]
    assets = load_chapter_assets(contract.chapter_key)
    prompt_input = DialoguePromptInput(
        chapter_key=contract.chapter_key,
        scene_key=contract.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="오늘은 솔직한 얘기를 하고 싶어요.",
        prior_chapter_transcripts=(CH1_ARCHIVE, CH2_ARCHIVE),
    )
    compiled = split_compiler(
        ARCHIVED_HAN_QUEST_REVISION, "SOME_DATE_YAJANG"
    ).compile_dialogue(
        persona=_persona(),
        relationship_profile=_profile(contract.chapter_key),
        prompt_input=prompt_input,
        contract=contract,
        assets=assets,
        required_predecessors=_required(contract.chapter_key),
    )
    binding = bindings[ArmPromptKey("candidate", contract.chapter_key, SplitPromptKind.DIALOGUE)]

    for drifted in (
        replace(compiled, persona_digest="0" * 64),
        replace(compiled, relationship_profile_digest="0" * 64),
        replace(compiled, transcript_policy_version="wrong"),
        replace(
            compiled,
            messages=(*compiled.messages[:-1], ChatMessage(ChatRole.USER, "wire drift")),
        ),
    ):
        with pytest.raises(LangfuseSplitPromptError, match="differs"):
            binding.verify_dialogue(prompt_input=prompt_input, compiled_prompt=drifted)


@pytest.mark.parametrize("drift", ["template", "config"])
def test_modular_remote_template_or_config_drift_is_rejected(drift: str) -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseModularPromptGateway(client)
    gateway.sync_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)
    definitions = build_repository_modular_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label=CANDIDATE_LABEL,
    )
    definition = definitions[0]
    remote = client.by_name_and_label[(definition.name, CANDIDATE_LABEL)]
    if drift == "config":
        remote.config = {**remote.config, "templateDigest": "0" * 64}
    else:
        remote.prompt = [dict(part) for part in remote.prompt]
        remote.prompt[0] = {
            **remote.prompt[0],
            "content": remote.prompt[0]["content"] + " drift",
        }

    with pytest.raises(LangfuseSplitPromptError, match="differs"):
        gateway.resolve_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)
    assert len(client.create_calls) == 9


def test_modular_profile_drift_stops_before_author_client_call() -> None:
    prompt_client, bindings = _bindings()
    author = StubStructuredAuthorClient([])
    contract = CONTRACTS["SOME_DATE_YAJANG"]
    persona = _persona()
    profile = _profile(contract.chapter_key)
    pipeline = model_pipeline(
        dialogue_client=author,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=contract,
        assets=load_chapter_assets(contract.chapter_key),
        r5_context=R5SplitGenerationContext(
            persona=persona,
            relationship_profile=profile,
                required_predecessors=_required(contract.chapter_key),
        ),
        prompt_compiler=_ProfileDriftCompiler(),
        dialogue_prompt_verifier=bindings[
            ArmPromptKey("candidate", contract.chapter_key, SplitPromptKind.DIALOGUE)
        ],
    )

    with pytest.raises(LangfuseSplitPromptError, match="differs"):
        pipeline.generate_dialogue(
            persona=persona,
            prompt_input=DialoguePromptInput(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=None,
                history=_history(),
                current_user_message="오늘은 솔직한 얘기를 하고 싶어요.",
                prior_chapter_transcripts=(CH1_ARCHIVE, CH2_ARCHIVE),
            ),
        )

    assert author.requests == []
    assert len(prompt_client.create_calls) == 9


def test_arm_prompt_binding_index_has_collision_free_baseline_and_candidate_18() -> None:
    client = FakeLangfusePromptClient()
    ch1 = LangfuseSplitPromptGateway(client)
    ch2 = LangfuseFirstDatePromptGateway(client)
    ch3 = LangfuseSomeDatePromptGateway(client)
    candidate = LangfuseModularPromptGateway(client)
    ch1.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    ch2.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    ch3.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    candidate.sync_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)

    index = build_arm_prompt_binding_index(
        baseline_first_meeting=ch1.resolve_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL),
        baseline_first_date=ch2.resolve_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL),
        baseline_some_date=ch3.resolve_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL),
        candidate=candidate.resolve_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL),
    )

    assert len(index) == 18
    assert set(index) == {
        ArmPromptKey(arm, chapter_id, kind)
        for arm in ("baseline", "candidate")
        for chapter_id in CONTRACTS
        for kind in SplitPromptKind
    }


def test_arm_prompt_binding_index_rejects_chapter_swapped_bindings() -> None:
    client = FakeLangfusePromptClient()
    ch1 = LangfuseSplitPromptGateway(client)
    ch2 = LangfuseFirstDatePromptGateway(client)
    ch3 = LangfuseSomeDatePromptGateway(client)
    candidate_gateway = LangfuseModularPromptGateway(client)
    ch1.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    ch2.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    ch3.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    candidate_gateway.sync_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)
    baseline_ch1 = ch1.resolve_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    baseline_ch2 = ch2.resolve_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    baseline_ch3 = ch3.resolve_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    candidate = candidate_gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label=CANDIDATE_LABEL,
    )
    ch1_key = ArmPromptKey("candidate", "FIRST_MEETING_CAFE", SplitPromptKind.DIALOGUE)
    ch3_key = ArmPromptKey("candidate", "SOME_DATE_YAJANG", SplitPromptKind.DIALOGUE)
    swapped_candidate = {
        **candidate,
        ch1_key: candidate[ch3_key],
        ch3_key: candidate[ch1_key],
    }

    with pytest.raises(LangfuseSplitPromptError, match="binding key differs"):
        build_arm_prompt_binding_index(
            baseline_first_meeting=baseline_ch1,
            baseline_first_date=baseline_ch2,
            baseline_some_date=baseline_ch3,
            candidate=swapped_candidate,
        )
    with pytest.raises(LangfuseSplitPromptError, match="baseline prompt name differs"):
        build_arm_prompt_binding_index(
            baseline_first_meeting=baseline_ch2,
            baseline_first_date=baseline_ch1,
            baseline_some_date=baseline_ch3,
            candidate=candidate,
        )


def test_every_candidate_binding_reports_metadata_for_the_live_runner() -> None:
    """The live runner asks each binding for metadata; a slots-dataclass subclass
    silently breaks zero-arg super(), so this path must be exercised, not assumed."""

    _, bindings = _bindings()

    assert len(bindings) == 9
    for key, binding in bindings.items():
        metadata = binding.metadata()
        assert metadata["arm"] == "candidate"
        assert metadata["chapterId"] == key.chapter_id
        assert metadata["personaRevision"] == "han-seoyun-musical-r5"
        assert metadata["transcriptPolicyVersion"] == (
            SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
        )
        # inherited fields must survive the override
        assert metadata["name"] == binding.name
        assert metadata["kind"] == key.prompt_kind.value
        assert metadata["templateDigest"] == binding.template_digest


def test_bindings_can_be_resolved_for_the_no_carryover_evaluation_policy() -> None:
    """Carryover policy is a runtime input, not a template property.

    The template bytes are identical either way — the prior placeholder simply
    expands to nothing — so a controlled memory-free run must still verify against
    the same managed prompt. Content is still pinned by the prior-archive metadata.
    """

    client = FakeLangfusePromptClient()
    gateway = LangfuseModularPromptGateway(client)
    gateway.sync_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)

    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label=CANDIDATE_LABEL,
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )

    key = ArmPromptKey("candidate", "FIRST_DATE_MUSICAL", SplitPromptKind.DIALOGUE)
    binding = bindings[key]
    assert binding.transcript_policy_version == NO_CARRYOVER_EVALUATION_POLICY
    assert binding.metadata()["transcriptPolicyVersion"] == (
        NO_CARRYOVER_EVALUATION_POLICY
    )

    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    prompt_input = DialoguePromptInput(
        chapter_key=contract.chapter_key,
        scene_key=contract.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="오늘 공연 기대돼요.",
        prior_chapter_transcripts=(),
    )
    compiled = split_compiler(
        ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL"
    ).compile_dialogue(
        persona=_persona(),
        relationship_profile=_profile("FIRST_DATE_MUSICAL"),
        prompt_input=prompt_input,
        contract=contract,
        assets=load_chapter_assets(contract.chapter_key),
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )

    binding.verify_dialogue(prompt_input=prompt_input, compiled_prompt=compiled)


def test_default_resolve_still_rejects_a_no_carryover_compiled_prompt() -> None:
    """A run that silently swaps policy must still be caught."""

    client = FakeLangfusePromptClient()
    gateway = LangfuseModularPromptGateway(client)
    gateway.sync_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)
    bindings = gateway.resolve_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)

    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    prompt_input = DialoguePromptInput(
        chapter_key=contract.chapter_key,
        scene_key=contract.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="오늘 공연 기대돼요.",
        prior_chapter_transcripts=(),
    )
    compiled = split_compiler(
        ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL"
    ).compile_dialogue(
        persona=_persona(),
        relationship_profile=_profile("FIRST_DATE_MUSICAL"),
        prompt_input=prompt_input,
        contract=contract,
        assets=load_chapter_assets(contract.chapter_key),
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )

    with pytest.raises(LangfuseSplitPromptError, match="transcript pin differs"):
        bindings[
            ArmPromptKey("candidate", "FIRST_DATE_MUSICAL", SplitPromptKind.DIALOGUE)
        ].verify_dialogue(prompt_input=prompt_input, compiled_prompt=compiled)
