from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from relationship_quest_eval.langfuse_gateway import EvaluationCredentials
from relationship_quest_eval.paths import load_evaluation_env


def test_evaluation_env_never_discovers_a_generic_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removing explicit env-file handling would load unrelated application secrets."""
    (tmp_path / ".env").write_text("RQC_EVAL_DISCOVERY_SENTINEL=loaded\n", encoding="utf-8")
    monkeypatch.delenv("RQC_EVAL_DISCOVERY_SENTINEL", raising=False)

    loaded = load_evaluation_env(root=tmp_path)

    assert loaded is None
    assert "RQC_EVAL_DISCOVERY_SENTINEL" not in os.environ


def test_explicit_evaluation_env_is_the_complete_credential_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Using override=False would silently retain ambient production credentials."""
    ambient = {
        "LANGFUSE_PUBLIC_KEY": "pk-production",
        "LANGFUSE_SECRET_KEY": "sk-production",
        "LANGFUSE_BASE_URL": "https://production-langfuse.example.com",
    }
    for name, value in ambient.items():
        monkeypatch.setenv(name, value)
    selected = tmp_path / "evaluation.env"
    selected.write_text(
        "LANGFUSE_PUBLIC_KEY=pk-evaluation\n"
        "LANGFUSE_SECRET_KEY=sk-evaluation\n"
        "LANGFUSE_BASE_URL=https://evaluation-langfuse.example.com\n",
        encoding="utf-8",
    )

    loaded = load_evaluation_env(env_file=selected)

    assert loaded == selected
    assert EvaluationCredentials.from_environment() == EvaluationCredentials(
        public_key="pk-evaluation",
        secret_key="sk-evaluation",
        base_url="https://evaluation-langfuse.example.com",
    )


def test_incomplete_explicit_evaluation_env_cannot_mix_with_ambient_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removing completeness validation would borrow the missing secret from ambient env."""
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-production")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-production")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://production-langfuse.example.com")
    selected = tmp_path / "incomplete.env"
    selected.write_text(
        "LANGFUSE_PUBLIC_KEY=pk-evaluation\n"
        "LANGFUSE_BASE_URL=https://evaluation-langfuse.example.com\n",
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="LANGFUSE_SECRET_KEY"):
        load_evaluation_env(env_file=selected)

    assert EvaluationCredentials.from_environment() == EvaluationCredentials(
        public_key="pk-production",
        secret_key="sk-production",
        base_url="https://production-langfuse.example.com",
    )


def test_cli_help_is_offline_and_imports_no_chat_package(tmp_path: Path) -> None:
    """Adding a chat import or credential lookup would break help in isolation."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).parents[1] / "src")
    result = subprocess.run(
        [sys.executable, "-m", "relationship_quest_eval.cli", "--help"],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "sync-langfuse-score-configs" in result.stdout
    assert "relationship_quest_chat" not in result.stderr


def test_archived_generation_command_returns_actionable_message(capsys) -> None:
    """Dropping the compatibility guard would leave operators with argparse noise."""
    from relationship_quest_eval.cli import main

    exit_code = main(["run-split-chapter-live", "--execute"])
    payload = json.loads(capsys.readouterr().err)

    assert exit_code == 2
    assert payload["status"] == "ARCHIVED_COMMAND"
    assert "chat archive" in payload["migration"]
    assert "run-runtime" in payload["migration"]


def test_cli_missing_explicit_env_file_fails_before_gateway_construction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Moving validation after gateway construction could attempt remote authentication."""
    from relationship_quest_eval.cli import main

    gateway_calls: list[None] = []

    class _UnreachableGateway:
        @classmethod
        def from_environment(cls):
            gateway_calls.append(None)
            raise AssertionError("a missing selected env file must fail before network setup")

    monkeypatch.setattr(
        "relationship_quest_eval.cli.LangfuseEvaluationGateway",
        _UnreachableGateway,
    )

    exit_code = main(
        ["verify-judge-evaluators", "--env-file", str(tmp_path / "missing.env")]
    )
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert "env file not found" in payload["error"]
    assert gateway_calls == []
