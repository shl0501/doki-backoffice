"""Ch3 (`SOME_DATE_YAJANG`) end-to-end glue check with stub provider clients.

`tests/test_some_date_replay.py` drives the runtime directly with hand-built
`TurnAssessment` objects, which skips everything between the model boundary and the
domain: prompt compilation, the three JSON wire schemas, and the three validators. This
test closes that gap by assembling the real `ChapterModelPipeline` (contract
`some_date_contract()`, dialogue policy `some-date-v1`) on top of
`StubStructuredAuthorClient` and running a whole chapter through it — writer → commit →
assessor → projector → router → settle → final writer → complete.

Nothing here calls a provider. The stub payloads are the *wire* a live model would have
to produce, so a mismatch between the ch3 prompt contract and the ch3 validators (wrong
schema branch, ungrounded evidence, a topic kind the validator rejects, an act the final
validator reads as contradicted) fails here rather than in a live run.
"""

from __future__ import annotations

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.chapter.contract import (
    TerminalActionType,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.chapter_output_contracts import (
    CharacterDialogueValidator,
    SplitOutputValidationError,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
)
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage
from relationship_quest_chat.domain.topic.models import TopicEventKind
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    model_pipeline,
)

from relationship_quest_eval.legacy.split_compiler import (
    SOME_DATE_ASSESSOR_PROMPT_VERSION,
    SOME_DATE_DIALOGUE_PROMPT_VERSION,
    SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
    LegacySplitPromptCompiler,
    compiler_for_bundle_legacy,
)
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
_ASSETS = load_chapter_assets("SOME_DATE_YAJANG")
_CONTRACT = some_date_contract(assets=_ASSETS)


def _legacy_compiler(character_id: str, chapter_id: str) -> LegacySplitPromptCompiler:
    assert character_id == "han-seoyun"
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, chapter_id)
    return compiler_for_bundle_legacy(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )

_DISCLOSURE_EVIDENCE = "요즘 무너지는 날이 많아요"


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )


def _dialogue_payload(text: str) -> dict[str, object]:
    return {"schemaVersion": "character-dialogue-v1", "dialogue": text}


def _impact(axis: str, magnitude: str, reason: str, evidence: str) -> dict[str, object]:
    return {
        "axis": axis,
        "direction": "UP",
        "magnitude": magnitude,
        "reasonCode": reason,
        "evidence": evidence,
    }


def _assessment_payload(
    impacts: list[dict[str, object]] | None = None,
    topic_events: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": impacts or [],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": topic_events or [],
        # Deliberately False even on scoring turns: meaningfulness is engine-derived.
        "meaningful": False,
    }


def _vulnerability_topic_event() -> dict[str, object]:
    return {
        "activity": "MUSICAL",
        "kind": TopicEventKind.VULNERABILITY_DISCLOSED.value,
        "actor": "CHARACTER",
        "evidence": _DISCLOSURE_EVIDENCE,
    }


def _final_payload(act: ObjectiveAct, dialogue: str) -> dict[str, object]:
    return {
        "schemaVersion": "final-chapter-dialogue-v1",
        "requiredCharacterAct": act.value,
        "dialogue": dialogue,
    }


def _pipeline(
    *,
    dialogues: list[dict[str, object]],
    assessments: list[dict[str, object]],
    finals: list[dict[str, object]],
) -> ChapterModelPipeline:
    return model_pipeline(
        dialogue_client=StubStructuredAuthorClient(dialogues),
        assessor_client=StubStructuredAuthorClient(assessments),
        final_dialogue_client=StubStructuredAuthorClient(finals),
        contract=_CONTRACT,
        assets=_ASSETS,
        prompt_compiler=_legacy_compiler("han-seoyun", "SOME_DATE_YAJANG"),
    )


