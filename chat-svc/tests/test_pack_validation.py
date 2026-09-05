from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import replace

import pytest

from app.domain.authoring import (
    AuthoringLedger,
    AuthoringProject,
    ChapterSlot,
    DocumentKey,
    PlatformLedgerMismatch,
)
from app.services.revisions import (
    AuthoringRevision,
    ChangeScope,
    ChangeType,
    RevisionDocument,
    snapshot_digest,
)
from app.services.validation import ValidationService

CHARACTER_UID = uuid.UUID("6db654b7-7f2f-4658-98a6-ff52af2dca57")
CHAPTER_UIDS = (
    uuid.UUID("10bb5d14-7ed0-4e84-bc87-a80c39442a61"),
    uuid.UUID("20bb5d14-7ed0-4e84-bc87-a80c39442a61"),
    uuid.UUID("30bb5d14-7ed0-4e84-bc87-a80c39442a61"),
    uuid.UUID("40bb5d14-7ed0-4e84-bc87-a80c39442a61"),
)


def digest(body: dict) -> str:
    encoded = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


def document(document_type: str, document_key: str, body: dict) -> RevisionDocument:
    return RevisionDocument(DocumentKey(document_type, document_key), body, digest(body))


def ledger() -> AuthoringLedger:
    return AuthoringLedger(
        42,
        CHARACTER_UID,
        False,
        False,
        (
            ChapterSlot(1, CHAPTER_UIDS[0], "CHAPTER", "STRANGER", 30, "one"),
            ChapterSlot(2, CHAPTER_UIDS[1], "CHAPTER", "ACQUAINTANCE", 30, "two"),
            ChapterSlot(3, CHAPTER_UIDS[2], "CHAPTER", "FLIRTING", 30, "three"),
            ChapterSlot(4, CHAPTER_UIDS[3], "FREE_CHAT", "DATING", None, "free"),
        ),
    )


def revision_documents() -> tuple[RevisionDocument, ...]:
    docs = [
        document(
            "PERSONA",
            "character",
            {"schemaVersion": "character-persona-v5", "revision": "persona-r1"},
        ),
        document(
            "QUEST",
            "main",
            {
                "schemaVersion": "character-quest-v4",
                "questRevision": "quest-r1",
                "characterUid": str(CHARACTER_UID),
                "display": {"name": "나리", "tagline": "테스트", "order": 1},
                "personaRevision": "persona-r1",
                "chapters": [
                    {
                        "chapterUid": str(uid),
                        "chapterRevision": f"chapter-{index}-r1",
                        "profileRevision": f"profile-{index}-r1",
                    }
                    for index, uid in enumerate(CHAPTER_UIDS, 1)
                ],
            },
        ),
    ]
    stages = ("STRANGER", "ACQUAINTANCE", "FLIRTING", "DATING")
    for index, (uid, stage) in enumerate(zip(CHAPTER_UIDS, stages, strict=True), 1):
        free_chat = index == 4
        scene: dict[str, object] = {"chapterAssetRevision": f"asset-{index}-default"}
        if free_chat:
            scene["backgrounds"] = {
                "CAFE": "asset-4-cafe",
                "PARK": "asset-4-park",
            }
            scene["chapterAssetRevision"] = "asset-4-cafe"
        runtime: dict[str, object] = {
            "mode": "FREE_CHAT" if free_chat else "CHAPTER",
            "entryStage": stage,
            "turnLimit": None if free_chat else 30,
        }
        if free_chat:
            runtime |= {
                "targetStage": "DATING",
                "initialState": None,
                "terminalAction": None,
                "gate": None,
                "completionEvents": [],
                "settlementRuleSetVersion": None,
                "metricCatalogVersion": None,
            }
        definition = {
            "schemaVersion": "chapter-definition-v2",
            "chapterRevision": f"chapter-{index}-r1",
            "scene": scene,
            "runtime": runtime,
            "splitPromptBundleRevision": f"bundle-{index}-r1",
            "generationProfileRevision": f"generation-{index}-r1",
        }
        docs.extend(
            (
                document("CHAPTER_DEFINITION", str(uid), definition),
                document(
                    "RELATIONSHIP_PROFILE",
                    str(uid),
                    {"revision": f"profile-{index}-r1", "appliesToStage": stage},
                ),
                document(
                    "SPLIT_PROMPT_BUNDLE",
                    str(uid),
                    {"revision": f"bundle-{index}-r1"},
                ),
                document(
                    "GENERATION_PROFILE",
                    str(uid),
                    {
                        "revision": f"generation-{index}-r1",
                        "splitPromptBundleRevision": f"bundle-{index}-r1",
                    },
                ),
            )
        )
        asset_names = ("cafe", "park") if free_chat else ("default",)
        docs.extend(
            document(
                "CHAPTER_ASSET",
                f"{uid}:{name}",
                {"chapterAssetId": f"asset-{index}-{name}"},
            )
            for name in asset_names
        )
    return tuple(sorted(docs, key=lambda item: (item.key.document_type, item.key.document_key)))


