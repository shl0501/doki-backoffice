from __future__ import annotations

import copy
import hashlib
import json
import uuid
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest
import sqlalchemy as sa

from app.api.auth import AdminPrincipal
from app.api.schemas.authoring import AuthoringRevisionResponse
from app.db.repository import SqlAuthoringRepository
from app.domain.authoring import (
    AuthoringDocument,
    AuthoringDocumentInvalid,
    AuthoringLedger,
    AuthoringProject,
    AuthoringRevisionNotFound,
    ChapterSlot,
    DocumentKey,
    PlatformLedgerMismatch,
)
from app.services.revisions import (
    AuthoringNoChanges,
    AuthoringRevision,
    ChangeScope,
    ChangeType,
    CharacterPackInvalid,
    RevisionDocument,
    RevisionService,
    build_revision,
    calculate_diff,
    calculate_scope,
)
from app.services.validation import EvidenceRequirement, required_evidence, validate_snapshot
from tests.test_pack_validation import CHAPTER_UIDS as VALID_CHAPTER_UIDS
from tests.test_pack_validation import CHARACTER_UID as VALID_CHARACTER_UID
from tests.test_pack_validation import documents_for_layout
from tests.test_pack_validation import ledger as valid_ledger
from tests.test_pack_validation import revision_documents as valid_revision_documents

AUTHOR = AdminPrincipal("author-1", frozenset({"AUTHOR"}))
CHARACTER_UID = uuid.UUID("6db654b7-7f2f-4658-98a6-ff52af2dca57")
CHAPTER_UID = uuid.UUID("ecbb5d14-7ed0-4e84-bc87-a80c39442a61")
SECOND_CHAPTER_UID = uuid.UUID("77075fba-090f-4598-8682-f8f9bb50dcdb")


class FakeApiSvc:
    def __init__(self) -> None:
        self.ledger = AuthoringLedger(
            42,
            CHARACTER_UID,
            False,
            False,
            (ChapterSlot(1, CHAPTER_UID, "CHAPTER", "INTRO", 30, "first"),),
        )

    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger:
        assert platform_character_id == 42
        return self.ledger


class FakeRepository:
    def __init__(self, documents: tuple[AuthoringDocument, ...]) -> None:
        ledger = AuthoringLedger(
            42,
            CHARACTER_UID,
            False,
            False,
            (ChapterSlot(1, CHAPTER_UID, "CHAPTER", "INTRO", 30, "first"),),
        )
        self.project = AuthoringProject(
            "project-1", 42, CHARACTER_UID, "ACTIVE", 1, None, "author-1", "author-1", ledger
        )
        self.documents = documents
        self.revisions = {}
        self.approved_revision_id = None

    async def get_project(self, project_id: str):
        return self.project if project_id == self.project.id else None

    async def create_revision(self, project_id, intent, target_key, ledger, created_by):
        from app.services.revisions import build_revision

        previous = (
            self.revisions[self.approved_revision_id]
            if self.approved_revision_id is not None
            else None
        )
        revision = build_revision(
            project=self.project,
            documents=self.documents,
            previous_revision=previous,
            intent=intent,
            target_key=target_key,
            ledger=ledger,
            created_by=created_by,
            revision_number=len(self.revisions) + 1,
            revision_id=f"revision-{len(self.revisions) + 1}",
        )
        self.revisions[revision.id] = revision
        self.project = replace(self.project, latest_revision_id=revision.id)
        return revision

    async def get_revision(self, revision_id: str):
        return self.revisions.get(revision_id)


def document(document_type: str, document_key: str, digest: str) -> AuthoringDocument:
    return AuthoringDocument(
        "project-1",
        DocumentKey(document_type, document_key),
        {"value": digest},
        digest * 64,
    )


