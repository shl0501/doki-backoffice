"""Backoffice git import must carry a v3-authored recommendation role through.

The importer derives ``promptRoles.replySuggestions`` and ``modelConfigs.reply_suggester``
from the authored bundle alone: no global default revision is injected, the pin comes from
``replySuggestions.modelConfigRevision``, and a bundle that authors the role without a
matching frame block is rejected.
"""

from __future__ import annotations

import copy
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

import scripts.import_git_authoring as import_cli
from app.domain.authoring import AuthoringProject
from app.services.validation import ValidationService
from scripts.import_git_authoring import CanonicalGitCompiler, ImportSourceInvalid
from scripts.prepare_locale_authoring import LocaleSource, prepare
from tests.test_import_git_authoring import FIXTURE_MODELS, _write_git_tree, _write_json
from tests.test_pack_validation import (
    FakeLedgerClient,
    FakeRepository,
    document,
    ledger,
    model_config,
    prompt_frame_v2_body,
    revision,
    revision_documents,
)

REPLY_MODEL_REVISION = "model-reply-suggester-r1"
REPLY_FRAME_REVISION = "split-frame-r5-v32"
# Actual-tree checks are opt-in: point this at a CHAT checkout's "data" directory to verify
# the real ACTIVE packs.  Nothing is hardcoded, so CI stays portable and only the synthetic
# fixture path runs by default.  The tree is read read-only (no database, no activation).
CHAT_AUTHORING_DATA_ENV = "RQC_CHAT_AUTHORING_TEST_DATA_DIR"


def _chat_authoring_data_dir() -> Path | None:
    configured = os.environ.get(CHAT_AUTHORING_DATA_ENV, "").strip()
    if not configured:
        return None
    candidate = Path(configured)
    return candidate if candidate.is_dir() else None


requires_chat_authoring_tree = pytest.mark.skipif(
    _chat_authoring_data_dir() is None,
    reason=f"{CHAT_AUTHORING_DATA_ENV} does not point at a CHAT content data directory",
)


def reply_role() -> dict:
    return {
        "promptVersion": "reply-suggestions-1-v1",
        "responseSchemaVersion": "reply-suggestions-v1",
        "modelConfigRevision": REPLY_MODEL_REVISION,
        "contract": "추천 답변 계약",
    }


def frame_v3() -> dict:
    frame = prompt_frame_v2_body()
    frame["schemaVersion"] = "prompt-frame-v3"
    frame["promptFrameRevision"] = REPLY_FRAME_REVISION
    frame["replySuggestions"] = {
        "instruction": "사용자가 그대로 보낼 수 있는 답변 후보를 만든다",
        "inputPolicyVersion": "reply-suggestion-input-policy-v1",
    }
    return frame


def v3_documents(
    *, reply_role_present: bool = True, frame_block_present: bool = True, reply_model: bool = True
) -> tuple:
    """Turn the canonical v2 fixture into the shape the new active packs publish."""

    documents = []
    for item in revision_documents():
        body = copy.deepcopy(item.body)
        if item.key.document_type == "SPLIT_PROMPT_BUNDLE":
            body["schemaVersion"] = "split-prompt-bundle-v3"
            body["frameRevision"] = REPLY_FRAME_REVISION
            if reply_role_present:
                body["replySuggestions"] = reply_role()
        elif item.key.document_type == "GENERATION_PROFILE":
            frame = frame_v3()
            if not frame_block_present:
                frame.pop("replySuggestions")
            body["promptFrame"] = frame
            if reply_role_present:
                body["promptRoles"]["replySuggestions"] = reply_role()
            if reply_model:
                body["modelConfigs"]["reply_suggester"] = model_config(REPLY_MODEL_REVISION)
        documents.append(document(item.key.document_type, item.key.document_key, body))
    return tuple(
        sorted(documents, key=lambda value: (value.key.document_type, value.key.document_key))
    )


def compiled_v3(tmp_path: Path, **kwargs) -> object:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir, v3_documents(**kwargs))
    return CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


def source_definitions(tmp_path: Path, **kwargs):
    """Write the v3 tree and read the raw definition map the source validator consumes."""

    data_dir = tmp_path / "data"
    _write_git_tree(data_dir, v3_documents(**kwargs))
    return data_dir, import_cli._GitSource(data_dir).definitions()


