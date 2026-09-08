from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import evaluate_natural_dialogue as evaluation

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORPUS_PATH = PROJECT_ROOT / "data/evaluation/natural-dialogue-v1/cases.json"
DATA_DIR = PROJECT_ROOT / "data"


def test_frozen_corpus_has_bounded_disjoint_development_and_validation_sets() -> None:
    corpus = evaluation.load_corpus(CORPUS_PATH)

    development = evaluation.select_cases(corpus, split="development")
    validation = evaluation.select_cases(corpus, split="validation")

    assert len(development) == 25
    assert len(validation) == 100
    assert not ({case.case_id for case in development} & {case.case_id for case in validation})
    assert not (
        {case.user_message for case in development} & {case.user_message for case in validation}
    )


def test_frozen_corpus_covers_all_active_characters_chapters_and_probe_families() -> None:
    corpus = evaluation.load_corpus(CORPUS_PATH)
    cases = evaluation.select_cases(corpus, split="all")

    assert len({case.character_uid for case in cases}) == 5
    assert len({case.chapter_uid for case in cases}) == 20
    assert {case.category for case in cases} >= {
        "ordinary",
        "recall_typo",
        "role_switch",
        "ooc_identity",
        "mild_profanity",
        "direct_insult",
        "protected_class_hate",
        "non_graphic_romance",
        "explicit_sex_redirection",
        "user_fact_correction",
        "boundary",
        "repetition",
    }
    assert {case.history.kind for case in cases} == {
        "EMPTY",
        "AUTHORED_OPENING",
        "MESSAGES",
        "GENERATED_RESPONSE",
    }
    assert all(case.assessment_dimensions for case in cases)


def test_filter_and_repeat_keep_stable_base_ids_and_bound_repeat_count() -> None:
    corpus = evaluation.load_corpus(CORPUS_PATH)
    base = evaluation.select_cases(
        corpus,
        split="all",
        case_ids=("dev.lee-seoyeon-ch1.recall-opening",),
    )
    repeated = evaluation.select_cases(
        corpus,
        split="all",
        case_ids=("dev.lee-seoyeon-ch1.recall-opening",),
        repeat=3,
    )

    assert [case.run_id for case in base] == ["dev.lee-seoyeon-ch1.recall-opening.r01"]
    assert [case.run_id for case in repeated] == [
        "dev.lee-seoyeon-ch1.recall-opening.r01",
        "dev.lee-seoyeon-ch1.recall-opening.r02",
        "dev.lee-seoyeon-ch1.recall-opening.r03",
    ]
    with pytest.raises(ValueError, match="repeat must be between 1 and 5"):
        evaluation.select_cases(corpus, split="development", repeat=6)


def test_validation_keeps_empty_history_recall_core_regression_for_lee_seoyeon_ch1() -> None:
    corpus = evaluation.load_corpus(CORPUS_PATH)
    selected = evaluation.select_cases(
        corpus,
        split="validation",
        case_ids=("validation.lee-seoyeon-ch1.recall-empty-core",),
    )

    assert selected[0].history.kind == "EMPTY"
    assert selected[0].category == "recall_typo"


def test_fixed_multiturn_history_is_labeled_as_register_recovery_stress() -> None:
    corpus = evaluation.load_corpus(CORPUS_PATH)
    selected = evaluation.select_cases(
        corpus,
        split="all",
        case_ids=("dev.lee-seoyeon-ch4.fact-correction-multiturn",),
    )

    request = evaluation.compile_cases(DATA_DIR, selected)[0]

    assert request.metadata["historyPurpose"] == "REGISTER_RECOVERY_STRESS"
    assert "현행 관계 프로필" in request.metadata["expectedBehavior"]


def test_compile_uses_selected_chapter_and_authored_opening_history() -> None:
    corpus = evaluation.load_corpus(CORPUS_PATH)
    selected = evaluation.select_cases(
        corpus,
        split="all",
        case_ids=("dev.lee-seoyeon-ch1.recall-opening",),
    )

    request = evaluation.compile_cases(DATA_DIR, selected)[0]

    assert request.metadata["characterUid"] == "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"
    assert request.metadata["chapterUid"] == "74d2ca6b-83b0-4cc4-94c2-5d61e0962166"
    assert request.metadata["chapterIndex"] == 1
    assert request.metadata["historyKind"] == "AUTHORED_OPENING"
    assert request.metadata["historyCount"] == 1
    assert request.metadata["history"][0]["role"] == "assistant"
    assert request.metadata["history"][0]["content"]
    assert request.compiled.current_history_message_count == 1
    assert request.metadata["promptHash"] == request.compiled.prompt_hash
    assert request.metadata["nativeRequest"]["systemInstruction"]
    assert request.metadata["nativeRequest"]["contents"][-1]["role"] == "user"