def expected_body_digest(value: str) -> str:
    canonical = json.dumps(
        {"value": value}, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def revision_document(item: RevisionDocument, body: dict) -> RevisionDocument:
    canonical = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return RevisionDocument(
        item.key,
        body,
        hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    )


def workspace_documents(
    documents: tuple[RevisionDocument, ...] | list[RevisionDocument],
) -> tuple[AuthoringDocument, ...]:
    return tuple(
        AuthoringDocument("project-1", item.key, item.body, item.body_sha256) for item in documents
    )


def valid_project() -> AuthoringProject:
    authoritative = valid_ledger()
    return AuthoringProject(
        "project-1",
        authoritative.platform_character_id,
        VALID_CHARACTER_UID,
        "ACTIVE",
        1,
        None,
        AUTHOR.actor_id,
        AUTHOR.actor_id,
        authoritative,
    )


def valid_initial_revision(*, revision_id: str = "revision-valid-base") -> AuthoringRevision:
    authoritative = valid_ledger()
    return build_revision(
        project=valid_project(),
        documents=workspace_documents(valid_revision_documents()),
        previous_revision=None,
        intent=ChangeType.INITIAL_CHARACTER,
        target_key=None,
        ledger=authoritative,
        created_by=AUTHOR.actor_id,
        revision_number=1,
        revision_id=revision_id,
    )


def multi_chapter_generation_documents(
    initial: AuthoringRevision,
    chapter_uids: tuple[uuid.UUID, ...],
) -> tuple[RevisionDocument, ...]:
    documents = []
    target_keys = {str(value) for value in chapter_uids}
    for item in initial.documents:
        body = copy.deepcopy(item.body)
        raw_uid = item.key.document_key.partition(":")[0]
        if raw_uid not in target_keys:
            documents.append(revision_document(item, body))
            continue
        index = VALID_CHAPTER_UIDS.index(uuid.UUID(raw_uid)) + 1
        bundle_revision = f"bundle-{index}-r2"
        model_revision = f"model-dialogue-{index}-r2"
        if item.key.document_type == "CHAPTER_DEFINITION":
            body["splitPromptBundleRevision"] = bundle_revision
        elif item.key.document_type == "SPLIT_PROMPT_BUNDLE":
            body["splitPromptBundleRevision"] = bundle_revision
            body["dialogue"]["modelConfigRevision"] = model_revision
        elif item.key.document_type == "GENERATION_PROFILE":
            body["promptRoles"]["dialogue"]["modelConfigRevision"] = model_revision
            body["modelConfigs"]["dialogue"]["configVersion"] = model_revision
        documents.append(revision_document(item, body))
    return tuple(documents)


def complete_documents() -> tuple[AuthoringDocument, ...]:
    return complete_documents_for(CHAPTER_UID)


def complete_documents_for(*chapter_uids: uuid.UUID) -> tuple[AuthoringDocument, ...]:
    return (
        document("PERSONA", "character", "a"),
        document("QUEST", "main", "b"),
        *(
            item
            for index, chapter_uid in enumerate(chapter_uids)
            for item in (
                document("CHAPTER_DEFINITION", str(chapter_uid), f"definition-{index}"),
                document("RELATIONSHIP_PROFILE", str(chapter_uid), f"profile-{index}"),
                document("CHAPTER_ASSET", f"{chapter_uid}:background", f"asset-{index}"),
            )
        ),
    )


async def load_persisted_revision(
    revision: AuthoringRevision, previous: AuthoringRevision | None = None
) -> AuthoringRevision:
    row_result = Mock()
    row_result.mappings.return_value.first.return_value = {
        "id": revision.id,
        "project_id": revision.project_id,
        "revision_number": revision.revision_number,
        "previous_revision_id": revision.previous_revision_id,
        "change_type": revision.change_type.value,
        "target_key": revision.target_key,
        "snapshot_digest": revision.snapshot_digest,
        "validation_state": revision.validation_state,
        "validation_report": revision.validation_report,
        "created_by": revision.created_by,
    }

    def document_result(owner: AuthoringRevision) -> Mock:
        result = Mock()
        result.mappings.return_value = [
            {
                "document_type": item.key.document_type,
                "document_key": item.key.document_key,
                "body": item.body,
                "body_sha256": item.body_sha256,
            }
            for item in owner.documents
        ]
        return result

    side_effects = [row_result, document_result(revision)]
    if previous is not None:
        side_effects.append(document_result(previous))
    connection = Mock()
    connection.execute = AsyncMock(side_effect=side_effects)
    context = AsyncMock()
    context.__aenter__.return_value = connection
    engine = Mock()
    engine.connect.return_value = context
    loaded = await SqlAuthoringRepository(engine).get_revision(revision.id)
    assert loaded is not None
    return loaded


@pytest.mark.asyncio
async def test_initial_revision_requires_full_pack():
    repository = FakeRepository((document("PERSONA", "character", "a"),))
    service = RevisionService(repository, FakeApiSvc())

    with pytest.raises(CharacterPackInvalid):
        await service.create_revision(
            repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
        )


@pytest.mark.asyncio
async def test_chapter_revision_rejects_unscoped_change():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    repository.documents = (
        document("PERSONA", "character", "f"),
        document("QUEST", "main", "b"),
        document("CHAPTER_DEFINITION", str(CHAPTER_UID), "g"),
        document("RELATIONSHIP_PROFILE", str(CHAPTER_UID), "d"),
        document("CHAPTER_ASSET", f"{CHAPTER_UID}:cafe", "e"),
    )

    with pytest.raises(AuthoringDocumentInvalid):
        await service.create_revision(
            repository.project.id,
            ChangeType.CHAPTER_REVISION,
            str(CHAPTER_UID),
            AUTHOR,
        )


@pytest.mark.asyncio
async def test_unchanged_workspace_has_no_revision():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id

    with pytest.raises(AuthoringNoChanges):
        await service.create_revision(
            repository.project.id, ChangeType.CHARACTER_REVISION, None, AUTHOR
        )


@pytest.mark.asyncio
async def test_revision_creation_refreshes_ledger_and_requires_new_slots():
    repository = FakeRepository(complete_documents())
    api_svc = FakeApiSvc()
    api_svc.ledger = replace(
        api_svc.ledger,
        chapter_slots=(
            *api_svc.ledger.chapter_slots,
            ChapterSlot(2, SECOND_CHAPTER_UID, "FREE_CHAT", "DATING", None, "second"),
        ),
    )
    service = RevisionService(repository, api_svc)

    with pytest.raises(CharacterPackInvalid):
        await service.create_revision(
            repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
        )


@pytest.mark.asyncio
async def test_revision_rejects_duplicate_uids_in_refreshed_platform_ledger():
    repository = FakeRepository(complete_documents())
    api_svc = FakeApiSvc()
    api_svc.ledger = replace(
        api_svc.ledger,
        chapter_slots=(
            *api_svc.ledger.chapter_slots,
            ChapterSlot(2, CHAPTER_UID, "FREE_CHAT", "DATING", None, "duplicate"),
        ),
    )
    service = RevisionService(repository, api_svc)

    with pytest.raises(PlatformLedgerMismatch):
        await service.create_revision(
            repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
        )


@pytest.mark.parametrize(
    "chapter_slots",
    [
        (),
        (ChapterSlot(2, VALID_CHAPTER_UIDS[0], "CHAPTER", "STRANGER", 30, None),),
        (ChapterSlot(1, VALID_CHAPTER_UIDS[0], "FREE_CHAT", "STRANGER", 30, None),),
    ],
)
def test_build_revision_rejects_non_catalog_or_mode_budget_ledger_shapes(chapter_slots):
    authoritative = replace(valid_ledger(), chapter_slots=chapter_slots)
    documents = (
        valid_revision_documents()
        if not chapter_slots
        else documents_for_layout(((chapter_slots[0], None),))
    )

    with pytest.raises(PlatformLedgerMismatch):
        build_revision(
            project=valid_project(),
            documents=workspace_documents(documents),
            previous_revision=None,
            intent=ChangeType.INITIAL_CHARACTER,
            target_key=None,
            ledger=authoritative,
            created_by=AUTHOR.actor_id,
            revision_number=1,
            revision_id="revision-invalid-ledger",
        )


def test_build_revision_accepts_variable_interleaved_catalog_shape():
    slots_and_targets = (
        (
            ChapterSlot(1, VALID_CHAPTER_UIDS[0], "FREE_CHAT", "STRANGER", None, None),
            "DATING",
        ),
        (
            ChapterSlot(2, VALID_CHAPTER_UIDS[1], "CHAPTER", "DATING", 30, None),
            None,
        ),
    )
    authoritative = replace(
        valid_ledger(), chapter_slots=tuple(slot for slot, _target in slots_and_targets)
    )

    candidate = build_revision(
        project=valid_project(),
        documents=workspace_documents(documents_for_layout(slots_and_targets)),
        previous_revision=None,
        intent=ChangeType.INITIAL_CHARACTER,
        target_key=None,
        ledger=authoritative,
        created_by=AUTHOR.actor_id,
        revision_number=1,
        revision_id="revision-flexible-ledger",
    )

    assert candidate.scope.chapter_uids == tuple(sorted(VALID_CHAPTER_UIDS[:2], key=str))


@pytest.mark.asyncio
async def test_character_revision_matches_persona_only_change():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    repository.documents = (
        document("PERSONA", "character", "f"),
        *complete_documents()[1:],
    )

    revision = await service.create_revision(
        repository.project.id, ChangeType.CHARACTER_REVISION, None, AUTHOR
    )

    assert revision.previous_revision_id == initial.id
    assert revision.scope.character_changed is True
    assert revision.scope.chapter_uids == ()
    assert revision.scope.quest_changed is False


def test_matching_persona_reference_sync_is_a_character_revision():
    previous = valid_revision_documents()
    current = []
    for item in previous:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("PERSONA", "character"):
            body["revision"] = "persona-r2"
            body["canon"]["facts"].append("새 장편을 준비한다")
        elif item.key == DocumentKey("QUEST", "main"):
            body["personaRevision"] = "persona-r2"
        current.append(revision_document(item, body))

    scope = calculate_scope(
        tuple(current),
        previous,
        change_type=ChangeType.QUEST_REVISION,
    )
    diff = calculate_diff(tuple(current), previous, scope)

    assert scope == ChangeScope(ChangeType.CHARACTER_REVISION, True, (), False)
    assert diff.changed == (
        DocumentKey("PERSONA", "character"),
        DocumentKey("QUEST", "main"),
    )
    assert all(
        item.before_sha256 is not None
        and item.after_sha256 is not None
        and item.before_sha256 != item.after_sha256
        for item in diff.digest_changes
    )


def test_matching_chapter_reference_sync_is_a_single_chapter_revision():
    previous = valid_revision_documents()
    target_uid = VALID_CHAPTER_UIDS[0]
    current = []
    for item in previous:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("QUEST", "main"):
            body["chapters"][0]["chapterRevision"] = "chapter-1-r2"
        elif item.key == DocumentKey("CHAPTER_DEFINITION", str(target_uid)):
            body["chapterRevision"] = "chapter-1-r2"
            body["display"]["title"] = "챕터 1 개정"
        current.append(revision_document(item, body))

    scope = calculate_scope(
        tuple(current),
        previous,
        change_type=ChangeType.QUEST_REVISION,
    )

    assert scope == ChangeScope(
        ChangeType.CHAPTER_REVISION,
        False,
        (target_uid,),
        False,
    )


def test_matching_profile_reference_sync_creates_a_valid_chapter_revision():
    authoritative = valid_ledger()
    project = valid_project()
    initial = valid_initial_revision(revision_id="revision-profile-base")
    target_uid = VALID_CHAPTER_UIDS[0]
    current = []
    for item in initial.documents:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("QUEST", "main"):
            body["chapters"][0]["profileRevision"] = "profile-1-r2"
        elif item.key == DocumentKey("RELATIONSHIP_PROFILE", str(target_uid)):
            body["revision"] = "profile-1-r2"
            body["entryPosture"].append("조금 더 편안하게 인사한다")
        current.append(revision_document(item, body))

    candidate = build_revision(
        project=project,
        documents=workspace_documents(current),
        previous_revision=initial,
        intent=ChangeType.CHAPTER_REVISION,
        target_key=str(target_uid),
        ledger=authoritative,
        created_by=AUTHOR.actor_id,
        revision_number=2,
        revision_id="revision-profile-r2",
    )
    report = validate_snapshot(candidate, authoritative)

    assert report.character_uid == VALID_CHARACTER_UID
    assert candidate.scope == ChangeScope(
        ChangeType.CHAPTER_REVISION,
        False,
        (target_uid,),
        False,
    )


@pytest.mark.asyncio
async def test_loaded_persona_reference_sync_reconstructs_character_scope():
    authoritative = valid_ledger()
    project = valid_project()
    initial = valid_initial_revision(revision_id="revision-persona-base")
    current = []
    for item in initial.documents:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("PERSONA", "character"):
            body["revision"] = "persona-r2"
            body["canon"]["facts"].append("새 장편을 준비한다")
        elif item.key == DocumentKey("QUEST", "main"):
            body["personaRevision"] = "persona-r2"
        current.append(revision_document(item, body))
    candidate = build_revision(
        project=project,
        documents=workspace_documents(current),
        previous_revision=initial,
        intent=ChangeType.CHARACTER_REVISION,
        target_key=None,
        ledger=authoritative,
        created_by=AUTHOR.actor_id,
        revision_number=2,
        revision_id="revision-persona-r2",
    )
    report = validate_snapshot(candidate, authoritative)
    candidate = replace(
        candidate,
        validation_state="VALIDATED",
        validation_report=report.to_dict(),
    )

    loaded = await load_persisted_revision(candidate, initial)

    assert loaded.scope == ChangeScope(ChangeType.CHARACTER_REVISION, True, (), False)


def test_changed_quest_revision_requires_full_dependency_publication():
    previous = valid_revision_documents()
    target_uid = VALID_CHAPTER_UIDS[0]
    current = []
    for item in previous:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("QUEST", "main"):
            body["questRevision"] = "quest-r2"
            body["chapters"][0]["chapterRevision"] = "chapter-1-r2"
        elif item.key == DocumentKey("CHAPTER_DEFINITION", str(target_uid)):
            body["chapterRevision"] = "chapter-1-r2"
            body["display"]["title"] = "퀘스트와 함께 개정"
        current.append(revision_document(item, body))

    scope = calculate_scope(
        tuple(current),
        previous,
        change_type=ChangeType.CHAPTER_REVISION,
    )

    assert scope == ChangeScope(
        ChangeType.QUEST_REVISION,
        False,
        VALID_CHAPTER_UIDS,
        True,
    )


def test_persona_reference_sync_does_not_hide_other_quest_changes():
    previous = valid_revision_documents()
    current = []
    for item in previous:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("PERSONA", "character"):
            body["revision"] = "persona-r2"
        elif item.key == DocumentKey("QUEST", "main"):
            body["personaRevision"] = "persona-r2"
            body["display"]["tagline"] = "퀘스트 본문도 바뀌었다"
        current.append(revision_document(item, body))

    with pytest.raises(AuthoringDocumentInvalid) as exc_info:
        calculate_scope(
            tuple(current),
            previous,
            change_type=ChangeType.CHARACTER_REVISION,
        )

    assert exc_info.value.details == {"document": "revision", "field": "changeType"}


def test_persona_reference_sync_does_not_hide_json_type_changes():
    previous = valid_revision_documents()
    current = []
    for item in previous:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("PERSONA", "character"):
            body["revision"] = "persona-r2"
        elif item.key == DocumentKey("QUEST", "main"):
            body["personaRevision"] = "persona-r2"
            body["display"]["order"] = True
        current.append(revision_document(item, body))

    with pytest.raises(AuthoringDocumentInvalid):
        calculate_scope(
            tuple(current),
            previous,
            change_type=ChangeType.CHARACTER_REVISION,
        )


def test_chapter_membership_order_change_remains_a_quest_revision():
    previous = valid_revision_documents()
    current = []
    for item in previous:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("QUEST", "main"):
            body["chapters"][0], body["chapters"][1] = (
                body["chapters"][1],
                body["chapters"][0],
            )
        current.append(revision_document(item, body))

    scope = calculate_scope(
        tuple(current),
        previous,
        change_type=ChangeType.CHAPTER_REVISION,
    )

    assert scope == ChangeScope(
        ChangeType.QUEST_REVISION,
        False,
        VALID_CHAPTER_UIDS,
        True,
    )


def test_two_chapter_reference_updates_require_quest_level_impact():
    previous = valid_revision_documents()
    changed_uids = VALID_CHAPTER_UIDS[:2]
    current = []
    for item in previous:
        body = copy.deepcopy(item.body)
        if item.key == DocumentKey("QUEST", "main"):
            for index in range(2):
                body["chapters"][index]["chapterRevision"] = f"chapter-{index + 1}-r2"
        elif (
            item.key.document_type == "CHAPTER_DEFINITION"
            and uuid.UUID(item.key.document_key) in changed_uids
        ):
            index = changed_uids.index(uuid.UUID(item.key.document_key)) + 1
            body["chapterRevision"] = f"chapter-{index}-r2"
        current.append(revision_document(item, body))

    scope = calculate_scope(
        tuple(current),
        previous,
        change_type=ChangeType.CHAPTER_REVISION,
    )

    assert scope == ChangeScope(
        ChangeType.QUEST_REVISION,
        False,
        VALID_CHAPTER_UIDS,
        True,
    )


def test_multi_chapter_generation_revision_keeps_scoped_quest_impact_and_evidence():
    authoritative = valid_ledger()
    initial = valid_initial_revision(revision_id="revision-multi-generation-base")
    target_uids = VALID_CHAPTER_UIDS[:2]
    candidate = build_revision(
        project=valid_project(),
        documents=workspace_documents(multi_chapter_generation_documents(initial, target_uids)),
        previous_revision=initial,
        intent=ChangeType.QUEST_REVISION,
        target_key="main",
        ledger=authoritative,
        created_by=AUTHOR.actor_id,
        revision_number=2,
        revision_id="revision-multi-generation-r2",
    )

    report = validate_snapshot(candidate, authoritative)
    diff = calculate_diff(candidate.documents, initial.documents, candidate.scope)
    requirements = required_evidence(candidate.scope, report)

    assert candidate.scope == ChangeScope(
        ChangeType.QUEST_REVISION,
        False,
        target_uids,
        False,
    )
    assert diff.changed == tuple(
        DocumentKey(document_type, str(chapter_uid))
        for document_type in (
            "CHAPTER_DEFINITION",
            "GENERATION_PROFILE",
            "SPLIT_PROMPT_BUNDLE",
        )
        for chapter_uid in target_uids
    )
    assert requirements == frozenset(
        {
            EvidenceRequirement("QUEST_PATH", identity="changed-path"),
            *(
                EvidenceRequirement("CHAPTER_FLOW", uid, "entry-progress-exit")
                for uid in target_uids
            ),
        }
    )


@pytest.mark.asyncio
async def test_chapter_revision_accepts_all_documents_scoped_to_one_chapter():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    repository.documents = (
        *complete_documents(),
        document("SPLIT_PROMPT_BUNDLE", str(CHAPTER_UID), "f"),
        document("GENERATION_PROFILE", str(CHAPTER_UID), "g"),
    )

    revision = await service.create_revision(
        repository.project.id,
        ChangeType.CHAPTER_REVISION,
        str(CHAPTER_UID),
        AUTHOR,
    )

    assert revision.scope.chapter_uids == (CHAPTER_UID,)
    assert revision.scope.kind is ChangeType.CHAPTER_REVISION


@pytest.mark.asyncio
async def test_chapter_revision_wrong_target_reports_target_key_field():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    documents = list(complete_documents())
    documents[2] = document("CHAPTER_DEFINITION", str(CHAPTER_UID), "changed")
    repository.documents = tuple(documents)

    with pytest.raises(AuthoringDocumentInvalid) as exc_info:
        await service.create_revision(
            repository.project.id,
            ChangeType.CHAPTER_REVISION,
            str(SECOND_CHAPTER_UID),
            AUTHOR,
        )

    assert exc_info.value.details["field"] == "targetKey"


@pytest.mark.asyncio
async def test_quest_revision_reports_all_current_ledger_chapters_when_quest_changes():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    documents = list(complete_documents())
    documents[1] = document("QUEST", "main", "f")
    repository.documents = tuple(documents)

    revision = await service.create_revision(
        repository.project.id, ChangeType.QUEST_REVISION, "main", AUTHOR
    )

    assert revision.scope.quest_changed is True
    assert revision.scope.chapter_uids == (CHAPTER_UID,)


@pytest.mark.asyncio
async def test_diff_exposes_only_keys_and_before_after_digests():
    repository = FakeRepository(complete_documents())
    service = RevisionService(repository, FakeApiSvc())
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    repository.documents = (
        document("PERSONA", "character", "f"),
        *complete_documents()[1:],
    )
    revision = await service.create_revision(
        repository.project.id, ChangeType.CHARACTER_REVISION, None, AUTHOR
    )

    diff = await service.diff_revision(revision.id)

    assert diff.previous_revision_id == initial.id
    assert diff.added == ()
    assert diff.changed == (DocumentKey("PERSONA", "character"),)
    assert diff.removed == ()
    assert [(item.before_sha256, item.after_sha256) for item in diff.digest_changes] == [
        (expected_body_digest("a"), expected_body_digest("f"))
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["get", "diff"])
async def test_missing_revision_uses_revision_not_found_error(operation: str):
    service = RevisionService(FakeRepository(complete_documents()), FakeApiSvc())

    with pytest.raises(AuthoringRevisionNotFound) as exc_info:
        if operation == "get":
            await service.get_revision("revision-missing")
        else:
            await service.diff_revision("revision-missing")

    assert exc_info.value.code == "AUTHORING_REVISION_NOT_FOUND"


@pytest.mark.asyncio
async def test_reserved_platform_ledger_is_not_in_snapshot_or_diff():
    documents = (
        *complete_documents(),
        document("PLATFORM_LEDGER", "authoritative", "f"),
    )
    repository = FakeRepository(documents)
    service = RevisionService(repository, FakeApiSvc())

    revision = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )

    assert all(document.key.document_type != "PLATFORM_LEDGER" for document in revision.documents)


