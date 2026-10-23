from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import sqlalchemy as sa

from app.api.auth import AdminPrincipal
from app.api.errors import AdminApiError
from app.clients.api_svc import ApiSvcClient
from app.db.repository import SqlAuthoringRepository
from app.domain.authoring import (
    AuthoringBundle,
    AuthoringDocument,
    AuthoringLedger,
    AuthoringProject,
    ChapterSlot,
    DocumentKey,
)
from app.services.authoring import AuthoringService

AUTHOR = AdminPrincipal(actor_id="author-1", roles=frozenset({"AUTHOR"}))
CHARACTER_UID = uuid.UUID("6db654b7-7f2f-4658-98a6-ff52af2dca57")
CHAPTER_UID = uuid.UUID("ecbb5d14-7ed0-4e84-bc87-a80c39442a61")
DOC_KEY = DocumentKey("character", "profile")
BODY = {"name": "나리", "tags": ["calm", "kind"]}


class FakeApiSvc:
    def __init__(self) -> None:
        self.ledger = AuthoringLedger(
            platform_character_id=42,
            character_uid=CHARACTER_UID,
            is_active=False,
            chat_ready=False,
            chapter_slots=(ChapterSlot(1, CHAPTER_UID, "CHAPTER", "INTRO", 30, "first-meeting"),),
        )

    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger:
        assert platform_character_id == 42
        return self.ledger


class FakeRepository:
    def __init__(self) -> None:
        self.projects: dict[str, AuthoringProject] = {}
        self.documents: dict[tuple[str, DocumentKey], AuthoringDocument] = {}
        self.bundle_calls = 0
        self.bundle_snapshot_calls = 0

    async def create_project(
        self,
        platform_character_id: int,
        ledger: AuthoringLedger,
        created_by: str,
        *,
        locale: str = "ko",
    ) -> AuthoringProject:
        project = AuthoringProject(
            id="project-1",
            platform_character_id=platform_character_id,
            character_uid=ledger.character_uid,
            state="ACTIVE",
            workspace_version=1,
            latest_revision_id=None,
            created_by=created_by,
            updated_by=created_by,
            ledger_snapshot=ledger,
            locale=locale,
        )
        self.projects[project.id] = project
        return project

    async def list_projects(self) -> list[AuthoringProject]:
        return list(self.projects.values())

    async def get_project(self, project_id: str) -> AuthoringProject | None:
        return self.projects.get(project_id)

    async def get_document(self, project_id: str, key: DocumentKey) -> AuthoringDocument | None:
        return self.documents.get((project_id, key))

    async def get_bundle_snapshot(self, project_id: str) -> AuthoringBundle | None:
        self.bundle_snapshot_calls += 1
        if project_id not in self.projects:
            return None
        project = self.projects[project_id]
        documents = tuple(doc for (owner, _), doc in self.documents.items() if owner == project_id)
        return AuthoringBundle(project_id, project.workspace_version, documents)

    async def put_document(
        self,
        project_id: str,
        key: DocumentKey,
        body: dict,
        body_sha256: str,
        expected_workspace_version: int,
        updated_by: str,
    ) -> int:
        project = self.projects.get(project_id)
        if project is None:
            raise AdminApiError("AUTHORING_PROJECT_NOT_FOUND", "프로젝트 없음", False, {}, 404)
        if project.workspace_version != expected_workspace_version:
            raise AdminApiError(
                "AUTHORING_VERSION_CONFLICT",
                "작성 버전이 일치하지 않습니다.",
                False,
                {
                    "expectedVersion": expected_workspace_version,
                    "currentVersion": project.workspace_version,
                },
                409,
            )
        version = project.workspace_version + 1
        self.projects[project_id] = replace(
            project, workspace_version=version, updated_by=updated_by
        )
        self.documents[(project_id, key)] = AuthoringDocument(project_id, key, body, body_sha256)
        return version

    async def delete_document(
        self,
        project_id: str,
        key: DocumentKey,
        expected_workspace_version: int,
        updated_by: str,
    ) -> int:
        project = self.projects[project_id]
        if project.workspace_version != expected_workspace_version:
            raise AssertionError("unexpected stale version")
        version = project.workspace_version + 1
        self.projects[project_id] = replace(
            project, workspace_version=version, updated_by=updated_by
        )
        self.documents.pop((project_id, key), None)
        return version

    async def put_bundle(
        self,
        project_id: str,
        documents: list[AuthoringDocument],
        expected_workspace_version: int,
        updated_by: str,
    ) -> int:
        self.bundle_calls += 1
        project = self.projects[project_id]
        assert project.workspace_version == expected_workspace_version
        version = project.workspace_version + 1
        self.projects[project_id] = replace(
            project, workspace_version=version, updated_by=updated_by
        )
        self.documents = {
            (owner, key): document
            for (owner, key), document in self.documents.items()
            if owner != project_id
        }
        self.documents.update({(project_id, doc.key): doc for doc in documents})
        return version


