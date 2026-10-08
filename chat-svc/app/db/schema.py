"""Pinned SQLAlchemy schema contract for chat authoring and immutable content."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

CHAT_SCHEMA_CONTRACT_REVISION = "0028_authoring_project_locale"


class ContentContractVersionMismatch(RuntimeError):
    code = "CONTENT_CONTRACT_VERSION_MISMATCH"


ADMIN_SCHEMA = "admin"
admin_metadata = sa.MetaData(schema=ADMIN_SCHEMA)

AUTHORING_CHANGE_TYPES = (
    "INITIAL_CHARACTER",
    "CHARACTER_REVISION",
    "CHAPTER_REVISION",
    "QUEST_REVISION",
)


def _timestamp(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.TIMESTAMP(timezone=True),
        nullable=nullable,
        server_default=None if nullable else sa.text("now()"),
    )


principals = sa.Table(
    "principals",
    admin_metadata,
    sa.Column("actor_id", sa.Text, primary_key=True),
    sa.Column("status", sa.Text, nullable=False),
    _timestamp("created_at"),
    _timestamp("updated_at"),
    sa.CheckConstraint(
        "char_length(actor_id) BETWEEN 1 AND 128",
        name="ck_admin_principals_actor_id_length",
    ),
    sa.CheckConstraint(
        "status IN ('ACTIVE','INACTIVE')",
        name="ck_admin_principals_status",
    ),
    sa.Index("idx_admin_principals_created", sa.text("created_at DESC"), sa.text("actor_id DESC")),
)

role_bindings = sa.Table(
    "role_bindings",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "actor_id",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("role", sa.Text, nullable=False),
    sa.Column(
        "granted_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    _timestamp("granted_at"),
    sa.Column(
        "revoked_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
    ),
    _timestamp("revoked_at", nullable=True),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_role_bindings_id_length",
    ),
    sa.CheckConstraint(
        "role IN ('AUTHOR','REVIEWER','PROMOTER','PRODUCTION_PUBLISHER','OWNER')",
        name="ck_admin_role_bindings_role",
    ),
    sa.CheckConstraint(
        "(revoked_by IS NULL) = (revoked_at IS NULL)",
        name="ck_admin_role_bindings_revocation",
    ),
    sa.Index(
        "uq_admin_role_bindings_active",
        "actor_id",
        "role",
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    ),
)

authoring_projects = sa.Table(
    "authoring_projects",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column("platform_character_id", sa.BigInteger, nullable=False),
    sa.Column("character_uid", sa.Uuid, nullable=False),
    # 저작 언어(migration 0028). 한 캐릭터는 언어마다 프로젝트를 하나씩 가진다.
    sa.Column("locale", sa.Text, nullable=False, server_default=sa.text("'ko'")),
    sa.Column("state", sa.Text, nullable=False),
    sa.Column("workspace_version", sa.Integer, nullable=False, server_default="1"),
    sa.Column(
        "latest_revision_id",
        sa.Text,
        sa.ForeignKey(
            "admin.authoring_revisions.id",
            name="fk_admin_authoring_projects_latest_revision",
            ondelete="RESTRICT",
            use_alter=True,
        ),
    ),
    sa.Column(
        "created_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column(
        "updated_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    _timestamp("created_at"),
    _timestamp("updated_at"),
    sa.CheckConstraint(
        "state IN ('ACTIVE','ARCHIVED')",
        name="ck_admin_authoring_projects_state",
    ),
    sa.CheckConstraint(
        "workspace_version > 0",
        name="ck_admin_authoring_projects_version",
    ),
    sa.CheckConstraint(
        "locale ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'",
        name="ck_admin_authoring_projects_locale",
    ),
    sa.UniqueConstraint(
        "platform_character_id",
        "locale",
        name="uq_admin_authoring_projects_platform_locale",
    ),
    sa.UniqueConstraint(
        "character_uid",
        "locale",
        name="uq_admin_authoring_projects_character_locale",
    ),
)

authoring_documents = sa.Table(
    "authoring_documents",
    admin_metadata,
    sa.Column(
        "project_id",
        sa.Text,
        sa.ForeignKey("admin.authoring_projects.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("document_type", sa.Text, nullable=False),
    sa.Column("document_key", sa.Text, nullable=False),
    sa.Column("body", JSONB, nullable=False),
    sa.Column("body_sha256", sa.Text, nullable=False),
    sa.PrimaryKeyConstraint(
        "project_id",
        "document_type",
        "document_key",
        name="pk_admin_authoring_documents",
    ),
    sa.CheckConstraint(
        "body_sha256 ~ '^[0-9a-f]{64}$'",
        name="ck_admin_authoring_documents_sha256",
    ),
)

authoring_revisions = sa.Table(
    "authoring_revisions",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "project_id",
        sa.Text,
        sa.ForeignKey("admin.authoring_projects.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("revision_number", sa.Integer, nullable=False),
    sa.Column(
        "previous_revision_id",
        sa.Text,
        sa.ForeignKey("admin.authoring_revisions.id", ondelete="RESTRICT"),
    ),
    sa.Column("change_type", sa.Text, nullable=False),
    sa.Column("target_key", sa.Text),
    sa.Column("snapshot_digest", sa.Text, nullable=False),
    sa.Column("validation_state", sa.Text, nullable=False, server_default="PENDING"),
    sa.Column("validation_report", JSONB),
    sa.Column(
        "created_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    _timestamp("created_at"),
    sa.CheckConstraint(
        "revision_number > 0",
        name="ck_admin_authoring_revisions_number",
    ),
    sa.CheckConstraint(
        "change_type IN "
        "('INITIAL_CHARACTER','CHARACTER_REVISION','CHAPTER_REVISION','QUEST_REVISION')",
        name="ck_admin_authoring_revisions_change_type",
    ),
    sa.CheckConstraint(
        "snapshot_digest ~ '^[0-9a-f]{64}$'",
        name="ck_admin_authoring_revisions_snapshot_digest",
    ),
    sa.CheckConstraint(
        "validation_state IN ('PENDING','VALIDATED','INVALID')",
        name="ck_admin_authoring_revisions_validation_state",
    ),
    sa.UniqueConstraint(
        "project_id",
        "revision_number",
        name="uq_admin_authoring_revisions_number",
    ),
)

authoring_revision_documents = sa.Table(
    "authoring_revision_documents",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "revision_id",
        sa.Text,
        sa.ForeignKey("admin.authoring_revisions.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("document_type", sa.Text, nullable=False),
    sa.Column("document_key", sa.Text, nullable=False),
    sa.Column("body", JSONB, nullable=False),
    sa.Column("body_sha256", sa.Text, nullable=False),
    sa.CheckConstraint(
        "body_sha256 ~ '^[0-9a-f]{64}$'",
        name="ck_admin_revision_documents_sha256",
    ),
    sa.UniqueConstraint(
        "revision_id",
        "document_type",
        "document_key",
        name="uq_admin_revision_documents_key",
    ),
)

content_drafts = sa.Table(
    "content_drafts",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column("state", sa.Text, nullable=False),
    sa.Column("draft_version", sa.Integer, nullable=False),
    sa.Column("artifact_uri", sa.Text, nullable=False),
    sa.Column("artifact_sha256", sa.Text, nullable=False),
    sa.Column("quest_revision", sa.Text, nullable=False),
    sa.Column(
        "authoring_revision_id",
        sa.Text,
        sa.ForeignKey("admin.authoring_revisions.id", ondelete="RESTRICT"),
    ),
    sa.Column("evidence_digest", sa.Text),
    sa.Column("closure_digest", sa.Text),
    sa.Column("closure_report", JSONB(none_as_null=True)),
    sa.Column("release_notes", sa.Text),
    sa.Column(
        "created_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column(
        "submitted_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
    ),
    _timestamp("created_at"),
    _timestamp("updated_at"),
    _timestamp("validated_at", nullable=True),
    _timestamp("submitted_at", nullable=True),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_content_drafts_id_length",
    ),
    sa.CheckConstraint(
        "state IN ('DRAFT','VALIDATED','SUBMITTED','APPROVED','REJECTED')",
        name="ck_admin_content_drafts_state",
    ),
    sa.CheckConstraint(
        "draft_version > 0",
        name="ck_admin_content_drafts_version",
    ),
    sa.CheckConstraint(
        "char_length(artifact_uri) BETWEEN 1 AND 500",
        name="ck_admin_content_drafts_artifact_uri_length",
    ),
    sa.CheckConstraint(
        "artifact_sha256 ~ '^[0-9a-f]{64}$'",
        name="ck_admin_content_drafts_artifact_sha256",
    ),
    sa.CheckConstraint(
        "char_length(quest_revision) BETWEEN 1 AND 128",
        name="ck_admin_content_drafts_quest_revision_length",
    ),
    sa.CheckConstraint(
        "closure_digest IS NULL OR closure_digest ~ '^[0-9a-f]{64}$'",
        name="ck_admin_content_drafts_closure_digest",
    ),
    sa.CheckConstraint(
        "evidence_digest IS NULL OR evidence_digest ~ '^[0-9a-f]{64}$'",
        name="ck_admin_content_drafts_evidence_digest",
    ),
    sa.CheckConstraint(
        "release_notes IS NULL OR char_length(release_notes) <= 2000",
        name="ck_admin_content_drafts_release_notes_length",
    ),
    sa.Index(
        "idx_admin_content_drafts_created",
        sa.text("created_at DESC"),
        sa.text("id DESC"),
    ),
)

draft_reviews = sa.Table(
    "draft_reviews",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "draft_id",
        sa.Text,
        sa.ForeignKey("admin.content_drafts.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("draft_version", sa.Integer, nullable=False),
    sa.Column("decision", sa.Text, nullable=False),
    sa.Column(
        "actor_id",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("artifact_sha256", sa.Text, nullable=False),
    sa.Column("closure_digest", sa.Text, nullable=False),
    sa.Column("evidence_digest", sa.Text),
    sa.Column("reason", sa.Text, nullable=False),
    _timestamp("created_at"),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_draft_reviews_id_length",
    ),
    sa.CheckConstraint(
        "draft_version > 0",
        name="ck_admin_draft_reviews_version",
    ),
    sa.CheckConstraint(
        "decision IN ('APPROVED','REJECTED')",
        name="ck_admin_draft_reviews_decision",
    ),
    sa.CheckConstraint(
        "artifact_sha256 ~ '^[0-9a-f]{64}$'",
        name="ck_admin_draft_reviews_artifact_sha256",
    ),
    sa.CheckConstraint(
        "closure_digest ~ '^[0-9a-f]{64}$'",
        name="ck_admin_draft_reviews_closure_digest",
    ),
    sa.CheckConstraint(
        "evidence_digest IS NULL OR evidence_digest ~ '^[0-9a-f]{64}$'",
        name="ck_admin_draft_reviews_evidence_digest",
    ),
    sa.CheckConstraint(
        "char_length(reason) BETWEEN 1 AND 500",
        name="ck_admin_draft_reviews_reason_length",
    ),
    sa.UniqueConstraint(
        "draft_id",
        "draft_version",
        name="uq_admin_draft_reviews_version",
    ),
)

draft_evidence = sa.Table(
    "draft_evidence",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "draft_id",
        sa.Text,
        sa.ForeignKey("admin.content_drafts.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column(
        "authoring_revision_id",
        sa.Text,
        sa.ForeignKey("admin.authoring_revisions.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("scenario", sa.Text, nullable=False),
    sa.Column("target_chapter_uid", sa.Uuid),
    sa.Column("model", sa.Text, nullable=False),
    sa.Column("run_id", sa.Text, nullable=False),
    sa.Column("result", JSONB, nullable=False),
    sa.Column("content", JSONB, nullable=False),
    sa.Column("content_sha256", sa.Text, nullable=False),
    sa.Column(
        "created_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    _timestamp("created_at"),
    sa.Column(
        "deleted_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
    ),
    _timestamp("deleted_at", nullable=True),
    sa.CheckConstraint(
        "content_sha256 ~ '^[0-9a-f]{64}$'",
        name="ck_admin_draft_evidence_content_sha256",
    ),
    sa.CheckConstraint(
        "(deleted_by IS NULL) = (deleted_at IS NULL)",
        name="ck_admin_draft_evidence_deletion",
    ),
    sa.UniqueConstraint(
        "draft_id",
        "content_sha256",
        name="uq_admin_draft_evidence_digest",
    ),
    sa.Index(
        "idx_admin_draft_evidence_active",
        "draft_id",
        "scenario",
        postgresql_where=sa.text("deleted_at IS NULL"),
    ),
)

environment_promotions = sa.Table(
    "environment_promotions",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "draft_id",
        sa.Text,
        sa.ForeignKey("admin.content_drafts.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("draft_version", sa.Integer, nullable=False),
    sa.Column("environment", sa.Text, nullable=False),
    sa.Column("state", sa.Text, nullable=False),
    sa.Column(
        "actor_id",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column(
        "review_id",
        sa.Text,
        sa.ForeignKey("admin.draft_reviews.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column(
        "authoring_revision_id",
        sa.Text,
        sa.ForeignKey("admin.authoring_revisions.id", ondelete="RESTRICT"),
    ),
    sa.Column("planned_manifest_hash", sa.Text),
    sa.Column("artifact_sha256", sa.Text, nullable=False),
    sa.Column("closure_digest", sa.Text, nullable=False),
    sa.Column("expected_release_id", sa.Text, nullable=False),
    sa.Column("source_environment", sa.Text),
    sa.Column("source_release_id", sa.Text),
    sa.Column("target_release_id", sa.Text),
    sa.Column("verify_status", sa.Text),
    sa.Column("error_code", sa.Text),
    sa.Column(
        "platform_sync_state",
        sa.Text,
        nullable=False,
        server_default="NOT_REQUESTED",
    ),
    sa.Column("platform_sync_error_code", sa.Text),
    _timestamp("platform_synced_at", nullable=True),
    _timestamp("created_at"),
    _timestamp("completed_at", nullable=True),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_environment_promotions_id_length",
    ),
    sa.CheckConstraint(
        "draft_version > 0",
        name="ck_admin_environment_promotions_version",
    ),
    sa.CheckConstraint(
        "state IN ('PENDING','PUBLISHED','CONFLICT','FAILED')",
        name="ck_admin_environment_promotions_state",
    ),
    sa.CheckConstraint(
        "char_length(environment) BETWEEN 1 AND 128",
        name="ck_admin_environment_promotions_environment_length",
    ),
    sa.CheckConstraint(
        "planned_manifest_hash IS NULL OR planned_manifest_hash ~ '^[0-9a-f]{64}$'",
        name="ck_admin_environment_promotions_planned_manifest_hash",
    ),
    sa.CheckConstraint(
        "(authoring_revision_id IS NULL) = (planned_manifest_hash IS NULL)",
        name="ck_admin_environment_promotions_recovery_identity",
    ),
    sa.CheckConstraint(
        "artifact_sha256 ~ '^[0-9a-f]{64}$'",
        name="ck_admin_environment_promotions_artifact_sha256",
    ),
    sa.CheckConstraint(
        "closure_digest ~ '^[0-9a-f]{64}$'",
        name="ck_admin_environment_promotions_closure_digest",
    ),
    sa.CheckConstraint(
        "(source_environment IS NULL) = (source_release_id IS NULL)",
        name="ck_admin_environment_promotions_source",
    ),
    sa.CheckConstraint(
        "source_environment IS NULL OR char_length(source_environment) BETWEEN 1 AND 128",
        name="ck_admin_environment_promotions_source_environment_length",
    ),
    sa.CheckConstraint(
        "expected_release_id ~ '^release-[0-9a-f]{32}$' AND "
        "(source_release_id IS NULL OR source_release_id ~ '^release-[0-9a-f]{32}$') "
        "AND (target_release_id IS NULL OR target_release_id ~ '^release-[0-9a-f]{32}$')",
        name="ck_admin_environment_promotions_release_ids",
    ),
    sa.CheckConstraint(
        "verify_status IS NULL OR verify_status IN ('PASSED','FAILED')",
        name="ck_admin_environment_promotions_verify_status",
    ),
    sa.CheckConstraint(
        "error_code IS NULL OR error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'",
        name="ck_admin_environment_promotions_error_code",
    ),
    sa.CheckConstraint(
        "platform_sync_state IN ('NOT_REQUESTED','PENDING','SYNCED','FAILED')",
        name="ck_admin_environment_promotions_platform_sync_state",
    ),
    sa.CheckConstraint(
        "platform_sync_error_code IS NULL OR platform_sync_error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'",
        name="ck_admin_environment_promotions_platform_sync_error_code",
    ),
    sa.CheckConstraint(
        "(platform_sync_state IN ('NOT_REQUESTED','PENDING') "
        "AND platform_sync_error_code IS NULL AND platform_synced_at IS NULL) OR "
        "(platform_sync_state = 'SYNCED' AND platform_sync_error_code IS NULL "
        "AND platform_synced_at IS NOT NULL) OR "
        "(platform_sync_state = 'FAILED' AND platform_sync_error_code IS NOT NULL "
        "AND platform_synced_at IS NULL)",
        name="ck_admin_environment_promotions_platform_sync_completion",
    ),
    sa.CheckConstraint(
        "(state = 'PENDING' AND completed_at IS NULL) OR "
        "(state <> 'PENDING' AND completed_at IS NOT NULL)",
        name="ck_admin_environment_promotions_completion",
    ),
    sa.Index(
        "idx_admin_environment_promotions_created",
        sa.text("created_at DESC"),
        sa.text("id DESC"),
    ),
)

idempotency_records = sa.Table(
    "idempotency_records",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "actor_id",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("operation", sa.Text, nullable=False),
    sa.Column("idempotency_key", sa.Text, nullable=False),
    sa.Column("request_hash", sa.Text, nullable=False),
    sa.Column("state", sa.Text, nullable=False),
    sa.Column("status_code", sa.Integer),
    sa.Column("response_body", JSONB(none_as_null=True)),
    sa.Column("resource_type", sa.Text),
    sa.Column("resource_id", sa.Text),
    _timestamp("created_at"),
    _timestamp("completed_at", nullable=True),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_idempotency_records_id_length",
    ),
    sa.CheckConstraint(
        "char_length(operation) BETWEEN 1 AND 128",
        name="ck_admin_idempotency_records_operation_length",
    ),
    sa.CheckConstraint(
        "char_length(idempotency_key) BETWEEN 1 AND 200",
        name="ck_admin_idempotency_records_key_length",
    ),
    sa.CheckConstraint(
        "request_hash ~ '^[0-9a-f]{64}$'",
        name="ck_admin_idempotency_records_request_hash",
    ),
    sa.CheckConstraint(
        "state IN ('IN_PROGRESS','COMPLETED')",
        name="ck_admin_idempotency_records_state",
    ),
    sa.CheckConstraint(
        "status_code IS NULL OR status_code BETWEEN 100 AND 599",
        name="ck_admin_idempotency_records_status_code",
    ),
    sa.CheckConstraint(
        "(resource_type IS NULL) = (resource_id IS NULL) AND "
        "(resource_type IS NULL OR (char_length(resource_type) BETWEEN 1 AND 128 "
        "AND char_length(resource_id) BETWEEN 1 AND 128))",
        name="ck_admin_idempotency_records_resource_length",
    ),
    sa.CheckConstraint(
        "(state = 'IN_PROGRESS' AND status_code IS NULL AND response_body IS NULL "
        "AND completed_at IS NULL) OR "
        "(state = 'COMPLETED' AND status_code IS NOT NULL AND response_body IS NOT NULL "
        "AND completed_at IS NOT NULL)",
        name="ck_admin_idempotency_records_completion",
    ),
    sa.UniqueConstraint(
        "actor_id",
        "operation",
        "idempotency_key",
        name="uq_admin_idempotency_records_scope",
    ),
)

audit_events = sa.Table(
    "audit_events",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "actor_id",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("action", sa.Text, nullable=False),
    sa.Column("target_type", sa.Text, nullable=False),
    sa.Column("target_id", sa.Text, nullable=False),
    sa.Column("request_id", sa.Text),
    sa.Column("idempotency_key", sa.Text),
    sa.Column("metadata", JSONB, nullable=False),
    _timestamp("created_at"),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_audit_events_id_length",
    ),
    sa.CheckConstraint(
        "char_length(action) BETWEEN 1 AND 128",
        name="ck_admin_audit_events_action_length",
    ),
    sa.CheckConstraint(
        "char_length(target_type) BETWEEN 1 AND 128",
        name="ck_admin_audit_events_target_type_length",
    ),
    sa.CheckConstraint(
        "char_length(target_id) BETWEEN 1 AND 128",
        name="ck_admin_audit_events_target_id_length",
    ),
    sa.CheckConstraint(
        "(request_id IS NULL OR char_length(request_id) BETWEEN 1 AND 200) AND "
        "(idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 1 AND 200)",
        name="ck_admin_audit_events_correlation_length",
    ),
    sa.Index(
        "idx_admin_audit_events_created",
        sa.text("created_at DESC"),
        sa.text("id DESC"),
    ),
    sa.Index("idx_admin_audit_events_actor", "actor_id"),
    sa.Index("idx_admin_audit_events_target", "target_type", "target_id"),
)

CONTENT_SCHEMA = "content"
content_metadata = sa.MetaData(schema=CONTENT_SCHEMA)


def _published_at() -> sa.Column:
    return sa.Column(
        "published_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def _payload_hash_check(column: str, name: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"{column} ~ '^[0-9a-f]{{64}}$'", name=name)


characters = sa.Table(
    "characters",
    content_metadata,
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.PrimaryKeyConstraint("character_uid", name="pk_content_characters"),
)

chapters = sa.Table(
    "chapters",
    content_metadata,
    sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.PrimaryKeyConstraint("chapter_uid", name="pk_content_chapters"),
    sa.ForeignKeyConstraint(
        ["character_uid"],
        ["content.characters.character_uid"],
        name="fk_content_chapters_character",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "chapter_uid",
        "character_uid",
        name="uq_content_chapters_owner_projection",
    ),
)

character_versions = sa.Table(
    "character_versions",
    content_metadata,
    sa.Column("id", sa.BigInteger, sa.Identity(), nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("revision", sa.Text, nullable=False),
    sa.Column("slug", sa.Text),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("tagline", sa.Text, nullable=False),
    sa.Column("display_order", sa.Integer, nullable=False),
    sa.Column("persona", JSONB, nullable=False),
    sa.Column("payload_hash", sa.Text, nullable=False),
    sa.PrimaryKeyConstraint("id", name="pk_content_character_versions"),
    sa.ForeignKeyConstraint(
        ["character_uid"],
        ["content.characters.character_uid"],
        name="fk_content_character_versions_character",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "character_uid",
        "revision",
        name="uq_character_versions_owner_revision",
    ),
    sa.UniqueConstraint(
        "id",
        "character_uid",
        "display_order",
        name="uq_character_versions_release_projection",
    ),
    _payload_hash_check(
        "payload_hash",
        "ck_content_character_versions_payload_hash",
    ),
)

chapter_versions = sa.Table(
    "chapter_versions",
    content_metadata,
    sa.Column("id", sa.BigInteger, sa.Identity(), nullable=False),
    sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("revision", sa.Text, nullable=False),
    sa.Column("source_chapter_revision", sa.Text, nullable=False),
    sa.Column("slug", sa.Text),
    sa.Column("number", sa.Integer, nullable=False),
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("goal", sa.Text, nullable=False),
    # FREE_CHAT 챕터는 턴 예산이 없다 → NULL
    sa.Column("turn_limit", sa.Integer, nullable=True),
    sa.Column("entry_stage", sa.Text, nullable=False),
    sa.Column("kernel_ready", sa.Boolean, nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("payload_hash", sa.Text, nullable=False),
    sa.PrimaryKeyConstraint("id", name="pk_content_chapter_versions"),
    sa.ForeignKeyConstraint(
        ["chapter_uid"],
        ["content.chapters.chapter_uid"],
        name="fk_content_chapter_versions_chapter",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "chapter_uid",
        "revision",
        name="uq_chapter_versions_owner_revision",
    ),
    sa.UniqueConstraint(
        "id",
        "chapter_uid",
        "number",
        name="uq_chapter_versions_release_projection",
    ),
    _payload_hash_check("payload_hash", "ck_content_chapter_versions_payload_hash"),
)

generation_profile_versions = sa.Table(
    "generation_profile_versions",
    content_metadata,
    sa.Column("id", sa.BigInteger, sa.Identity(), nullable=False),
    sa.Column("revision", sa.Text, nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("payload_hash", sa.Text, nullable=False),
    sa.PrimaryKeyConstraint("id", name="pk_content_generation_profile_versions"),
    sa.UniqueConstraint("revision", name="uq_generation_profile_versions_revision"),
    _payload_hash_check(
        "payload_hash",
        "ck_content_generation_profile_versions_payload_hash",
    ),
)

content_releases = sa.Table(
    "content_releases",
    content_metadata,
    sa.Column("id", sa.Text, nullable=False),
    sa.Column("previous_release_id", sa.Text),
    sa.Column("source_commit", sa.Text),
    sa.Column("manifest_hash", sa.Text, nullable=False),
    sa.Column("published_by", sa.Text),
    _published_at(),
    sa.PrimaryKeyConstraint("id", name="pk_content_content_releases"),
    sa.ForeignKeyConstraint(
        ["previous_release_id"],
        ["content.content_releases.id"],
        name="fk_content_releases_previous",
        ondelete="RESTRICT",
    ),
    _payload_hash_check("manifest_hash", "ck_content_releases_manifest_hash"),
)

release_characters = sa.Table(
    "release_characters",
    content_metadata,
    sa.Column("release_id", sa.Text, nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    # 콘텐츠 언어(chat-svc migration 0027). 언어마다 자기 캐릭터 버전을 pin한다.
    sa.Column("locale", sa.Text, nullable=False, server_default=sa.text("'ko'")),
    sa.Column("character_version_id", sa.BigInteger, nullable=False),
    sa.Column("display_order", sa.Integer, nullable=False),
    sa.PrimaryKeyConstraint(
        "release_id",
        "character_uid",
        "locale",
        name="pk_content_release_characters",
    ),
    sa.ForeignKeyConstraint(
        ["release_id"],
        ["content.content_releases.id"],
        name="fk_content_release_characters_release",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["character_uid"],
        ["content.characters.character_uid"],
        name="fk_content_release_characters_character",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["character_version_id", "character_uid", "display_order"],
        [
            "content.character_versions.id",
            "content.character_versions.character_uid",
            "content.character_versions.display_order",
        ],
        name="fk_content_release_characters_version_projection",
        ondelete="RESTRICT",
    ),
    sa.CheckConstraint(
        "locale ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'",
        name="ck_content_release_characters_locale",
    ),
    sa.UniqueConstraint(
        "release_id",
        "character_uid",
        "character_version_id",
        name="uq_release_characters_snapshot_target",
    ),
    sa.UniqueConstraint(
        "release_id",
        "character_uid",
        "locale",
        "character_version_id",
        name="uq_release_characters_locale_snapshot",
    ),
    sa.Index(
        "idx_release_characters_page",
        "release_id",
        "display_order",
        "character_uid",
    ),
)

release_chapters = sa.Table(
    "release_chapters",
    content_metadata,
    sa.Column("release_id", sa.Text, nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
    # 콘텐츠 언어(chat-svc migration 0025). 같은 chapterUid가 언어별 버전을 가진다.
    sa.Column("locale", sa.Text, nullable=False, server_default=sa.text("'ko'")),
    sa.Column("chapter_version_id", sa.BigInteger, nullable=False),
    sa.Column("generation_profile_version_id", sa.BigInteger, nullable=False),
    sa.Column("number", sa.Integer, nullable=False),
    sa.PrimaryKeyConstraint(
        "release_id",
        "character_uid",
        "chapter_uid",
        "locale",
        name="pk_content_release_chapters",
    ),
    sa.ForeignKeyConstraint(
        ["release_id", "character_uid", "locale"],
        [
            "content.release_characters.release_id",
            "content.release_characters.character_uid",
            "content.release_characters.locale",
        ],
        name="fk_content_release_chapters_release_character",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["chapter_uid", "character_uid"],
        ["content.chapters.chapter_uid", "content.chapters.character_uid"],
        name="fk_content_release_chapters_chapter_owner",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["chapter_version_id", "chapter_uid", "number"],
        [
            "content.chapter_versions.id",
            "content.chapter_versions.chapter_uid",
            "content.chapter_versions.number",
        ],
        name="fk_content_release_chapters_version_projection",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["generation_profile_version_id"],
        ["content.generation_profile_versions.id"],
        name="fk_content_release_chapters_generation_profile_version",
        ondelete="RESTRICT",
    ),
    sa.CheckConstraint(
        "locale ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'",
        name="ck_content_release_chapters_locale",
    ),
    sa.UniqueConstraint(
        "release_id",
        "character_uid",
        "chapter_uid",
        "chapter_version_id",
        "generation_profile_version_id",
        name="uq_release_chapters_snapshot_target",
    ),
    sa.UniqueConstraint(
        "release_id",
        "character_uid",
        "chapter_uid",
        "locale",
        "chapter_version_id",
        "generation_profile_version_id",
        name="uq_release_chapters_locale_snapshot",
    ),
    sa.Index(
        "idx_release_chapters_character",
        "release_id",
        "character_uid",
        "number",
        "chapter_uid",
    ),
)

content_release_head = sa.Table(
    "content_release_head",
    content_metadata,
    sa.Column("singleton", sa.SmallInteger, nullable=False, server_default=sa.text("1")),
    sa.Column("release_id", sa.Text, nullable=False),
    sa.PrimaryKeyConstraint("singleton", name="pk_content_content_release_head"),
    sa.ForeignKeyConstraint(
        ["release_id"],
        ["content.content_releases.id"],
        name="fk_content_release_head_release",
        ondelete="RESTRICT",
    ),
    sa.CheckConstraint("singleton = 1", name="ck_content_release_head_singleton"),
)


def metadata_signature(metadata: sa.MetaData) -> tuple[tuple[str, str, str, str, bool, bool], ...]:
    """Return the stable table/column contract consumed by the service."""
    return tuple(
        sorted(
            (
                table.schema or "",
                table.name,
                column.name,
                str(column.type),
                column.nullable,
                column.primary_key,
            )
            for table in metadata.tables.values()
            for column in table.columns
        )
    )


def assert_schema_contract(
    connection: sa.Connection,
    expected_revision: str = CHAT_SCHEMA_CONTRACT_REVISION,
) -> None:
    """Reject startup unless the Admin database has exactly the pinned Alembic head."""
    result = connection.execute(sa.text("SELECT version_num FROM alembic_version"))
    actual_revisions = set(result.scalars().all())
    if actual_revisions != {expected_revision}:
        raise ContentContractVersionMismatch(
            f"database schema revision does not match expected contract {expected_revision}"
        )


__all__ = [
    "CHAT_SCHEMA_CONTRACT_REVISION",
    "ContentContractVersionMismatch",
    "admin_metadata",
    "assert_schema_contract",
    "content_metadata",
    "metadata_signature",
]
