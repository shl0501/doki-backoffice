from unittest.mock import Mock

import pytest

from app.db.schema import (
    CHAT_SCHEMA_CONTRACT_REVISION,
    ContentContractVersionMismatch,
    admin_metadata,
    assert_schema_contract,
    content_metadata,
    metadata_signature,
)

EXPECTED_ADMIN_SIGNATURE = (
    ("admin", "audit_events", "action", "TEXT", False, False),
    ("admin", "audit_events", "actor_id", "TEXT", False, False),
    ("admin", "audit_events", "created_at", "TIMESTAMP", False, False),
    ("admin", "audit_events", "id", "TEXT", False, True),
    ("admin", "audit_events", "idempotency_key", "TEXT", True, False),
    ("admin", "audit_events", "metadata", "JSONB", False, False),
    ("admin", "audit_events", "request_id", "TEXT", True, False),
    ("admin", "audit_events", "target_id", "TEXT", False, False),
    ("admin", "audit_events", "target_type", "TEXT", False, False),
    ("admin", "authoring_documents", "body", "JSONB", False, False),
    ("admin", "authoring_documents", "body_sha256", "TEXT", False, False),
    ("admin", "authoring_documents", "document_key", "TEXT", False, True),
    ("admin", "authoring_documents", "document_type", "TEXT", False, True),
    ("admin", "authoring_documents", "project_id", "TEXT", False, True),
    ("admin", "authoring_projects", "character_uid", "CHAR(32)", False, False),
    ("admin", "authoring_projects", "created_at", "TIMESTAMP", False, False),
    ("admin", "authoring_projects", "created_by", "TEXT", False, False),
    ("admin", "authoring_projects", "id", "TEXT", False, True),
    ("admin", "authoring_projects", "latest_revision_id", "TEXT", True, False),
    ("admin", "authoring_projects", "locale", "TEXT", False, False),
    ("admin", "authoring_projects", "platform_character_id", "BIGINT", False, False),
    ("admin", "authoring_projects", "state", "TEXT", False, False),
    ("admin", "authoring_projects", "updated_at", "TIMESTAMP", False, False),
    ("admin", "authoring_projects", "updated_by", "TEXT", False, False),
    ("admin", "authoring_projects", "workspace_version", "INTEGER", False, False),
    ("admin", "authoring_revision_documents", "body", "JSONB", False, False),
    ("admin", "authoring_revision_documents", "body_sha256", "TEXT", False, False),
    ("admin", "authoring_revision_documents", "document_key", "TEXT", False, False),
    ("admin", "authoring_revision_documents", "document_type", "TEXT", False, False),
    ("admin", "authoring_revision_documents", "id", "TEXT", False, True),
    ("admin", "authoring_revision_documents", "revision_id", "TEXT", False, False),
    ("admin", "authoring_revisions", "change_type", "TEXT", False, False),
    ("admin", "authoring_revisions", "created_at", "TIMESTAMP", False, False),
    ("admin", "authoring_revisions", "created_by", "TEXT", False, False),
    ("admin", "authoring_revisions", "id", "TEXT", False, True),
    ("admin", "authoring_revisions", "previous_revision_id", "TEXT", True, False),
    ("admin", "authoring_revisions", "project_id", "TEXT", False, False),
    ("admin", "authoring_revisions", "revision_number", "INTEGER", False, False),
    ("admin", "authoring_revisions", "snapshot_digest", "TEXT", False, False),
    ("admin", "authoring_revisions", "target_key", "TEXT", True, False),
    ("admin", "authoring_revisions", "validation_report", "JSONB", True, False),
    ("admin", "authoring_revisions", "validation_state", "TEXT", False, False),
    ("admin", "content_drafts", "artifact_sha256", "TEXT", False, False),
    ("admin", "content_drafts", "artifact_uri", "TEXT", False, False),
    ("admin", "content_drafts", "authoring_revision_id", "TEXT", True, False),
    ("admin", "content_drafts", "closure_digest", "TEXT", True, False),
    ("admin", "content_drafts", "closure_report", "JSONB", True, False),
    ("admin", "content_drafts", "created_at", "TIMESTAMP", False, False),
    ("admin", "content_drafts", "created_by", "TEXT", False, False),
    ("admin", "content_drafts", "draft_version", "INTEGER", False, False),
    ("admin", "content_drafts", "evidence_digest", "TEXT", True, False),
    ("admin", "content_drafts", "id", "TEXT", False, True),
    ("admin", "content_drafts", "quest_revision", "TEXT", False, False),
    ("admin", "content_drafts", "release_notes", "TEXT", True, False),
    ("admin", "content_drafts", "state", "TEXT", False, False),
    ("admin", "content_drafts", "submitted_at", "TIMESTAMP", True, False),
    ("admin", "content_drafts", "submitted_by", "TEXT", True, False),
    ("admin", "content_drafts", "updated_at", "TIMESTAMP", False, False),
    ("admin", "content_drafts", "validated_at", "TIMESTAMP", True, False),
    ("admin", "draft_evidence", "authoring_revision_id", "TEXT", False, False),
    ("admin", "draft_evidence", "content", "JSONB", False, False),
    ("admin", "draft_evidence", "content_sha256", "TEXT", False, False),
    ("admin", "draft_evidence", "created_at", "TIMESTAMP", False, False),
    ("admin", "draft_evidence", "created_by", "TEXT", False, False),
    ("admin", "draft_evidence", "deleted_at", "TIMESTAMP", True, False),
    ("admin", "draft_evidence", "deleted_by", "TEXT", True, False),
    ("admin", "draft_evidence", "draft_id", "TEXT", False, False),
    ("admin", "draft_evidence", "id", "TEXT", False, True),
    ("admin", "draft_evidence", "model", "TEXT", False, False),
    ("admin", "draft_evidence", "result", "JSONB", False, False),
    ("admin", "draft_evidence", "run_id", "TEXT", False, False),
    ("admin", "draft_evidence", "scenario", "TEXT", False, False),
    ("admin", "draft_evidence", "target_chapter_uid", "CHAR(32)", True, False),
    ("admin", "draft_reviews", "actor_id", "TEXT", False, False),
    ("admin", "draft_reviews", "artifact_sha256", "TEXT", False, False),
    ("admin", "draft_reviews", "closure_digest", "TEXT", False, False),
    ("admin", "draft_reviews", "created_at", "TIMESTAMP", False, False),
    ("admin", "draft_reviews", "decision", "TEXT", False, False),
    ("admin", "draft_reviews", "draft_id", "TEXT", False, False),
    ("admin", "draft_reviews", "draft_version", "INTEGER", False, False),
    ("admin", "draft_reviews", "evidence_digest", "TEXT", True, False),
    ("admin", "draft_reviews", "id", "TEXT", False, True),
    ("admin", "draft_reviews", "reason", "TEXT", False, False),
    ("admin", "environment_promotions", "actor_id", "TEXT", False, False),
    ("admin", "environment_promotions", "artifact_sha256", "TEXT", False, False),
    ("admin", "environment_promotions", "authoring_revision_id", "TEXT", True, False),
    ("admin", "environment_promotions", "closure_digest", "TEXT", False, False),
    ("admin", "environment_promotions", "completed_at", "TIMESTAMP", True, False),
    ("admin", "environment_promotions", "created_at", "TIMESTAMP", False, False),
    ("admin", "environment_promotions", "draft_id", "TEXT", False, False),
    ("admin", "environment_promotions", "draft_version", "INTEGER", False, False),
    ("admin", "environment_promotions", "environment", "TEXT", False, False),
    ("admin", "environment_promotions", "error_code", "TEXT", True, False),
    ("admin", "environment_promotions", "expected_release_id", "TEXT", False, False),
    ("admin", "environment_promotions", "id", "TEXT", False, True),
    ("admin", "environment_promotions", "planned_manifest_hash", "TEXT", True, False),
    ("admin", "environment_promotions", "platform_sync_error_code", "TEXT", True, False),
    ("admin", "environment_promotions", "platform_sync_state", "TEXT", False, False),
    ("admin", "environment_promotions", "platform_synced_at", "TIMESTAMP", True, False),
    ("admin", "environment_promotions", "review_id", "TEXT", False, False),
    ("admin", "environment_promotions", "source_environment", "TEXT", True, False),
    ("admin", "environment_promotions", "source_release_id", "TEXT", True, False),
    ("admin", "environment_promotions", "state", "TEXT", False, False),
    ("admin", "environment_promotions", "target_release_id", "TEXT", True, False),
    ("admin", "environment_promotions", "verify_status", "TEXT", True, False),
    ("admin", "idempotency_records", "actor_id", "TEXT", False, False),
    ("admin", "idempotency_records", "completed_at", "TIMESTAMP", True, False),
    ("admin", "idempotency_records", "created_at", "TIMESTAMP", False, False),
    ("admin", "idempotency_records", "id", "TEXT", False, True),
    ("admin", "idempotency_records", "idempotency_key", "TEXT", False, False),
    ("admin", "idempotency_records", "operation", "TEXT", False, False),
    ("admin", "idempotency_records", "request_hash", "TEXT", False, False),
    ("admin", "idempotency_records", "resource_id", "TEXT", True, False),
    ("admin", "idempotency_records", "resource_type", "TEXT", True, False),
    ("admin", "idempotency_records", "response_body", "JSONB", True, False),
    ("admin", "idempotency_records", "state", "TEXT", False, False),
    ("admin", "idempotency_records", "status_code", "INTEGER", True, False),
    ("admin", "principals", "actor_id", "TEXT", False, True),
    ("admin", "principals", "created_at", "TIMESTAMP", False, False),
    ("admin", "principals", "status", "TEXT", False, False),
    ("admin", "principals", "updated_at", "TIMESTAMP", False, False),
    ("admin", "role_bindings", "actor_id", "TEXT", False, False),
    ("admin", "role_bindings", "granted_at", "TIMESTAMP", False, False),
    ("admin", "role_bindings", "granted_by", "TEXT", False, False),
    ("admin", "role_bindings", "id", "TEXT", False, True),
    ("admin", "role_bindings", "revoked_at", "TIMESTAMP", True, False),
    ("admin", "role_bindings", "revoked_by", "TEXT", True, False),
    ("admin", "role_bindings", "role", "TEXT", False, False),
)
EXPECTED_CONTENT_SIGNATURE = (
    ("content", "chapter_versions", "chapter_uid", "CHAR(32)", False, False),
    ("content", "chapter_versions", "entry_stage", "TEXT", False, False),
    ("content", "chapter_versions", "goal", "TEXT", False, False),
    ("content", "chapter_versions", "id", "BIGINT", False, True),
    ("content", "chapter_versions", "kernel_ready", "BOOLEAN", False, False),
    ("content", "chapter_versions", "number", "INTEGER", False, False),
    ("content", "chapter_versions", "payload", "JSONB", False, False),
    ("content", "chapter_versions", "payload_hash", "TEXT", False, False),
    ("content", "chapter_versions", "revision", "TEXT", False, False),
    ("content", "chapter_versions", "slug", "TEXT", True, False),
    ("content", "chapter_versions", "source_chapter_revision", "TEXT", False, False),
    ("content", "chapter_versions", "title", "TEXT", False, False),
    ("content", "chapter_versions", "turn_limit", "INTEGER", True, False),
    ("content", "chapters", "chapter_uid", "CHAR(32)", False, True),
    ("content", "chapters", "character_uid", "CHAR(32)", False, False),
    ("content", "character_versions", "character_uid", "CHAR(32)", False, False),
    ("content", "character_versions", "display_order", "INTEGER", False, False),
    ("content", "character_versions", "id", "BIGINT", False, True),
    ("content", "character_versions", "name", "TEXT", False, False),
    ("content", "character_versions", "payload_hash", "TEXT", False, False),
    ("content", "character_versions", "persona", "JSONB", False, False),
    ("content", "character_versions", "revision", "TEXT", False, False),
    ("content", "character_versions", "slug", "TEXT", True, False),
    ("content", "character_versions", "tagline", "TEXT", False, False),
    ("content", "characters", "character_uid", "CHAR(32)", False, True),
    ("content", "content_release_head", "release_id", "TEXT", False, False),
    ("content", "content_release_head", "singleton", "SMALLINT", False, True),
    ("content", "content_releases", "id", "TEXT", False, True),
    ("content", "content_releases", "manifest_hash", "TEXT", False, False),
    ("content", "content_releases", "previous_release_id", "TEXT", True, False),
    ("content", "content_releases", "published_at", "TIMESTAMP", False, False),
    ("content", "content_releases", "published_by", "TEXT", True, False),
    ("content", "content_releases", "source_commit", "TEXT", True, False),
    ("content", "generation_profile_versions", "id", "BIGINT", False, True),
    ("content", "generation_profile_versions", "payload", "JSONB", False, False),
    ("content", "generation_profile_versions", "payload_hash", "TEXT", False, False),
    ("content", "generation_profile_versions", "revision", "TEXT", False, False),
    ("content", "release_chapters", "chapter_uid", "CHAR(32)", False, True),
    ("content", "release_chapters", "chapter_version_id", "BIGINT", False, False),
    ("content", "release_chapters", "character_uid", "CHAR(32)", False, True),
    ("content", "release_chapters", "generation_profile_version_id", "BIGINT", False, False),
    ("content", "release_chapters", "locale", "TEXT", False, True),
    ("content", "release_chapters", "number", "INTEGER", False, False),
    ("content", "release_chapters", "release_id", "TEXT", False, True),
    ("content", "release_characters", "character_uid", "CHAR(32)", False, True),
    ("content", "release_characters", "character_version_id", "BIGINT", False, False),
    ("content", "release_characters", "display_order", "INTEGER", False, False),
    ("content", "release_characters", "locale", "TEXT", False, True),
    ("content", "release_characters", "release_id", "TEXT", False, True),
)


