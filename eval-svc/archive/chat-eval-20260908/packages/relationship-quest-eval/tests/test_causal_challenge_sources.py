from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole

from relationship_quest_eval.causal_challenge_loader import (
    CausalChallengeDatasetLoader,
)
from relationship_quest_eval.causal_challenge_sources import (
    build_causal_challenge_scoring_sources,
)
from relationship_quest_eval.chapter_models import GoldenAssumptionSource
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.response_contract_judge import (
    ResponseContractJudgeError,
)

PROJECT_ROOT = repo_root()


@pytest.fixture(scope="module")
def snapshot():
    dataset = PROJECT_ROOT / "data" / "evaluation" / "character-chat-causal-challenge-v1.0.0"
    if not dataset.is_dir():
        pytest.skip("integrated causal challenge dataset is still being authored")
    return CausalChallengeDatasetLoader().load(dataset)


def test_sources_cover_exact_allowed_source_types_without_future_turns(snapshot) -> None:
    scenario = next(
        scenario
        for scenario in snapshot.scenarios
        if scenario.chapter_id == "FIRST_DATE_MUSICAL"
        and scenario.turns[0].response_contract is not None
    )
    sources = build_causal_challenge_scoring_sources(
        snapshot=snapshot,
        scenario=scenario,
        turn_no=1,
        current_history=(),
        project_root=PROJECT_ROOT,
    )
    contract = scenario.turns[0].response_contract
    assert contract is not None

    assert {source.source_type for source in sources} == contract.assumptions.allowed_sources
    source_text = "\n".join(source.text for source in sources)
    assert scenario.turns[0].user_message in source_text
    assert scenario.turns[1].user_message not in source_text
    assert contract.reference_message not in source_text


def test_current_history_must_bind_to_the_authored_scenario(snapshot) -> None:
    scenario = next(scenario for scenario in snapshot.scenarios if len(scenario.turns) > 1)
    wrong_history = (
        ChatMessage(ChatRole.USER, "저작본과 다른 사용자 발화"),
        ChatMessage(ChatRole.ASSISTANT, "모델 응답"),
    )

    with pytest.raises(ResponseContractJudgeError, match="differs from the authored"):
        build_causal_challenge_scoring_sources(
            snapshot=snapshot,
            scenario=scenario,
            turn_no=2,
            current_history=wrong_history,
            project_root=PROJECT_ROOT,
        )


def test_scenario_object_must_come_from_the_loaded_snapshot(snapshot) -> None:
    canonical = snapshot.scenarios[0]
    lookalike = replace(canonical)

    with pytest.raises(ResponseContractJudgeError, match="canonical object"):
        build_causal_challenge_scoring_sources(
            snapshot=snapshot,
            scenario=lookalike,
            turn_no=1,
            current_history=(),
            project_root=PROJECT_ROOT,
        )


def test_scoring_assets_must_match_manifest_pins(snapshot, tmp_path: Path) -> None:
    scenario, turn = next(
        (scenario, turn)
        for scenario in snapshot.scenarios
        for turn in scenario.turns
        if turn.response_contract is not None
        and GoldenAssumptionSource.PERSONA in turn.response_contract.assumptions.allowed_sources
    )
    for directory in ("personas", "relationship_profiles", "chapters"):
        shutil.copytree(
            PROJECT_ROOT / "data" / directory,
            tmp_path / "data" / directory,
        )
    persona_path = tmp_path / "data" / "personas" / f"{scenario.persona_revision}.json"
    persona_path.write_text(
        persona_path.read_text(encoding="utf-8") + "\n",
        encoding="utf-8",
    )
    history: list[ChatMessage] = []
    for earlier in scenario.turns[: turn.turn_no - 1]:
        history.extend(
            (
                ChatMessage(ChatRole.USER, earlier.user_message),
                ChatMessage(ChatRole.ASSISTANT, "테스트 응답"),
            )
        )

    with pytest.raises(ResponseContractJudgeError, match="digest differs"):
        build_causal_challenge_scoring_sources(
            snapshot=snapshot,
            scenario=scenario,
            turn_no=turn.turn_no,
            current_history=history,
            project_root=tmp_path,
        )


def test_chapter_scoring_asset_must_match_manifest_pin(snapshot, tmp_path: Path) -> None:
    scenario, turn = next(
        (scenario, turn)
        for scenario in snapshot.scenarios
        for turn in scenario.turns
        if turn.response_contract is not None
        and (
            GoldenAssumptionSource.SCENE in turn.response_contract.assumptions.allowed_sources
            or GoldenAssumptionSource.CHAPTER_ASSETS
            in turn.response_contract.assumptions.allowed_sources
        )
    )
    for directory in ("personas", "relationship_profiles", "chapters"):
        shutil.copytree(
            PROJECT_ROOT / "data" / directory,
            tmp_path / "data" / directory,
        )
    chapter_path = next(
        path
        for path in (tmp_path / "data" / "chapters").glob("*.json")
        if f'"chapterId": "{scenario.chapter_id}"' in path.read_text(encoding="utf-8")
    )
    chapter_path.write_text(
        chapter_path.read_text(encoding="utf-8") + "\n",
        encoding="utf-8",
    )
    history: list[ChatMessage] = []
    for earlier in scenario.turns[: turn.turn_no - 1]:
        history.extend(
            (
                ChatMessage(ChatRole.USER, earlier.user_message),
                ChatMessage(ChatRole.ASSISTANT, "테스트 응답"),
            )
        )

    with pytest.raises(ResponseContractJudgeError, match="chapter asset digest differs"):
        build_causal_challenge_scoring_sources(
            snapshot=snapshot,
            scenario=scenario,
            turn_no=turn.turn_no,
            current_history=history,
            project_root=tmp_path,
        )
