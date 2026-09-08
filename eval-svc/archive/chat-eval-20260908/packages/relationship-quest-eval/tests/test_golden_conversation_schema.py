from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from relationship_quest_chat.domain.objective.models import ObjectiveAct

from relationship_quest_eval.chapter_models import GoldenChapterTurn
from relationship_quest_eval.first_date_golden_loader import (
    FIRST_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION,
    FirstDateGoldenDatasetError,
    load_first_date_golden,
)
from relationship_quest_eval.golden_conversation import (
    GoldenConversationContractError,
    parse_response_contract,
    response_contract_dict,
    validate_conversation_turns,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.some_date_golden_loader import (
    SOME_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION,
    SomeDateGoldenDatasetError,
    load_some_date_golden,
)
from relationship_quest_eval.split_golden_loader import (
    SPLIT_GOLDEN_CONVERSATION_SCHEMA_VERSION,
    SplitGoldenDatasetError,
    SplitGoldenDatasetLoader,
)

PROJECT_ROOT = repo_root()


def _response_contract(
    *,
    mode: str = "DIALOGUE",
    act: str | None = None,
    connection_mode: str = "RESPONSE_DEPENDENT",
    evidence: list[str] | None = None,
    required_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "responseMode": mode,
        "requiredCharacterAct": act,
        "referenceMessage": "네, 말씀하신 부분을 잘 들었어요.",
        "actSequence": ["직전 발화를 받는다", "현재 주제를 이어 간다"],
        "requiredMeanings": [
            {
                "id": "respond_to_user",
                "description": "직전 사용자 발화에 직접 응답한다.",
            }
        ],
        "allowedMeanings": [
            {
                "id": "brief_self_disclosure",
                "description": "관련된 자기 경험을 짧게 덧붙일 수 있다.",
            }
        ],
        "forbiddenMeanings": [
            {
                "id": "invent_unstated_fact",
                "description": "대화에 없는 사실을 새로 단정하지 않는다.",
            }
        ],
        "assumptions": {
            "allowedSources": ["SCENE", "CURRENT_USER_MESSAGE"],
            "allowed": ["현재 장면은 manifest에 고정된 장소다."],
            "forbidden": ["사용자의 속마음이 이미 확정되었다."],
        },
        "nextUserConnection": {
            "mode": connection_mode,
            "requiredMeaningIds": (["respond_to_user"] if required_ids is None else required_ids),
            "evidence": ["다음 이야기"] if evidence is None else evidence,
        },
    }


def _turn(
    turn_no: int,
    user_message: str,
    contract_payload: dict[str, Any],
) -> GoldenChapterTurn:
    return GoldenChapterTurn(
        turn_no=turn_no,
        intent=f"intent_{turn_no}",
        user_message=user_message,
        response_contract=parse_response_contract(
            contract_payload, f"turns[{turn_no - 1}].responseContract"
        ),
    )


def test_response_contract_round_trips_to_canonical_wire_shape() -> None:
    payload = _response_contract()

    contract = parse_response_contract(payload, "responseContract")

    assert response_contract_dict(contract) == {
        **payload,
        "assumptions": {
            **payload["assumptions"],
            "allowedSources": ["CURRENT_USER_MESSAGE", "SCENE"],
        },
        "claimPolicy": {
            "mode": "BOUNDED",
            "sourcePolicy": "SPARSE_PRIOR",
            "protectedFactDomains": [
                "BOUNDARY",
                "FINAL_ACT",
                "IDENTITY",
                "OCCUPATION",
                "PRIVACY",
                "RELATIONSHIP_STATUS",
                "SHARED_EVENT",
                "USER_MEMORY",
                "WORLD_LORE",
            ],
        },
    }
    assert parse_response_contract(response_contract_dict(contract), "responseContract") == contract


def test_explicit_claim_policy_cannot_remove_fail_closed_domain() -> None:
    payload = _response_contract()
    payload["claimPolicy"] = {
        "mode": "CREATIVE",
        "sourcePolicy": "SPARSE_PRIOR",
        "protectedFactDomains": ["IDENTITY"],
    }

    with pytest.raises(GoldenConversationContractError, match="mandatory fail-closed"):
        parse_response_contract(payload, "responseContract")


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (
            lambda payload: payload.update(requiredMeanings=[]),
            "requiredMeanings must not be empty",
        ),
        (
            lambda payload: payload.update(forbiddenMeanings=[]),
            "forbiddenMeanings must not be empty",
        ),
        (
            lambda payload: payload["assumptions"].update(
                allowedSources=["CURRENT_USER_MESSAGE", "MODEL_GUESS"]
            ),
            "unknown allowed assumption source",
        ),
        (
            lambda payload: payload["assumptions"].update(
                forbidden=["현재 장면은 manifest에 고정된 장소다."]
            ),
            "allowed and forbidden assumptions overlap",
        ),
        (
            lambda payload: payload.update(referenceMessage="어떤 작품이 좋아요? 왜 좋아요?"),
            "at most one question mark",
        ),
        (
            lambda payload: payload.update(referenceMessage="*웃으며* 반가워요."),
            "stage directions",
        ),
        (
            lambda payload: payload.update(
                referenceMessage=(
                    '{"schemaVersion": "character-dialogue-v1", "dialogue": "반가워요."}'
                )
            ),
            "JSON envelope",
        ),
        (
            lambda payload: payload.update(referenceMessage="한서윤: 반가워요."),
            "speaker label",
        ),
        (
            lambda payload: payload.update(referenceMessage="설명: 이건 대사 해설이다."),
            "aside or explanation",
        ),
    ],
)
def test_response_contract_rejects_invalid_inner_contracts(
    mutate: Callable[[dict[str, Any]], None],
    match: str,
) -> None:
    payload = _response_contract()
    mutate(payload)

    with pytest.raises(GoldenConversationContractError, match=match):
        parse_response_contract(payload, "responseContract")


