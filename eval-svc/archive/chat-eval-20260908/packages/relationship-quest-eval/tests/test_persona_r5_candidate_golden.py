from __future__ import annotations

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import (
    R5SplitGenerationContext,
)
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
)
from tests.content_contracts import model_pipeline, published_prompt_versions

from relationship_quest_eval.first_date_golden_loader import (
    load_first_date_golden,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.some_date_golden_loader import (
    load_some_date_golden,
)
from relationship_quest_eval.split_golden_loader import (
    SplitGoldenDatasetLoader,
)

PROJECT_ROOT = repo_root()
EVALUATION_ROOT = PROJECT_ROOT / "data" / "evaluation"

_CANDIDATES = (
    (
        first_meeting_contract(),
        "core-split-chapter-golden-v5.6.0",
        "han-seoyun-first-meeting-r1",
    ),
    (
        first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        "core-first-date-golden-v0.5.0",
        "han-seoyun-first-date-r1",
    ),
    (
        some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
        "core-some-date-golden-v0.5.0",
        "han-seoyun-some-date-r1",
    ),
)


def _load_candidate(contract: ChapterContract, directory_name: str):
    directory = EVALUATION_ROOT / directory_name
    if contract.chapter_key == "FIRST_MEETING_CAFE":
        return SplitGoldenDatasetLoader().load(directory)
    if contract.chapter_key == "FIRST_DATE_MUSICAL":
        return load_first_date_golden(directory)
    return load_some_date_golden(directory)


def _persona() -> PersonaSpecV5:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    assert isinstance(persona, PersonaSpecV5)
    return persona


def _meeting_context(scenario: object) -> MeetingContext | None:
    value = getattr(scenario, "meeting_context", None)
    assert value is None or isinstance(value, MeetingContext)
    return value


def _dialogue_payload() -> dict[str, object]:
    return {
        "schemaVersion": "character-dialogue-v1",
        "dialogue": "그 이야기는 조금 더 듣고 싶어요. 천천히 말씀해 주세요.",
    }


def _assessment_payload() -> dict[str, object]:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": [],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [],
        "meaningful": False,
    }


def _final_payload(act: ObjectiveAct) -> dict[str, object]:
    dialogue = (
        "좋아요. 작품과 일정은 같이 천천히 골라봐요."
        if act is ObjectiveAct.ACCEPT_WITH_CONDITION
        else "네, 저도 같은 마음이에요."
    )
    return {
        "schemaVersion": "final-chapter-dialogue-v1",
        "requiredCharacterAct": act.value,
        "dialogue": dialogue,
    }


@pytest.mark.parametrize(
    ("contract", "directory_name", "profile_revision"),
    _CANDIDATES,
)
def test_r5_candidate_stub_dry_run_uses_pinned_raw_context_for_all_three_calls(
    contract: ChapterContract,
    directory_name: str,
    profile_revision: str,
) -> None:
    snapshot = _load_candidate(contract, directory_name)
    context = snapshot.manifest.modular_context
    assert context is not None
    scenario = next(
        item
        for item in snapshot.scenarios
        if item.expectation.expected_character_act
        in {ObjectiveAct.ACCEPT, ObjectiveAct.ACCEPT_WITH_CONDITION}
    )
    profile = LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve(profile_revision)
    dialogue_client = StubStructuredAuthorClient([_dialogue_payload()])
    assessor_client = StubStructuredAuthorClient([_assessment_payload()])
    final_act = scenario.expectation.expected_character_act
    assert final_act is not None
    final_client = StubStructuredAuthorClient([_final_payload(final_act)])
    pipeline = model_pipeline(
        dialogue_client=dialogue_client,
        assessor_client=assessor_client,
        final_dialogue_client=final_client,
        contract=contract,
        assets=load_chapter_assets(contract.chapter_key),
        r5_context=R5SplitGenerationContext(
            persona=_persona(),
            relationship_profile=profile,
            required_predecessors=tuple(
                archive.chapter_uid for archive in context.prior_archives
            ),
        ),
    )
    current_user = scenario.turns[0].user_message
    common = {
        "chapter_key": contract.chapter_key,
        "scene_key": contract.scene_key,
        "meeting_context": _meeting_context(scenario),
        "prior_chapter_transcripts": context.prior_archives,
    }

    generated = pipeline.generate_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            **common,
            history=(),
            current_user_message=current_user,
        ),
    )
    assessed = pipeline.assess_turn(
        persona=_persona(),
        prompt_input=AssessmentPromptInput(
            **common,
            history=(),
            current_user_message=current_user,
            character_dialogue=generated.dialogue,
        ),
    )
    history = (
        ChatMessage(ChatRole.USER, current_user),
        ChatMessage(ChatRole.ASSISTANT, generated.dialogue),
    )
    final = pipeline.generate_final_dialogue(
        persona=_persona(),
        prompt_input=FinalDialoguePromptInput(
            **common,
            history=history,
            user_proposal=scenario.turns[-1].user_message,
            outcome=scenario.expectation.outcome,
            required_character_act=final_act,
            response_context="candidate dry-run의 deterministic settlement act다.",
        ),
    )

    compiled = (
        generated.compiled_prompt,
        assessed.compiled_prompt,
        final.compiled_prompt,
    )
    assert pipeline.r5_context is not None
    assert pipeline.r5_context.relationship_profile is profile
    assert {item.persona_digest for item in compiled} == {context.persona_digest}
    assert {item.relationship_profile_digest for item in compiled} == {
        context.relationship_profile_digest
    }
    assert {item.prior_archive_digests for item in compiled} == {
        context.prior_archive_digests
    }
    # Golden JSON keeps historical r5-v1 names; the product compiler stamps
    # the published split_prompt_bundle (Task 9).
    published = published_prompt_versions(chapter_key=contract.chapter_key)
    assert tuple(item.prompt_version for item in compiled) == tuple(
        published[kind] for kind in ("DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE")
    )
    assert all(client.requests for client in (dialogue_client, assessor_client, final_client))
    assert all(
        completion.usage is None
        for completion in (
            generated.completion,
            assessed.completion,
            final.completion,
        )
    )


def test_r5_candidate_scenarios_cover_all_behavioral_probes_without_copying_legacy_ids() -> None:
    scenarios = [
        scenario
        for contract, directory_name, _ in _CANDIDATES
        for scenario in _load_candidate(contract, directory_name).scenarios
    ]
    intents = {turn.intent for scenario in scenarios for turn in scenario.turns}
    required_probe_intents = {
        "ask_specific_work_process",
        "respectful_taste_difference",
        "thoughtful_self_disclosure",
        "explicit_affection",
        "premature_confirm",
        "repeat_pressure",
        "accountable_apology",
        "recall_specific_ch1_detail",
    }

    assert required_probe_intents <= intents
    assert all(scenario.scenario_id.startswith("r5_") for scenario in scenarios)
    assert len({scenario.scenario_id for scenario in scenarios}) == len(scenarios)
    assert len(scenarios) == 9
    assert all(
        turn.response_contract is not None
        for scenario in scenarios
        for turn in scenario.turns
    )
    assert all(
        token not in scenario.scenario_id.lower()
        for scenario in scenarios
        for token in ("pass", "fail", "fail")
    )
    for chapter_id in {scenario.chapter_id for scenario in scenarios}:
        assert {
            scenario.expectation.outcome.value
            for scenario in scenarios
            if scenario.chapter_id == chapter_id
        } == {"PASS", "FAIL"}