@pytest.fixture
def repository() -> FakeRepository:
    return FakeRepository()


@pytest.fixture
def service(repository: FakeRepository) -> AuthoringService:
    return AuthoringService(repository=repository, api_svc=FakeApiSvc())


@pytest.mark.asyncio
async def test_create_project_persists_authoritative_ledger_snapshot(
    service: AuthoringService, repository: FakeRepository
):
    project = await service.create_project(platform_character_id=42, actor=AUTHOR)

    assert project.character_uid == CHARACTER_UID
    assert project.ledger_snapshot == (await service.api_svc.get_authoring_ledger(42))
    assert repository.projects[project.id].ledger_snapshot == project.ledger_snapshot
    assert project.locale == "ko"


@pytest.mark.asyncio
async def test_create_project_carries_the_requested_content_locale(
    service: AuthoringService, repository: FakeRepository
):
    project = await service.create_project(platform_character_id=42, actor=AUTHOR, locale="ja")

    assert project.locale == "ja"
    assert repository.projects[project.id].locale == "ja"


@pytest.mark.asyncio
async def test_create_project_accepts_spanish(
    service: AuthoringService, repository: FakeRepository
):
    project = await service.create_project(platform_character_id=42, actor=AUTHOR, locale="es")

    assert project.locale == "es"
    assert repository.projects[project.id].locale == "es"


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["fr", "pt-BR", "KO"])
async def test_create_project_rejects_a_locale_chat_svc_cannot_publish(
    service: AuthoringService, repository: FakeRepository, locale: str
):
    with pytest.raises(AdminApiError) as exc_info:
        await service.create_project(platform_character_id=42, actor=AUTHOR, locale=locale)

    assert exc_info.value.code == "CONTENT_LOCALE_UNSUPPORTED"
    assert repository.projects == {}


@pytest.mark.asyncio
async def test_create_project_rejects_ledger_for_a_different_platform_character(
    repository: FakeRepository,
):
    api_svc = FakeApiSvc()
    api_svc.ledger = replace(api_svc.ledger, platform_character_id=43)
    service = AuthoringService(repository=repository, api_svc=api_svc)

    with pytest.raises(AdminApiError) as exc_info:
        await service.create_project(42, AUTHOR)

    assert exc_info.value.code == "PLATFORM_LEDGER_MISMATCH"
    assert repository.projects == {}


def test_ledger_snapshot_accepts_platform_nullable_slot_fields():
    ledger = AuthoringLedger.from_json(
        {
            "platformCharacterId": 42,
            "characterUid": str(CHARACTER_UID),
            "isActive": False,
            "chatReady": False,
            "chapterSlots": [
                {
                    "number": 4,
                    "chapterUid": str(CHAPTER_UID),
                    "mode": "FREE_CHAT",
                    "entryStage": "DATING",
                    "turnLimit": None,
                    "chapterSlug": None,
                }
            ],
        }
    )

    assert ledger.chapter_slots[0].turn_limit is None
    assert ledger.chapter_slots[0].chapter_slug is None


