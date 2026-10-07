import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from sqlalchemy.engine import make_url

from app.config import Settings

SERVICE_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = SERVICE_ROOT / "docker-compose.yml"
ENV_EXAMPLE = SERVICE_ROOT / ".env.example"


def _compose() -> dict[str, object]:
    assert COMPOSE_FILE.is_file(), "chat-svc/docker-compose.yml must be checked in"
    return yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))


def _render_compose() -> dict[str, object]:
    if shutil.which("docker") is None:
        pytest.skip("Docker Compose CLI is unavailable")
    environment = dict(os.environ)
    environment.update(
        ADMIN_DATABASE_URL=(
            "postgresql+asyncpg://rqc_admin:admin-test@chat-db:5432/relationship_quest"
        ),
        CONTENT_DATABASE_URL=(
            "postgresql+asyncpg://rqc_content:content-test@chat-db:5432/relationship_quest"
        ),
        CONTENT_ENVIRONMENT="staging",
        API_SVC_BASE_URL="http://api-svc:8000",
        API_SVC_ADMIN_TOKEN="api-test-token",
        JWT_SECRET="deployment-test-jwt-secret-at-least-32-characters",
        ALLOWED_HOSTS="chat-authoring.example.test",
    )
    result = subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE_FILE), "config", "--format", "json"],
        cwd=SERVICE_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_deployment_has_one_authoring_service_and_no_database_or_publish_jobs() -> None:
    services = _compose()["services"]

    assert set(services) == {"chat-authoring-api"}
    service = services["chat-authoring-api"]
    command = " ".join(service.get("command", []))
    assert "alembic" not in command
    assert "publish" not in command
    assert "migrate" not in command


def test_deployment_requires_separate_writer_urls_and_trusted_runtime_settings() -> None:
    service = _compose()["services"]["chat-authoring-api"]
    environment = service["environment"]

    assert environment == {
        "DEBUG": "false",
        "ADMIN_DATABASE_URL": "${ADMIN_DATABASE_URL:?ADMIN_DATABASE_URL is required}",
        "RQC_ADMIN_BOOTSTRAP_OWNER_ID": "${RQC_ADMIN_BOOTSTRAP_OWNER_ID:-}",
        "CONTENT_DATABASE_URL": "${CONTENT_DATABASE_URL:?CONTENT_DATABASE_URL is required}",
        "CONTENT_ENVIRONMENT": "${CONTENT_ENVIRONMENT:?CONTENT_ENVIRONMENT is required}",
        "EXPECTED_ALEMBIC_REVISION": "0027_release_character_locale",
        "API_SVC_BASE_URL": "${API_SVC_BASE_URL:?API_SVC_BASE_URL is required}",
        "API_SVC_ADMIN_TOKEN": "${API_SVC_ADMIN_TOKEN:?API_SVC_ADMIN_TOKEN is required}",
        "JWT_SECRET": "${JWT_SECRET:?JWT_SECRET is required}",
        "ALLOWED_HOSTS": "${ALLOWED_HOSTS:?ALLOWED_HOSTS is required}",
    }
    assert environment["ADMIN_DATABASE_URL"] != environment["CONTENT_DATABASE_URL"]


def test_rendered_deployment_preserves_credentials_and_has_a_healthcheck() -> None:
    service = _render_compose()["services"]["chat-authoring-api"]
    admin = make_url(service["environment"]["ADMIN_DATABASE_URL"])
    content = make_url(service["environment"]["CONTENT_DATABASE_URL"])

    assert admin.username == "rqc_admin"
    assert content.username == "rqc_content"
    assert (admin.get_backend_name(), admin.host, admin.port, admin.database) == (
        content.get_backend_name(),
        content.host,
        content.port,
        content.database,
    )
    assert service["environment"]["EXPECTED_ALEMBIC_REVISION"] == ("0027_release_character_locale")
    assert service["healthcheck"]["test"] == [
        "CMD",
        "python",
        "-c",
        (
            "import urllib.request; "
            "urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).read()"
        ),
    ]


def test_local_example_uses_distinct_roles_on_the_same_chat_database() -> None:
    values = {
        key: value
        for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
        for key, value in (line.split("=", 1),)
    }
    admin = make_url(values["ADMIN_DATABASE_URL"])
    content = make_url(values["CONTENT_DATABASE_URL"])

    assert admin.username == "rqc_admin"
    assert content.username == "rqc_content"
    assert admin.username != content.username
    assert (admin.host, admin.port, admin.database) == (
        content.host,
        content.port,
        content.database,
    )
    assert admin.database == "chat_svc"
    assert values["RQC_ADMIN_BOOTSTRAP_OWNER_ID"] == "local-owner"


def test_local_example_satisfies_the_production_startup_guards() -> None:
    values = {
        key: value
        for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
        for key, value in (line.split("=", 1),)
    }

    settings = Settings(
        debug=False,
        admin_database_url=values["ADMIN_DATABASE_URL"],
        admin_bootstrap_owner_id=values["RQC_ADMIN_BOOTSTRAP_OWNER_ID"],
        content_database_url=values["CONTENT_DATABASE_URL"],
        content_environment=values["CONTENT_ENVIRONMENT"],
        expected_alembic_revision=values["EXPECTED_ALEMBIC_REVISION"],
        api_svc_base_url=values["API_SVC_BASE_URL"],
        api_svc_admin_token=values["API_SVC_ADMIN_TOKEN"],
        jwt_secret=values["JWT_SECRET"],
        allowed_hosts=values["ALLOWED_HOSTS"],
    )

    assert settings.debug is False
    assert settings.expected_alembic_revision == "0027_release_character_locale"
    assert settings.admin_bootstrap_owner_id == "local-owner"
