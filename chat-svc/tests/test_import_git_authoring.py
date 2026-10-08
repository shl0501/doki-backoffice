from __future__ import annotations

import asyncio
import copy
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

import scripts.import_git_authoring as import_cli
from app.config import Settings
from app.db.publisher import OverlayPublisher
from app.db.schema import (
    admin_metadata,
    audit_events,
    authoring_documents,
    authoring_projects,
    authoring_revision_documents,
    authoring_revisions,
    character_versions,
    content_drafts,
    content_metadata,
    content_release_head,
    content_releases,
    principals,
    role_bindings,
)
from app.db.session import DatabaseEngines
from app.domain.authoring import AuthoringLedger, ChapterSlot, PlatformLedgerMismatch
from app.main import create_app
from scripts.import_git_authoring import (
    AdminImportOutcome,
    CanonicalGitCompiler,
    CompiledGitAuthoring,
    ContentHeadSnapshot,
    GitAuthoringImporter,
    ImportAdminConflict,
    ImportCharacterNotFound,
    ImportContentVerificationFailed,
    ImportDigestMismatch,
    ImportResult,
    ImportSourceInvalid,
    ReadOnlyContentHeadReader,
    SqlAdminImporter,
    build_parser,
)
from tests.pg_safety import require_destructive_test_database
from tests.test_pack_validation import (
    documents_for_layout,
    ledger,
    revision,
    revision_documents,
)
from tests.test_release_rehearsal_pg import (
    _initial_revision as _rehearsal_initial_revision,
)
from tests.test_release_rehearsal_pg import _persona_only_revision

CHARACTER_UID = uuid.UUID("6db654b7-7f2f-4658-98a6-ff52af2dca57")
CHAPTER_UIDS = tuple(
    uuid.UUID(f"{number}0bb5d14-7ed0-4e84-bc87-a80c39442a61") for number in range(1, 5)
)
SECOND_CHARACTER_UID = uuid.UUID("7db654b7-7f2f-4658-98a6-ff52af2dca57")
SECOND_CHAPTER_UIDS = tuple(
    uuid.UUID(f"{number}1bb5d14-7ed0-4e84-bc87-a80c39442a61") for number in range(1, 5)
)
MATCHING_MANIFEST = "a" * 64
HEAD = "release-11111111111111111111111111111111"
# chat-svc manifest 재료(챕터 목록 재료에 언어가 들어간다)로 계산한 fixture release의 값.
FIXTURE_MANIFEST = "ad4a6f421c88f29940a6286cf9f4e629ffea8245b77b2506e9312f00f28a2747"
FIXTURE_MODELS = {
    "dialogue": "model-dialogue-r1",
    "assessor": "model-assessor-r1",
    "final": "model-final-r1",
    "user_final": "model-user-final-r1",
}
EMPTY_HEAD = "release-00000000000000000000000000000000"


def _ledger() -> AuthoringLedger:
    return AuthoringLedger(
        platform_character_id=42,
        character_uid=CHARACTER_UID,
        is_active=True,
        chat_ready=True,
        chapter_slots=(
            ChapterSlot(1, CHAPTER_UIDS[0], "CHAPTER", "STRANGER", 30, "one"),
            ChapterSlot(2, CHAPTER_UIDS[1], "CHAPTER", "ACQUAINTANCE", 30, "two"),
            ChapterSlot(3, CHAPTER_UIDS[2], "CHAPTER", "FLIRTING", 30, "three"),
            ChapterSlot(4, CHAPTER_UIDS[3], "FREE_CHAT", "DATING", None, "free"),
        ),
    )


class _LedgerClient:
    def __init__(self, ledgers: tuple[AuthoringLedger, ...] | None = None) -> None:
        self.ledgers = ledgers or (_ledger(),)
        self.calls = 0

    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger:
        assert platform_character_id == 42
        ledger_index = min(self.calls, len(self.ledgers) - 1)
        self.calls += 1
        return self.ledgers[ledger_index]


class _Compiler:
    def __init__(self, manifest_hash: str) -> None:
        self.manifest_hash = manifest_hash

    def compile(
        self, data_dir: Path, ledger: AuthoringLedger, locale: str = "ko"
    ) -> CompiledGitAuthoring:
        assert data_dir == Path("/explicit/git/data")
        assert ledger == _ledger()
        assert locale == "ko"
        return CompiledGitAuthoring(
            manifest_hash=self.manifest_hash,
            character_uid=CHARACTER_UID,
            documents=(),
        )


class _ContentReader:
    def __init__(self) -> None:
        self.head = ContentHeadSnapshot(HEAD, MATCHING_MANIFEST)
        self.reads = 0
        self.locked = False

    async def verified_head(self) -> ContentHeadSnapshot:
        self.reads += 1
        return self.head

    @asynccontextmanager
    async def locked_verified_head(self) -> AsyncIterator[ContentHeadSnapshot]:
        self.reads += 1
        self.locked = True
        try:
            yield self.head
        finally:
            self.locked = False


class _AdminImporter:
    def __init__(self) -> None:
        self.calls: list[tuple[CompiledGitAuthoring, AuthoringLedger, str]] = []

    async def import_initial(
        self,
        compiled: CompiledGitAuthoring,
        ledger: AuthoringLedger,
        actor: str,
    ) -> AdminImportOutcome:
        self.calls.append((compiled, ledger, actor))
        return AdminImportOutcome(
            project_id="project-imported",
            revision_id="revision-imported",
            replayed=False,
        )


