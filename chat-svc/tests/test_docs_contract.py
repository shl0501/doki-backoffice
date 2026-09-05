"""Operational documentation contract for the chat authoring control plane."""

from pathlib import Path

SERVICE = Path(__file__).resolve().parents[1]
REPO = SERVICE.parent
ONBOARDING = REPO / "docs/runbooks/character-onboarding.md"
API_CONTRACT = REPO / "docs/contracts/character-apis.md"
RELEASE_RUNBOOK = SERVICE / "docs/release-runbook.md"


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
        "0004_authoring_workspace",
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
