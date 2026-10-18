from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.domain.authoring import AuthoringDocument, AuthoringLedger, AuthoringProject, DocumentKey
from app.services.git_source_validation import validate_git_definition_tree
from app.services.revisions import (
    AuthoringRevision,
    ChangeScope,
    ChangeType,
    RevisionDocument,
    build_revision,
    snapshot_digest,
)
from app.services.validation import canonical_digest, validate_snapshot

FIXTURES = Path(__file__).parent / "fixtures" / "hindi-closure"


@pytest.mark.parametrize("slug", ("han-somin", "lee-haeun", "lee-seoyeon", "park-sera", "seo-jian"))
def test_git_tree_validates_v6_persona(slug):
    pack = json.loads((FIXTURES / f"{slug}.json").read_text())
    persona = next(item["body"] for item in pack["documents"] if item["documentType"] == "PERSONA")
    validate_git_definition_tree({("persona", persona["revision"]): persona})


def test_git_tree_rejects_invalid_v6_persona():
    pack = json.loads((FIXTURES / "han-somin.json").read_text())
    persona = next(item["body"] for item in pack["documents"] if item["documentType"] == "PERSONA")
    invalid = {key: value for key, value in persona.items() if key != "facts"}
    with pytest.raises(ValueError, match="PERSONA"):
        validate_git_definition_tree({("persona", persona["revision"]): invalid})


def hindi_revision(slug: str = "han-somin"):
    pack = json.loads((FIXTURES / f"{slug}.json").read_text())
    ledger = AuthoringLedger.from_json(pack["ledger"])
    documents = tuple(
        RevisionDocument(
            DocumentKey(item["documentType"], item["documentKey"]),
            item["body"],
            canonical_digest(item["body"]),
        )
        for item in pack["documents"]
    )
    revision = AuthoringRevision(
        "revision-hi",
        "project-hi",
        1,
        None,
        ChangeType.INITIAL_CHARACTER,
        None,
        snapshot_digest(documents),
        "PENDING",
        None,
        "author",
        documents,
        ChangeScope(
            ChangeType.INITIAL_CHARACTER,
            True,
            tuple(slot.chapter_uid for slot in ledger.chapter_slots),
            True,
        ),
    )
    return revision, ledger


@pytest.mark.parametrize("slug", ("han-somin", "lee-haeun", "lee-seoyeon", "park-sera", "seo-jian"))
def test_real_hindi_closure_passes_canonical_validation_without_losing_locale(slug):
    revision, ledger = hindi_revision(slug)
    report = validate_snapshot(revision, ledger)
    assert not report.findings
    assert len(report.progression_chapter_uids) == 3
    assert len(report.free_chat_chapter_uids) == 1
    assert (
        next(d.body for d in revision.documents if d.key.document_type == "QUEST")["locale"] == "hi"
    )


def test_mixed_locale_closure_is_rejected_before_promotion():
    revision, ledger = hindi_revision()
    documents = tuple(
        replace(
            d,
            body={**d.body, "locale": "en"},
            body_sha256=canonical_digest({**d.body, "locale": "en"}),
        )
        if d.key.document_type == "PERSONA"
        else d
        for d in revision.documents
    )
    revision = replace(revision, documents=documents, snapshot_digest=snapshot_digest(documents))
    with pytest.raises(ValueError, match="PERSONA:locale"):
        validate_snapshot(revision, ledger)


def test_existing_workspace_can_snapshot_an_entire_new_locale_as_quest_revision():
    current, ledger = hindi_revision()
    previous_docs = tuple(
        replace(
            d,
            body={**d.body, "locale": "ko"},
            body_sha256=canonical_digest({**d.body, "locale": "ko"}),
        )
        if d.key.document_type != "GENERATION_PROFILE"
        else d
        for d in current.documents
    )
    previous = replace(
        current,
        id="revision-ko",
        documents=previous_docs,
        snapshot_digest=snapshot_digest(previous_docs),
    )
    project = AuthoringProject(
        "project-hi", 1, ledger.character_uid, "ACTIVE", 2, previous.id, "author", "author", ledger
    )
    authored = tuple(
        AuthoringDocument(project.id, d.key, d.body, d.body_sha256) for d in current.documents
    )
    created = build_revision(
        project=project,
        documents=authored,
        previous_revision=previous,
        intent=ChangeType.QUEST_REVISION,
        target_key="main",
        ledger=ledger,
        created_by="author",
        revision_number=2,
        revision_id="revision-hi-2",
    )
    assert created.scope.kind is ChangeType.QUEST_REVISION
    assert created.scope.character_changed
    assert created.scope.quest_changed
    assert set(created.scope.chapter_uids) == {s.chapter_uid for s in ledger.chapter_slots}
    assert previous.documents == previous_docs