def _write_json(path: Path, body: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(body, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_git_tree(root: Path, documents: tuple | None = None) -> None:
    documents = revision_documents() if documents is None else documents
    by_key = {document.key: document.body for document in documents}
    quest = by_key[next(key for key in by_key if key.document_type == "QUEST")]
    persona = by_key[next(key for key in by_key if key.document_type == "PERSONA")]
    _write_json(root / "quests" / f"{quest['questRevision']}.json", quest)
    _write_json(root / "personas" / f"{persona['revision']}.json", persona)
    _write_json(
        root / "pointers" / "content-pointers-v1.json",
        {
            "schemaVersion": "content-pointer-manifest-v1",
            "pointers": [
                {
                    "kind": "quest",
                    "key": quest["characterUid"],
                    "state": "ACTIVE",
                    "revision": quest["questRevision"],
                }
            ],
        },
    )
    written_frames: set[str] = set()
    written_models: set[str] = set()
    for document in documents:
        body = document.body
        if document.key.document_type == "CHAPTER_DEFINITION":
            _write_json(root / "chapter_definitions" / f"{body['chapterRevision']}.json", body)
        elif document.key.document_type == "RELATIONSHIP_PROFILE":
            _write_json(root / "relationship_profiles" / f"{body['revision']}.json", body)
        elif document.key.document_type == "CHAPTER_ASSET":
            _write_json(root / "chapters" / f"{body['chapterAssetId']}.json", body)
        elif document.key.document_type == "SPLIT_PROMPT_BUNDLE":
            _write_json(
                root / "split_prompt_bundles" / f"{body['splitPromptBundleRevision']}.json",
                body,
            )
        elif document.key.document_type == "GENERATION_PROFILE":
            frame = body["promptFrame"]
            frame_revision = frame["promptFrameRevision"]
            if frame_revision not in written_frames:
                _write_json(root / "prompt_frames" / f"{frame_revision}.json", frame)
                written_frames.add(frame_revision)
            for config in body["modelConfigs"].values():
                revision = config["configVersion"]
                if revision not in written_models:
                    _write_json(root / "models" / f"{revision}.json", config)
                    written_models.add(revision)


def _add_second_active_pack(root: Path, *, frame_revision: str) -> None:
    primary_frame_revision = "split-frame-r5-v12"
    old_frame_path = root / "prompt_frames" / "frame-r1.json"
    primary_frame = json.loads(old_frame_path.read_text(encoding="utf-8"))
    primary_frame["promptFrameRevision"] = primary_frame_revision
    _write_json(root / "prompt_frames" / f"{primary_frame_revision}.json", primary_frame)
    old_frame_path.unlink()
    if frame_revision != primary_frame_revision:
        second_frame = copy.deepcopy(primary_frame)
        second_frame["promptFrameRevision"] = frame_revision
        _write_json(root / "prompt_frames" / f"{frame_revision}.json", second_frame)

    for bundle_path in sorted((root / "split_prompt_bundles").glob("*.json")):
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        bundle["frameRevision"] = primary_frame_revision
        _write_json(bundle_path, bundle)

    quest_path = root / "quests" / "quest-r1.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    second_quest = copy.deepcopy(quest)
    second_quest["questRevision"] = "quest-second-r1"
    second_quest["characterUid"] = str(SECOND_CHARACTER_UID)
    second_quest["display"]["order"] = 2
    for index, binding in enumerate(second_quest["chapters"]):
        source_definition_path = root / "chapter_definitions" / f"{binding['chapterRevision']}.json"
        definition = json.loads(source_definition_path.read_text(encoding="utf-8"))
        source_bundle_revision = definition["splitPromptBundleRevision"]
        bundle = json.loads(
            (root / "split_prompt_bundles" / f"{source_bundle_revision}.json").read_text(
                encoding="utf-8"
            )
        )
        bundle_revision = f"{source_bundle_revision}-second"
        bundle["splitPromptBundleRevision"] = bundle_revision
        bundle["frameRevision"] = frame_revision
        _write_json(root / "split_prompt_bundles" / f"{bundle_revision}.json", bundle)
        chapter_revision = f"{binding['chapterRevision']}-second"
        definition["chapterRevision"] = chapter_revision
        definition["splitPromptBundleRevision"] = bundle_revision
        _write_json(root / "chapter_definitions" / f"{chapter_revision}.json", definition)
        binding["chapterUid"] = str(SECOND_CHAPTER_UIDS[index])
        binding["chapterRevision"] = chapter_revision
    _write_json(root / "quests" / "quest-second-r1.json", second_quest)

    pointer_path = root / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(pointer_path.read_text(encoding="utf-8"))
    manifest["pointers"].append(
        {
            "kind": "quest",
            "key": str(SECOND_CHARACTER_UID),
            "state": "ACTIVE",
            "revision": "quest-second-r1",
        }
    )
    _write_json(pointer_path, manifest)


def _add_unused_asset_pointer(root: Path, *, key: str, chapter_id: str) -> None:
    asset = json.loads((root / "chapters" / "asset-1-default.json").read_text(encoding="utf-8"))
    asset["chapterAssetId"] = "unused-asset-r1"
    asset["chapterId"] = chapter_id
    _write_json(root / "chapters" / "unused-asset-r1.json", asset)
    pointer_path = root / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(pointer_path.read_text(encoding="utf-8"))
    manifest["pointers"].append(
        {
            "kind": "chapter_asset",
            "key": key,
            "state": "ACTIVE",
            "revision": "unused-asset-r1",
        }
    )
    _write_json(pointer_path, manifest)


def test_canonical_git_compiler_maps_exact_source_files_to_authoring_documents(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)

    compiled = CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())

    expected = {
        document.key: (document.body, document.body_sha256) for document in revision_documents()
    }
    actual = {
        document.key: (document.body, document.body_sha256) for document in compiled.documents
    }
    assert actual == expected
    assert compiled.character_uid == CHARACTER_UID
    assert compiled.manifest_hash == FIXTURE_MANIFEST


def test_canonical_git_compiler_accepts_pointer_crlf_without_rewriting_source(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    pointer_path = data_dir / "pointers" / "content-pointers-v1.json"
    original_bytes = pointer_path.read_bytes().replace(b"\n", b"\r\n")
    pointer_path.write_bytes(original_bytes)

    compiled = CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())

    assert compiled.manifest_hash == FIXTURE_MANIFEST
    assert pointer_path.read_bytes() == original_bytes


def test_canonical_git_compiler_still_rejects_definition_crlf(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    definition_path = next((data_dir / "chapter_definitions").glob("*.json"))
    definition_path.write_bytes(definition_path.read_bytes().replace(b"\n", b"\r\n"))

    with pytest.raises(ImportSourceInvalid, match="encoding is not canonical"):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


@pytest.mark.parametrize(
    "audio_ref",
    [
        None,
        "d9c24e85-e626-4623-a812-3b378e30f99a",
        "api-svc/characters/42/openings/stage-1.mp3",
        "characters/42/openings/stage-1.mp3",
        "D9C24E85-E626-4623-A812-3B378E30F99A",
    ],
)
def test_canonical_git_compiler_reads_historical_opening_without_rewriting_source(
    tmp_path: Path, audio_ref: str | None
):
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    definition_path = next((data_dir / "chapter_definitions").glob("*.json"))
    historical = json.loads(definition_path.read_text(encoding="utf-8"))
    historical["chapterRevision"] = "historical-chapter-r1"
    historical["opening"] = {"text": "안녕하세요", "audioRef": audio_ref}
    historical_path = data_dir / "chapter_definitions" / "historical-chapter-r1.json"
    _write_json(historical_path, historical)
    original_bytes = historical_path.read_bytes()

    compiled = CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())

    assert compiled.manifest_hash == FIXTURE_MANIFEST
    assert historical_path.read_bytes() == original_bytes


@pytest.mark.parametrize(
    "audio_ref", ["https://cdn.test/opening.mp3", "/opening.mp3", "../opening.mp3", "a//b", "a\\b"]
)
def test_canonical_git_compiler_rejects_unsafe_historical_opening(
    tmp_path: Path, audio_ref: str
):
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    definition_path = next((data_dir / "chapter_definitions").glob("*.json"))
    historical = json.loads(definition_path.read_text(encoding="utf-8"))
    historical["chapterRevision"] = "historical-chapter-r1"
    historical["opening"] = {"text": "안녕하세요", "audioRef": audio_ref}
    _write_json(data_dir / "chapter_definitions" / "historical-chapter-r1.json", historical)

    with pytest.raises(ImportSourceInvalid, match="opening.audioRef"):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


def test_canonical_git_compiler_imports_current_writer_contract_and_historical_speech_edit(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    frame_path = data_dir / "prompt_frames" / "frame-r1.json"
    frame = json.loads(frame_path.read_text(encoding="utf-8"))
    frame["schemaVersion"] = "prompt-frame-v2"
    frame["writer"].update(
        {
            "openingTurnBlock": "{character_name}의 첫 말을 쓴다",
            "currentHistoryStatusBlocks": {
                "EMPTY": "현재 이력이 없다",
                "PRESENT": "현재 이력을 따른다",
            },
            "currentResponsePriority": "{character_name}의 {character_voice}를 우선한다",
        }
    )
    _write_json(frame_path, frame)
    historical_frame = copy.deepcopy(frame)
    historical_frame["promptFrameRevision"] = "split-frame-r5-v25"
    historical_frame["writer"].pop("currentHistoryStatusBlocks")
    historical_frame["writer"].pop("currentResponsePriority")
    historical_frame["writer"]["speechEdit"] = {
        "instruction": "{draft}의 의미를 유지하며 짧은 문장을 고른다",
        "targetSentenceCount": 2,
        "targetCharacters": 120,
        "maxSentenceCount": 4,
        "maxCharacters": 400,
    }
    _write_json(
        data_dir / "prompt_frames" / "split-frame-r5-v25.json",
        historical_frame,
    )
    for bundle_path in sorted((data_dir / "split_prompt_bundles").glob("*.json")):
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        bundle["compilerOptions"]["writerRegister"] = "v3"
        _write_json(bundle_path, bundle)

    compiled = CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())

    profiles = [
        item.body
        for item in compiled.documents
        if item.key.document_type == "GENERATION_PROFILE"
    ]
    assert profiles
    assert all(
        profile["promptRoles"]["compilerOptions"]["writerRegister"] == "v3"
        for profile in profiles
    )
    assert all(
        profile["promptFrame"]["writer"]["currentHistoryStatusBlocks"]
        == {"EMPTY": "현재 이력이 없다", "PRESENT": "현재 이력을 따른다"}
        for profile in profiles
    )
    assert all(
        profile["promptFrame"]["writer"]["currentResponsePriority"]
        == "{character_name}의 {character_voice}를 우선한다"
        for profile in profiles
    )


@pytest.mark.parametrize(
    "slots_and_targets",
    [
        (
            (
                ChapterSlot(1, CHAPTER_UIDS[0], "FREE_CHAT", "STRANGER", None, None),
                None,
            ),
        ),
        (
            (
                ChapterSlot(1, CHAPTER_UIDS[0], "FREE_CHAT", "STRANGER", None, None),
                "DATING",
            ),
            (
                ChapterSlot(2, CHAPTER_UIDS[1], "CHAPTER", "DATING", 30, None),
                "ACQUAINTANCE",
            ),
            (
                ChapterSlot(3, CHAPTER_UIDS[2], "FREE_CHAT", "ACQUAINTANCE", None, None),
                None,
            ),
        ),
    ],
    ids=("free-chat-only", "interleaved-multiple-free-chat"),
)
def test_canonical_git_compiler_accepts_variable_active_pack_layouts(
    tmp_path: Path, slots_and_targets
) -> None:
    data_dir = tmp_path / "data"
    documents = documents_for_layout(slots_and_targets)
    flexible_ledger = replace(ledger(), chapter_slots=tuple(item[0] for item in slots_and_targets))
    _write_git_tree(data_dir, documents)

    compiled = CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, flexible_ledger)

    compiled_quest = next(
        item.body for item in compiled.documents if item.key.document_type == "QUEST"
    )
    assert tuple(item["chapterUid"] for item in compiled_quest["chapters"]) == tuple(
        str(slot.chapter_uid) for slot, _target in slots_and_targets
    )
    assert {
        item.key.document_key
        for item in compiled.documents
        if item.key.document_type == "CHAPTER_DEFINITION"
    } == {str(slot.chapter_uid) for slot, _target in slots_and_targets}


