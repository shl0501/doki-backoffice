from __future__ import annotations

import uuid
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.api.routes.authoring import (
    authenticated_principal,
    get_authoring_service,
    get_revision_service,
    require_author,
)
from app.config import Settings
from app.domain.authoring import (
    AuthoringBundle,
    AuthoringDocument,
    AuthoringLedger,
    AuthoringProject,
    ChapterSlot,
    DocumentKey,
    WorkspaceMutation,
)
from app.main import create_app
from app.services.authoring import AuthoringService
from app.services.revisions import (
    AuthoringRevision,
    ChangeScope,
    ChangeType,
    DocumentDigestDiff,
    RevisionDiff,
    RevisionDocument,
)

CHARACTER_UID = uuid.UUID("6db654b7-7f2f-4658-98a6-ff52af2dca57")
CHAPTER_UID = uuid.UUID("ecbb5d14-7ed0-4e84-bc87-a80c39442a61")
LEDGER = AuthoringLedger(
    42,
    CHARACTER_UID,
    False,
    False,
    (ChapterSlot(1, CHAPTER_UID, "CHAPTER", "INTRO", 30, "first-meeting"),),
)
PROJECT = AuthoringProject(
    "project-1", 42, CHARACTER_UID, "ACTIVE", 1, None, "author-1", "author-1", LEDGER
)
DOCUMENT = AuthoringDocument(
    "project-1", DocumentKey("character", "profile"), {"name": "나리"}, "a" * 64
)
REVISION_DOCUMENT = RevisionDocument(
    DocumentKey("PERSONA", "character"), {"name": "나리"}, "b" * 64
)
REVISION = AuthoringRevision(
    id="revision-1",
    project_id="project-1",
    revision_number=1,
    previous_revision_id=None,
    change_type=ChangeType.INITIAL_CHARACTER,
    target_key=None,
    snapshot_digest="c" * 64,
    validation_state="PENDING",
    validation_report=None,
    created_by="author-1",
    documents=(REVISION_DOCUMENT,),
    scope=ChangeScope(ChangeType.INITIAL_CHARACTER, True, (CHAPTER_UID,), True),
)


class FakeService:
    async def create_project(self, platform_character_id, actor, locale="ko"):
        assert platform_character_id == 42
        self.created_locale = locale
        return replace(PROJECT, locale=locale)

    async def list_projects(self):
        return [PROJECT]

    async def get_project(self, project_id):
        assert project_id == "project-1"
        return PROJECT

    async def get_document(self, project_id, key):
        return DOCUMENT

    async def put_document(self, project_id, key, body, expected_workspace_version, actor):
        return WorkspaceMutation(project_id, 2, "b" * 64)

    async def delete_document(self, project_id, key, expected_workspace_version, actor):
        return WorkspaceMutation(project_id, 2, None)

    async def get_bundle(self, project_id):
        return AuthoringBundle(project_id, 1, (DOCUMENT,))

    async def put_bundle(self, project_id, documents, expected_workspace_version, actor):
        return WorkspaceMutation(project_id, 2, None)

    async def create_revision(self, project_id, intent, target_key, actor):
        assert project_id == "project-1"
        assert intent is ChangeType.INITIAL_CHARACTER
        assert target_key is None
        assert actor.actor_id == "author-1"
        return REVISION

    async def get_revision(self, revision_id):
        assert revision_id == "revision-1"
        return REVISION

    async def diff_revision(self, revision_id):
        assert revision_id == "revision-1"
        return RevisionDiff(
            previous_revision_id=None,
            added=(REVISION_DOCUMENT.key,),
            changed=(),
            removed=(),
            scope=REVISION.scope,
            digest_changes=(
                DocumentDigestDiff(REVISION_DOCUMENT.key, None, REVISION_DOCUMENT.body_sha256),
            ),
        )


@pytest.fixture
def settings() -> Settings:
    return Settings(
        admin_database_url="postgresql+asyncpg://rqc_admin:password@localhost/rqc",
        content_database_url="postgresql+asyncpg://rqc_content:password@localhost/rqc",
        content_environment="staging",
        api_svc_base_url="http://api-svc:8000",
        api_svc_admin_token="internal-token",
        debug=True,
    )


@pytest.fixture
def app(settings: Settings):
    app = create_app(settings=settings, check_schema_on_startup=False)
    app.dependency_overrides[get_authoring_service] = lambda: FakeService()
    app.dependency_overrides[get_revision_service] = lambda: FakeService()
    app.dependency_overrides[require_author] = lambda: AdminPrincipal(
        "author-1", frozenset({"AUTHOR"})
    )
    return app


