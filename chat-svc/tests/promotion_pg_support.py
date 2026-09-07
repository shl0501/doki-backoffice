from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.auth import AdminPrincipal
from app.db.schema import (
    admin_metadata,
    audit_events,
    authoring_documents,
    authoring_projects,
    authoring_revision_documents,
    authoring_revisions,
    content_drafts,
    content_metadata,
    content_release_head,
    content_releases,
    draft_reviews,
    environment_promotions,
    idempotency_records,
    principals,
    role_bindings,
)
from app.domain.authoring import DocumentKey
from app.services.promotions import PromotionCommand, PromotionState
from app.services.reviews import request_fingerprint
from app.services.revisions import (
    AuthoringRevision,
    ChangeScope,
    ChangeType,
    RevisionDocument,
    snapshot_digest,
)

NOW = datetime(2026, 9, 5, tzinfo=UTC)
HEAD = "release-11111111111111111111111111111111"
PROMOTION_ID = "promotion-pg-1"
CHARACTER_UID = uuid.UUID("11111111-1111-4111-8111-111111111111")
CHAPTER_UIDS = tuple(
    uuid.UUID(value)
    for value in (
        "21111111-1111-4111-8111-111111111111",
        "31111111-1111-4111-8111-111111111111",
        "41111111-1111-4111-8111-111111111111",
        "51111111-1111-4111-8111-111111111111",
    )
)
PROMOTER = AdminPrincipal("promoter", frozenset({"PROMOTER"}))
SECOND_PROMOTER = AdminPrincipal("reconciler", frozenset({"PROMOTER"}))