def test_prepare_command_preserves_the_real_hindi_asset_closure(tmp_path):
    import subprocess
    import sys

    revision, ledger = hindi_revision()
    directories = {
        "QUEST": ("quests", "questRevision"),
        "PERSONA": ("personas", "revision"),
        "CHAPTER_DEFINITION": ("chapter_definitions", "chapterRevision"),
        "RELATIONSHIP_PROFILE": ("relationship_profiles", "revision"),
        "CHAPTER_ASSET": ("chapters", "chapterAssetId"),
        "SPLIT_PROMPT_BUNDLE": ("split_prompt_bundles", "splitPromptBundleRevision"),
    }

    def write(directory, field, body):
        folder = tmp_path / "data" / directory
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{body[field]}.json").write_text(json.dumps(body, ensure_ascii=False))

    for document in revision.documents:
        if document.key.document_type == "GENERATION_PROFILE":
            write("prompt_frames", "promptFrameRevision", document.body["promptFrame"])
            for config in document.body["modelConfigs"].values():
                write("models", "configVersion", config)
        else:
            directory, field = directories[document.key.document_type]
            write(directory, field, document.body)
    quest = next(d.body for d in revision.documents if d.key.document_type == "QUEST")
    pointers = tmp_path / "data" / "pointers"
    pointers.mkdir()
    (pointers / "content-pointers-v2.json").write_text(
        json.dumps(
            {
                "schemaVersion": "content-pointer-manifest-v2",
                "pointers": [
                    {
                        "kind": "quest",
                        "key": str(ledger.character_uid),
                        "locale": "hi",
                        "state": "ACTIVE",
                        "revision": quest["questRevision"],
                    }
                ],
            }
        )
    )
    ledger_file = tmp_path / "ledger.json"
    ledger_file.write_text(json.dumps(ledger.to_json()))
    output = tmp_path / "bundle.json"
    result = subprocess.run(
        [
            sys.executable,
            "scripts/prepare_locale_authoring.py",
            "--data-dir",
            str(tmp_path / "data"),
            "--locale",
            "hi",
            "--ledger-file",
            str(ledger_file),
            "--workspace-version",
            "7",
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    prepared = json.loads(output.read_text())
    assert prepared["expectedWorkspaceVersion"] == 7
    actual = {(d["documentType"], d["documentKey"]): d["body"] for d in prepared["documents"]}
    # CHAPTER_ASSET의 key suffix는 background 이름으로 정규화되지만 원문은 동일하다.
    assert sorted((t, canonical_digest(b)) for (t, _key), b in actual.items()) == sorted(
        (d.key.document_type, d.body_sha256) for d in revision.documents
    )
    assert {(t, k): b for (t, k), b in actual.items() if t != "CHAPTER_ASSET"} == {
        (d.key.document_type, d.key.document_key): d.body
        for d in revision.documents
        if d.key.document_type != "CHAPTER_ASSET"
    }


def test_new_language_persona_requires_full_journey_evidence():
    from app.services.validation import required_evidence

    revision, ledger = hindi_revision()
    report = validate_snapshot(revision, ledger)
    scope = replace(revision.scope, kind=ChangeType.QUEST_REVISION)
    requirements = required_evidence(scope, report)
    journeys = [r for r in requirements if r.scenario == "FULL_JOURNEY"]
    assert {r.identity for r in journeys} == {"journey-1", "journey-2"}
    assert {r.identity for r in requirements if r.scenario == "FREE_CHAT_BACKGROUND"} == {
        "REHEARSAL_ROOM",
        "CAFE",
        "PARK",
    }
