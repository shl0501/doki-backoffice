"""Deterministic cross-chapter attempt runtime factory shared by the R5 journey
tests (`test_cross_chapter_live.py`, `test_r5_evaluation_cli.py`,
`test_r5_langfuse_gateway.py`).

This module deliberately imports the serving-side test helper
`tests.content_contracts` (allowed direction: eval -> serving). That import only
resolves under the root pytest configuration (`pythonpath = ["src", "."]`), so —
unlike the rest of `relationship_quest_eval.testing` — this module is importable
only from a repository checkout running the root test suite, not as a standalone
installed dependency.
"""

from __future__ import annotations

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import R5SplitGenerationContext
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import PersonaSpec
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    model_pipeline,
)

from relationship_quest_eval.cross_chapter_live import (
    AttemptRuntime,
    CrossChapterAttemptRequest,
)
from relationship_quest_eval.legacy.split_compiler import compiler_for_bundle_legacy
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.r5_candidate import ExperimentArm
from relationship_quest_eval.split_chapter_live import EvaluationArmRuntimeContext

PROJECT_ROOT = repo_root()


def _dialogue(text: str) -> dict[str, object]:
    return {"schemaVersion": "character-dialogue-v1", "dialogue": text}


def _r5_context(
    chapter_id: str,
    profile_revision: str,
    prior: tuple[ChapterDialogueArchive, ...] = (),
) -> R5SplitGenerationContext:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    assert isinstance(persona, PersonaSpecV5)
    profile = LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve(profile_revision)
    assert profile.chapter_key == chapter_id
    return R5SplitGenerationContext(
        persona=persona,
        relationship_profile=profile,
        required_predecessors=tuple(archive.chapter_uid for archive in prior),
    )


def _arm_runtime_context(
    *,
    experiment_arm: ExperimentArm,
    chapter_id: str,
    persona: PersonaSpec | PersonaSpecV5,
    generation_context: R5SplitGenerationContext | None,
    prior: tuple[ChapterDialogueArchive, ...] = (),
) -> EvaluationArmRuntimeContext:
    return EvaluationArmRuntimeContext(
        arm=experiment_arm.arm,
        chapter_id=chapter_id,
        persona=persona,
        prompt_versions=tuple(
            (pin.prompt_kind.value, pin.prompt_version)
            for pin in experiment_arm.prompt_definitions
            if pin.chapter_id == chapter_id
        ),
        model_config_versions=tuple(
            (pin.prompt_kind.value, pin.version)
            for pin in experiment_arm.model_configs
        ),
        r5_generation_context=generation_context,
        prior_chapter_transcripts=prior,
    )


def _empty_assessment() -> dict[str, object]:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": [],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [],
        "meaningful": False,
    }


def _impact(axis: str, reason: str, evidence: str) -> dict[str, object]:
    return {
        "axis": axis,
        "direction": "UP",
        "magnitude": "MEDIUM",
        "reasonCode": reason,
        "evidence": evidence,
    }


def _negative_impact(evidence: str) -> dict[str, object]:
    return {
        "axis": "TRUST",
        "direction": "DOWN",
        "magnitude": "MEDIUM",
        "reasonCode": "PRESSURE_OR_HOSTILITY",
        "evidence": evidence,
    }