@pytest.mark.asyncio
async def test_sql_repository_locks_project_and_atomically_inserts_initial_snapshot():
    project_result = Mock()
    project_result.mappings.return_value.first.return_value = {
        "id": "project-1",
        "platform_character_id": 42,
        "character_uid": CHARACTER_UID,
        "state": "ACTIVE",
        "workspace_version": 7,
        "latest_revision_id": None,
        "created_by": "author-1",
        "updated_by": "author-1",
        "locale": "ko",
    }
    documents_result = Mock()
    documents_result.mappings.return_value = [
        {
            "project_id": document.project_id,
            "document_type": document.key.document_type,
            "document_key": document.key.document_key,
            "body": document.body,
            "body_sha256": document.body_sha256,
        }
        for document in complete_documents()
    ]
    previous_result = Mock()
    previous_result.mappings.return_value.first.return_value = None
    number_result = Mock()
    number_result.scalar_one.return_value = 0
    connection = Mock()
    connection.execute = AsyncMock(
        side_effect=[
            project_result,
            documents_result,
            previous_result,
            number_result,
            Mock(),
            Mock(),
            Mock(),
            Mock(),
        ]
    )
    transaction = AsyncMock()
    transaction.__aenter__.return_value = connection
    engine = Mock()
    engine.begin.return_value = transaction
    repository = SqlAuthoringRepository(engine)
    ledger = FakeApiSvc().ledger

    revision = await repository.create_revision(
        "project-1", ChangeType.INITIAL_CHARACTER, None, ledger, AUTHOR.actor_id
    )

    assert revision.revision_number == 1
    statements = [call.args[0] for call in connection.execute.await_args_list]
    dialect = sa.dialects.postgresql.dialect()
    assert "FOR UPDATE" in str(statements[0].compile(dialect=dialect))
    assert "content_drafts.state" in str(statements[2].compile(dialect=dialect))
    assert "INSERT INTO admin.authoring_revisions" in str(statements[4].compile(dialect=dialect))
    assert "INSERT INTO admin.authoring_revision_documents" in str(
        statements[5].compile(dialect=dialect)
    )
    assert "UPDATE admin.authoring_projects" in str(statements[6].compile(dialect=dialect))