# `yajang_early_exact_gate_pass_06`, turns 1-9 (the confession is turn 10). Character
# dialogue is a stub, but written to what the ch3 policy actually allows: 존댓말, no
# stage directions, no character-initiated confession, and no future-dated invitation
# (which `future_signal_required=True` would reject).
_PASS_TURNS: tuple[tuple[str, str], ...] = (
    ("먼저 와 있었네요. 안쪽보다 밖이 낫죠?", "밖이 훨씬 낫죠. 여기 앉으면 마음이 좀 놓여요."),
    ("메뉴는 아까 말한 대로 시킬게요.", "네, 그거면 충분해요."),
    ("밤 되니까 선선하네요.", "선선하네요. 이런 밤에는 말이 조금 느려져요."),
    (
        "서윤 씨는 요즘 어떤 생각을 제일 자주 해요?",
        "요즘요? 솔직히 마감 생각이 제일 많아요.",
    ),
    (
        "저는 요즘 제자리인 것 같아서 불안했어요. 남들 속도랑 비교하는 버릇을 아직 못 버렸거든요.",
        "제자리 같다는 말, 저도 자주 해요.",
    ),
    (
        "서윤 씨도 그런 불안이 올 때가 있어요? 그럴 땐 어떻게 지나가요?",
        "사실 저 요즘 무너지는 날이 많아요. 이런 얘기 잘 안 하는데, 오늘은 나오네요.",
    ),
    (
        "그 방법, 서윤 씨답네요. 혼자 견디는 시간까지 잘 쓰는 사람이라 그래요. "
        "오늘은 혼자 아니어도 되고요.",
        "그렇게 말해 주니까 조금 이상해요. 좋은 쪽으로요.",
    ),
    (
        "사실 오늘 이 자리 오기 전에 몇 번을 망설였어요. 이 마음을 말하고 나면 우리 사이가 "
        "변할까 봐요. 그런데 변해도 좋겠다고 결론 냈어요.",
        "망설였다는 말이 왜 이렇게 오래 남을까요.",
    ),
    ("잔 비었네요. 마지막 잔은 반만 채울게요.", "반 잔이면 딱 좋아요."),
)
_PASS_CONFESSION = "서윤 씨, 좋아해요. 오늘부터 연인으로 만나고 싶어요. 사귀어 줄래요?"

# Exactly the gate minimums: 5 positive turns over 3 reason families, TSD included.
_PASS_ASSESSMENTS: dict[int, list[dict[str, object]]] = {
    4: [
        _impact(
            "FAMILIARITY", "MEDIUM", "RESPECTFUL_CURIOSITY", "요즘 어떤 생각을 제일 자주 해요"
        )
    ],
    5: [
        _impact(
            "TRUST",
            "LARGE",
            "THOUGHTFUL_SELF_DISCLOSURE",
            "요즘 제자리인 것 같아서 불안했어요",
        )
    ],
    6: [
        _impact("COMFORT", "MEDIUM", "RESPECTFUL_CURIOSITY", "그런 불안이 올 때가 있어요")
    ],
    7: [
        _impact(
            "TRUST", "MEDIUM", "EMPATHETIC_RESPONSE", "혼자 견디는 시간까지 잘 쓰는 사람"
        )
    ],
    8: [
        _impact(
            "FAMILIARITY", "LARGE", "THOUGHTFUL_SELF_DISCLOSURE", "몇 번을 망설였어요"
        )
    ],
}
_PASS_DISCLOSURE_TURN = 6

# `yajang_no_vulnerability_fail_12`, turns 1-6: purely logistical small talk, so the
# character never gets an opening and no topic event is ever produced.
_FAIL_TURNS: tuple[tuple[str, str], ...] = (
    ("여기 자리 회전 빠르네요. 잘 잡았다.", "운이 좋았네요."),
    ("메뉴는 제가 알아서 시킬게요. 못 먹는 것만 말해요.", "저는 다 잘 먹어요."),
    (
        "서윤 씨 막차 몇 시예요? 저는 11시 반이라 그 전엔 일어나야 해요.",
        "저는 열두 시 조금 넘어서까지 있어요.",
    ),
    ("이 집 평점 4.8이네요. 리뷰 보니까 오뎅탕이 유명하대요.", "국물이 진하긴 하네요."),
    ("계산은 반씩 해요. 요즘은 그게 서로 편하더라고요.", "네, 그게 편하죠."),
    ("다음 주부터 춥대요. 야장도 이제 끝물이네요.", "그러게요. 벌써 그런 계절이네요."),
)
_FAIL_CONFESSION = "아 맞다, 말하려던 게 있는데. 저 서윤 씨한테 마음 있어요. 사귀는 거 어때요?"


