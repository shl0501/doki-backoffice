"""Operational documentation contract for the chat authoring control plane."""

import importlib
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.middleware.trustedhost import TrustedHostMiddleware
from uvicorn.importer import import_from_string

from app.api.routes.reviews import get_review_service
from app.config import Settings
from app.main import create_app

SERVICE = Path(__file__).resolve().parents[1]
REPO = SERVICE.parent
ONBOARDING = REPO / "docs/runbooks/character-onboarding.md"
API_CONTRACT = REPO / "docs/contracts/character-apis.md"
RELEASE_RUNBOOK = SERVICE / "docs/release-runbook.md"
ACCEPTANCE_REPORT = SERVICE / "docs/acceptance-report.md"
README = SERVICE / "README.md"
PYPROJECT = SERVICE / "pyproject.toml"


def test_onboarding_uses_quest_v4_and_backoffice_api() -> None:
    text = ONBOARDING.read_text(encoding="utf-8")
    assert "Quest v4" in text
    assert "FREE_CHAT" in text
    assert "/admin/v1/authoring/projects" in text
    assert "relationship-quest-admin-api" not in text


def test_onboarding_documents_the_complete_revision_review_and_publish_contract() -> None:
    text = ONBOARDING.read_text(encoding="utf-8")
    for phrase in (
        '"platformCharacterId"',
        '"expectedWorkspaceVersion"',
        '"changeType"',
        '"targetKey"',
        "Idempotency-Key",
        '"expectedReleaseId"',
        "FULL_JOURNEY",
        "FREE_CHAT_BACKGROUND",
        "두 번 연속",
        "/platform-sync",
    ):
        assert phrase in text


def test_current_docs_separate_flexible_authoring_readiness_and_runtime_eligibility() -> None:
    onboarding = ONBOARDING.read_text(encoding="utf-8")
    contract = API_CONTRACT.read_text(encoding="utf-8")

    for phrase in (
        "3+1 기본 template",
        "고정 개수",
        "실제 progression",
        "모든 실제 FREE_CHAT background",
        "독립 review",
        "FREE_CHAT-only",
        "CHAPTER_LOCKED",
    ):
        assert phrase in onboarding

    for phrase in (
        "현재 catalog",
        "DB를 갱신하지 않는다",
        "chatReady=false",
        "chatEnabled",
        "isActive",
        '{"chatEnabled":false}',
        "content readiness",
    ):
        assert phrase in contract


def test_current_docs_name_both_schema_owners_and_operator_prerequisites() -> None:
    contract = API_CONTRACT.read_text(encoding="utf-8")
    release = RELEASE_RUNBOOK.read_text(encoding="utf-8")
    readme = README.read_text(encoding="utf-8")

    assert "0004_authoring_workspace" not in contract
    for text in (contract, release, readme):
        assert "057_drop_stage_opening_columns" in text
        assert "0007_authoring_workspace" in text
    for phrase in (
        "live schema",
        "미배포",
        "삭제된 값",
    ):
        assert phrase in release
    assert "--product-api-dir" in readme


def test_acceptance_history_adds_current_actual_and_synthetic_evidence() -> None:
    report = ACCEPTANCE_REPORT.read_text(encoding="utf-8")

    for phrase in (
        "2026-09-07 upstream-main reconciliation",
        "057_drop_stage_opening_columns",
        "0007_authoring_workspace",
        "PostgreSQL 16.14",
        "productChatAllowedBeforeActivation",
        "productChatAllowedAfterActivation",
        "runtimeRunOwner",
        "synthetic evidence",
        "actual process/runtime observations",
        "0006_drop_quest_playthroughs",
        "Historical record",
        "현재 운영 지침으로 사용하지 않고",
    ):
        assert phrase in report


def test_acceptance_pg_evidence_preserves_warning_counts_and_sources() -> None:
    report = ACCEPTANCE_REPORT.read_text(encoding="utf-8")

    for result in (
        "29 passed, 34 warnings",
        "33 passed, 34 warnings",
        "240 passed, 2445 deselected, 1 warning",
    ):
        assert result in report
    assert report.count("240 passed, 2445 deselected, 1 warning") >= 2
    assert report.count("Alembic `missing-path_separator` deprecation") >= 2
    assert report.count("Starlette/httpx TestClient deprecation") >= 2


def test_repeatable_acceptance_invocation_names_both_source_paths() -> None:
    report = ACCEPTANCE_REPORT.read_text(encoding="utf-8")
    current_invocation = report.split("## Repeatable acceptance boundary", maxsplit=1)[1]

    assert "--runtime-repo /path/to/relationship-quest-chat" in current_invocation
    assert "--product-api-dir /path/to/api-svc" in current_invocation