def generation_profiles(compiled) -> list[dict]:
    return [
        item.body for item in compiled.documents if item.key.document_type == "GENERATION_PROFILE"
    ]


def test_source_validation_accepts_a_reply_role_with_a_referenced_model_config(
    tmp_path: Path,
) -> None:
    """The authored reply role must close its model reference like every other role."""

    _data_dir, definitions = source_definitions(tmp_path)

    import_cli.validate_git_definition_tree(definitions)


def test_source_validation_rejects_a_reply_role_with_an_unknown_model_config(
    tmp_path: Path,
) -> None:
    data_dir, _definitions = source_definitions(tmp_path)
    bundle_path = data_dir / "split_prompt_bundles" / "bundle-1-r1.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    bundle["replySuggestions"]["modelConfigRevision"] = "model-reply-missing-r1"
    _write_json(bundle_path, bundle)

    with pytest.raises(ValueError, match="unknown modelConfigRevision model-reply-missing-r1"):
        import_cli.validate_git_definition_tree(import_cli._GitSource(data_dir).definitions())


@pytest.mark.parametrize("value", [None, "absent"], ids=("null", "absent"))
def test_source_validation_preserves_absent_or_null_reply_roles(
    tmp_path: Path, value: object
) -> None:
    """v1/v2 and v3-without-role bundles must keep validating unchanged."""

    data_dir, _definitions = source_definitions(tmp_path)
    for bundle_path in sorted((data_dir / "split_prompt_bundles").glob("*.json")):
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        if value == "absent":
            bundle.pop("replySuggestions", None)
        else:
            bundle["replySuggestions"] = None
        _write_json(bundle_path, bundle)

    import_cli.validate_git_definition_tree(import_cli._GitSource(data_dir).definitions())


def test_canonical_git_compiler_pins_the_authored_reply_role(tmp_path: Path) -> None:
    compiled = compiled_v3(tmp_path)

    profiles = generation_profiles(compiled)
    assert len(profiles) == 4
    for profile in profiles:
        assert profile["promptRoles"]["replySuggestions"] == reply_role()
        assert profile["modelConfigs"]["reply_suggester"]["configVersion"] == (REPLY_MODEL_REVISION)
        assert set(profile["modelConfigs"]) == {
            "dialogue",
            "assessor",
            "final",
            "user_final",
            "reply_suggester",
        }


def test_canonical_git_compiler_keeps_free_chat_roles_independent_of_the_reply_role(
    tmp_path: Path,
) -> None:
    compiled = compiled_v3(tmp_path)

    free_chat = [
        profile
        for profile in generation_profiles(compiled)
        if profile["promptRoles"]["assessment"] is None
    ]
    assert len(free_chat) == 1
    assert free_chat[0]["promptRoles"]["finalDialogue"] is None
    assert free_chat[0]["promptRoles"]["replySuggestions"] == reply_role()


def test_canonical_git_compiler_omits_reply_keys_when_the_bundle_does_not_author_them(
    tmp_path: Path,
) -> None:
    compiled = compiled_v3(tmp_path, reply_role_present=False, frame_block_present=False)

    profiles = generation_profiles(compiled)
    assert profiles
    for profile in profiles:
        assert "replySuggestions" not in profile["promptRoles"]
        assert "reply_suggester" not in profile["modelConfigs"]


def test_canonical_git_compiler_rejects_a_reply_role_without_a_frame_block(
    tmp_path: Path,
) -> None:
    with pytest.raises(ImportSourceInvalid, match="replySuggestions requires a frame block"):
        compiled_v3(tmp_path, frame_block_present=False)


def test_canonical_git_compiler_rejects_an_unknown_reply_model_config(tmp_path: Path) -> None:
    # The source-wide reference closure now rejects the dangling revision before the
    # compiler resolves it, so the failure surfaces with the same message as the other
    # roles instead of the later "missing model_config revision".
    with pytest.raises(ImportSourceInvalid, match="unknown modelConfigRevision"):
        compiled_v3(tmp_path, reply_model=False)


@pytest.mark.asyncio
async def test_compiled_v3_pack_validates_as_an_authoring_revision(tmp_path: Path) -> None:
    compiled = compiled_v3(tmp_path)
    repository = FakeRepository(revision(documents=compiled.documents))

    report = await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")

    assert report.character_uid is not None
    assert repository.saved is not None
    assert repository.saved[1] == "VALIDATED"