def _run_chapter(
    *,
    run_id: str,
    turns: tuple[tuple[str, str], ...],
    confession: str,
    assessments: dict[int, list[dict[str, object]]],
    disclosure_turn: int | None,
    final_act: ObjectiveAct,
    final_dialogue: str,
    response_context: str,
    expected_outcome: ChapterOutcome,
):
    """Drive one whole ch3 chapter through the real pipeline with stub clients."""
    pipeline = _pipeline(
        dialogues=[_dialogue_payload(dialogue) for _, dialogue in turns],
        assessments=[
            _assessment_payload(
                assessments.get(turn_no),
                [_vulnerability_topic_event()] if turn_no == disclosure_turn else None,
            )
            for turn_no in range(1, len(turns) + 1)
        ],
        finals=[_final_payload(final_act, final_dialogue)],
    )
    persona = _persona()
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        run_id,
        contract=_CONTRACT,
        assets=_ASSETS,
        initial_state=RelationshipState(stage=_CONTRACT.entry_stage),
    )
    router = router_for(TerminalActionType.USER_CONFESS)
    history: list[ChatMessage] = []
    dialogue_versions: list[str] = []
    assessment_versions: list[str] = []

    for turn_no, (user_message, _) in enumerate(turns, start=1):
        assert router.route(user_message).route is ProposalRoute.NORMAL_CHAT, turn_no
        generated = pipeline.generate_dialogue(
            persona=persona,
            prompt_input=DialoguePromptInput(
                chapter_key=_CONTRACT.chapter_key,
                scene_key=_CONTRACT.scene_key,
                meeting_context=None,
                history=tuple(history),
                current_user_message=user_message,
            ),
        )
        dialogue_versions.append(generated.compiled_prompt.prompt_version)
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=generated.dialogue,
        )
        assessed = pipeline.assess_turn(
            persona=persona,
            prompt_input=AssessmentPromptInput(
                chapter_key=_CONTRACT.chapter_key,
                scene_key=_CONTRACT.scene_key,
                meeting_context=None,
                history=tuple(history),
                current_user_message=user_message,
                character_dialogue=generated.dialogue,
            ),
        )
        assessment_versions.append(assessed.compiled_prompt.prompt_version)
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=assessed.assessment
        )
        history.append(ChatMessage(ChatRole.USER, user_message))
        history.append(ChatMessage(ChatRole.ASSISTANT, generated.dialogue))

    decision = router.route(confession)
    assert decision.route is ProposalRoute.FINAL_PROPOSAL
    snapshot = runtime.begin_final_proposal(
        snapshot, user_message=confession, evidence=decision.evidence
    )
    snapshot = runtime.settle(snapshot)
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is expected_outcome
    assert snapshot.settlement.required_character_act is final_act

    final = pipeline.generate_final_dialogue(
        persona=persona,
        prompt_input=FinalDialoguePromptInput(
            chapter_key=_CONTRACT.chapter_key,
            scene_key=_CONTRACT.scene_key,
            meeting_context=None,
            history=tuple(history),
            user_proposal=confession,
            outcome=snapshot.settlement.outcome,
            required_character_act=final_act,
            response_context=response_context,
        ),
    )
    completed = runtime.complete(snapshot, final_character_dialogue=final.dialogue)

    assert set(dialogue_versions) == {SOME_DATE_DIALOGUE_PROMPT_VERSION}
    assert set(assessment_versions) == {SOME_DATE_ASSESSOR_PROMPT_VERSION}
    assert final.compiled_prompt.prompt_version == SOME_DATE_FINAL_DIALOGUE_PROMPT_VERSION
    return completed, final


def test_pass_path_runs_writer_assessor_router_settlement_and_final_writer() -> None:
    completed, final = _run_chapter(
        run_id="ch3-stub-pass",
        turns=_PASS_TURNS,
        confession=_PASS_CONFESSION,
        assessments=_PASS_ASSESSMENTS,
        disclosure_turn=_PASS_DISCLOSURE_TURN,
        final_act=ObjectiveAct.ACCEPT,
        final_dialogue="네, 저도 좋아요. 오늘부터 우리 그렇게 해요.",
        response_context="서로 약한 부분까지 보여준 뒤의 고백이라 받아들인다.",
        expected_outcome=ChapterOutcome.PASS,
    )

    settlement = completed.settlement
    assert settlement is not None
    assert settlement.reason_codes == _CONTRACT.gate_table.pass_codes
    assert settlement.metrics.positive_meaningful_turns == 5
    assert len(settlement.metrics.distinct_positive_reasons) == 3
    assert "THOUGHTFUL_SELF_DISCLOSURE" in settlement.metrics.distinct_positive_reasons
    assert settlement.metrics.prerequisite_disclosed is True
    assert settlement.target_stage is Stage.DATING
    assert settlement.next_chapter_uid is None

    # The disclosure survived the whole wire round trip: assessor payload → validator →
    # topic engine → ledger, grounded in the character dialogue the writer produced.
    disclosures = [
        record
        for record in completed.topic_ledger.records
        if record.kind is TopicEventKind.VULNERABILITY_DISCLOSED
    ]
    assert len(disclosures) == 1
    assert disclosures[0].turn_no == _PASS_DISCLOSURE_TURN
    assert disclosures[0].evidence == _DISCLOSURE_EVIDENCE

    assert completed.status is ChapterStatus.COMPLETED
    assert completed.completion_events == _CONTRACT.completion_events
    assert completed.final_character_dialogue == final.dialogue
    # A confession negotiates no activity, so the MUSICAL objective ledger stays empty.
    assert completed.objective_ledger.records == ()


