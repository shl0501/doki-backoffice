from __future__ import annotations

import json
from pathlib import Path

import pytest
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.stub import (
    StubStructuredAuthorClient,
    StubTextAuthorClient,
)
from relationship_quest_chat.application.chapter_generation import R5SplitGenerationContext
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
    CharacterDialogueValidator,
    SplitOutputValidationError,
)
from tests.content_contracts import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    model_pipeline,
)

from relationship_quest_eval.chapter_models import GoldenResponseMode
from relationship_quest_eval.cli import main
from relationship_quest_eval.golden_conversation import (
    PLAIN_TEXT_WRITER_FORBIDDEN_MEANING_IDS,
    GoldenConversationContractError,
    validate_plain_text_writer_output,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.split_chapter_live import (
    EvaluationArmRuntimeContext,
    SplitChapterLiveEvaluationRequest,
    SplitChapterLiveEvaluationRunner,
)
from relationship_quest_eval.split_golden_loader import SplitGoldenDatasetLoader

PROJECT_ROOT = repo_root()
V56_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.6.0"
V57_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.7.0"
PLAIN_TEXT_CASE_ID = "r5_ch1_plain_text_writer_01"
_NEGATIVES = (
    (
        '{"schemaVersion": "character-dialogue-v1", "dialogue": "반가워요."}',
        "JSON envelope",
    ),
    ("한서윤: 반가워요.", "speaker label"),
    ("설명: 이건 대사 해설이다.", "aside or explanation"),
    ("*웃으며* 반가워요.", "stage directions"),
)


def _load(directory: Path):
    return SplitGoldenDatasetLoader().load(directory)


def test_v57_loads_and_keeps_v56_compatible() -> None:
    v56 = _load(V56_DIR)
    v57 = _load(V57_DIR)

    assert v56.manifest.version == "5.6.0"
    assert len(v56.scenarios) == 3
    assert PLAIN_TEXT_CASE_ID not in v56.scenario_map()
    assert v57.manifest.version == "5.7.0"
    assert v57.manifest.scenario_schema_version == v56.manifest.scenario_schema_version
    assert len(v57.scenarios) == 4
    assert set(v56.scenario_map()) <= set(v57.scenario_map())
    assert PLAIN_TEXT_CASE_ID in v57.scenario_map()


def test_plain_text_writer_case_forbids_json_label_and_aside() -> None:
    scenario = _load(V57_DIR).scenario_map()[PLAIN_TEXT_CASE_ID]
    dialogue_turns = [
        turn
        for turn in scenario.turns
        if turn.response_contract is not None
        and turn.response_contract.response_mode is GoldenResponseMode.DIALOGUE
    ]
    assert dialogue_turns
    for turn in dialogue_turns:
        forbidden_ids = {
            meaning.meaning_id for meaning in turn.response_contract.forbidden_meanings
        }
        assert set(PLAIN_TEXT_WRITER_FORBIDDEN_MEANING_IDS) <= forbidden_ids


def test_active_han_first_meeting_uses_character_dialogue_text_v1() -> None:
    bundle = archived_chapter_content(
        ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"
    ).prompt_bundle
    assert bundle.dialogue.response_schema_version == CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION
    # 아카이브된 han-seoyun-quest-v10이 pin한 번들 — donor 승격 이후에도 이 값으로 고정된다.
    assert bundle.revision == "first-meeting-generic-r5-v9"


def test_plain_text_writer_references_pass_output_contract() -> None:
    scenario = _load(V57_DIR).scenario_map()[PLAIN_TEXT_CASE_ID]
    validator = CharacterDialogueValidator()
    for turn in scenario.turns:
        contract = turn.response_contract
        assert contract is not None
        validate_plain_text_writer_output(contract.reference_message)
        if contract.response_mode is GoldenResponseMode.DIALOGUE:
            assert validator.validate_text(contract.reference_message) == (
                contract.reference_message
            )


@pytest.mark.parametrize(("text", "match"), _NEGATIVES)
def test_plain_text_writer_output_rejects_malformed_references(text: str, match: str) -> None:
    with pytest.raises(GoldenConversationContractError, match=match):
        validate_plain_text_writer_output(text)


@pytest.mark.parametrize(("text", "match"), _NEGATIVES)
def test_plain_text_writer_generated_output_uses_domain_format_guard(text: str, match: str) -> None:
    with pytest.raises(SplitOutputValidationError, match=match) as exc:
        CharacterDialogueValidator().validate_text(text)
    assert exc.value.codes == ("DIALOGUE_FORMAT_INVALID",)


def test_v57_runner_rejects_generated_json_envelope_without_repair(tmp_path: Path) -> None:
    snapshot = _load(V57_DIR)
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    profile = LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve("han-seoyun-first-meeting-r1")
    r5_context = R5SplitGenerationContext(
        persona=persona,
        relationship_profile=profile,
        required_predecessors=(),
    )
    invalid = '{"schemaVersion": "character-dialogue-v1", "dialogue": "반가워요."}'
    dialogue_client = StubTextAuthorClient([invalid])
    pipeline = model_pipeline(
        dialogue_client=dialogue_client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=content.contract,
        assets=content.assets,
        r5_context=r5_context,
    )
    runner = SplitChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        pipeline=pipeline,
        output_directory=tmp_path / "plain-text-invalid",
        arm_runtime_context=EvaluationArmRuntimeContext(
            arm="candidate",
            chapter_id="FIRST_MEETING_CAFE",
            persona=persona,
            prompt_versions=(
                ("DIALOGUE", content.prompt_bundle.dialogue.prompt_version),
                ("ASSESSOR", content.prompt_bundle.assessment.prompt_version),
                ("FINAL_DIALOGUE", content.prompt_bundle.final_dialogue.prompt_version),
            ),
            model_config_versions=(
                ("DIALOGUE", content.prompt_bundle.dialogue.model_config_revision),
                ("ASSESSOR", content.prompt_bundle.assessment.model_config_revision),
                ("FINAL_DIALOGUE", content.prompt_bundle.final_dialogue.model_config_revision),
            ),
            r5_generation_context=r5_context,
        ),
    )

    with pytest.raises(SplitOutputValidationError) as exc:
        runner.run(
            SplitChapterLiveEvaluationRequest(
                run_id="plain-text-invalid",
                scenario_id=PLAIN_TEXT_CASE_ID,
            )
        )

    assert "DIALOGUE_FORMAT_INVALID" in exc.value.codes
    assert len(dialogue_client.requests) == 1


def test_validate_split_chapter_dataset_cli_accepts_v57(capsys) -> None:
    exit_code = main(["validate-split-chapter-dataset", "--dataset", str(V57_DIR)])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["version"] == "5.7.0"
    assert output["scenarioCount"] == 4
    assert PLAIN_TEXT_CASE_ID in output["scenarioIds"]
    assert output["outcomeCounts"] == {"FAIL": 2, "PASS": 2}


def test_run_split_chapter_live_plain_text_writer_case_is_candidate_dry_run(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-split-chapter-live",
            "--dataset",
            str(V57_DIR),
            "--scenario-id",
            PLAIN_TEXT_CASE_ID,
            "--arm",
            "candidate",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["executionAuthorized"] is False
    assert output["experimentArm"] == "candidate"
    assert output["scenarioId"] == PLAIN_TEXT_CASE_ID
    assert output["datasetVersion"] == "5.7.0"
    assert not output_dir.exists()
