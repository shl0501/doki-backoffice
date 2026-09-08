"""Legacy (r3/r4) assessor-contract render tests moved from serving
`tests/test_assessor_v3_prompt.py` — these exercise `_assessor_contract*`,
`_first_date_assessor_contract`, `_some_date_assessor_contract`, and
`_r5_assessor_contract`, all of which live only in
`relationship_quest_eval.legacy.split_compiler` now (Task 7 of the
2026-08-19 legacy-prompting-extraction design). The two genuinely r5 tests
(reason-axis matrix rendering, r5 compiler wiring) stayed in serving.
"""

from __future__ import annotations

import pytest

from relationship_quest_eval.legacy.split_compiler import (
    ASSESSOR_PROMPT_VERSION_V2,
    ASSESSOR_PROMPT_VERSION_V3,
)
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()


def test_v3_contract_carries_new_vocabulary_and_rules() -> None:
    from relationship_quest_eval.legacy.split_compiler import _assessor_contract_v3

    text = _assessor_contract_v3()
    assert text.startswith("[TURN_ASSESSOR: first-meeting-turn-assessor-v3]")
    # 파생 "이유 목록"(_reason_vocabulary_lines(RelationshipRuleSet.v2())) 자체가 실제로
    # 본문에 포함됐는지 판별한다. 아래 신규 사유 5개·상호성·우선순위 규칙 assertion만으로는
    # 이 파생 호출이 누락돼도 여전히 통과한다 — 신규 5개 코드와 "되받"/"직전 턴"/
    # "TRUST 축을 우선"은 전부 _V3_NEW_REASON_RULES·_V3_AXIS_PRIORITY_RULES 산문에만 있어도
    # 나온다. "이유와 최대 크기"는 _reason_vocabulary_lines()가 항상 붙이는 고정 라벨이고,
    # THOUGHTFUL_PROPOSAL은 v1 전용 코드로 이 산문 블록 어디에도 등장하지 않아(직접 확인:
    # SHARED_INTEREST는 산문의 "SHARED_INTEREST_DISCOVERED" flag 후보 문구에 부분문자열로도
    # 걸리므로 판별력이 없다 — 대신 THOUGHTFUL_PROPOSAL을 쓴다) 파생 목록에서만 올 수 있다.
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    # 신규 사유 5개가 이유 목록에 있다.
    for code in (
        "SINCERE_COMPLIMENT",
        "FLIRTATIOUS_TENSION",
        "BOUNDARY_RESPECT",
        "AWKWARD_OVERSTEP",
        "DISENGAGED_RESPONSE",
    ):
        assert code in text
    # 상호성(양방향 쌍)·축 우선순위 규칙이 명시된다.
    assert "되받" in text
    assert "직전 턴" in text
    assert "TRUST 축을 우선" in text


def test_v2_contract_text_is_unchanged() -> None:
    from relationship_quest_eval.legacy.split_compiler import _assessor_contract

    text = _assessor_contract()
    assert "FLIRTATIOUS_TENSION" not in text
    assert ASSESSOR_PROMPT_VERSION_V2 != ASSESSOR_PROMPT_VERSION_V3


def test_first_date_v3_keeps_v2_discipline_and_adds_new_vocabulary() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets

    from relationship_quest_eval.legacy.split_compiler import (
        FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
        _first_date_assessor_contract,
    )

    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    text = _first_date_assessor_contract(assets, version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3)
    assert text.startswith("[TURN_ASSESSOR: first-date-turn-assessor-v3]")
    # v2의 과대 credit 무변화 규칙 2종은 문구 그대로 유지된다.
    assert "장면 운영 질문" in text
    assert "들뜬 감탄이 반복되면" in text
    # 신규 어휘·규칙. FLIRTATIOUS_TENSION/"TRUST 축을 우선"만으로는 판별력이 없다 — 둘 다
    # _V3_NEW_REASON_RULES/_V3_AXIS_PRIORITY_RULES 산문에만 있어도 나온다(Task 3 리뷰에서
    # 발견된 함정과 동일 클래스). "이유와 최대 크기"(파생 헬퍼의 고정 라벨)와
    # THOUGHTFUL_PROPOSAL(v1 전용 코드로 산문 어디에도 없음 — SHARED_INTEREST는
    # "SHARED_INTEREST_DISCOVERED" flag 후보 문구와 겹쳐 판별력이 없다)로
    # `_reason_vocabulary_lines(RelationshipRuleSet.v2())` 호출 자체가 실제로 일어났는지
    # 판별한다.
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    assert "FLIRTATIOUS_TENSION" in text
    assert "TRUST 축을 우선" in text


def test_some_date_v2_adds_new_vocabulary() -> None:
    from relationship_quest_eval.legacy.split_compiler import (
        SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
        _some_date_assessor_contract,
    )

    text = _some_date_assessor_contract(version=SOME_DATE_ASSESSOR_PROMPT_VERSION_V2)
    assert text.startswith("[TURN_ASSESSOR: some-date-turn-assessor-v2]")
    # 파생 이유 목록 호출 자체의 판별자(근거는 ch2 v3 테스트와 동일).
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    assert "BOUNDARY_RESPECT" in text
    assert "되받" in text