def test_api_contract_describes_real_auth_roles_and_partial_revision_scope() -> None:
    text = API_CONTRACT.read_text(encoding="utf-8")
    for phrase in (
        "Authorization: Bearer",
        "X-Admin-Actor-Id",
        "trusted internal bearer",
        "OWNER",
        "AUTHOR",
        "REVIEWER",
        "PROMOTER",
        "PRODUCTION_PUBLISHER",
        "CHARACTER_REVISION",
        "CHAPTER_REVISION",
        "QUEST_REVISION",
        "questChanged=false",
    ):
        assert phrase in text
    assert "OAuth" in text and "범위 밖" in text


def test_release_runbook_pins_safe_cutover_recovery_and_rollback() -> None:
    text = RELEASE_RUNBOOK.read_text(encoding="utf-8") if RELEASE_RUNBOOK.exists() else ""
    ordered = (
        "migration",
        "schema fence",
        "git import dry-run",
        "git import apply",
        "disposable PostgreSQL",
        "old mutation block",
        "writer secret",
        "smoke",
        "old surface",
    )
    positions = [text.index(value) for value in ordered]
    assert positions == sorted(positions)
    for phrase in (
        "0007_authoring_workspace",
        "CONTENT_ENVIRONMENT",
        "rqc_admin",
        "rqc_content",
        "IDEMPOTENCY_IN_PROGRESS",
        "PENDING",
        "이전 승인 revision",
        "새 revision",
        "새 release",
        "platform sync",
        "Content HEAD",
        "UPDATE",
        "RQC_ALLOW_DESTRUCTIVE_TEST_DB=1",
    ):
        assert phrase in text


def test_release_runbook_uses_executable_settings_driver_and_factory() -> None:
    """Keep the launch recipe tied to the service's executable configuration."""

    text = RELEASE_RUNBOOK.read_text(encoding="utf-8")
    required_settings = {
        "ADMIN_DATABASE_URL",
        "CONTENT_DATABASE_URL",
        "CONTENT_ENVIRONMENT",
        "API_SVC_BASE_URL",
        "API_SVC_ADMIN_TOKEN",
        "JWT_SECRET",
        "DEBUG",
        "ALLOWED_HOSTS",
    }
    assert required_settings <= {name.upper() for name in Settings.model_fields}
    for variable in required_settings:
        assert variable in text

    dependencies = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["dependencies"]
    assert any(dependency.startswith("asyncpg") for dependency in dependencies)
    assert not any(dependency.startswith("psycopg") for dependency in dependencies)
    module = importlib.import_module("app.main")
    assert callable(module.create_app)
    assert not hasattr(module, "app")
    assert import_from_string("app.main:create_app") is module.create_app
    assert "postgresql+asyncpg://" in text
    assert "uv run uvicorn app.main:create_app --factory" in text
    assert "export RQC_ADMIN_BOOTSTRAP_OWNER_ID" in text
    assert "principal history" in text
    assert "OWNER role을 자동 복구하지 않는다" in text
    assert "postgresql+psycopg://" not in text
    assert "app.main:app" not in text


def test_exact_documented_production_environment_enables_all_safety_controls(
    monkeypatch,
) -> None:
    text = RELEASE_RUNBOOK.read_text(encoding="utf-8")
    documented = {}
    for line in text.splitlines():
        if not line.startswith("export ") or "=" not in line:
            continue
        name, value = line.removeprefix("export ").split("=", 1)
        documented[name] = value.strip().strip('"')
    values = {
        "ADMIN_DATABASE_URL": "postgresql+asyncpg://rqc_admin:test@localhost/rqc_docs",
        "CONTENT_DATABASE_URL": "postgresql+asyncpg://rqc_content:test@localhost/rqc_docs",
        "CONTENT_ENVIRONMENT": "staging",
        "API_SVC_BASE_URL": "http://localhost:8000",
        "API_SVC_ADMIN_TOKEN": "internal-token",
        "JWT_SECRET": "unique-production-doc-secret-at-least-32-characters",
        "DEBUG": "false",
        "ALLOWED_HOSTS": "authoring.example.internal",
    }
    assert set(values) <= set(documented)
    for name, value in values.items():
        monkeypatch.setenv(name, value)

    settings = Settings(_env_file=None)
    app = create_app(settings, check_schema_on_startup=False)
    app.state.database_engines = SimpleNamespace(admin=object())
    service = get_review_service(SimpleNamespace(app=app))

    assert settings.debug is False
    assert settings.allowed_host_list == ["authoring.example.internal"]
    assert any(item.cls is TrustedHostMiddleware for item in app.user_middleware)
    assert service.production is True


