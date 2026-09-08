from __future__ import annotations

import os
from pathlib import Path

import pytest

from relationship_quest_eval.paths import (
    REPO_ROOT_ENV,
    RepoRootNotFound,
    eval_package_root,
    load_evaluation_env,
    repo_root,
)


def test_repo_root_is_the_serving_project_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(REPO_ROOT_ENV, raising=False)
    root = repo_root()
    assert (root / "pyproject.toml").is_file()
    assert 'name = "relationship-quest-chat"' in (root / "pyproject.toml").read_text()
    assert (root / "data" / "evaluation").is_dir()
    assert (root / "src" / "relationship_quest_chat").is_dir()


def test_repo_root_env_override_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n')
    monkeypatch.setenv(REPO_ROOT_ENV, str(tmp_path))
    assert repo_root() == tmp_path.resolve()


def test_repo_root_env_override_must_point_at_a_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(REPO_ROOT_ENV, str(tmp_path / "missing"))
    with pytest.raises(RepoRootNotFound):
        repo_root()


def test_eval_package_root_is_the_workspace_member() -> None:
    root = eval_package_root()
    assert root.name == "relationship-quest-eval"
    assert (root / "pyproject.toml").is_file()
    assert (root / "src" / "relationship_quest_eval" / "paths.py").is_file()


def test_load_evaluation_env_prefers_env_eval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_text("RQC_SPLIT_TEST_VAR=from-env\n")
    (tmp_path / ".env.eval").write_text("RQC_SPLIT_TEST_VAR=from-env-eval\n")
    monkeypatch.delenv("RQC_SPLIT_TEST_VAR", raising=False)
    loaded = load_evaluation_env(tmp_path)
    assert loaded == tmp_path / ".env.eval"
    assert os.environ["RQC_SPLIT_TEST_VAR"] == "from-env-eval"
    assert capsys.readouterr().err == ""
    monkeypatch.delenv("RQC_SPLIT_TEST_VAR", raising=False)


def test_load_evaluation_env_falls_back_to_env_with_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_text("RQC_SPLIT_TEST_VAR=from-env\n")
    monkeypatch.delenv("RQC_SPLIT_TEST_VAR", raising=False)
    loaded = load_evaluation_env(tmp_path)
    assert loaded == tmp_path / ".env"
    assert os.environ["RQC_SPLIT_TEST_VAR"] == "from-env"
    assert ".env.eval" in capsys.readouterr().err
    monkeypatch.delenv("RQC_SPLIT_TEST_VAR", raising=False)
    assert load_evaluation_env(tmp_path / "empty-dir-that-does-not-exist") is None