def test_some_date_v1_contract_is_unchanged() -> None:
    from relationship_quest_eval.legacy.split_compiler import _some_date_assessor_contract

    text = _some_date_assessor_contract()
    assert text.startswith("[TURN_ASSESSOR: some-date-turn-assessor-v1]")
    assert "FLIRTATIOUS_TENSION" not in text


# ---------------------------------------------------------------------------
# `_r5_assessor_contract(policy_id, assets, *, vocabulary=...)` — mirror-only header
# over the shared (legacy) assessor body, used by the eval Langfuse prompt mirrors.
#
# `vocabulary="v2"` (default) is the CURRENT wire: rule-set v1 reason vocabulary, the
# v2-era prompt bodies, r5-v1 names — byte-unchanged from before this knob existed.
# `vocabulary="v3"` is the REBALANCED wire: rule-set v2, v3-family bodies, r5-v2 names.
# The vocabulary label and the prompt-version/rule-set numbers deliberately do not line
# up (see `_r5_assessor_contract` docstring) — tests below spell out the actual string
# each time rather than relying on the label to "look right".
# ---------------------------------------------------------------------------


def test_r5_assessor_v3_vocabulary_gets_r5_v2_version_string() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets

    from relationship_quest_eval.legacy.split_compiler import _r5_assessor_contract

    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    text, schema = _r5_assessor_contract("first-date-v1", assets, vocabulary="v3")
    assert text.startswith("[TURN_ASSESSOR: first-date-turn-assessor-r5-v2]")
    assert "FLIRTATIOUS_TENSION" in text
    # Discriminating (Task 3/4 review lesson): "FLIRTATIOUS_TENSION"/"TRUST 축을 우선"
    # alone can pass even if `_reason_vocabulary_lines(RelationshipRuleSet.v2())` never
    # ran, because _V3_NEW_REASON_RULES/_V3_AXIS_PRIORITY_RULES prose also contains them.
    # "이유와 최대 크기" is the derived helper's fixed label and THOUGHTFUL_PROPOSAL is a
    # v1-only code absent from that prose, so both only appear if the derived call fired.
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    codes = schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]
    assert "FLIRTATIOUS_TENSION" in codes


def test_r5_assessor_default_vocabulary_is_unchanged() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets

    from relationship_quest_eval.legacy.split_compiler import _r5_assessor_contract

    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    text, schema = _r5_assessor_contract("first-date-v1", assets)
    assert text.startswith("[TURN_ASSESSOR: first-date-turn-assessor-r5-v1]")
    assert "FLIRTATIOUS_TENSION" not in text
    codes = schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]
    assert "FLIRTATIOUS_TENSION" not in codes


def test_r5_assessor_v3_vocabulary_first_meeting_gets_r5_v2_version_string() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
    from relationship_quest_chat.domain.chapter.contract import first_meeting_contract

    from relationship_quest_eval.legacy.split_compiler import _r5_assessor_contract

    assets = load_chapter_assets(first_meeting_contract().chapter_key)
    text, schema = _r5_assessor_contract("first-meeting-v1", assets, vocabulary="v3")
    assert text.startswith("[TURN_ASSESSOR: first-meeting-turn-assessor-r5-v2]")
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    assert "FLIRTATIOUS_TENSION" in text
    codes = schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]
    assert "FLIRTATIOUS_TENSION" in codes

    default_text, default_schema = _r5_assessor_contract("first-meeting-v1", assets)
    assert default_text.startswith("[TURN_ASSESSOR: first-meeting-turn-assessor-r5-v1]")
    assert "FLIRTATIOUS_TENSION" not in default_text
    default_codes = default_schema["properties"]["impacts"]["items"]["properties"][
        "reasonCode"
    ]["enum"]
    assert "FLIRTATIOUS_TENSION" not in default_codes


def test_r5_assessor_v3_vocabulary_some_date_gets_r5_v2_version_string() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets

    from relationship_quest_eval.legacy.split_compiler import _r5_assessor_contract

    assets = load_chapter_assets("SOME_DATE_YAJANG")
    text, schema = _r5_assessor_contract("some-date-v1", assets, vocabulary="v3")
    assert text.startswith("[TURN_ASSESSOR: some-date-turn-assessor-r5-v2]")
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    assert "BOUNDARY_RESPECT" in text
    codes = schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]
    assert "BOUNDARY_RESPECT" in codes

    default_text, default_schema = _r5_assessor_contract("some-date-v1", assets)
    assert default_text.startswith("[TURN_ASSESSOR: some-date-turn-assessor-r5-v1]")
    assert "BOUNDARY_RESPECT" not in default_text
    default_codes = default_schema["properties"]["impacts"]["items"]["properties"][
        "reasonCode"
    ]["enum"]
    assert "BOUNDARY_RESPECT" not in default_codes


def test_r5_assessor_contract_rejects_unknown_vocabulary() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets

    from relationship_quest_eval.legacy.split_compiler import _r5_assessor_contract

    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    with pytest.raises(ValueError, match="unsupported assessor vocabulary"):
        _r5_assessor_contract("first-date-v1", assets, vocabulary="bogus")