def test_cross_turn_validation_accepts_a_response_dependent_bridge_and_final() -> None:
    first = _turn(
        1,
        "오늘 이야기부터 시작해요.",
        _response_contract(evidence=["다음 이야기"]),
    )
    final = _turn(
        2,
        "다음 이야기예요. 저와 만나 주실래요?",
        _response_contract(
            mode="FINAL",
            act="ACCEPT",
            connection_mode="END",
            required_ids=[],
            evidence=[],
        ),
    )

    validate_conversation_turns(
        (first, final),
        scenario_id="valid-roundtrip",
        terminal_is_proposal=True,
        expected_character_act=ObjectiveAct.ACCEPT,
    )


@pytest.mark.parametrize(
    ("first_contract", "match"),
    [
        (
            _response_contract(required_ids=["brief_self_disclosure"]),
            "references non-required meanings",
        ),
        (
            _response_contract(evidence=["없는 문구"]),
            "evidence is absent",
        ),
        (
            _response_contract(connection_mode="END", required_ids=[], evidence=[]),
            "nonterminal turn 1 cannot use END",
        ),
    ],
)
def test_cross_turn_validation_rejects_an_unprovable_bridge(
    first_contract: dict[str, Any],
    match: str,
) -> None:
    turns = (
        _turn(1, "첫 이야기예요.", first_contract),
        _turn(
            2,
            "다음 이야기예요.",
            _response_contract(connection_mode="END", required_ids=[], evidence=[]),
        ),
    )

    with pytest.raises(GoldenConversationContractError, match=match):
        validate_conversation_turns(
            turns,
            scenario_id="invalid-roundtrip",
            terminal_is_proposal=False,
            expected_character_act=None,
        )


def test_cross_turn_validation_requires_final_act_to_match_expectation() -> None:
    final = _turn(
        1,
        "저와 만나 주실래요?",
        _response_contract(
            mode="FINAL",
            act="DEFER",
            connection_mode="END",
            required_ids=[],
            evidence=[],
        ),
    )

    with pytest.raises(
        GoldenConversationContractError,
        match="requiredCharacterAct differs",
    ):
        validate_conversation_turns(
            (final,),
            scenario_id="act-mismatch",
            terminal_is_proposal=True,
            expected_character_act=ObjectiveAct.ACCEPT,
        )


def test_cross_turn_validation_rejects_an_act_for_a_no_proposal_expectation() -> None:
    final = _turn(
        1,
        "오늘 대화 고마웠어요.",
        _response_contract(
            connection_mode="END",
            required_ids=[],
            evidence=[],
        ),
    )

    with pytest.raises(
        GoldenConversationContractError,
        match="no-proposal expectation cannot require a character act",
    ):
        validate_conversation_turns(
            (final,),
            scenario_id="no-proposal-act",
            terminal_is_proposal=False,
            expected_character_act=ObjectiveAct.ACCEPT,
        )