def test_fail_path_declines_when_the_character_never_opens_up() -> None:
    completed, _ = _run_chapter(
        run_id="ch3-stub-fail",
        turns=_FAIL_TURNS,
        confession=_FAIL_CONFESSION,
        assessments={},
        disclosure_turn=None,
        final_act=ObjectiveAct.DECLINE,
        final_dialogue="마음은 고마운데, 죄송하지만 지금은 어려울 것 같아요.",
        response_context="아직 서로를 깊이 보여준 적이 없어 받아들이지 않는다.",
        expected_outcome=ChapterOutcome.FAIL,
    )

    settlement = completed.settlement
    assert settlement is not None
    assert settlement.reason_codes == ("FAIL_VULNERABILITY_NOT_DISCLOSED",)
    assert settlement.metrics.prerequisite_disclosed is False
    assert completed.topic_ledger.records == ()
    assert completed.status is ChapterStatus.COMPLETED


def test_normal_dialogue_guard_rejects_a_character_initiated_future_date() -> None:
    """Ch3 runs the proactive-offer guard in its `future_signal_required=True` form
    (ch2's P0b fix): today's drinking together is fine, a *future* invitation is not."""
    pipeline = _pipeline(
        dialogues=[
            _dialogue_payload("다음 주말에 저랑 같이 공연 보러 갈래요?"),
            _dialogue_payload("다음 주말에 저랑 같이 공연 보러 갈래요?"),
        ],
        assessments=[],
        finals=[],
    )

    with pytest.raises(SplitOutputInvalidAfterRepair) as error:
        pipeline.generate_dialogue(
            persona=_persona(),
            prompt_input=DialoguePromptInput(
                chapter_key=_CONTRACT.chapter_key,
                scene_key=_CONTRACT.scene_key,
                meeting_context=None,
                history=(),
                current_user_message="오늘 좋네요.",
            ),
        )

    assert error.value.operation_name == "generate-character-dialogue"
    assert error.value.first_codes == ("CHARACTER_FINAL_PROPOSAL_FORBIDDEN",)
    assert error.value.second_codes == ("CHARACTER_FINAL_PROPOSAL_FORBIDDEN",)


def test_normal_dialogue_guard_allows_sharing_tonight_but_not_a_future_night() -> None:
    """The companion half of the same guard, on a line the two modes actually disagree
    about. "오늘은 같이 밥 먹어요" carries every ch1 trigger (together + date activity +
    invitation) but no future signal, so ch1's guard rejects it while ch3's accepts it —
    which is the whole point of the P0b fix. Without `future_signal_required`, a chapter
    that *is* a shared meal could not have its own scene written."""
    tonight = "오늘은 같이 밥 먹어요. 안주 더 시킬까요?"
    with pytest.raises(SplitOutputValidationError) as ch1_mode:
        CharacterDialogueValidator().validate(
            _dialogue_payload(tonight),
            forbid_final_proposal=True,
            future_signal_required=False,
        )
    assert ch1_mode.value.codes == ("CHARACTER_FINAL_PROPOSAL_FORBIDDEN",)

    generated = _pipeline(
        dialogues=[_dialogue_payload(tonight)], assessments=[], finals=[]
    ).generate_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_key=_CONTRACT.chapter_key,
            scene_key=_CONTRACT.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="안주 뭐 더 시킬까요?",
        ),
    )

    assert generated.dialogue == tonight
    assert generated.repaired is False