def test_historical_git_import_rejects_chapter_bundle_opening_override(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    bundle_path = data_dir / "split_prompt_bundles" / "bundle-1-r1.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    bundle["dialogue"]["openingBlock"] = "{character_name}의 챕터 첫 말을 쓴다"
    _write_json(bundle_path, bundle)

    with pytest.raises(ValueError, match="turn block overrides are FREE_CHAT only"):
        import_cli.validate_git_definition_tree(import_cli._GitSource(data_dir).definitions())


def test_historical_git_import_requires_free_chat_bundle_overrides(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    bundle_path = data_dir / "split_prompt_bundles" / "bundle-4-r1.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    bundle["dialogue"].pop("turnBlock")
    bundle["dialogue"].pop("openingBlock")
    _write_json(bundle_path, bundle)

    with pytest.raises(ValueError, match="needs dialogue.turnBlock and openingBlock"):
        import_cli.validate_git_definition_tree(import_cli._GitSource(data_dir).definitions())


def test_canonical_git_compiler_rejects_null_target_before_a_following_chapter(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    definition_path = data_dir / "chapter_definitions" / "chapter-1-r1.json"
    definition = json.loads(definition_path.read_text(encoding="utf-8"))
    definition["runtime"]["targetStage"] = None
    _write_json(definition_path, definition)

    with pytest.raises(ValueError, match="stage chain breaks before chapter-2-r1"):
        import_cli.validate_git_definition_tree(import_cli._GitSource(data_dir).definitions())


def test_canonical_git_compiler_requires_an_active_quest_for_authoritative_uid(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    missing_ledger = replace(ledger(), character_uid=uuid.uuid4())

    with pytest.raises(ImportCharacterNotFound):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, missing_ledger)


def test_canonical_git_compiler_rejects_unknown_pointer_kind(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    pointer_path = data_dir / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(pointer_path.read_text(encoding="utf-8"))
    manifest["pointers"].append(
        {
            "kind": "model_config",
            "key": "dialogue",
            "state": "ACTIVE",
            "revision": "model-dialogue-r1",
        }
    )
    _write_json(pointer_path, manifest)

    with pytest.raises(ImportSourceInvalid, match="invalid pointer manifest entry"):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


def test_canonical_git_compiler_rejects_non_uuid_active_asset_pointer(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    _add_unused_asset_pointer(data_dir, key="not-a-uuid", chapter_id="not-a-uuid")

    with pytest.raises(
        ImportSourceInvalid,
        match="active chapter_asset pointer key must be a canonical UUID: not-a-uuid",
    ):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


def test_canonical_git_compiler_accepts_canonical_active_asset_pointer_key(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    _add_unused_asset_pointer(
        data_dir,
        key="11111111-1111-4111-8111-111111111111",
        chapter_id="UNUSED_CHAPTER",
    )

    compiled = CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())

    assert compiled.manifest_hash == FIXTURE_MANIFEST


def test_canonical_git_compiler_rejects_non_uuid_active_quest_pointer(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    pointer_path = data_dir / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(pointer_path.read_text(encoding="utf-8"))
    manifest["pointers"][0]["key"] = "not-a-uuid"
    _write_json(pointer_path, manifest)

    with pytest.raises(
        ImportSourceInvalid,
        match="active quest pointer key must be a canonical UUID: not-a-uuid",
    ):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


def test_canonical_git_compiler_allows_retired_legacy_pointer_key(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    pointer_path = data_dir / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(pointer_path.read_text(encoding="utf-8"))
    manifest["pointers"].append(
        {
            "kind": "chapter_asset",
            "key": "LEGACY_CHAPTER_ID",
            "state": "RETIRED",
            "revision": None,
        }
    )
    _write_json(pointer_path, manifest)

    compiled = CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())

    assert compiled.manifest_hash == FIXTURE_MANIFEST


def test_canonical_git_compiler_rejects_different_frames_across_active_packs(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    _add_second_active_pack(data_dir, frame_revision="split-frame-r5-v11")

    with pytest.raises(
        ImportSourceInvalid,
        match="active ko quest packs must use one prompt frame",
    ):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


def test_canonical_git_compiler_accepts_one_shared_frame_across_active_packs(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    _add_second_active_pack(data_dir, frame_revision="split-frame-r5-v12")

    compiled = CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())

    assert compiled.character_uid == CHARACTER_UID


def test_canonical_git_compiler_rejects_active_quest_without_display_order(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    quest_path = data_dir / "quests" / "quest-r1.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["display"]["order"] = None
    _write_json(quest_path, quest)

    with pytest.raises(
        ImportSourceInvalid,
        match="active quest quest-r1 is missing display.order",
    ):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


def test_canonical_git_compiler_rejects_duplicate_source_revision(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    asset = json.loads((data_dir / "chapters" / "asset-1-default.json").read_text(encoding="utf-8"))
    _write_json(data_dir / "chapters" / "duplicate.json", asset)

    with pytest.raises(ImportSourceInvalid, match="revision is declared by two files"):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


def test_canonical_git_compiler_rejects_activity_references(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    definition_path = data_dir / "chapter_definitions" / "chapter-1-r1.json"
    definition = json.loads(definition_path.read_text(encoding="utf-8"))
    definition["scene"]["activityRevision"] = "activity-r1"
    _write_json(definition_path, definition)

    with pytest.raises(ImportSourceInvalid, match="unknown activityRevision"):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


def test_canonical_git_compiler_rejects_unreferenced_invalid_model_config(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    _write_json(
        data_dir / "models" / "unused-invalid.json",
        {"configVersion": "unused-invalid"},
    )

    with pytest.raises(ImportSourceInvalid, match="MODEL_CONFIG"):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


def test_canonical_git_compiler_rejects_historical_chapter_uid_owner_change(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    active_quest_path = data_dir / "quests" / "quest-r1.json"
    historical = json.loads(active_quest_path.read_text(encoding="utf-8"))
    historical["questRevision"] = "historical-quest-r1"
    historical["characterUid"] = "11111111-1111-4111-8111-111111111111"
    _write_json(data_dir / "quests" / "historical-quest-r1.json", historical)

    with pytest.raises(ImportSourceInvalid, match="chapter owner changed"):
        CanonicalGitCompiler(FIXTURE_MODELS).compile(data_dir, ledger())


@pytest.mark.asyncio
async def test_import_refuses_digest_mismatch_before_admin_mutation() -> None:
    content = _ContentReader()
    admin = _AdminImporter()
    importer = GitAuthoringImporter(
        compiler=_Compiler("b" * 64),
        content_reader=content,
        admin_importer=admin,
        ledger_client=_LedgerClient(),
    )

    with pytest.raises(ImportDigestMismatch) as exc_info:
        await importer.import_pack(
            Path("/explicit/git/data"),
            platform_character_id=42,
            actor="migration-agent",
            apply=True,
        )

    assert exc_info.value.source_manifest_hash == "b" * 64
    assert exc_info.value.content_manifest_hash == MATCHING_MANIFEST
    assert content.reads == 1
    assert admin.calls == []


@pytest.mark.asyncio
async def test_import_never_changes_content_head() -> None:
    content = _ContentReader()
    admin = _AdminImporter()
    importer = GitAuthoringImporter(
        compiler=_Compiler(MATCHING_MANIFEST),
        content_reader=content,
        admin_importer=admin,
        ledger_client=_LedgerClient(),
    )
    before = content.head

    result = await importer.import_pack(
        Path("/explicit/git/data"),
        platform_character_id=42,
        actor="migration-agent",
        apply=True,
    )

    assert result.mode == "APPLIED"
    assert content.head == before
    assert len(admin.calls) == 1


@pytest.mark.asyncio
async def test_apply_holds_verified_content_guard_through_admin_commit() -> None:
    content = _ContentReader()

    class GuardCheckingAdmin(_AdminImporter):
        async def import_initial(
            self,
            compiled: CompiledGitAuthoring,
            ledger: AuthoringLedger,
            actor: str,
        ) -> AdminImportOutcome:
            assert content.locked is True
            return await super().import_initial(compiled, ledger, actor)

    admin = GuardCheckingAdmin()
    importer = GitAuthoringImporter(
        compiler=_Compiler(MATCHING_MANIFEST),
        content_reader=content,
        admin_importer=admin,
        ledger_client=_LedgerClient(),
    )

    await importer.import_pack(
        Path("/explicit/git/data"),
        platform_character_id=42,
        actor="migration-agent",
        apply=True,
    )

    assert content.locked is False


@pytest.mark.asyncio
async def test_changed_second_platform_ledger_prevents_first_admin_write() -> None:
    content = _ContentReader()
    admin = _AdminImporter()
    ledger_client = _LedgerClient((_ledger(), replace(_ledger(), chat_ready=False)))
    importer = GitAuthoringImporter(
        compiler=_Compiler(MATCHING_MANIFEST),
        content_reader=content,
        admin_importer=admin,
        ledger_client=ledger_client,
    )

    with pytest.raises(ImportAdminConflict, match="platform ledger changed"):
        await importer.import_pack(
            Path("/explicit/git/data"),
            platform_character_id=42,
            actor="migration-agent",
            apply=True,
        )

    assert ledger_client.calls == 2
    assert admin.calls == []


@pytest.mark.asyncio
async def test_default_dry_run_performs_no_admin_write() -> None:
    content = _ContentReader()
    admin = _AdminImporter()
    ledger_client = _LedgerClient()
    importer = GitAuthoringImporter(
        compiler=_Compiler(MATCHING_MANIFEST),
        content_reader=content,
        admin_importer=admin,
        ledger_client=ledger_client,
    )

    result = await importer.import_pack(
        Path("/explicit/git/data"),
        platform_character_id=42,
        actor="migration-agent",
    )

    assert result == ImportResult(
        mode="DRY_RUN",
        release_id=HEAD,
        manifest_hash=MATCHING_MANIFEST,
        project_id=None,
        revision_id=None,
        document_count=0,
        replayed=False,
    )
    assert ledger_client.calls == 1
    assert admin.calls == []


def _required_cli_args() -> list[str]:
    return [
        "--data-dir",
        "/explicit/git/data",
        "--platform-character-id",
        "42",
        "--actor",
        "migration-agent",
    ]


def test_cli_defaults_to_dry_run_and_apply_is_explicit() -> None:
    parser = build_parser()

    assert parser.parse_args(_required_cli_args()).apply is False
    assert parser.parse_args([*_required_cli_args(), "--dry-run"]).apply is False
    assert parser.parse_args([*_required_cli_args(), "--apply"]).apply is True


def test_cli_rejects_dry_run_and_apply_together_with_exact_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = build_parser()

    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args([*_required_cli_args(), "--dry-run", "--apply"])

    assert exc_info.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == (
        "import-git-authoring: error: argument --apply: not allowed with argument --dry-run"
    )


def test_cli_rejects_non_positive_platform_id_with_exact_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = build_parser()
    args = _required_cli_args()
    args[args.index("42")] = "0"

    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(args)

    assert exc_info.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == (
        "import-git-authoring: error: argument --platform-character-id: "
        "platform character ID must be a positive integer"
    )


def test_cli_rejects_blank_actor_with_exact_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = build_parser()
    args = _required_cli_args()
    args[args.index("migration-agent")] = "   "

    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(args)

    assert exc_info.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == (
        "import-git-authoring: error: argument --actor: actor must be non-empty"
    )


def test_cli_reports_authoritative_ledger_failure_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def missing_ledger(_args) -> ImportResult:
        raise PlatformLedgerMismatch()

    monkeypatch.setattr(import_cli, "_run_cli", missing_ledger)

    assert import_cli.main(_required_cli_args()) == 1
    assert capsys.readouterr().err == (
        "import-git-authoring: error: PLATFORM_LEDGER_MISMATCH: "
        "플랫폼 원장과 작성 프로젝트가 일치하지 않습니다.\n"
    )


@pytest_asyncio.fixture
async def pg_engines() -> AsyncIterator[tuple[AsyncEngine, AsyncEngine]]:
    database_url = os.environ.get("RQC_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("RQC_TEST_DATABASE_URL is not configured")
    admin_engine = create_async_engine(database_url)
    content_engine = create_async_engine(database_url)
    await require_destructive_test_database(database_url, admin_engine)
    async with admin_engine.begin() as connection:
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS admin CASCADE"))
        await connection.execute(sa.text("DROP SCHEMA IF EXISTS content CASCADE"))
        await connection.execute(sa.text("CREATE SCHEMA admin"))
        await connection.execute(sa.text("CREATE SCHEMA content"))
        await connection.run_sync(admin_metadata.create_all)
        await connection.run_sync(content_metadata.create_all)
        await connection.execute(
            sa.insert(principals).values(actor_id="migration-agent", status="ACTIVE")
        )
        await connection.execute(
            sa.insert(role_bindings).values(
                id="role-import-author",
                actor_id="migration-agent",
                role="AUTHOR",
                granted_by="migration-agent",
            )
        )
    try:
        yield admin_engine, content_engine
    finally:
        await content_engine.dispose()
        await admin_engine.dispose()


async def _seed_matching_content(content_engine: AsyncEngine) -> ContentHeadSnapshot:
    empty_manifest = "0831b9d1bb639c78b5ff0cd566da55ac701b6bc8c96a279f2e84265477fcf2a3"
    async with content_engine.begin() as connection:
        await connection.execute(
            sa.insert(content_releases).values(id=EMPTY_HEAD, manifest_hash=empty_manifest)
        )
        await connection.execute(
            sa.insert(content_release_head).values(singleton=1, release_id=EMPTY_HEAD)
        )
    candidate = replace(revision(), validation_state="VALIDATED")
    publisher = OverlayPublisher(content_engine)
    plan = await publisher.plan(candidate, EMPTY_HEAD)
    publication = await publisher.publish(
        candidate,
        EMPTY_HEAD,
        "seed",
        planned_manifest_hash=plan.manifest_hash,
    )
    assert publication.manifest_hash == FIXTURE_MANIFEST
    return ContentHeadSnapshot(publication.release_id, publication.manifest_hash)


class _InspectingContentReader(ReadOnlyContentHeadReader):
    transaction_read_only: str | None = None

    async def _read_verified_head(self, connection: AsyncConnection) -> ContentHeadSnapshot:
        self.transaction_read_only = await connection.scalar(sa.text("SHOW transaction_read_only"))
        return await super()._read_verified_head(connection)


@pytest.mark.pg
@pytest.mark.asyncio
async def test_content_head_is_verified_inside_a_database_read_only_transaction(
    pg_engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    _admin_engine, content_engine = pg_engines
    expected = await _seed_matching_content(content_engine)
    reader = _InspectingContentReader(content_engine)

    actual = await reader.verified_head()

    assert actual == expected
    assert reader.transaction_read_only == "on"


@pytest.mark.pg
@pytest.mark.asyncio
async def test_apply_guard_sets_read_only_before_taking_publisher_lock(
    pg_engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    _admin_engine, content_engine = pg_engines
    expected = await _seed_matching_content(content_engine)
    statements: list[str] = []

    def record_statement(_conn, _cursor, statement, _parameters, _context, _many) -> None:
        statements.append(statement)

    sa.event.listen(content_engine.sync_engine, "before_cursor_execute", record_statement)
    try:
        async with ReadOnlyContentHeadReader(content_engine).locked_verified_head() as actual:
            assert actual == expected
    finally:
        sa.event.remove(content_engine.sync_engine, "before_cursor_execute", record_statement)

    assert statements[0] == "SET TRANSACTION READ ONLY"
    assert statements[1].startswith("SELECT pg_advisory_xact_lock")


@pytest.mark.pg
@pytest.mark.asyncio
async def test_apply_blocks_publisher_head_change_until_admin_import_commits(
    tmp_path: Path,
    pg_engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    admin_engine, content_engine = pg_engines
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    expected_head = await _seed_matching_content(content_engine)
    publisher = OverlayPublisher(content_engine)
    candidate, _ = _persona_only_revision(_rehearsal_initial_revision())
    plan = await publisher.plan(candidate, expected_head.release_id)
    entered_admin = asyncio.Event()
    continue_admin = asyncio.Event()

    class BlockingAdminImporter:
        async def import_initial(
            self,
            compiled: CompiledGitAuthoring,
            current_ledger: AuthoringLedger,
            actor: str,
        ) -> AdminImportOutcome:
            entered_admin.set()
            await continue_admin.wait()
            return await SqlAdminImporter(admin_engine).import_initial(
                compiled,
                current_ledger,
                actor,
            )

    importer = GitAuthoringImporter(
        compiler=CanonicalGitCompiler(FIXTURE_MODELS),
        content_reader=ReadOnlyContentHeadReader(content_engine),
        admin_importer=BlockingAdminImporter(),
        ledger_client=_LedgerClient(),
    )
    import_task = asyncio.create_task(
        importer.import_pack(
            data_dir,
            platform_character_id=42,
            actor="migration-agent",
            apply=True,
        )
    )
    publish_task: asyncio.Task | None = None
    try:
        await asyncio.wait_for(entered_admin.wait(), timeout=2)
        publish_task = asyncio.create_task(
            publisher.publish(
                candidate,
                expected_head.release_id,
                "concurrent-publisher",
                planned_manifest_hash=plan.manifest_hash,
            )
        )
        await asyncio.sleep(0.1)
        assert publish_task.done() is False
        assert await publisher.current_head() == expected_head.release_id

        continue_admin.set()
        imported = await asyncio.wait_for(import_task, timeout=2)
        published = await asyncio.wait_for(publish_task, timeout=2)
    finally:
        continue_admin.set()
        if not import_task.done():
            import_task.cancel()
        if publish_task is not None and not publish_task.done():
            publish_task.cancel()

    assert imported.mode == "APPLIED"
    assert published.release_id != expected_head.release_id
    assert await publisher.current_head() == published.release_id


@pytest.mark.pg
@pytest.mark.asyncio
async def test_apply_atomically_imports_only_authoring_rows_and_replays(
    tmp_path: Path,
    pg_engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    admin_engine, content_engine = pg_engines
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    expected_head = await _seed_matching_content(content_engine)
    importer = GitAuthoringImporter(
        compiler=CanonicalGitCompiler(FIXTURE_MODELS),
        content_reader=ReadOnlyContentHeadReader(content_engine),
        admin_importer=SqlAdminImporter(admin_engine),
        ledger_client=_LedgerClient(),
    )
    async with content_engine.connect() as connection:
        before_head = await connection.scalar(
            sa.select(content_release_head.c.release_id).where(
                content_release_head.c.singleton == 1
            )
        )

    dry_run = await importer.import_pack(
        data_dir,
        platform_character_id=42,
        actor="migration-agent",
    )
    async with admin_engine.connect() as connection:
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_projects)) == 0
        )
    applied = await importer.import_pack(
        data_dir,
        platform_character_id=42,
        actor="migration-agent",
        apply=True,
    )
    replayed = await importer.import_pack(
        data_dir,
        platform_character_id=42,
        actor="migration-agent",
        apply=True,
    )

    assert dry_run.mode == "DRY_RUN"
    assert dry_run.project_id is None
    assert dry_run.revision_id is None
    assert applied.mode == "APPLIED"
    assert applied.release_id == expected_head.release_id
    assert applied.manifest_hash == FIXTURE_MANIFEST
    assert applied.replayed is False
    assert replayed == replace(applied, replayed=True)
    async with admin_engine.connect() as connection:
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_projects)) == 1
        )
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_documents))
            == len(revision_documents()) + 1
        )
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_revisions))
            == 1
        )
        assert await connection.scalar(
            sa.select(sa.func.count()).select_from(authoring_revision_documents)
        ) == len(revision_documents())
        assert await connection.scalar(sa.select(sa.func.count()).select_from(content_drafts)) == 0
        stored_revision = (
            (await connection.execute(sa.select(authoring_revisions))).mappings().one()
        )
        assert stored_revision["validation_state"] == "VALIDATED"
        assert stored_revision["validation_report"]["characterUid"] == str(CHARACTER_UID)
        stored_project = (await connection.execute(sa.select(authoring_projects))).mappings().one()
        assert stored_project["created_by"] == "migration-agent"
        assert stored_project["updated_by"] == "migration-agent"
        import_audits = (
            await connection.execute(
                sa.select(audit_events.c.action, audit_events.c.actor_id).where(
                    audit_events.c.action == "AUTHORING_IMPORT_APPLIED"
                )
            )
        ).all()
        assert import_audits == [("AUTHORING_IMPORT_APPLIED", "migration-agent")]
    async with content_engine.connect() as connection:
        after_head = await connection.scalar(
            sa.select(content_release_head.c.release_id).where(
                content_release_head.c.singleton == 1
            )
        )
    assert after_head == before_head


@pytest.mark.pg
@pytest.mark.asyncio
async def test_imported_revision_requires_db_author_role_before_authenticated_draft_bridge(
    tmp_path: Path,
    pg_engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    """An import author enters review through HTTP only after a durable AUTHOR grant."""

    admin_engine, content_engine = pg_engines
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    expected_head = await _seed_matching_content(content_engine)
    importer = GitAuthoringImporter(
        compiler=CanonicalGitCompiler(FIXTURE_MODELS),
        content_reader=ReadOnlyContentHeadReader(content_engine),
        admin_importer=SqlAdminImporter(admin_engine),
        ledger_client=_LedgerClient(),
    )
    async with admin_engine.begin() as connection:
        await connection.execute(
            sa.delete(role_bindings).where(role_bindings.c.actor_id == "migration-agent")
        )

    with pytest.raises(ImportAdminConflict, match="active AUTHOR"):
        await importer.import_pack(
            data_dir,
            platform_character_id=42,
            actor="migration-agent",
            apply=True,
        )
    async with admin_engine.connect() as connection:
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_projects)) == 0
        )

    async with admin_engine.begin() as connection:
        await connection.execute(
            sa.insert(role_bindings).values(
                id="role-import-author-restored",
                actor_id="migration-agent",
                role="AUTHOR",
                granted_by="migration-agent",
            )
        )
    imported = await importer.import_pack(
        data_dir,
        platform_character_id=42,
        actor="migration-agent",
        apply=True,
    )
    assert imported.revision_id is not None

    token = "test-backoffice-bearer-at-least-32-characters"
    settings = Settings(
        admin_database_url="postgresql+asyncpg://rqc_admin:test@localhost/rqc_test_import",
        content_database_url="postgresql+asyncpg://rqc_content:test@localhost/rqc_test_import",
        content_environment="staging",
        api_svc_base_url="http://localhost:8000",
        api_svc_admin_token="test-platform-admin-token",
        jwt_secret=token,
        debug=True,
    )
    app = create_app(settings, check_schema_on_startup=False)
    app.state.database_engines = DatabaseEngines(admin_engine, content_engine)
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Admin-Actor-Id": "migration-agent",
        "Idempotency-Key": "bridge-imported-revision-1",
    }
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/admin/v1/drafts",
            headers=headers,
            json={"authoringRevisionId": imported.revision_id},
        )
        assert created.status_code == 201
        assert created.json()["authoringRevisionId"] == imported.revision_id
        assert created.json()["state"] == "DRAFT"

    async with admin_engine.connect() as connection:
        revision_author = await connection.scalar(
            sa.select(authoring_revisions.c.created_by).where(
                authoring_revisions.c.id == imported.revision_id
            )
        )
        draft = (
            await connection.execute(
                sa.select(content_drafts.c.created_by, content_drafts.c.authoring_revision_id)
            )
        ).one()
        assert revision_author == "migration-agent"
        assert draft.created_by == revision_author
        assert draft.authoring_revision_id == imported.revision_id
    assert await OverlayPublisher(content_engine).current_head() == expected_head.release_id


@pytest.mark.pg
@pytest.mark.asyncio
async def test_import_audit_failure_rolls_back_all_authoring_rows(
    tmp_path: Path,
    pg_engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    admin_engine, content_engine = pg_engines
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    await _seed_matching_content(content_engine)

    class AuditFailureImporter(SqlAdminImporter):
        async def _append_import_audit(self, *_args, **_kwargs) -> None:
            raise RuntimeError("audit insert failed")

    importer = GitAuthoringImporter(
        compiler=CanonicalGitCompiler(FIXTURE_MODELS),
        content_reader=ReadOnlyContentHeadReader(content_engine),
        admin_importer=AuditFailureImporter(admin_engine),
        ledger_client=_LedgerClient(),
    )

    with pytest.raises(RuntimeError, match="audit insert failed"):
        await importer.import_pack(
            data_dir,
            platform_character_id=42,
            actor="migration-agent",
            apply=True,
        )

    async with admin_engine.connect() as connection:
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_projects)) == 0
        )
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_revisions))
            == 0
        )
        assert await connection.scalar(sa.select(sa.func.count()).select_from(audit_events)) == 0


