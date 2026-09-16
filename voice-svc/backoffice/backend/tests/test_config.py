import logging
from pathlib import Path

import pytest
from pydantic import ValidationError

from app import config
from app.config import (
    DEFAULT_ALLOWED_ORIGIN,
    DEFAULT_PORT,
    REPO_ROOT,
    Settings,
    load_repo_env,
    parse_allowed_origins,
    parse_env_text,
)


def write(directory: Path, name: str, text: str) -> None:
    (directory / name).write_text(text, encoding="utf-8")


def warnings_from(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def test_repo_root_is_the_voice_svc_directory() -> None:
    assert (REPO_ROOT / "backoffice" / "backend" / "pyproject.toml").is_file()
    assert (REPO_ROOT / "docker-compose.yml").is_file()


def test_shell_env_wins_over_env_files(tmp_path: Path) -> None:
    write(tmp_path, ".env", "API_TOKEN=from-dotenv\nOTHER=from-dotenv\n")
    env = {"API_TOKEN": "from-shell"}

    assert load_repo_env(tmp_path, env) == [".env"]
    assert env == {"API_TOKEN": "from-shell", "OTHER": "from-dotenv"}


def test_shell_value_is_kept_even_when_empty(tmp_path: Path) -> None:
    write(tmp_path, ".env", "API_TOKEN=from-dotenv\n")
    env = {"API_TOKEN": ""}

    load_repo_env(tmp_path, env)

    assert env == {"API_TOKEN": ""}


def test_profile_file_wins_over_dotenv(tmp_path: Path) -> None:
    write(tmp_path, ".env.local", "SHARED=from-profile\nPROFILE_ONLY=p\n")
    write(tmp_path, ".env", "SHARED=from-dotenv\nBASE_ONLY=b\n")
    env = {"APP_ENV": "local"}

    assert load_repo_env(tmp_path, env) == [".env.local", ".env"]
    assert env == {
        "APP_ENV": "local",
        "SHARED": "from-profile",
        "PROFILE_ONLY": "p",
        "BASE_ONLY": "b",
    }


def test_shell_env_wins_over_profile_file(tmp_path: Path) -> None:
    write(tmp_path, ".env.local", "SHARED=from-profile\n")
    env = {"APP_ENV": "local", "SHARED": "from-shell"}

    load_repo_env(tmp_path, env)

    assert env["SHARED"] == "from-shell"


def test_without_app_env_only_dotenv_is_read(tmp_path: Path) -> None:
    write(tmp_path, ".env.local", "SHARED=from-profile\n")
    write(tmp_path, ".env", "SHARED=from-dotenv\n")
    env: dict[str, str] = {}

    assert load_repo_env(tmp_path, env) == [".env"]
    assert env == {"SHARED": "from-dotenv"}


def test_missing_profile_file_warns_and_falls_back_to_dotenv(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    write(tmp_path, ".env", "SHARED=from-dotenv\n")
    env = {"APP_ENV": "staging"}

    with caplog.at_level(logging.WARNING, logger="app.config"):
        loaded = load_repo_env(tmp_path, env)

    assert loaded == [".env"]
    assert env["SHARED"] == "from-dotenv"
    messages = warnings_from(caplog)
    assert len(messages) == 1
    assert "APP_ENV=staging" in messages[0]
    assert ".env.staging" in messages[0]


def test_missing_files_are_skipped_without_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    env: dict[str, str] = {}

    with caplog.at_level(logging.WARNING, logger="app.config"):
        assert load_repo_env(tmp_path, env) == []

    assert env == {}
    assert warnings_from(caplog) == []


def test_present_profile_file_does_not_warn(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    write(tmp_path, ".env.local", "A=1\n")
    with caplog.at_level(logging.WARNING, logger="app.config"):
        assert load_repo_env(tmp_path, {"APP_ENV": "local"}) == [".env.local"]
    assert warnings_from(caplog) == []


def test_overlay_feeds_settings_through_the_process_env(tmp_path: Path) -> None:
    write(
        tmp_path,
        ".env",
        "API_TOKEN=file-token\nALLOWED_ORIGINS= http://a.test , ,http://b.test\n",
    )

    load_repo_env(tmp_path)
    settings = Settings()

    assert settings.api_token == "file-token"
    assert settings.auth_enabled is True
    assert settings.allowed_origins == ["http://a.test", "http://b.test"]


def test_get_settings_loads_env_files_from_repo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path, ".env", "API_TOKEN=repo-root-token\n")
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path)
    config.get_settings.cache_clear()
    try:
        assert config.get_settings().api_token == "repo-root-token"
    finally:
        config.get_settings.cache_clear()


def test_settings_defaults() -> None:
    settings = Settings()

    assert settings.api_token is None
    assert settings.auth_enabled is False
    assert settings.allowed_origins == [DEFAULT_ALLOWED_ORIGIN]
    assert settings.port == DEFAULT_PORT == 8788
    assert settings.secret_values() == []


def test_empty_api_token_disables_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_TOKEN", "")
    assert Settings().auth_enabled is False


def test_set_but_empty_allowed_origins_allows_no_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_ORIGINS", "")
    assert Settings().allowed_origins == []


@pytest.mark.parametrize("raw", ["*", "http://localhost:5173, *"])
def test_wildcard_origin_is_rejected(raw: str) -> None:
    with pytest.raises(ValidationError, match="not allowed"):
        Settings(allowed_origins=raw)


def test_parse_allowed_origins_trims_and_drops_empty_entries() -> None:
    assert parse_allowed_origins(" http://a.test ,,http://b.test, ") == [
        "http://a.test",
        "http://b.test",
    ]
    assert parse_allowed_origins(None) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("A=1\nB=2", {"A": "1", "B": "2"}),
        ("# comment\nA=1 # trailing comment\n", {"A": "1"}),
        ("export A=1", {"A": "1"}),
        ('A="multi\\nline"', {"A": "multi\nline"}),
        ("A='single # kept'", {"A": "single # kept"}),
        ("A=`backtick`", {"A": "backtick"}),
        ('A="unterminated\nB=2', {"A": '"unterminated', "B": "2"}),
        ("A=1\r\nB=2\r\n", {"A": "1", "B": "2"}),
        ("  SPACED  =  value  ", {"SPACED": "value"}),
        ("EMPTY=\nNEXT=1", {"EMPTY": "", "NEXT": "1"}),
        ("NOEQUALS\nA=1", {"A": "1"}),
        ("A=first\nA=second", {"A": "second"}),
        ("A=http://host/#fragment", {"A": "http://host/"}),
    ],
)
def test_env_file_syntax_matches_node_dotenv(text: str, expected: dict[str, str]) -> None:
    assert parse_env_text(text) == expected
