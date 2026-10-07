import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from app import cli
from app.config import Settings

BACKEND_DIR = Path(__file__).resolve().parents[1]

EXPECTED_EVALUATION = {
    "ab-batch",
    "battery",
    "score-speaker",
    "score-prosody",
    "accept-model",
    "stress-test",
    "prune-registry",
}


def test_evaluation_command_set() -> None:
    from app.evaluation.commands import COMMANDS

    assert set(cli.EVALUATION_COMMANDS) == EXPECTED_EVALUATION == set(COMMANDS)


@pytest.mark.parametrize("command", sorted(EXPECTED_EVALUATION))
def test_every_evaluation_command_is_dispatched_with_its_raw_argv(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.evaluation import commands as evaluation

    seen: list[tuple[str, list[str]]] = []

    def record(argv: Any, name: str = command) -> int:
        seen.append((name, list(argv)))
        return 7

    monkeypatch.setitem(evaluation.COMMANDS, command, record)
    # `--config=smoke` is JS-style argv that argparse would reject outright.
    assert cli.main([command, "--config=smoke"]) == 7
    assert seen == [(command, ["--config=smoke"])]


def test_ab_batch_dry_run_needs_no_settings(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["ab-batch", "--dry-run", "--voice-id=abc", "--text=한 줄."]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["voice_id"] == "abc"
    assert printed["planned_fish_calls"] == 2


def test_pipeline_passes_the_js_style_flags_through_argparse(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # argparse would reject `--config=smoke`; the pipeline command keeps the JS argv verbatim.
    assert cli.main(["pipeline", "--dry-run", "--config=smoke"]) == 0
    assert "=== dry-run" in capsys.readouterr().out


def test_pipeline_help_lists_every_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["pipeline", "--help"]) == 0
    printed = capsys.readouterr().out
    for flag in ("--config=", "--resume=", "--clip-decisions=", "--voice-id=", "--language="):
        assert flag in printed


def test_pipeline_reports_a_bad_flag_as_a_message_not_a_traceback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["pipeline", "--dry-run", "--config=nope"]) == cli.EXIT_FAILED
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "설정 세트가 없습니다: nope" in captured.err
    assert "Traceback" not in captured.err


def test_seed_emotion_scripts_dry_run_validates_the_committed_seed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["seed-emotion-scripts", "--dry-run"]) == 0
    printed = capsys.readouterr().out
    assert "감정 대본 Seed 검증 완료" in printed
    assert "언어 ko (ko.json) — 감정 줄 54(태그 54) · 검증 줄 5 · 디자인 줄 3" in printed
    assert "언어 en (en.json)" in printed and "언어 ja (ja.json)" in printed


def test_removed_asset_deletion_command_is_unknown() -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["apply-asset-deletions"])
    assert exit_info.value.code == 2


def test_missing_command_is_a_usage_error() -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main([])
    assert exit_info.value.code == 2


@pytest.fixture
def uvicorn_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_run(*args: Any, **kwargs: Any) -> None:
        calls.append({"args": args, **kwargs})

    monkeypatch.setattr(uvicorn, "run", fake_run)
    monkeypatch.setattr(logging, "basicConfig", lambda **_kwargs: None)
    return calls


def test_serve_runs_the_app_factory_on_the_requested_port(
    monkeypatch: pytest.MonkeyPatch, uvicorn_calls: list[dict[str, Any]]
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(port=8788))

    assert cli.main(["serve", "--port", "8799"]) == 0

    assert uvicorn_calls == [
        {"args": ("app.main:create_app",), "factory": True, "host": "0.0.0.0", "port": 8799}
    ]


def test_serve_defaults_to_the_settings_port(
    monkeypatch: pytest.MonkeyPatch, uvicorn_calls: list[dict[str, Any]]
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(port=9001))

    assert cli.main(["serve"]) == 0

    assert uvicorn_calls[0]["port"] == 9001


def test_serve_rejects_unknown_arguments(uvicorn_calls: list[dict[str, Any]]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["serve", "--bogus"])
    assert exit_info.value.code == 2
    assert uvicorn_calls == []


def test_module_entry_point_exit_code() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "app.cli", "ab-batch", "--help"],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0
    assert "--voice-id" in completed.stdout