@pytest.mark.pg
@pytest.mark.asyncio
async def test_digest_mismatch_rolls_back_before_any_admin_row(
    tmp_path: Path,
    pg_engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    admin_engine, content_engine = pg_engines
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    expected_head = await _seed_matching_content(content_engine)
    persona_path = data_dir / "personas" / "persona-r1.json"
    persona = json.loads(persona_path.read_text(encoding="utf-8"))
    persona["canon"]["facts"].append("RDS에는 없는 변경")
    _write_json(persona_path, persona)
    importer = GitAuthoringImporter(
        compiler=CanonicalGitCompiler(FIXTURE_MODELS),
        content_reader=ReadOnlyContentHeadReader(content_engine),
        admin_importer=SqlAdminImporter(admin_engine),
        ledger_client=_LedgerClient(),
    )

    with pytest.raises(ImportDigestMismatch):
        await importer.import_pack(
            data_dir,
            platform_character_id=42,
            actor="migration-agent",
            apply=True,
        )

    async with admin_engine.connect() as connection:
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_projects)) == 0
        )
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_documents))
            == 0
        )
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_revisions))
            == 0
        )
    assert await OverlayPublisher(content_engine).current_head() == expected_head.release_id


@pytest.mark.pg
@pytest.mark.asyncio
async def test_content_verification_failure_prevents_all_admin_rows(
    tmp_path: Path,
    pg_engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    admin_engine, content_engine = pg_engines
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    await _seed_matching_content(content_engine)
    async with content_engine.begin() as connection:
        await connection.execute(sa.update(character_versions).values(persona={"tampered": True}))
    importer = GitAuthoringImporter(
        compiler=CanonicalGitCompiler(FIXTURE_MODELS),
        content_reader=ReadOnlyContentHeadReader(content_engine),
        admin_importer=SqlAdminImporter(admin_engine),
        ledger_client=_LedgerClient(),
    )

    with pytest.raises(ImportContentVerificationFailed):
        await importer.import_pack(
            data_dir,
            platform_character_id=42,
            actor="migration-agent",
            apply=True,
        )

    async with admin_engine.connect() as connection:
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_projects)) == 0
        )
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_documents))
            == 0
        )
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_revisions))
            == 0
        )