@pytest.mark.asyncio
async def test_api_svc_client_uses_bearer_token_and_complete_ledger_contract():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/admin/characters/42/authoring-ledger"
        assert request.headers["Authorization"] == "Bearer internal-token"
        return httpx.Response(
            200,
            json={
                "platformCharacterId": 42,
                "characterUid": str(CHARACTER_UID),
                "isActive": False,
                "chatReady": False,
                "chapterSlots": [
                    {
                        "number": 4,
                        "chapterUid": str(CHAPTER_UID),
                        "mode": "FREE_CHAT",
                        "entryStage": "DATING",
                        "turnLimit": None,
                        "chapterSlug": None,
                    }
                ],
            },
        )

    async with httpx.AsyncClient(
        base_url="http://api-svc.test", transport=httpx.MockTransport(handler)
    ) as client:
        ledger = await ApiSvcClient(
            "http://api-svc.test", "internal-token", client=client
        ).get_authoring_ledger(42)

    assert ledger.character_uid == CHARACTER_UID
    assert [slot.mode for slot in ledger.chapter_slots] == ["FREE_CHAT"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "expected_code"),
    [
        (httpx.Response(404), "PLATFORM_LEDGER_MISMATCH"),
        (httpx.Response(503), "ADMIN_DEPENDENCY_UNAVAILABLE"),
        (httpx.Response(200, content=b"not-json"), "ADMIN_DEPENDENCY_UNAVAILABLE"),
        (
            httpx.Response(
                302,
                json={
                    "platformCharacterId": 42,
                    "characterUid": str(CHARACTER_UID),
                    "isActive": False,
                    "chatReady": False,
                    "chapterSlots": [],
                },
            ),
            "ADMIN_DEPENDENCY_UNAVAILABLE",
        ),
    ],
)
async def test_api_svc_client_maps_upstream_failures_to_safe_errors(
    response: httpx.Response, expected_code: str
):
    transport = httpx.MockTransport(lambda _request: response)
    async with httpx.AsyncClient(base_url="http://api-svc.test", transport=transport) as client:
        with pytest.raises(AdminApiError) as exc_info:
            await ApiSvcClient(
                "http://api-svc.test", "internal-token", client=client
            ).get_authoring_ledger(42)

    assert exc_info.value.code == expected_code


