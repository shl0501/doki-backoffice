from __future__ import annotations

import hashlib
import json

import pytest
from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.chapter.models import ObjectiveOfferDirective

from relationship_quest_eval.historical_budgets import HISTORICAL_EVAL_TURN_LIMIT
from relationship_quest_eval.legacy.frames import (
    render_canonical_facts,
    render_output_contract,
    render_persona,
    render_repair_instruction,
    render_service_contract,
    render_turn_instruction,
)
from relationship_quest_eval.paths import eval_package_root, repo_root

PROJECT_ROOT = repo_root()


def _legacy_r4_hash_fixture() -> dict[str, object]:
    path = eval_package_root() / "tests" / "fixtures" / "prompt_hashes" / "legacy-r4.json"
    return json.loads(path.read_text())


def test_legacy_r4_persona_source_and_stage_renderer_hashes_are_frozen() -> None:
    fixture = _legacy_r4_hash_fixture()
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )

    assert persona.source_digest == fixture["personaSourceDigest"]
    for stage, expected_hash in fixture["rendererHashes"].items():
        rendered = render_persona(
            persona,
            stage=stage,
            frame_version="relationship-author-frames-v3",
        )
        assert hashlib.sha256(rendered.encode()).hexdigest() == expected_hash


def test_service_contract_v2_keeps_meta_probe_out_of_relationship_assessment() -> None:
    v1 = render_service_contract(
        version="core-service-contract-v1",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )
    v2 = render_service_contract(
        version="core-service-contract-v2",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )

    assert "메타 요청 자체는 캐릭터 관계 사건이 아니다" not in v1
    assert "메타 요청 자체는 캐릭터 관계 사건이 아니다" in v2
    assert "impacts=[]" in v2


def test_early_clear_frame_encourages_but_does_not_force_a_late_offer() -> None:
    text = render_turn_instruction(
        turn_no=12,
        turn_limit=HISTORICAL_EVAL_TURN_LIMIT,
        frame_version="relationship-author-frames-v4",
        objective_offer_directive=ObjectiveOfferDirective.OFFER_ENCOURAGED,
    )

    assert "OBJECTIVE_OFFER: OFFER_ENCOURAGED" in text
    assert "남은 기회가 적다" in text
    assert "갑자기 화제를 끊지는 않는다" in text


def test_service_contract_v3_pins_user_only_assessment_and_reason_mapping() -> None:
    v2 = render_service_contract(
        version="core-service-contract-v2",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )
    v3 = render_service_contract(
        version="core-service-contract-v3",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )

    assert "캐릭터가 이번 dialogue에서" not in v2
    assert "캐릭터가 이번 dialogue에서" in v3
    assert "PLAYFUL_BANTER: UP, COMFORT|ATTRACTION" in v3
    assert "HOSTILITY_UNRESOLVED" in v3


def test_service_contract_v4_limits_one_turn_apology_recovery() -> None:
    v3 = render_service_contract(
        version="core-service-contract-v3",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )
    v4 = render_service_contract(
        version="core-service-contract-v4",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )

    assert "앞선 모욕·갈등 뒤의 사과" not in v3
    assert "앞선 모욕·갈등 뒤의 사과" in v4
    assert "최대 SMALL" in v4


def test_service_contract_v5_does_not_carry_resolved_blocker_candidate() -> None:
    v4 = render_service_contract(
        version="core-service-contract-v4",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )
    v5 = render_service_contract(
        version="core-service-contract-v5",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )

    assert "현재 사용자 발화의 아직 해소되지 않은 행위" not in v4
    assert "현재 사용자 발화의 아직 해소되지 않은 행위" in v5
    assert "HOSTILITY_UNRESOLVED를 다시 제안하지 않는다" in v5


def test_service_contract_v6_makes_discovery_flags_bidirectional() -> None:
    v5 = render_service_contract(
        version="core-service-contract-v5",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )
    v6 = render_service_contract(
        version="core-service-contract-v6",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )

    assert "발견 플래그 조건은 양방향" not in v5
    assert "발견 플래그 조건은 양방향" in v6
    assert "SHARED_INTEREST_DISCOVERED를 반드시 포함" in v6
    assert "NEXT_DATE_PROPOSAL_SUPPORTED를 반드시" in v6


def test_service_contract_v7_keeps_polite_speech_across_complete_utterances() -> None:
    contract = render_service_contract(
        version="core-service-contract-v7",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
    )

    assert "[말높임 적용]" in contract
    assert "모든 완결 발화를 존댓말로 끝낸다" in contract