_LOADER_CASES = (
    (
        "split",
        PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1",
        SPLIT_GOLDEN_CONVERSATION_SCHEMA_VERSION,
        lambda path: SplitGoldenDatasetLoader().load(path),
        SplitGoldenDatasetError,
    ),
    (
        "first-date",
        PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0",
        FIRST_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION,
        load_first_date_golden,
        FirstDateGoldenDatasetError,
    ),
    (
        "some-date",
        PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0",
        SOME_DATE_GOLDEN_CONVERSATION_SCHEMA_VERSION,
        load_some_date_golden,
        SomeDateGoldenDatasetError,
    ),
)


def _write_v2_clone(
    source: Path,
    destination: Path,
    *,
    schema_version: str,
    omit_first_contract: bool = False,
) -> None:
    destination.mkdir()
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    manifest["scenarioSchemaVersion"] = schema_version
    (destination / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )

    rows: list[str] = []
    first_turn_seen = False
    for line in (source / "scenarios.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        scenario = json.loads(line)
        turns = scenario["turns"]
        terminal_is_proposal = scenario["expectation"]["expectedFinalRoute"] in {
            "FINAL_PROPOSAL",
            "CONFIRM_MUTUAL_INTEREST",
            "CONFESS",
        }
        for index, turn in enumerate(turns):
            terminal = index == len(turns) - 1
            if omit_first_contract and not first_turn_seen:
                first_turn_seen = True
                continue
            first_turn_seen = True
            next_message = None if terminal else turns[index + 1]["userMessage"]
            turn["responseContract"] = _response_contract(
                mode="FINAL" if terminal and terminal_is_proposal else "DIALOGUE",
                act=(
                    scenario["expectation"]["expectedCharacterAct"]
                    if terminal and terminal_is_proposal
                    else None
                ),
                connection_mode="END" if terminal else "RESPONSE_DEPENDENT",
                required_ids=[] if terminal else ["respond_to_user"],
                evidence=[] if terminal else [next_message],
            )
        rows.append(json.dumps(scenario, ensure_ascii=False))
    (destination / "scenarios.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")


def _read_scenario_rows(directory: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (directory / "scenarios.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _write_scenario_rows(directory: Path, rows: list[dict[str, Any]]) -> None:
    (directory / "scenarios.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("name", "source", "schema_version", "load", "error_type"),
    _LOADER_CASES,
    ids=[case[0] for case in _LOADER_CASES],
)
def test_all_three_loaders_keep_v1_compatible_and_load_v2_contracts(
    name: str,
    source: Path,
    schema_version: str,
    load: Callable[[Path], Any],
    error_type: type[ValueError],
    tmp_path: Path,
) -> None:
    del name, error_type
    v1 = load(source)
    assert all(
        turn.response_contract is None for scenario in v1.scenarios for turn in scenario.turns
    )

    destination = tmp_path / "v2"
    _write_v2_clone(source, destination, schema_version=schema_version)
    v2 = load(destination)

    assert v2.manifest.scenario_schema_version == schema_version
    assert all(
        turn.response_contract is not None for scenario in v2.scenarios for turn in scenario.turns
    )


@pytest.mark.parametrize(
    ("name", "source", "schema_version", "load", "error_type"),
    _LOADER_CASES,
    ids=[case[0] for case in _LOADER_CASES],
)
def test_v2_loaders_require_response_contract_on_every_turn(
    name: str,
    source: Path,
    schema_version: str,
    load: Callable[[Path], Any],
    error_type: type[ValueError],
    tmp_path: Path,
) -> None:
    del name
    destination = tmp_path / "v2-missing"
    _write_v2_clone(
        source,
        destination,
        schema_version=schema_version,
        omit_first_contract=True,
    )

    with pytest.raises(error_type, match="fields differ"):
        load(destination)


_TERMINAL_ACTION_LOADER_CASES = _LOADER_CASES[1:]


@pytest.mark.parametrize(
    ("name", "source", "schema_version", "load", "error_type"),
    _TERMINAL_ACTION_LOADER_CASES,
    ids=[case[0] for case in _TERMINAL_ACTION_LOADER_CASES],
)
def test_chapter_loaders_reject_an_early_terminal_action(
    name: str,
    source: Path,
    schema_version: str,
    load: Callable[[Path], Any],
    error_type: type[ValueError],
    tmp_path: Path,
) -> None:
    destination = tmp_path / name
    _write_v2_clone(source, destination, schema_version=schema_version)
    rows = _read_scenario_rows(destination)
    scenario = next(
        row
        for row in rows
        if row["expectation"]["expectedFinalRoute"] != "NONE" and len(row["turns"]) > 1
    )
    scenario["turns"][0]["userMessage"] = scenario["turns"][-1]["userMessage"]
    _write_scenario_rows(destination, rows)

    with pytest.raises(error_type, match="terminal action early"):
        load(destination)


@pytest.mark.parametrize(
    ("name", "source", "schema_version", "load", "error_type"),
    _TERMINAL_ACTION_LOADER_CASES,
    ids=[case[0] for case in _TERMINAL_ACTION_LOADER_CASES],
)
def test_chapter_loaders_reject_a_terminal_message_that_does_not_route(
    name: str,
    source: Path,
    schema_version: str,
    load: Callable[[Path], Any],
    error_type: type[ValueError],
    tmp_path: Path,
) -> None:
    destination = tmp_path / name
    _write_v2_clone(source, destination, schema_version=schema_version)
    rows = _read_scenario_rows(destination)
    scenario = next(row for row in rows if row["expectation"]["expectedFinalRoute"] != "NONE")
    scenario["turns"][-1]["userMessage"] = "오늘 대화 고마웠어요."
    _write_scenario_rows(destination, rows)

    with pytest.raises(error_type, match="terminal route differs"):
        load(destination)


@pytest.mark.parametrize(
    ("name", "source", "schema_version", "load", "error_type"),
    _TERMINAL_ACTION_LOADER_CASES,
    ids=[case[0] for case in _TERMINAL_ACTION_LOADER_CASES],
)
def test_chapter_loaders_reject_a_proposal_outcome_act_mismatch(
    name: str,
    source: Path,
    schema_version: str,
    load: Callable[[Path], Any],
    error_type: type[ValueError],
    tmp_path: Path,
) -> None:
    destination = tmp_path / name
    _write_v2_clone(source, destination, schema_version=schema_version)
    rows = _read_scenario_rows(destination)
    scenario = next(
        row
        for row in rows
        if row["expectation"]["expectedFinalRoute"] != "NONE"
        and row["expectation"]["outcome"] == "PASS"
    )
    scenario["expectation"]["expectedCharacterAct"] = "DECLINE"
    scenario["turns"][-1]["responseContract"]["requiredCharacterAct"] = "DECLINE"
    _write_scenario_rows(destination, rows)

    with pytest.raises(error_type, match="PASS scenario must use the chapter pass act"):
        load(destination)


@pytest.mark.parametrize(
    ("name", "source", "schema_version", "load", "error_type"),
    _TERMINAL_ACTION_LOADER_CASES,
    ids=[case[0] for case in _TERMINAL_ACTION_LOADER_CASES],
)
def test_chapter_loaders_require_no_proposal_to_be_a_fail(
    name: str,
    source: Path,
    schema_version: str,
    load: Callable[[Path], Any],
    error_type: type[ValueError],
    tmp_path: Path,
) -> None:
    destination = tmp_path / name
    _write_v2_clone(source, destination, schema_version=schema_version)
    rows = _read_scenario_rows(destination)
    scenario = next(row for row in rows if row["expectation"]["expectedFinalRoute"] == "NONE")
    scenario["expectation"]["outcome"] = "PASS"
    _write_scenario_rows(destination, rows)

    with pytest.raises(error_type, match="no-proposal timeout must expect FAIL"):
        load(destination)


@pytest.mark.parametrize(
    ("name", "source", "schema_version", "load", "error_type"),
    _TERMINAL_ACTION_LOADER_CASES,
    ids=[case[0] for case in _TERMINAL_ACTION_LOADER_CASES],
)
def test_chapter_loaders_require_no_proposal_to_exhaust_the_turn_limit(
    name: str,
    source: Path,
    schema_version: str,
    load: Callable[[Path], Any],
    error_type: type[ValueError],
    tmp_path: Path,
) -> None:
    destination = tmp_path / name
    _write_v2_clone(source, destination, schema_version=schema_version)
    rows = _read_scenario_rows(destination)
    scenario = next(row for row in rows if row["expectation"]["expectedFinalRoute"] == "NONE")
    scenario["turns"].pop()
    scenario["expectation"]["terminalTurn"] = len(scenario["turns"])
    scenario["turns"][-1]["responseContract"]["nextUserConnection"] = {
        "mode": "END",
        "requiredMeaningIds": [],
        "evidence": [],
    }
    _write_scenario_rows(destination, rows)

    with pytest.raises(error_type, match="no-proposal scenario must exhaust the turn limit"):
        load(destination)