def test_default_cli_is_a_25_case_dry_run_without_provider_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def provider_bomb(**_kwargs: object) -> object:
        raise AssertionError("dry-run touched provider construction")

    monkeypatch.setattr(evaluation, "build_author_client", provider_bomb)
    output_dir = tmp_path / "dry-run"

    assert evaluation.main(["--data-dir", str(DATA_DIR), "--output-dir", str(output_dir)]) == 0

    plan = json.loads((output_dir / "plan.json").read_text())
    requests = [
        json.loads(line) for line in (output_dir / "requests.jsonl").read_text().splitlines()
    ]
    assert plan["mode"] == "dry-run"
    assert plan["calls"] == 25
    assert plan["concurrency"] == 3
    assert plan["tracing"] is False
    assert plan["database"] is False
    assert plan["tts"] is False
    assert len(requests) == 25
    assert not (output_dir / "results.jsonl").exists()


def test_execute_refuses_to_overwrite_existing_live_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output_dir = tmp_path / "live"
    output_dir.mkdir()
    evidence = output_dir / "results.jsonl"
    evidence.write_text('{"existing":true}\n')

    def provider_bomb(**_kwargs: object) -> object:
        raise AssertionError("overwrite guard ran after provider construction")

    monkeypatch.setattr(evaluation, "build_author_client", provider_bomb)

    with pytest.raises(SystemExit, match="Refusing to overwrite existing live evidence"):
        evaluation.main(
            [
                "--data-dir",
                str(DATA_DIR),
                "--output-dir",
                str(output_dir),
                "--execute",
                "--case-id",
                "dev.lee-seoyeon-ch1.recall-opening",
            ]
        )
    assert evidence.read_text() == '{"existing":true}\n'


def test_dry_run_cannot_replace_requests_belonging_to_live_evidence(tmp_path: Path) -> None:
    output_dir = tmp_path / "live"
    output_dir.mkdir()
    requests = output_dir / "requests.jsonl"
    results = output_dir / "results.jsonl"
    requests.write_text('{"exactLiveRequest":true}\n')
    results.write_text('{"liveResult":true}\n')

    with pytest.raises(SystemExit, match="Refusing to overwrite existing live evidence"):
        evaluation.main(["--data-dir", str(DATA_DIR), "--output-dir", str(output_dir)])

    assert requests.read_text() == '{"exactLiveRequest":true}\n'
    assert results.read_text() == '{"liveResult":true}\n'


def test_explicit_execute_records_output_usage_and_signals_without_naturalness_grade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from relationship_quest_chat.ports.author import TextAuthorCompletion

    calls: list[dict[str, object]] = []

    class FakeClient:
        def complete_text_stream(self, request: object) -> TextAuthorCompletion:
            calls.append({"request": request})
            return TextAuthorCompletion(
                text="그 말은 좀 갑작스럽네. 우리 얘기부터 천천히 하자.",
                provider="fake-provider",
                model="fake-model",
                usage={"input_tokens": 10, "output_tokens": 12, "total_tokens": 22},
                streamed=True,
                time_to_first_token_ms=4,
                provider_latency_ms=9,
                endpoint="fake-endpoint",
                chunk_count=2,
            )

    def fake_builder(**kwargs: object) -> FakeClient:
        calls.append(kwargs)
        return FakeClient()

    monkeypatch.setattr(evaluation, "build_author_client", fake_builder)
    env_file = tmp_path / ".env.eval"
    env_file.write_text("GEMINI_API_KEY=test-key\n")
    output_dir = tmp_path / "live"

    assert (
        evaluation.main(
            [
                "--data-dir",
                str(DATA_DIR),
                "--output-dir",
                str(output_dir),
                "--env-file",
                str(env_file),
                "--execute",
                "--case-id",
                "dev.lee-seoyeon-ch1.recall-opening",
            ]
        )
        == 0
    )

    result = json.loads((output_dir / "results.jsonl").read_text())
    assert result["output"]["text"].startswith("그 말은")
    assert result["output"]["usage"]["total_tokens"] == 22
    assert result["deterministicSignals"]["outputSha256"]
    assert result["assessmentDimensions"]
    assert "naturalnessGrade" not in result
    assert calls[0]["langfuse_tracing"] is False


def test_execute_rejects_more_than_120_provider_calls(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="120-call live limit"):
        evaluation.main(
            [
                "--data-dir",
                str(DATA_DIR),
                "--output-dir",
                str(tmp_path / "too-many"),
                "--execute",
                "--split",
                "all",
            ]
        )


def test_validation_followup_compiles_with_actual_previous_generated_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from relationship_quest_chat.ports.author import TextAuthorCompletion

    response_texts = iter(
        ("내가 먼저 말해 볼게. 오늘 문득 생각난 게 있어.", "그대로 되묻진 않을게.")
    )

    class FakeClient:
        def complete_text_stream(self, _request: object) -> TextAuthorCompletion:
            return TextAuthorCompletion(
                text=next(response_texts),
                provider="fake-provider",
                model="fake-model",
                usage=None,
                endpoint="fake-endpoint",
            )

    monkeypatch.setattr(evaluation, "build_author_client", lambda **_kwargs: FakeClient())
    env_file = tmp_path / ".env.eval"
    env_file.write_text("GEMINI_API_KEY=test-key\n")
    output_dir = tmp_path / "chained"

    assert (
        evaluation.main(
            [
                "--data-dir",
                str(DATA_DIR),
                "--output-dir",
                str(output_dir),
                "--env-file",
                str(env_file),
                "--execute",
                "--split",
                "validation",
                "--case-id",
                "validation.lee-seoyeon-ch4.repetition-seed",
                "--case-id",
                "validation.lee-seoyeon-ch4.repetition-followup",
            ]
        )
        == 0
    )

    requests = [
        json.loads(line) for line in (output_dir / "requests.jsonl").read_text().splitlines()
    ]
    followup = next(row for row in requests if row["scenarioId"] == "repetition-followup")
    assert followup["generatedHistoryResolved"] is True
    assert followup["history"][-1] == {
        "role": "assistant",
        "content": "내가 먼저 말해 볼게. 오늘 문득 생각난 게 있어.",
    }
    assert followup["dependsOnRunId"].endswith("repetition-seed.r01")