@requires_chat_authoring_tree
def test_actual_active_chat_content_tree_compiles_and_carries_the_reply_role() -> None:
    """End-to-end gate over the real ACTIVE packs, read straight from the git tree."""

    data_dir = _chat_authoring_data_dir()
    assert data_dir is not None
    compiler = CanonicalGitCompiler()
    source = LocaleSource(data_dir)
    quests = _current_active_quests(data_dir, source)
    assert quests
    packs = []
    for quest in quests:
        documents = compiler._documents(source, quest)
        ledger = import_cli._ledger_from_source(quest, documents)
        prepared = prepare(data_dir, quest.get("locale", "ko"), ledger, 1)
        assert {item["documentType"] for item in prepared["documents"]} == {
            document.key.document_type for document in documents
        }
        packs.append((quest, documents, ledger))

    chapter_count = 0
    for quest, documents, _ledger in packs:
        definitions = [item for item in documents if item.key.document_type == "CHAPTER_DEFINITION"]
        profiles = [item for item in documents if item.key.document_type == "GENERATION_PROFILE"]
        assert len(definitions) == len(profiles) == len(quest["chapters"])
        chapter_count += len(definitions)
        for profile in profiles:
            role = profile.body["promptRoles"]["replySuggestions"]
            assert role is not None
            assert profile.body["promptFrame"]["replySuggestions"] is not None
            assert (
                profile.body["modelConfigs"]["reply_suggester"]["configVersion"]
                == role["modelConfigRevision"]
            )

    assert chapter_count == sum(len(quest["chapters"]) for quest in quests)


def _current_active_quests(data_dir, source):
    manifest = json.loads((data_dir / "pointers/content-pointers-v2.json").read_text())
    return [
        source.definition("quest", p["revision"])
        for p in manifest["pointers"]
        if p["kind"] == "quest" and p["state"] == "ACTIVE"
    ]


class _QuestValidationRepository:
    """Minimal repository so the real service path can run without a database."""

    def __init__(self, candidate, project: AuthoringProject) -> None:
        self.candidate = candidate
        self.project = project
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


class _QuestLedgerClient:
    def __init__(self, ledger) -> None:
        self.ledger = ledger
        self.calls = 0

    async def get_authoring_ledger(self, platform_character_id: int):
        assert platform_character_id == self.ledger.platform_character_id
        self.calls += 1
        return self.ledger


@requires_chat_authoring_tree
@pytest.mark.asyncio
async def test_actual_active_chat_content_tree_validates_as_authoring_revisions() -> None:
    """Drive the real active packs through ValidationService, not the synthetic fixture."""

    data_dir = _chat_authoring_data_dir()
    assert data_dir is not None
    compiler = CanonicalGitCompiler()
    source = LocaleSource(data_dir)
    quests = _current_active_quests(data_dir, source)

    progression_total = 0
    free_chat_total = 0
    for quest in quests:
        documents = compiler._documents(source, quest)
        ledger = replace(
            import_cli._ledger_from_source(quest, documents),
            is_active=True,
            chat_ready=True,
        )
        revision = replace(
            import_cli._initial_revision(documents, ledger),
            id=f"revision-{ledger.character_uid}",
            project_id=f"project-{ledger.character_uid}",
        )
        project = AuthoringProject(
            id=revision.project_id,
            platform_character_id=ledger.platform_character_id,
            character_uid=ledger.character_uid,
            state="ACTIVE",
            workspace_version=1,
            latest_revision_id=revision.id,
            created_by="author-1",
            updated_by="author-1",
            ledger_snapshot=ledger,
        )
        repository = _QuestValidationRepository(revision, project)
        service = ValidationService(repository, _QuestLedgerClient(ledger))

        report = await service.validate_revision(revision.id)

        assert report.character_uid == ledger.character_uid
        assert report.findings == ()
        assert repository.saved is not None and repository.saved[1] == "VALIDATED"
        progression_total += len(report.progression_chapter_uids)
        free_chat_total += len(report.free_chat_chapter_uids)

    expected_progression = sum(
        source.definition("chapter_definition", b["chapterRevision"])["runtime"].get(
            "mode", "CHAPTER"
        )
        != "FREE_CHAT"
        for quest in quests
        for b in quest["chapters"]
    )
    assert progression_total == expected_progression
    assert progression_total + free_chat_total == sum(len(q["chapters"]) for q in quests)