@pytest.mark.pg
@pytest.mark.asyncio
async def test_conflicting_existing_project_fails_without_partial_import(
    tmp_path: Path,
    pg_engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    admin_engine, content_engine = pg_engines
    data_dir = tmp_path / "data"
    _write_git_tree(data_dir)
    await _seed_matching_content(content_engine)
    async with admin_engine.begin() as connection:
        await connection.execute(
            sa.insert(authoring_projects).values(
                id="project-preexisting",
                platform_character_id=42,
                character_uid=CHARACTER_UID,
                state="ACTIVE",
                workspace_version=1,
                created_by="migration-agent",
                updated_by="migration-agent",
            )
        )
    importer = GitAuthoringImporter(
        compiler=CanonicalGitCompiler(FIXTURE_MODELS),
        content_reader=ReadOnlyContentHeadReader(content_engine),
        admin_importer=SqlAdminImporter(admin_engine),
        ledger_client=_LedgerClient(),
    )

    with pytest.raises(ImportAdminConflict):
        await importer.import_pack(
            data_dir,
            platform_character_id=42,
            actor="migration-agent",
            apply=True,
        )

    async with admin_engine.connect() as connection:
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_projects)) == 1
        )
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_documents))
            == 0
        )
        assert (
            await connection.scalar(sa.select(sa.func.count()).select_from(authoring_revisions))
            == 0
        )