def test_default_settings_fail_closed_without_production_secret_and_hosts(monkeypatch) -> None:
    for name in ("DEBUG", "JWT_SECRET", "ALLOWED_HOSTS"):
        monkeypatch.delenv(name, raising=False)
    values = {
        "admin_database_url": "postgresql+asyncpg://rqc_admin:test@localhost/rqc_docs",
        "content_database_url": "postgresql+asyncpg://rqc_content:test@localhost/rqc_docs",
        "content_environment": "staging",
        "api_svc_base_url": "http://localhost:8000",
        "api_svc_admin_token": "internal-token",
    }

    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(**values, _env_file=None)


def test_api_contract_matches_openapi_idempotency_boundary() -> None:
    """Derive the mutation-header boundary from generated OpenAPI, not prose alone."""

    settings = Settings(
        admin_database_url="postgresql+asyncpg://rqc_admin:test@localhost/rqc_test_docs",
        content_database_url="postgresql+asyncpg://rqc_content:test@localhost/rqc_test_docs",
        content_environment="staging",
        api_svc_base_url="http://localhost:8000",
        api_svc_admin_token="test-token",
        jwt_secret="test-doc-secret-at-least-32-characters",
        debug=True,
    )
    openapi = create_app(settings, check_schema_on_startup=False).openapi()
    paths = openapi["paths"]

    def requires_idempotency(method: str, path: str) -> bool:
        parameters = paths[path][method.lower()].get("parameters", [])
        return any(
            parameter.get("in") == "header"
            and parameter.get("name") == "Idempotency-Key"
            and parameter.get("required") is True
            for parameter in parameters
        )

    actual_required = {
        (method.upper(), path)
        for path, operations in paths.items()
        for method in operations
        if method.lower() in {"post", "put", "delete", "patch"}
        and requires_idempotency(method, path)
    }
    assert actual_required == {
        ("POST", "/admin/v1/drafts"),
        ("POST", "/admin/v1/drafts/{draft_id}/validate"),
        ("POST", "/admin/v1/drafts/{draft_id}/submit"),
        ("POST", "/admin/v1/drafts/{draft_id}/approve"),
        ("POST", "/admin/v1/drafts/{draft_id}/reject"),
        ("POST", "/admin/v1/drafts/{draft_id}/evidence"),
        ("DELETE", "/admin/v1/drafts/{draft_id}/evidence/{evidence_id}"),
        ("POST", "/admin/v1/environments/{environment}/promotions"),
        ("POST", "/admin/v1/promotions/{promotion_id}/platform-sync"),
        ("POST", "/admin/v1/rbac/principals/{actor_id}/roles"),
        ("DELETE", "/admin/v1/rbac/principals/{actor_id}/roles/{role}"),
        ("POST", "/admin/v1/rbac/principals/{actor_id}/activate"),
        ("POST", "/admin/v1/rbac/principals/{actor_id}/deactivate"),
    }
    assert not requires_idempotency("POST", "/admin/v1/authoring/projects")
    assert not requires_idempotency("PUT", "/admin/v1/authoring/projects/{project_id}/bundle")
    assert not requires_idempotency("POST", "/admin/v1/authoring/projects/{project_id}/revisions")
    assert not requires_idempotency("POST", "/admin/v1/promotions/{promotion_id}/reconcile")

    def required_body_fields(method: str, path: str) -> set[str]:
        schema = paths[path][method.lower()]["requestBody"]["content"]["application/json"]["schema"]
        component = schema["$ref"].rsplit("/", 1)[-1]
        return set(openapi["components"]["schemas"][component].get("required", []))

    for method, path in (
        (
            "PUT",
            "/admin/v1/authoring/projects/{project_id}/documents/{document_type}/{document_key}",
        ),
        (
            "DELETE",
            "/admin/v1/authoring/projects/{project_id}/documents/{document_type}/{document_key}",
        ),
        ("PUT", "/admin/v1/authoring/projects/{project_id}/bundle"),
    ):
        assert "expectedWorkspaceVersion" in required_body_fields(method, path)
    assert "expectedWorkspaceVersion" not in required_body_fields(
        "POST", "/admin/v1/authoring/projects/{project_id}/revisions"
    )

    text = API_CONTRACT.read_text(encoding="utf-8")
    for phrase in (
        "revision 재시도는 idempotent하지 않다",
        "expectedWorkspaceVersion CAS",
        "reconcile에는 `Idempotency-Key`가 없다",
        '"error":{"code"',
    ):
        assert phrase in text