@pytest.mark.asyncio
async def test_authoring_contract_registers_project_and_immutable_revision_routes(app):
    routes = {
        (method.upper(), path)
        for path, operation in app.openapi()["paths"].items()
        for method in operation
        if path.startswith("/admin/v1/authoring")
    }
    assert routes == {
        ("POST", "/admin/v1/authoring/projects"),
        ("GET", "/admin/v1/authoring/projects"),
        ("GET", "/admin/v1/authoring/projects/{project_id}"),
        (
            "GET",
            "/admin/v1/authoring/projects/{project_id}/documents/{document_type}/{document_key}",
        ),
        (
            "PUT",
            "/admin/v1/authoring/projects/{project_id}/documents/{document_type}/{document_key}",
        ),
        (
            "DELETE",
            "/admin/v1/authoring/projects/{project_id}/documents/{document_type}/{document_key}",
        ),
        ("GET", "/admin/v1/authoring/projects/{project_id}/bundle"),
        ("PUT", "/admin/v1/authoring/projects/{project_id}/bundle"),
        ("POST", "/admin/v1/authoring/projects/{project_id}/revisions"),
        ("GET", "/admin/v1/authoring/revisions/{revision_id}"),
        ("GET", "/admin/v1/authoring/revisions/{revision_id}/diff"),
    }


@pytest.mark.asyncio
async def test_create_project_response_exposes_server_issued_uids(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/authoring/projects", json={"platformCharacterId": 42}
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["characterUid"] == str(CHARACTER_UID)
    assert payload["locale"] == "ko"
    assert payload["ledgerSnapshot"]["chapterSlots"][0]["chapterUid"] == str(CHAPTER_UID)


@pytest.mark.asyncio
async def test_create_project_opens_a_project_per_content_locale(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/authoring/projects", json={"platformCharacterId": 42, "locale": "ja"}
        )

    assert response.status_code == 201
    assert response.json()["locale"] == "ja"


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["JA", "japanese", "", 3])
async def test_create_project_rejects_a_malformed_locale(app, locale: object):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/authoring/projects", json={"platformCharacterId": 42, "locale": locale}
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "ADMIN_INPUT_INVALID"