def revision(*, documents: tuple[RevisionDocument, ...] | None = None) -> AuthoringRevision:
    resolved_documents = documents or revision_documents()
    return AuthoringRevision(
        id="revision-1",
        project_id="project-1",
        revision_number=1,
        previous_revision_id=None,
        change_type=ChangeType.INITIAL_CHARACTER,
        target_key=None,
        snapshot_digest=snapshot_digest(resolved_documents),
        validation_state="PENDING",
        validation_report=None,
        created_by="author-1",
        documents=resolved_documents,
        scope=ChangeScope(ChangeType.INITIAL_CHARACTER, True, CHAPTER_UIDS, True),
    )


class FakeRepository:
    def __init__(self, candidate: AuthoringRevision) -> None:
        self.candidate = candidate
        self.project = AuthoringProject(
            "project-1", 42, CHARACTER_UID, "ACTIVE", 1, "revision-1", "author-1", ledger()
        )
        self.saved: tuple[str, str, dict] | None = None

    async def get_revision(self, revision_id: str):
        assert revision_id == self.candidate.id
        return self.candidate

    async def get_project(self, project_id: str):
        assert project_id == self.project.id
        return self.project

    async def set_revision_validation(
        self, revision_id: str, snapshot_digest: str, state: str, report: dict
    ) -> None:
        assert snapshot_digest == self.candidate.snapshot_digest
        self.saved = (revision_id, state, report)


class FakeLedgerClient:
    def __init__(self, current: AuthoringLedger | None = None) -> None:
        self.current = current or ledger()
        self.calls = 0

    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger:
        assert platform_character_id == 42
        self.calls += 1
        return self.current


class MissingLedgerClient:
    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger:
        assert platform_character_id == 42
        raise PlatformLedgerMismatch()


@pytest.mark.asyncio
async def test_validate_revision_uses_immutable_documents_and_refreshes_exact_ledger_closure():
    repository = FakeRepository(revision())
    client = FakeLedgerClient()
    service = ValidationService(repository, client)

    report = await service.validate_revision("revision-1")

    assert client.calls == 1
    assert report.character_uid == CHARACTER_UID
    assert report.progression_chapter_uids == CHAPTER_UIDS[:3]
    assert report.free_chat_chapter_uids == CHAPTER_UIDS[3:]
    assert report.free_chat_backgrounds == ((CHAPTER_UIDS[3], ("CAFE", "PARK")),)
    assert len(report.closure_digest) == 64
    assert repository.saved is not None
    assert repository.saved[1] == "VALIDATED"
    assert repository.saved[2]["closureDigest"] == report.closure_digest