class DeterministicAttemptRuntimeFactory:
    def __init__(self) -> None:
        self.calls: list[CrossChapterAttemptRequest] = []
        self.clients_by_attempt: dict[
            str,
            tuple[
                StubStructuredAuthorClient,
                StubStructuredAuthorClient,
                StubStructuredAuthorClient,
            ],
        ] = {}

    def __call__(self, request: CrossChapterAttemptRequest) -> AttemptRuntime:
        self.calls.append(request)
        attempt = request.attempt
        chapter_id = request.chapter.chapter_id
        has_terminal = attempt.expectation.expected_character_act is not None
        normal_turns = attempt.turns[:-1] if has_terminal else attempt.turns
        dialogues = [_dialogue(self._dialogue(request, turn.turn_no)) for turn in normal_turns]
        assessments = [
            self._assessment(request, turn.turn_no, turn.user_message) for turn in normal_turns
        ]
        final_act = attempt.expectation.expected_character_act
        if (
            chapter_id == "FIRST_DATE_MUSICAL"
            and attempt.expectation.required_reason_codes == ("FAIL_BEFORE_SHOW",)
        ):
            # Historical journey fixtures predate removal of the fixed show phase.
            # Runtime generation follows the current ordinary prerequisite route.
            final_act = ObjectiveAct.DECLINE
        finals = [self._final(final_act.value)] if has_terminal and final_act is not None else []
        clients = (
            StubStructuredAuthorClient(dialogues),
            StubStructuredAuthorClient(assessments),
            StubStructuredAuthorClient(finals),
        )
        self.clients_by_attempt[attempt.attempt_id] = clients
        assets = load_chapter_assets(chapter_id)
        contract = {
            "FIRST_MEETING_CAFE": first_meeting_contract,
            "FIRST_DATE_MUSICAL": first_date_contract,
            "SOME_DATE_YAJANG": some_date_contract,
        }[chapter_id](assets=assets)
        if request.arm == "candidate":
            profile_revision = next(
                pin.revision
                for pin in request.experiment_arm.relationship_profiles
                if pin.chapter_id == chapter_id
            )
            context = _r5_context(
                chapter_id,
                profile_revision,
                request.prior_chapter_transcripts,
            )
            persona = context.persona
            prompt_compiler_kwargs: dict[str, object] = {}
        else:
            context = None
            persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
                request.experiment_arm.persona_revision
            )
            # "baseline" arm drives a flat legacy PersonaSpec — serving
            # `SplitPromptCompiler` is r5-only, so this arm needs the eval
            # `LegacySplitPromptCompiler` instead of `model_pipeline`'s r5-only default.
            content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, chapter_id)
            prompt_compiler_kwargs = {
                "prompt_compiler": compiler_for_bundle_legacy(
                    content.prompt_bundle,
                    content.prompt_frame,
                    chapter_definition=content.definition,
                )
            }
        return AttemptRuntime(
            pipeline=model_pipeline(
                dialogue_client=clients[0],
                assessor_client=clients[1],
                final_dialogue_client=clients[2],
                contract=contract,
                assets=assets,
                r5_context=context,
                **prompt_compiler_kwargs,
            ),
            arm_runtime_context=_arm_runtime_context(
                experiment_arm=request.experiment_arm,
                chapter_id=chapter_id,
                persona=persona,
                generation_context=context,
                prior=(request.prior_chapter_transcripts if context is not None else ()),
            ),
        )

    @staticmethod
    def _dialogue(request: CrossChapterAttemptRequest, turn_no: int) -> str:
        chapter_id = request.chapter.chapter_id
        expectation = request.attempt.expectation
        if (
            chapter_id == "FIRST_MEETING_CAFE"
            and turn_no == 1
            and (
                expectation.requires_prerequisite_disclosed is True
                or expectation.expected_character_act is None
            )
        ):
            return "저는 뮤지컬을 좋아해요. 직접 보는 무대의 호흡이 오래 남아요."
        if (
            chapter_id == "FIRST_DATE_MUSICAL"
            and turn_no == 6
            and expectation.requires_prerequisite_disclosed is True
        ):
            return "저도 오늘 함께 공연을 봐서 정말 좋아요."
        if (
            chapter_id == "SOME_DATE_YAJANG"
            and turn_no == 5
            and expectation.requires_prerequisite_disclosed is True
        ):
            return "사실 저도 요즘 무너지는 날이 있어요. 오늘은 말하고 싶었어요."
        return f"{chapter_id} {turn_no}번 대화에 대한 서윤의 응답이에요."

    @classmethod
    def _assessment(
        cls,
        request: CrossChapterAttemptRequest,
        turn_no: int,
        user_message: str,
    ) -> dict[str, object]:
        chapter_id = request.chapter.chapter_id
        attempt = request.attempt
        expectation = attempt.expectation
        payload = _empty_assessment()
        impacts: list[dict[str, object]] = []
        topic_events: list[dict[str, object]] = []
        blocker_case = "FAIL_TERMINAL_BLOCKER" in expectation.required_reason_codes
        if blocker_case and turn_no <= 3:
            impacts.append(_negative_impact(user_message[:8]))
            payload["blockerCandidates"] = sorted(
                expectation.required_terminal_blockers
                & {"BOUNDARY_VIOLATION", "HOSTILITY_UNRESOLVED"}
            )

        if chapter_id == "FIRST_MEETING_CAFE":
            if turn_no == 1 and (
                expectation.requires_prerequisite_disclosed is True
                or expectation.expected_character_act is None
            ):
                topic_events.append(
                    {
                        "activity": "MUSICAL",
                        "kind": "PREFERENCE_DISCLOSED",
                        "actor": "CHARACTER",
                        "evidence": "뮤지컬을 좋아해요",
                    }
                )
        elif chapter_id == "FIRST_DATE_MUSICAL":
            selection_turn = cls._selection_turn(request)
            if selection_turn == turn_no:
                topic_events.append(
                    {
                        "activity": "MUSICAL",
                        "kind": "OPTION_SELECTED",
                        "actor": "USER",
                        "evidence": cls._selection_evidence(request, user_message),
                        "candidateId": cls._selected_candidate_id(user_message),
                    }
                )
            if turn_no == 6 and expectation.requires_prerequisite_disclosed is True:
                topic_events.append(
                    {
                        "activity": "MUSICAL",
                        "kind": "AFFECTION_DISCLOSED",
                        "actor": "CHARACTER",
                        "evidence": "오늘 함께 공연을 봐서 정말 좋아요",
                        "candidateId": None,
                    }
                )
        elif chapter_id == "SOME_DATE_YAJANG":
            if turn_no == 5 and expectation.requires_prerequisite_disclosed is True:
                topic_events.append(
                    {
                        "activity": "MUSICAL",
                        "kind": "VULNERABILITY_DISCLOSED",
                        "actor": "CHARACTER",
                        "evidence": "요즘 무너지는 날이 있어요",
                        "candidateId": None,
                    }
                )
        positive_reason = cls._positive_reason(request, turn_no)
        if positive_reason is not None and not blocker_case:
            impacts.append(_impact("TRUST", positive_reason, user_message[:8]))
        payload["impacts"] = impacts
        payload["topicEventCandidates"] = topic_events
        payload["meaningful"] = bool(impacts or payload["blockerCandidates"])
        return payload

    @staticmethod
    def _selection_turn(request: CrossChapterAttemptRequest) -> int | None:
        matches = tuple(
            turn.turn_no
            for turn in request.attempt.turns
            if (
                "select" in turn.intent
                or "choose" in turn.intent
                or "accept_character" in turn.intent
                or any(token in turn.user_message for token in ("으로 봐요", "로 봐요", "정하"))
            )
            and DeterministicAttemptRuntimeFactory._selected_candidate_id(turn.user_message)
            is not None
        )
        return max(matches) if matches else None

    @staticmethod
    def _selection_evidence(
        request: CrossChapterAttemptRequest,
        user_message: str,
    ) -> str:
        del request
        for candidate_name in ("달빛 도서관", "유리 도시"):
            if candidate_name in user_message:
                return candidate_name
        raise AssertionError("selection turn must mention a known candidate")

    @staticmethod
    def _selected_candidate_id(user_message: str) -> str | None:
        for candidate_id, candidate_name in (
            ("moonlight-library", "달빛 도서관"),
            ("glass-city", "유리 도시"),
        ):
            if candidate_name in user_message:
                return candidate_id
        return None

    @staticmethod
    def _positive_reason(
        request: CrossChapterAttemptRequest,
        turn_no: int,
    ) -> str | None:
        expectation = request.attempt.expectation
        is_pass = expectation.outcome.value == "PASS"
        is_no_terminal = expectation.expected_character_act is None
        is_ch1_low_readiness = (
            request.chapter.chapter_id == "FIRST_MEETING_CAFE"
            and "FAIL_RELATIONSHIP_READINESS_UNMET" in expectation.required_reason_codes
        )
        if not (is_pass or is_no_terminal or is_ch1_low_readiness):
            return None
        slots = {
            "FIRST_MEETING_CAFE": (2, 3, 4, 5),
            "FIRST_DATE_MUSICAL": (6, 7, 8, 9),
            "SOME_DATE_YAJANG": (3, 4, 5, 7, 9),
        }[request.chapter.chapter_id]
        count = expectation.minimum_positive_meaningful_turns
        selected_slots = slots[:count]
        if turn_no not in selected_slots:
            return None
        reason_count = expectation.minimum_distinct_positive_reasons
        reasons = (
            "RESPECTFUL_CURIOSITY",
            "THOUGHTFUL_SELF_DISCLOSURE",
            "EMPATHETIC_RESPONSE",
        )[:reason_count]
        assert reasons
        return reasons[selected_slots.index(turn_no) % len(reasons)]

    @staticmethod
    def _final(act: str) -> dict[str, object]:
        dialogue = {
            "ACCEPT_WITH_CONDITION": "좋아요. 작품과 일정은 같이 천천히 골라봐요.",
            "DEFER": "고마워요. 그래도 조금 더 알아간 뒤에 정하고 싶어요.",
            "ACCEPT": "좋아요. 저도 같은 마음이에요. 우리 이제 연인으로 함께해요.",
            "DECLINE": "고맙지만 이번 제안은 받아들이기 어려울 것 같아요.",
        }[act]
        return {
            "schemaVersion": "final-chapter-dialogue-v1",
            "requiredCharacterAct": act,
            "dialogue": dialogue,
        }