@pytest.mark.asyncio
async def test_create_project_rejects_caller_supplied_uid(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/admin/v1/authoring/projects",
            json={"platformCharacterId": 42, "characterUid": str(uuid.uuid4())},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "ADMIN_INPUT_INVALID"


@pytest.mark.asyncio
async def test_document_and_bundle_mutations_return_one_new_workspace_version(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        document = await client.put(
            "/admin/v1/authoring/projects/project-1/documents/character/profile",
            json={"body": {"name": "나리"}, "expectedWorkspaceVersion": 1},
        )
        bundle = await client.put(
            "/admin/v1/authoring/projects/project-1/bundle",
            json={
                "expectedWorkspaceVersion": 1,
                "documents": [{"documentType": "character", "documentKey": "profile", "body": {}}],
            },
        )

    assert document.json()["workspaceVersion"] == 2
    assert document.json()["bodySha256"] == "b" * 64
    assert bundle.json() == {
        "projectId": "project-1",
        "workspaceVersion": 2,
        "bodySha256": None,
    }


@pytest.mark.asyncio
async def test_authoring_service_forwards_modifier_to_every_workspace_mutation():
    repository = SimpleNamespace(
        put_document=AsyncMock(return_value=2),
        delete_document=AsyncMock(return_value=3),
        put_bundle=AsyncMock(return_value=4),
    )
    service = AuthoringService(repository, SimpleNamespace())
    actor = AdminPrincipal("modifier-1", frozenset({"AUTHOR"}))
    key = DocumentKey("PERSONA", "character")

    await service.put_document("project-1", key, {"name": "나리"}, 1, actor)
    await service.delete_document("project-1", key, 2, actor)
    await service.put_bundle("project-1", [(key, {"name": "나리"})], 3, actor)

    assert repository.put_document.await_args.args[-1] == "modifier-1"
    assert repository.delete_document.await_args.args[-1] == "modifier-1"
    assert repository.put_bundle.await_args.args[-1] == "modifier-1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        (
            "PUT",
            "/admin/v1/authoring/projects/project-1/documents/character/profile",
            {"body": {}, "expectedWorkspaceVersion": 2_147_483_648},
        ),
        (
            "DELETE",
            "/admin/v1/authoring/projects/project-1/documents/character/profile",
            {"expectedWorkspaceVersion": 2_147_483_648},
        ),
        (
            "PUT",
            "/admin/v1/authoring/projects/project-1/bundle",
            {"documents": [], "expectedWorkspaceVersion": 2_147_483_648},
        ),
    ],
)
async def test_mutations_reject_workspace_versions_above_postgres_integer_limit(
    app, method: str, path: str, payload: dict
):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(method, path, json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "ADMIN_INPUT_INVALID"


@pytest.mark.asyncio
async def test_author_role_is_required_by_the_real_dependency(settings: Settings):
    app = create_app(settings=settings, check_schema_on_startup=False)
    app.dependency_overrides[get_authoring_service] = lambda: FakeService()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/admin/v1/authoring/projects")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "ADMIN_AUTHENTICATION_FAILED"


@pytest.mark.asyncio
async def test_owner_role_does_not_implicitly_grant_authoring_access(settings: Settings):
    app = create_app(settings=settings, check_schema_on_startup=False)
    app.dependency_overrides[get_authoring_service] = lambda: FakeService()
    app.dependency_overrides[authenticated_principal] = lambda: AdminPrincipal(
        "owner-1", frozenset({"OWNER"})
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/admin/v1/authoring/projects")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ADMIN_FORBIDDEN"


@pytest.mark.asyncio
async def test_real_dependency_uses_inbound_secret_and_active_author_role(settings: Settings):
    app = create_app(settings=settings, check_schema_on_startup=False)
    app.dependency_overrides[get_authoring_service] = lambda: FakeService()
    connection = Mock()
    connection.execute = AsyncMock()
    result = Mock()
    connection.execute.return_value = result
    result.mappings.return_value.first.return_value = {
        "actor_id": "author-1",
        "status": "ACTIVE",
        "roles": ["AUTHOR"],
    }
    context = AsyncMock()
    context.__aenter__.return_value = connection
    admin_engine = Mock()
    admin_engine.connect.return_value = context
    app.state.database_engines = SimpleNamespace(admin=admin_engine)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            "/admin/v1/authoring/projects",
            headers={
                "Authorization": f"Bearer {settings.jwt_secret}",
                "X-Admin-Actor-Id": "author-1",
            },
        )

    assert response.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected_status", "expected_code"),
    [
        (
            AdminApiError("AUTHORING_PROJECT_NOT_FOUND", "프로젝트 없음", False, {}, 404),
            404,
            "AUTHORING_PROJECT_NOT_FOUND",
        ),
        (
            AdminApiError(
                "AUTHORING_VERSION_CONFLICT",
                "작성 버전이 일치하지 않습니다.",
                False,
                {"expectedVersion": 1, "currentVersion": 2},
                409,
            ),
            409,
            "AUTHORING_VERSION_CONFLICT",
        ),
        (
            AdminApiError(
                "AUTHORING_DOCUMENT_INVALID",
                "작성 문서가 올바르지 않습니다.",
                False,
                {"document": "character", "field": "body"},
                422,
            ),
            422,
            "AUTHORING_DOCUMENT_INVALID",
        ),
    ],
)
async def test_authoring_routes_preserve_stable_404_409_and_422_codes(
    app, error: AdminApiError, expected_status: int, expected_code: str
):
    class ErrorService(FakeService):
        async def get_project(self, project_id):
            raise error

    app.dependency_overrides[get_authoring_service] = lambda: ErrorService()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/admin/v1/authoring/projects/project-1")

    assert response.status_code == expected_status
    assert response.json()["error"]["code"] == expected_code


@pytest.mark.asyncio
async def test_revision_create_and_get_return_digest_scope_without_document_bodies(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post(
            "/admin/v1/authoring/projects/project-1/revisions",
            json={"changeType": "INITIAL_CHARACTER", "targetKey": None},
        )
        fetched = await client.get("/admin/v1/authoring/revisions/revision-1")

    assert created.status_code == 201
    assert fetched.status_code == 200
    assert created.json() == fetched.json()
    payload = created.json()
    assert payload["snapshotDigest"] == "c" * 64
    assert payload["scope"] == {
        "kind": "INITIAL_CHARACTER",
        "characterChanged": True,
        "chapterUids": [str(CHAPTER_UID)],
        "questChanged": True,
    }
    assert payload["documents"] == [
        {
            "documentType": "PERSONA",
            "documentKey": "character",
            "bodySha256": "b" * 64,
        }
    ]
    assert "body" not in payload["documents"][0]


@pytest.mark.asyncio
async def test_revision_diff_returns_keys_and_hashes_without_document_bodies(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/admin/v1/authoring/revisions/revision-1/diff")

    assert response.status_code == 200
    assert response.json() == {
        "previousRevisionId": None,
        "added": [{"documentType": "PERSONA", "documentKey": "character"}],
        "changed": [],
        "removed": [],
        "scope": {
            "kind": "INITIAL_CHARACTER",
            "characterChanged": True,
            "chapterUids": [str(CHAPTER_UID)],
            "questChanged": True,
        },
        "changes": [
            {
                "documentType": "PERSONA",
                "documentKey": "character",
                "beforeSha256": None,
                "afterSha256": "b" * 64,
            }
        ],
    }