def test_repository_has_no_revision_document_mutation_surface():
    assert not hasattr(SqlAuthoringRepository, "put_revision_document")
    assert not hasattr(SqlAuthoringRepository, "delete_revision_document")


@pytest.mark.asyncio
async def test_revision_recomputes_canonical_document_digest_from_body():
    documents = list(complete_documents())
    documents[0] = AuthoringDocument(
        "project-1",
        DocumentKey("PERSONA", "character"),
        {"z": 1, "a": "한글"},
        "0" * 64,
    )
    repository = FakeRepository(tuple(documents))
    service = RevisionService(repository, FakeApiSvc())

    revision = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )

    canonical = json.dumps(
        {"z": 1, "a": "한글"},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    persona = next(
        item for item in revision.documents if item.key == DocumentKey("PERSONA", "character")
    )
    assert persona.body_sha256 == expected


@pytest.mark.asyncio
async def test_loaded_revision_reconstructs_actual_multi_chapter_scope():
    row_result = Mock()
    row_result.mappings.return_value.first.return_value = {
        "id": "revision-3",
        "project_id": "project-1",
        "revision_number": 3,
        "previous_revision_id": "revision-1",
        "change_type": "QUEST_REVISION",
        "target_key": "main",
        "snapshot_digest": "a" * 64,
        "validation_state": "PENDING",
        "validation_report": None,
        "created_by": "author-1",
    }
    current_documents = [
        document("PERSONA", "character", "a"),
        document("QUEST", "main", "b"),
        document("CHAPTER_DEFINITION", str(CHAPTER_UID), "changed-one"),
        document("RELATIONSHIP_PROFILE", str(CHAPTER_UID), "d"),
        document("CHAPTER_ASSET", f"{CHAPTER_UID}:cafe", "e"),
        document("CHAPTER_DEFINITION", str(SECOND_CHAPTER_UID), "changed-two"),
        document("RELATIONSHIP_PROFILE", str(SECOND_CHAPTER_UID), "g"),
        document("CHAPTER_ASSET", f"{SECOND_CHAPTER_UID}:park", "h"),
    ]
    previous_documents = [
        *current_documents[:2],
        document("CHAPTER_DEFINITION", str(CHAPTER_UID), "old-one"),
        *current_documents[3:5],
        document("CHAPTER_DEFINITION", str(SECOND_CHAPTER_UID), "old-two"),
        *current_documents[6:],
    ]

    def document_rows(items):
        return [
            {
                "document_type": item.key.document_type,
                "document_key": item.key.document_key,
                "body": item.body,
                "body_sha256": expected_body_digest(item.body["value"]),
            }
            for item in items
        ]

    current_result = Mock()
    current_result.mappings.return_value = document_rows(current_documents)
    previous_result = Mock()
    previous_result.mappings.return_value = document_rows(previous_documents)
    connection = Mock()
    connection.execute = AsyncMock(side_effect=[row_result, current_result, previous_result])
    context = AsyncMock()
    context.__aenter__.return_value = connection
    engine = Mock()
    engine.connect.return_value = context
    repository = SqlAuthoringRepository(engine)

    revision = await repository.get_revision("revision-3")

    assert revision is not None
    assert revision.scope.kind is ChangeType.QUEST_REVISION
    assert revision.scope.quest_changed is False
    assert revision.scope.chapter_uids == tuple(sorted((CHAPTER_UID, SECOND_CHAPTER_UID), key=str))


@pytest.mark.asyncio
async def test_multi_chapter_create_and_read_responses_use_identical_scope_order():
    assert str(CHAPTER_UID) > str(SECOND_CHAPTER_UID)
    api_svc = FakeApiSvc()
    api_svc.ledger = replace(
        api_svc.ledger,
        chapter_slots=(
            ChapterSlot(1, CHAPTER_UID, "CHAPTER", "INTRO", 30, "first"),
            ChapterSlot(2, SECOND_CHAPTER_UID, "FREE_CHAT", "DATING", None, "second"),
        ),
    )
    repository = FakeRepository(complete_documents_for(CHAPTER_UID, SECOND_CHAPTER_UID))
    created = await RevisionService(repository, api_svc).create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )

    loaded = await load_persisted_revision(created)
    created_response = AuthoringRevisionResponse.from_domain(created).model_dump(
        by_alias=True, mode="json"
    )
    loaded_response = AuthoringRevisionResponse.from_domain(loaded).model_dump(
        by_alias=True, mode="json"
    )
    assert created_response == loaded_response
    assert created_response["scope"]["chapterUids"] == [
        str(SECOND_CHAPTER_UID),
        str(CHAPTER_UID),
    ]
    assert all("body" not in item for item in created_response["documents"])