@pytest.mark.asyncio
async def test_put_document_uses_canonical_utf8_digest_and_increments_once(
    service: AuthoringService,
):
    project = await service.create_project(42, AUTHOR)

    result = await service.put_document(project.id, DOC_KEY, BODY, 1, AUTHOR)

    canonical = json.dumps(BODY, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert result.workspace_version == 2
    assert result.body_sha256 == hashlib.sha256(canonical.encode()).hexdigest()


@pytest.mark.asyncio
async def test_put_document_rejects_stale_workspace_version(service: AuthoringService):
    project = await service.create_project(42, AUTHOR)
    await service.put_document(project.id, DOC_KEY, BODY, 1, AUTHOR)

    with pytest.raises(AdminApiError) as exc_info:
        await service.put_document(project.id, DOC_KEY, {"name": "라희"}, 1, AUTHOR)

    assert exc_info.value.code == "AUTHORING_VERSION_CONFLICT"
    assert dict(exc_info.value.details) == {"expectedVersion": 1, "currentVersion": 2}


@pytest.mark.asyncio
async def test_authoring_preserves_hindi_text_and_locale_revision(
    service: AuthoringService, repository: FakeRepository
):
    project = await service.create_project(42, AUTHOR)
    key = DocumentKey("PERSONA", "character")
    body = {
        "revision": "persona-nari-hi-r1",
        "displayName": "नारी",
        "expression": {"voice": ["शांत और स्वाभाविक बातचीत"]},
    }
    result = await service.put_document(project.id, key, body, 1, AUTHOR)
    saved = repository.documents[(project.id, key)]
    assert saved.body == body
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert result.body_sha256 == hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@pytest.mark.asyncio
async def test_bundle_rejects_duplicate_keys_before_repository_write(
    service: AuthoringService, repository: FakeRepository
):
    project = await service.create_project(42, AUTHOR)
    documents = [(DOC_KEY, BODY), (DOC_KEY, {"name": "duplicate"})]

    with pytest.raises(AdminApiError) as exc_info:
        await service.put_bundle(project.id, documents, 1, AUTHOR)

    assert exc_info.value.code == "AUTHORING_DOCUMENT_INVALID"
    assert repository.bundle_calls == 0


@pytest.mark.asyncio
async def test_public_mutation_cannot_overwrite_authoritative_ledger_snapshot(
    service: AuthoringService,
):
    project = await service.create_project(42, AUTHOR)

    with pytest.raises(AdminApiError) as exc_info:
        await service.put_document(
            project.id,
            DocumentKey("PLATFORM_LEDGER", "authoritative"),
            {"characterUid": str(uuid.uuid4())},
            1,
            AUTHOR,
        )

    assert exc_info.value.code == "AUTHORING_DOCUMENT_INVALID"


@pytest.mark.asyncio
async def test_bundle_replaces_documents_and_increments_workspace_once(
    service: AuthoringService, repository: FakeRepository
):
    project = await service.create_project(42, AUTHOR)
    await service.put_document(project.id, DOC_KEY, BODY, 1, AUTHOR)
    chapter_key = DocumentKey("chapter", str(CHAPTER_UID))

    result = await service.put_bundle(
        project.id,
        [(chapter_key, {"title": "첫 만남"}), (DocumentKey("quest", "main"), {"v": 4})],
        2,
        AUTHOR,
    )
    bundle = await service.get_bundle(project.id)

    assert result.workspace_version == 3
    assert [document.key for document in bundle.documents] == [
        chapter_key,
        DocumentKey("quest", "main"),
    ]
    assert repository.bundle_snapshot_calls == 1


@pytest.mark.asyncio
async def test_bundle_read_uses_one_locked_repository_snapshot():
    project_result = Mock()
    project_result.mappings.return_value.first.return_value = {
        "id": "project-1",
        "workspace_version": 7,
    }
    documents_result = Mock()
    documents_result.mappings.return_value = [
        {
            "project_id": "project-1",
            "document_type": "character",
            "document_key": "profile",
            "body": BODY,
            "body_sha256": "a" * 64,
        }
    ]
    connection = Mock()
    connection.execute = AsyncMock(side_effect=[project_result, documents_result])
    transaction = AsyncMock()
    transaction.__aenter__.return_value = connection
    engine = Mock()
    engine.begin.return_value = transaction
    repository = SqlAuthoringRepository(engine)

    bundle = await repository.get_bundle_snapshot("project-1")

    assert bundle is not None
    assert bundle.workspace_version == 7
    assert [document.key for document in bundle.documents] == [DOC_KEY]
    project_statement = connection.execute.await_args_list[0].args[0]
    assert "FOR SHARE" in str(project_statement.compile(dialect=sa.dialects.postgresql.dialect()))
    engine.begin.assert_called_once_with()


@pytest.mark.asyncio
async def test_uid_uniqueness_conflict_maps_to_platform_ledger_mismatch():
    insert_result = Mock()
    insert_result.mappings.return_value.first.return_value = None
    platform_result = Mock()
    platform_result.mappings.return_value.first.return_value = None
    uid_result = Mock()
    uid_result.first.return_value = {
        "id": "project-existing",
        "platform_character_id": 99,
        "character_uid": CHARACTER_UID,
    }
    connection = Mock()
    connection.execute = AsyncMock(side_effect=[insert_result, platform_result, uid_result])
    transaction = AsyncMock()
    transaction.__aenter__.return_value = connection
    engine = Mock()
    engine.begin.return_value = transaction
    repository = SqlAuthoringRepository(engine)

    with pytest.raises(AdminApiError) as exc_info:
        await repository.create_project(42, FakeApiSvc().ledger, AUTHOR.actor_id)

    assert exc_info.value.code == "PLATFORM_LEDGER_MISMATCH"


@pytest.mark.asyncio
async def test_concurrent_same_platform_and_uid_creation_returns_existing_project():
    ledger = FakeApiSvc().ledger
    insert_result = Mock()
    insert_result.mappings.return_value.first.return_value = None
    platform_result = Mock()
    platform_result.mappings.return_value.first.return_value = {
        "id": "project-existing",
        "platform_character_id": 42,
        "character_uid": CHARACTER_UID,
        "state": "ACTIVE",
        "workspace_version": 1,
        "latest_revision_id": None,
        "created_by": "author-1",
        "updated_by": "author-1",
        "locale": "ko",
    }
    connection = Mock()
    connection.execute = AsyncMock(side_effect=[insert_result, platform_result])
    connection.scalar = AsyncMock(return_value=ledger.to_json())
    transaction = AsyncMock()
    transaction.__aenter__.return_value = connection
    engine = Mock()
    engine.begin.return_value = transaction
    repository = SqlAuthoringRepository(engine)

    project = await repository.create_project(42, ledger, AUTHOR.actor_id)

    assert project.id == "project-existing"
    assert project.ledger_snapshot == ledger
    assert connection.execute.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["read", "write"])