def test_schema_fence_rejects_wrong_head():
    connection = Mock()
    result = Mock()
    result.scalars.return_value.all.return_value = ["0003_ordered_terminal_delivery"]
    connection.execute.return_value = result

    with pytest.raises(ContentContractVersionMismatch):
        assert_schema_contract(connection, expected_revision="0007_authoring_workspace")


def test_schema_fence_rejects_multiple_heads_even_when_one_matches():
    connection = Mock()
    result = Mock()
    result.scalars.return_value.all.return_value = [
        CHAT_SCHEMA_CONTRACT_REVISION,
        "0003_ordered_terminal_delivery",
    ]
    connection.execute.return_value = result

    with pytest.raises(ContentContractVersionMismatch):
        assert_schema_contract(connection)


def test_schema_fence_accepts_exact_head():
    connection = Mock()
    result = Mock()
    result.scalars.return_value.all.return_value = [CHAT_SCHEMA_CONTRACT_REVISION]
    connection.execute.return_value = result

    assert_schema_contract(connection)


def test_admin_metadata_matches_committed_contract_signature():
    assert metadata_signature(admin_metadata) == EXPECTED_ADMIN_SIGNATURE


def test_content_metadata_matches_committed_contract_signature():
    assert metadata_signature(content_metadata) == EXPECTED_CONTENT_SIGNATURE