@pytest.mark.asyncio
async def test_quest_only_create_and_read_responses_use_identical_scope_order():
    api_svc = FakeApiSvc()
    api_svc.ledger = replace(
        api_svc.ledger,
        chapter_slots=(
            ChapterSlot(1, CHAPTER_UID, "CHAPTER", "INTRO", 30, "first"),
            ChapterSlot(2, SECOND_CHAPTER_UID, "FREE_CHAT", "DATING", None, "second"),
        ),
    )
    repository = FakeRepository(complete_documents_for(CHAPTER_UID, SECOND_CHAPTER_UID))
    service = RevisionService(repository, api_svc)
    initial = await service.create_revision(
        repository.project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR
    )
    repository.approved_revision_id = initial.id
    documents = list(repository.documents)
    documents[1] = document("QUEST", "main", "quest-changed")
    repository.documents = tuple(documents)
    created = await service.create_revision(
        repository.project.id, ChangeType.QUEST_REVISION, "main", AUTHOR
    )

    loaded = await load_persisted_revision(created, initial)

    created_response = AuthoringRevisionResponse.from_domain(created).model_dump(
        by_alias=True, mode="json"
    )
    loaded_response = AuthoringRevisionResponse.from_domain(loaded).model_dump(
        by_alias=True, mode="json"
    )
    assert created_response == loaded_response
    assert created_response["scope"]["chapterUids"] == [
        str(SECOND_CHAPTER_UID),
        str(CHAPTER_UID),
    ]