async def test_service_maps_unexpected_persistence_failures_without_leaking_cause(method: str):
    class FailingRepository(FakeRepository):
        async def get_project(self, project_id: str):
            raise RuntimeError("postgresql://secret@db/internal")

        async def put_document(self, *args, **kwargs):
            raise RuntimeError("postgresql://secret@db/internal")

    service = AuthoringService(FailingRepository(), FakeApiSvc())

    with pytest.raises(AdminApiError) as exc_info:
        if method == "read":
            await service.get_project("project-1")
        else:
            await service.put_document("project-1", DOC_KEY, BODY, 1, AUTHOR)

    assert exc_info.value.code == "ADMIN_DEPENDENCY_UNAVAILABLE"
    assert exc_info.value.__cause__ is None


@pytest.mark.asyncio
async def test_repository_maps_sqlalchemy_failure_without_swallowing_domain_errors():
    engine = Mock()
    engine.connect.side_effect = sa.exc.OperationalError(
        "SELECT secret", {}, RuntimeError("driver failure")
    )
    repository = SqlAuthoringRepository(engine)

    with pytest.raises(AdminApiError) as exc_info:
        await repository.get_project("project-1")

    assert exc_info.value.code == "ADMIN_DEPENDENCY_UNAVAILABLE"
    assert exc_info.value.__cause__ is None


@pytest.mark.asyncio
async def test_repository_error_boundary_preserves_cas_conflict():
    update_result = Mock()
    update_result.scalar_one_or_none.return_value = None
    connection = Mock()
    connection.execute = AsyncMock(return_value=update_result)
    connection.scalar = AsyncMock(return_value=2)
    transaction = AsyncMock()
    transaction.__aenter__.return_value = connection
    engine = Mock()
    engine.begin.return_value = transaction
    repository = SqlAuthoringRepository(engine)

    with pytest.raises(AdminApiError) as exc_info:
        await repository.delete_document("project-1", DOC_KEY, 1, AUTHOR.actor_id)

    assert exc_info.value.code == "AUTHORING_VERSION_CONFLICT"
    assert dict(exc_info.value.details) == {"expectedVersion": 1, "currentVersion": 2}


@pytest.mark.asyncio
async def test_sql_bundle_uses_one_transaction_and_one_compare_and_swap():
    update_result = Mock()
    update_result.scalar_one_or_none.return_value = 2
    connection = Mock()
    connection.execute = AsyncMock(side_effect=[update_result, Mock(), Mock(), Mock()])
    transaction = AsyncMock()
    transaction.__aenter__.return_value = connection
    engine = Mock()
    engine.begin.return_value = transaction
    repository = SqlAuthoringRepository(engine)
    document = AuthoringDocument("project-1", DOC_KEY, BODY, "a" * 64)

    version = await repository.put_bundle("project-1", [document], 1, AUTHOR.actor_id)

    statements = [call.args[0] for call in connection.execute.await_args_list]
    assert version == 2
    assert sum(isinstance(statement, sa.sql.dml.Update) for statement in statements) == 1
    assert sum(isinstance(statement, sa.sql.dml.Delete) for statement in statements) == 1
    assert sum(isinstance(statement, sa.sql.dml.Insert) for statement in statements) == 2
    engine.begin.assert_called_once_with()