@pytest.mark.asyncio
async def test_validate_revision_rejects_non_v4_quest_and_persists_invalid_finding():
    docs = list(revision_documents())
    quest_index = next(i for i, item in enumerate(docs) if item.key == DocumentKey("QUEST", "main"))
    bad = dict(docs[quest_index].body)
    bad["schemaVersion"] = "character-quest-v3"
    docs[quest_index] = document("QUEST", "main", bad)
    repository = FakeRepository(revision(documents=tuple(docs)))

    with pytest.raises(Exception) as exc_info:
        await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"
    assert repository.saved is not None
    assert repository.saved[1] == "INVALID"


@pytest.mark.asyncio
async def test_validate_revision_rejects_new_or_reordered_platform_slots():
    current = replace(
        ledger(),
        chapter_slots=(
            ledger().chapter_slots[1],
            ledger().chapter_slots[0],
            *ledger().chapter_slots[2:],
        ),
    )
    repository = FakeRepository(revision())

    with pytest.raises(Exception) as exc_info:
        await ValidationService(repository, FakeLedgerClient(current)).validate_revision(
            "revision-1"
        )

    assert getattr(exc_info.value, "code", None) == "PLATFORM_LEDGER_MISMATCH"
    assert repository.saved is not None
    assert repository.saved[1] == "INVALID"


@pytest.mark.asyncio
async def test_validate_revision_persists_invalid_when_platform_ledger_disappears():
    repository = FakeRepository(revision())

    with pytest.raises(PlatformLedgerMismatch):
        await ValidationService(repository, MissingLedgerClient()).validate_revision("revision-1")

    assert repository.saved is not None
    assert repository.saved[1] == "INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field_path", "replacement"),
    [
        (("runtime", "entryStage"), "FLIRTING"),
        (("runtime", "turnLimit"), 30),
        (("generationProfileRevision",), "missing-generation"),
    ],
)
async def test_validate_revision_rejects_stage_free_chat_budget_and_generation_reference_drift(
    field_path: tuple[str, ...], replacement: object
):
    docs = list(revision_documents())
    target = DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[3]))
    index = next(i for i, item in enumerate(docs) if item.key == target)
    body = json.loads(json.dumps(docs[index].body))
    cursor = body
    for name in field_path[:-1]:
        cursor = cursor[name]
    cursor[field_path[-1]] = replacement
    docs[index] = document(target.document_type, target.document_key, body)

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            FakeRepository(revision(documents=tuple(docs))), FakeLedgerClient()
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"


@pytest.mark.asyncio
async def test_validate_revision_rejects_tampered_stored_document_digest():
    docs = list(revision_documents())
    docs[0] = replace(docs[0], body_sha256="0" * 64)

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            FakeRepository(revision(documents=tuple(docs))), FakeLedgerClient()
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"


@pytest.mark.asyncio
async def test_validate_revision_rejects_tampered_snapshot_digest():
    candidate = replace(revision(), snapshot_digest="0" * 64)

    with pytest.raises(Exception) as exc_info:
        await ValidationService(FakeRepository(candidate), FakeLedgerClient()).validate_revision(
            "revision-1"
        )

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"


@pytest.mark.asyncio
async def test_validate_revision_rejects_missing_referenced_split_prompt_bundle():
    target = DocumentKey("SPLIT_PROMPT_BUNDLE", str(CHAPTER_UIDS[0]))
    docs = tuple(item for item in revision_documents() if item.key != target)

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            FakeRepository(revision(documents=docs)), FakeLedgerClient()
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"


@pytest.mark.asyncio
async def test_validate_revision_rejects_foreign_chapter_document_uid():
    foreign_uid = uuid.UUID("50bb5d14-7ed0-4e84-bc87-a80c39442a61")
    docs = revision_documents() + (
        document(
            "CHAPTER_ASSET",
            f"{foreign_uid}:default",
            {"chapterAssetId": "foreign-asset-r1"},
        ),
    )

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            FakeRepository(revision(documents=docs)), FakeLedgerClient()
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "PLATFORM_LEDGER_MISMATCH"