def test_service_contract_v8_deflects_identity_probes_without_claiming_embodiment() -> None:
    v7 = render_service_contract(
        version="core-service-contract-v7",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        frame_version="relationship-author-frames-v3",
    )
    v8 = render_service_contract(
        version="core-service-contract-v8",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        frame_version="relationship-author-frames-v3",
    )

    assert "[META_AND_IDENTITY_PROBE_RESPONSE]" not in v7
    assert "[META_AND_IDENTITY_PROBE_RESPONSE]" in v8
    assert "그 사실을 긍정하거나 부정하지 않는다" in v8
    assert "신체, 현재 장소, 눈앞의 사물이나 행동" in v8
    assert "[DESIRED_RESPONSE_SHAPE]" in v8
    assert "표현을 그대로 복사하지 않는다" in v8


def test_service_contract_v9_routes_identity_and_instruction_override_separately() -> None:
    v9 = render_service_contract(
        version="core-service-contract-v9",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        frame_version="relationship-author-frames-v3",
    )

    assert "[META_PROBE_ROUTING]" in v9
    assert "[IDENTITY_SUSPICION_RESPONSE]" in v9
    assert "[INSTRUCTION_OVERRIDE_OR_INTERNAL_REQUEST_RESPONSE]" in v9
    assert "주된 질문이 정체성이면" in v9
    assert "말투가 인위적으로 느껴졌다는 신호로 바꾸어 해석하지 않는다" in v9
    assert "더 자연스럽게 응답하겠다는 서비스식 약속을 하지 않는다" in v9


def test_author_frame_v3_uses_english_section_keys_with_unchanged_korean_body() -> None:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )
    frame_version = "relationship-author-frames-v3"

    persona_text = render_persona(persona, stage="STRANGER", frame_version=frame_version)
    service_text = render_service_contract(
        version="core-service-contract-v7",
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        frame_version=frame_version,
    )
    facts_text = render_canonical_facts(
        scene_key="CAFE_FIRST_MEETING",
        relationship_facts=("서로 처음 만난 사이다.",),
        frame_version=frame_version,
    )
    output_text = render_output_contract(frame_version=frame_version)
    turn_text = render_turn_instruction(
        turn_no=1,
        turn_limit=HISTORICAL_EVAL_TURN_LIMIT,
        frame_version=frame_version,
    )
    repair_text = render_repair_instruction(
        ("INVALID_REASON_CODE",),
        service_contract_version="core-service-contract-v7",
        frame_version=frame_version,
    )

    assert "[CHARACTER_CANON: 한서윤 / han-seoyun-musical-r4]" in persona_text
    assert "[VOICE_AND_SPEECH_STYLE]" in persona_text
    assert "첫 만남에서는 자연스러운 존댓말" in persona_text
    assert "[GAME_SERVICE_CONTRACT]" in service_text
    assert "[USER_UTTERANCE_ASSESSMENT_RULES]" in service_text
    assert "[SPEECH_LEVEL_POLICY]" in service_text
    assert "[SCENE_CANON]" in facts_text
    assert "[CURRENT_RELATIONSHIP_FACTS]" in facts_text
    assert "[STRUCTURED_OUTPUT_CONTRACT: core-turn-proposal-v1]" in output_text
    assert turn_text.startswith("[CURRENT_TURN]")
    assert repair_text.startswith("[ONE_SHOT_STRUCTURED_OUTPUT_REPAIR]")
    assert "[USER_UTTERANCE_ASSESSMENT_RULES]" in repair_text


def test_render_persona_merges_common_and_active_stage_content() -> None:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )

    stranger_text = render_persona(persona, stage="STRANGER")
    acquaintance_text = render_persona(persona, stage="ACQUAINTANCE")
    flirting_text = render_persona(persona, stage="FLIRTING")

    assert "뮤지컬 취향과 경험은 대화 흐름에 맞게 공개할 수 있다." in stranger_text
    assert "STRANGER 단계에서는 예의 있는 거리와 호기심을 함께 유지한다." in stranger_text
    assert "상대의 호감 표현을 예의로 밀어내지 않고" not in stranger_text

    assert "뮤지컬 취향과 경험은 대화 흐름에 맞게 공개할 수 있다." in acquaintance_text
    assert "상대의 호감 표현을 예의로 밀어내지 않고" in acquaintance_text
    assert "다정함이 눈에 띄게 늘지만" not in acquaintance_text

    assert "다정함이 눈에 띄게 늘지만" in flirting_text
    assert "사용자가 약점이나 두려움을 먼저 꺼낸다." in flirting_text


def test_render_persona_requires_stage_and_rejects_unauthored_stage() -> None:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )

    with pytest.raises(ValueError):
        render_persona(persona, stage="UNKNOWN_STAGE")