def _digest(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _document(document_type: str, document_key: str, body: dict) -> RevisionDocument:
    return RevisionDocument(DocumentKey(document_type, document_key), body, _digest(body))


def approved_revision() -> AuthoringRevision:
    bindings = []
    documents: list[RevisionDocument] = [
        _document("PERSONA", "character", {"revision": "persona-r1"})
    ]
    entry_stages = ("STRANGER", "ACQUAINTANCE", "FLIRTING", "DATING")
    for number, (chapter_uid, entry_stage) in enumerate(
        zip(CHAPTER_UIDS, entry_stages, strict=True), 1
    ):
        chapter_revision = f"chapter-r{number}"
        profile_revision = f"profile-r{number}"
        asset_revision = f"asset-r{number}"
        bundle_revision = f"bundle-r{number}"
        bindings.append(
            {
                "chapterUid": str(chapter_uid),
                "chapterSlug": f"chapter-{number}",
                "chapterRevision": chapter_revision,
                "profileRevision": profile_revision,
            }
        )
        documents.extend(
            (
                _document(
                    "CHAPTER_DEFINITION",
                    str(chapter_uid),
                    {
                        "chapterRevision": chapter_revision,
                        "chapterId": f"chapter-{number}",
                        "display": {
                            "title": f"Chapter {number}",
                            "goalSummary": f"Goal {number}",
                            "kernelReady": True,
                        },
                        "scene": {
                            "chapterAssetRevision": asset_revision,
                            "activityRevision": None,
                        },
                        "runtime": {
                            "mode": "FREE_CHAT" if number == 4 else "CHAPTER",
                            "entryStage": entry_stage,
                            "turnLimit": None if number == 4 else 30,
                        },
                        "splitPromptBundleRevision": bundle_revision,
                    },
                ),
                _document(
                    "RELATIONSHIP_PROFILE",
                    str(chapter_uid),
                    {"revision": profile_revision},
                ),
                _document(
                    "CHAPTER_ASSET",
                    f"{chapter_uid}:default",
                    {"chapterAssetId": asset_revision},
                ),
                _document(
                    "SPLIT_PROMPT_BUNDLE",
                    str(chapter_uid),
                    {"splitPromptBundleRevision": bundle_revision},
                ),
                _document(
                    "GENERATION_PROFILE",
                    str(chapter_uid),
                    {
                        "promptFrame": {"promptFrameRevision": f"frame-r{number}"},
                        "promptRoles": {"dialogue": {"promptVersion": f"dialogue-r{number}"}},
                        "modelConfigs": {"dialogue": {"configVersion": f"model-r{number}"}},
                    },
                ),
            )
        )
    documents.append(
        _document(
            "QUEST",
            "main",
            {
                "questRevision": "quest-r1",
                "characterUid": str(CHARACTER_UID),
                "characterSlug": "test-character",
                "display": {"name": "Test", "tagline": "Safe", "order": 1},
                "personaRevision": "persona-r1",
                "chapters": bindings,
            },
        )
    )
    ordered = tuple(
        sorted(documents, key=lambda item: (item.key.document_type, item.key.document_key))
    )
    report = {
        "schemaVersion": "authoring-validation-report-v1",
        "closureDigest": "c" * 64,
        "characterUid": str(CHARACTER_UID),
        "progressionChapterUids": [str(value) for value in CHAPTER_UIDS[:3]],
        "freeChatChapterUids": [str(CHAPTER_UIDS[3])],
        "freeChatBackgrounds": [{"chapterUid": str(CHAPTER_UIDS[3]), "backgrounds": ["default"]}],
        "findings": [],
    }
    return AuthoringRevision(
        id="revision-pg-1",
        project_id="project-pg-1",
        revision_number=1,
        previous_revision_id=None,
        change_type=ChangeType.INITIAL_CHARACTER,
        target_key=None,
        snapshot_digest=snapshot_digest(ordered),
        validation_state="VALIDATED",
        validation_report=report,
        created_by="author",
        documents=ordered,
        scope=ChangeScope(ChangeType.INITIAL_CHARACTER, True, CHAPTER_UIDS, True),
    )


async def reset_schemas(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS admin CASCADE"))
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS content CASCADE"))
        await connection.execute(sa.text("CREATE SCHEMA admin"))
        await connection.execute(sa.text("CREATE SCHEMA content"))
        await connection.run_sync(admin_metadata.create_all)
        await connection.run_sync(content_metadata.create_all)


async def seed_authoring(engine: AsyncEngine) -> AuthoringRevision:
    revision = approved_revision()
    async with engine.begin() as connection:
        for actor_id in ("author", "reviewer", "promoter", "reconciler", "owner"):
            await connection.execute(
                sa.insert(principals).values(
                    actor_id=actor_id,
                    status="ACTIVE",
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
        await connection.execute(
            sa.insert(role_bindings),
            [
                {
                    "id": "role-promoter",
                    "actor_id": "promoter",
                    "role": "PROMOTER",
                    "granted_by": "owner",
                    "granted_at": NOW,
                },
                {
                    "id": "role-reconciler",
                    "actor_id": "reconciler",
                    "role": "PROMOTER",
                    "granted_by": "owner",
                    "granted_at": NOW,
                },
                {
                    "id": "role-reviewer",
                    "actor_id": "reviewer",
                    "role": "REVIEWER",
                    "granted_by": "owner",
                    "granted_at": NOW,
                },
            ],
        )
        await connection.execute(
            sa.insert(authoring_projects).values(
                id=revision.project_id,
                platform_character_id=42,
                character_uid=CHARACTER_UID,
                state="ACTIVE",
                workspace_version=1,
                latest_revision_id=None,
                created_by="author",
                updated_by="author",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        ledger_body = {
            "platformCharacterId": 42,
            "characterUid": str(CHARACTER_UID),
            "isActive": False,
            "chatReady": False,
            "chapterSlots": [
                {
                    "number": number,
                    "chapterUid": str(chapter_uid),
                    "mode": "FREE_CHAT" if number == 4 else "CHAPTER",
                    "entryStage": (
                        "DATING"
                        if number == 4
                        else ("STRANGER", "ACQUAINTANCE", "FLIRTING")[number - 1]
                    ),
                    "turnLimit": None if number == 4 else 30,
                    "chapterSlug": f"chapter-{number}",
                }
                for number, chapter_uid in enumerate(CHAPTER_UIDS, 1)
            ],
        }
        await connection.execute(
            sa.insert(authoring_documents).values(
                project_id=revision.project_id,
                document_type="PLATFORM_LEDGER",
                document_key="authoritative",
                body=ledger_body,
                body_sha256=_digest(ledger_body),
            )
        )
        await connection.execute(
            sa.insert(authoring_revisions).values(
                id=revision.id,
                project_id=revision.project_id,
                revision_number=revision.revision_number,
                previous_revision_id=None,
                change_type=revision.change_type.value,
                target_key=None,
                snapshot_digest=revision.snapshot_digest,
                validation_state=revision.validation_state,
                validation_report=revision.validation_report,
                created_by=revision.created_by,
                created_at=NOW,
            )
        )
        await connection.execute(
            sa.update(authoring_projects)
            .where(authoring_projects.c.id == revision.project_id)
            .values(latest_revision_id=revision.id)
        )
        await connection.execute(
            sa.insert(authoring_revision_documents),
            [
                {
                    "id": f"revision-document-{index}",
                    "revision_id": revision.id,
                    "document_type": document.key.document_type,
                    "document_key": document.key.document_key,
                    "body": document.body,
                    "body_sha256": document.body_sha256,
                }
                for index, document in enumerate(revision.documents, 1)
            ],
        )
        await connection.execute(
            sa.insert(content_drafts).values(
                id="draft-pg-1",
                state="APPROVED",
                draft_version=1,
                artifact_uri="s3://artifacts/draft-pg-1",
                artifact_sha256="b" * 64,
                quest_revision="quest-r1",
                authoring_revision_id=revision.id,
                evidence_digest="e" * 64,
                closure_digest="c" * 64,
                closure_report={"closureDigest": "c" * 64},
                release_notes=None,
                created_by="author",
                submitted_by="author",
                created_at=NOW,
                updated_at=NOW,
                validated_at=NOW,
                submitted_at=NOW,
            )
        )
        await connection.execute(
            sa.insert(draft_reviews).values(
                id="review-pg-1",
                draft_id="draft-pg-1",
                draft_version=1,
                decision="APPROVED",
                actor_id="reviewer",
                artifact_sha256="b" * 64,
                closure_digest="c" * 64,
                evidence_digest="e" * 64,
                reason="approved",
                created_at=NOW,
            )
        )
    return revision


async def seed_content_head(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            sa.insert(content_releases).values(id=HEAD, manifest_hash="d" * 64)
        )
        await connection.execute(
            sa.insert(content_release_head).values(singleton=1, release_id=HEAD)
        )


def promotion_command() -> PromotionCommand:
    return PromotionCommand(
        environment="staging",
        draft_id="draft-pg-1",
        draft_version=1,
        expected_release_id=HEAD,
    )


async def seed_promotion(
    engine: AsyncEngine,
    manifest_hash: str,
    *,
    state: PromotionState = PromotionState.PENDING,
    promotion_id: str = PROMOTION_ID,
    include_original_claim: bool = True,
    target_release_id: str | None = None,
) -> None:
    completed_at = None if state is PromotionState.PENDING else NOW
    async with engine.begin() as connection:
        await connection.execute(
            sa.insert(environment_promotions).values(
                id=promotion_id,
                draft_id="draft-pg-1",
                draft_version=1,
                environment="staging",
                state=state.value,
                actor_id="promoter",
                review_id="review-pg-1",
                authoring_revision_id="revision-pg-1",
                planned_manifest_hash=manifest_hash,
                artifact_sha256="b" * 64,
                closure_digest="c" * 64,
                expected_release_id=HEAD,
                source_environment=None,
                source_release_id=None,
                target_release_id=target_release_id,
                verify_status="PASSED" if state is PromotionState.PUBLISHED else None,
                error_code=None,
                platform_sync_state="NOT_REQUESTED",
                created_at=NOW,
                completed_at=completed_at,
            )
        )
        if include_original_claim:
            request_hash = request_fingerprint(
                "PROMOTE_DRAFT",
                "promoter",
                "draft-pg-1",
                promotion_command().fingerprint_payload(),
            )
            await connection.execute(
                sa.insert(idempotency_records).values(
                    id="idem-promotion-pg-1",
                    actor_id="promoter",
                    operation="PROMOTE_DRAFT",
                    idempotency_key="publish-pg-1",
                    request_hash=request_hash,
                    state="IN_PROGRESS",
                    created_at=NOW,
                )
            )
            await connection.execute(
                sa.insert(audit_events).values(
                    id="audit-promotion-pg-1",
                    actor_id="promoter",
                    action="PROMOTION_PENDING",
                    target_type="PROMOTION",
                    target_id=promotion_id,
                    request_id="request-pg-1",
                    idempotency_key="publish-pg-1",
                    metadata={"plannedManifestHash": manifest_hash},
                    created_at=NOW,
                )
            )


__all__ = [
    "CHARACTER_UID",
    "CHAPTER_UIDS",
    "HEAD",
    "NOW",
    "PROMOTER",
    "PROMOTION_ID",
    "SECOND_PROMOTER",
    "approved_revision",
    "promotion_command",
    "reset_schemas",
    "seed_authoring",
    "seed_content_head",
    "seed_promotion",
]
