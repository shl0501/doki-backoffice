from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from relationship_quest_eval.chapter_draft import (
    ChapterDraftError,
    LangfuseChapterDraftService,
    default_import_directory,
)
from relationship_quest_eval.chapter_loader import GoldenChapterDatasetLoader
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v3.1.0"
DATASET_V4_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v4.0.0"


class NotFoundError(Exception):
    pass


class FakeLangfuseClient:
    def __init__(self) -> None:
        self.dataset = None
        self.items: list[SimpleNamespace] = []
        self.flush_count = 0

    def get_dataset(self, name: str):
        if self.dataset is None or self.dataset.name != name:
            raise NotFoundError(name)
        return self.dataset

    def create_dataset(self, **kwargs):
        self.dataset = SimpleNamespace(
            id="chapter-draft-1",
            items=self.items,
            version=datetime(2026, 8, 4, 4, 0, tzinfo=UTC),
            **kwargs,
        )
        return self.dataset

    def create_dataset_item(self, **kwargs):
        item = SimpleNamespace(status=SimpleNamespace(value="ACTIVE"), **kwargs)
        self.items.append(item)
        return item

    def flush(self) -> None:
        self.flush_count += 1


def _published_draft():
    snapshot = GoldenChapterDatasetLoader().load(DATASET_DIR)
    client = FakeLangfuseClient()
    service = LangfuseChapterDraftService(client)
    result = service.publish(snapshot=snapshot)
    return snapshot, client, service, result


def test_publish_creates_editable_schema_backed_chapter_items() -> None:
    snapshot, client, service, result = _published_draft()

    assert result.status == "CREATED"
    assert result.item_count == len(snapshot.scenarios) == 5
    assert client.flush_count == 1
    assert client.dataset.metadata["workflowVersion"] == "solo-chapter-draft-v1"
    assert client.dataset.input_schema["properties"]["turns"]["minItems"] == 15
    assert set(client.items[0].expected_output) == {
        "expectation",
        "rubric",
        "labelRationale",
    }

    repeated = service.publish(snapshot=snapshot)

    assert repeated.status == "UNCHANGED"
    assert client.flush_count == 1


def test_publish_refuses_to_overwrite_a_langfuse_edit() -> None:
    snapshot, client, service, _ = _published_draft()
    client.items[0].input = deepcopy(client.items[0].input)
    client.items[0].input["turns"][0]["userMessage"] = "Langfuse에서 수정한 발화"

    with pytest.raises(ChapterDraftError, match="contains edits"):
        service.publish(snapshot=snapshot)


def test_publish_v4_exposes_context_and_confirmation_contract() -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V4_DIR)
    client = FakeLangfuseClient()

    result = LangfuseChapterDraftService(client).publish(
        snapshot=snapshot,
        dataset_name="relationship-quest/chapter-golden-v4-context-draft",
    )

    assert result.item_count == 10
    assert "meetingContext" in client.dataset.input_schema["required"]
    expected_schema = client.dataset.expected_output_schema["properties"][
        "expectation"
    ]
    assert "expectedConfirmationPath" in expected_schema["required"]
    assert "expectedCharacterAct" in expected_schema["required"]
    assert client.items[0].input["meetingContext"] in {
        "ARRANGED_INTRODUCTION",
        "CHANCE_ENCOUNTER",
    }
    assert client.items[0].expected_output["expectation"][
        "expectedConfirmationPath"
    ] in {"USER_PROPOSE_CHARACTER_ACCEPT", "CHARACTER_PROPOSE"}


def test_import_creates_new_immutable_repository_version(tmp_path: Path) -> None:
    snapshot, client, service, _ = _published_draft()
    target_item = next(
        item
        for item in client.items
        if item.input["scenarioId"] == "first_meeting_appearance_to_musical_late_pass_02"
    )
    target_item.input = deepcopy(target_item.input)
    target_item.input["turns"][0]["userMessage"] = "수정된 첫 만남 발화입니다."
    output = tmp_path / "core-chapter-golden-v3.2.0"

    result = service.import_as_new_version(
        base_snapshot=snapshot,
        output_directory=output,
        new_version="3.2.0",
        now=lambda: datetime(2026, 8, 4, 5, 0, tzinfo=UTC),
    )

    assert result.status == "CREATED"
    assert result.output_directory == output.resolve()
    imported = GoldenChapterDatasetLoader().load(output)
    assert imported.manifest.version == "3.2.0"
    assert len(imported.scenarios) == 5
    changed = imported.scenario_map()[target_item.input["scenarioId"]]
    assert changed.turns[0].user_message == "수정된 첫 만남 발화입니다."
    provenance = json.loads((output / "langfuse-import.json").read_text())
    assert provenance["draftDatasetId"] == "chapter-draft-1"
    assert provenance["baseManifestHash"] == snapshot.manifest_hash


def test_import_unchanged_draft_does_not_create_a_version(tmp_path: Path) -> None:
    snapshot, _, service, _ = _published_draft()
    output = tmp_path / "core-chapter-golden-v3.2.0"

    result = service.import_as_new_version(
        base_snapshot=snapshot,
        output_directory=output,
        new_version="3.2.0",
    )

    assert result.status == "NO_CHANGES"
    assert result.output_directory is None
    assert not output.exists()


def test_import_v4_preserves_context_and_confirmation_contract(tmp_path: Path) -> None:
    snapshot = GoldenChapterDatasetLoader().load(DATASET_V4_DIR)
    client = FakeLangfuseClient()
    service = LangfuseChapterDraftService(client)
    draft_name = "relationship-quest/chapter-golden-v4-context-draft"
    service.publish(snapshot=snapshot, dataset_name=draft_name)
    target_item = client.items[0]
    target_item.expected_output = deepcopy(target_item.expected_output)
    target_item.expected_output["labelRationale"] += " Langfuse edit."
    output = tmp_path / "core-chapter-golden-v4.1.0"

    result = service.import_as_new_version(
        base_snapshot=snapshot,
        output_directory=output,
        new_version="4.1.0",
        dataset_name=draft_name,
        now=lambda: datetime(2026, 8, 4, 8, 0, tzinfo=UTC),
    )

    assert result.status == "CREATED"
    imported = GoldenChapterDatasetLoader().load(output)
    scenario = imported.scenario_map()[target_item.input["scenarioId"]]
    assert scenario.meeting_context.value == target_item.input["meetingContext"]
    assert scenario.expectation.expected_confirmation_path.value == (
        target_item.expected_output["expectation"]["expectedConfirmationPath"]
    )
    assert scenario.expectation.expected_character_act.value == (
        target_item.expected_output["expectation"]["expectedCharacterAct"]
    )


def test_import_rejects_invalid_remote_item_before_writing(tmp_path: Path) -> None:
    snapshot, client, service, _ = _published_draft()
    client.items[0].expected_output = {"expectation": {}}
    output = tmp_path / "core-chapter-golden-v3.2.0"

    with pytest.raises(ChapterDraftError, match="expectedOutput fields differ"):
        service.import_as_new_version(
            base_snapshot=snapshot,
            output_directory=output,
            new_version="3.2.0",
        )

    assert not output.exists()


def test_default_import_directory_replaces_version_suffix() -> None:
    assert default_import_directory(DATASET_DIR, "3.2.0") == (
        DATASET_DIR.parent / "core-chapter-golden-v3.2.0"
    )