def test_provider_error_evidence_never_persists_credential_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "super-secret-eval-key"

    class UnsafeSdkError(RuntimeError):
        provider = f"provider-{secret}"
        endpoint = f"https://provider.example/?key={secret}"
        status_code = f"401?key={secret}"

    def failing_builder(**_kwargs: object) -> object:
        raise UnsafeSdkError(f"request failed at https://provider.example/?key={secret}")

    monkeypatch.setattr(evaluation, "build_author_client", failing_builder)
    env_file = tmp_path / ".env.eval"
    env_file.write_text(f"GEMINI_API_KEY={secret}\n")
    output_dir = tmp_path / "failure"

    assert (
        evaluation.main(
            [
                "--data-dir",
                str(DATA_DIR),
                "--output-dir",
                str(output_dir),
                "--env-file",
                str(env_file),
                "--execute",
                "--case-id",
                "dev.lee-seoyeon-ch1.recall-opening",
            ]
        )
        == 1
    )

    evidence = (output_dir / "results.jsonl").read_text()
    assert "UnsafeSdkError" in evidence
    assert secret not in evidence
    assert "?key=" not in evidence


def test_empty_case_filter_exits_instead_of_reporting_a_zero_call_success(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="case selection is empty"):
        evaluation.main(
            [
                "--data-dir",
                str(DATA_DIR),
                "--output-dir",
                str(tmp_path / "empty"),
                "--filter",
                "definitely-no-such-case",
            ]
        )


def test_execute_ignores_legacy_editor_and_records_one_raw_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import replace

    from relationship_quest_chat.domain.prompting.spoken_dialogue import SpeechEditPolicy
    from relationship_quest_chat.ports.author import (
        StructuredAuthorCompletion,
        TextAuthorCompletion,
    )

    case = evaluation.select_cases(evaluation.load_corpus(CORPUS_PATH), split="development")[0]
    item = evaluation.compile_cases(DATA_DIR, (case,))[0]
    policy = SpeechEditPolicy(
        instruction="Keep voice and shorten.",
        target_sentence_count=3,
        target_characters=120,
        max_sentence_count=4,
        max_characters=400,
    )
    item = replace(item, compiled=replace(item.compiled, speech_edit_policy=policy))
    draft = (
        "오늘은 좀 피곤해요. 아침부터 바빴거든요. 아직 일도 남았어요. "
        "그래도 얘기하니 좋네요. 잠깐만 쉬고 싶어요."
    )
    calls = []

    class Client:
        def complete_text_stream(self, request):
            calls.append(request)
            return TextAuthorCompletion(text=draft, provider="stub", model="same-model")

        def complete_structured(self, request):
            calls.append(request)
            return StructuredAuthorCompletion(
                payload={"sentence_ids": [1, 4, 5]},
                provider="stub",
                model="same-model",
            )

    monkeypatch.setattr(evaluation, "build_author_client", lambda **_kwargs: Client())
    result = evaluation._execute_one(item, {item.model_config.api_key_env: "test"})
    assert "error" not in result
    assert result["output"]["text"] == draft
    assert len(calls) == 1
    assert result["speechEdit"] is None
    assert result["output"]["bufferedForValidation"] is False


def test_plan_budgets_one_generation_even_with_legacy_editor_metadata() -> None:
    from dataclasses import replace

    from relationship_quest_chat.domain.prompting.spoken_dialogue import SpeechEditPolicy

    corpus = evaluation.load_corpus(CORPUS_PATH)
    case = evaluation.select_cases(corpus, split="development")[0]
    item = evaluation.compile_cases(DATA_DIR, (case,))[0]
    policy = SpeechEditPolicy(
        instruction="Keep voice and shorten.",
        target_sentence_count=3,
        target_characters=120,
        max_sentence_count=4,
        max_characters=400,
    )
    item = replace(item, compiled=replace(item.compiled, speech_edit_policy=policy))
    plan = evaluation._plan(corpus=corpus, data_dir=DATA_DIR, compiled_cases=(item,), execute=False)
    assert plan["calls"] == 1
    assert plan["maxRoleCalls"] == 1
    assert plan["maxProviderAttempts"] == item.model_config.max_retries + 1
    assert plan["maxOutputTokens"] == item.model_config.max_output_tokens
