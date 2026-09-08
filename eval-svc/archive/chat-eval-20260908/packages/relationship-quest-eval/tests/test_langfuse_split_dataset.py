from __future__ import annotations

from types import SimpleNamespace

from relationship_quest_eval.first_date_golden_loader import (
    load_first_date_golden,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.split_golden_loader import SplitGoldenDatasetLoader
from relationship_quest_eval.split_langfuse_gateway import (
    LangfuseSplitDatasetGateway,
)

PROJECT_ROOT = repo_root()
DATASET_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
)
FIRST_DATE_DATASET_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"
)


class NotFoundError(Exception):
    pass


class FakeLangfuseClient:
    def __init__(self) -> None:
        self.dataset = None
        self.items = []
        self.flush_count = 0

    def get_dataset(self, name: str):
        if self.dataset is None or self.dataset.name != name:
            raise NotFoundError(name)
        return self.dataset

    def create_dataset(self, **kwargs):
        self.dataset = SimpleNamespace(id="split-dataset-1", items=self.items, **kwargs)
        return self.dataset

    def create_dataset_item(self, **kwargs):
        item = SimpleNamespace(**kwargs)
        self.items.append(item)
        return item

    def flush(self) -> None:
        self.flush_count += 1


def test_split_dataset_sync_is_repository_backed_and_idempotent() -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)
    client = FakeLangfuseClient()
    gateway = LangfuseSplitDatasetGateway(client)

    created = gateway.sync_dev_dataset(snapshot)
    unchanged = gateway.sync_dev_dataset(snapshot)

    assert created.status == "CREATED"
    assert unchanged.status == "UNCHANGED"
    assert created.item_count == unchanged.item_count == 14
    assert client.flush_count == 1
    assert client.dataset.metadata["manifestHash"] == snapshot.manifest_hash
    assert client.dataset.metadata["sourceOfTruth"] == "repository"
    assert client.items[0].input["turns"]
    assert set(client.items[0].expected_output) == {"expectation", "rubric"}


def test_first_date_dataset_sync_mirrors_ch2_manifest_and_beat_expectations() -> None:
    snapshot = load_first_date_golden(FIRST_DATE_DATASET_DIR)
    client = FakeLangfuseClient()
    gateway = LangfuseSplitDatasetGateway(client)

    created = gateway.sync_first_date_dev_dataset(snapshot)
    unchanged = gateway.sync_first_date_dev_dataset(snapshot)

    assert created.status == "CREATED"
    assert unchanged.status == "UNCHANGED"
    assert created.item_count == unchanged.item_count == 12
    assert created.dataset_name == "core-first-date-split-chapter-golden-v0-2-0-dev"
    metadata = client.dataset.metadata
    assert metadata["chapterId"] == "FIRST_DATE_MUSICAL"
    assert metadata["personaRevision"] == "han-seoyun-musical-r4"
    assert metadata["manifestHash"] == snapshot.manifest_hash
    assert metadata["sourceOfTruth"] == "repository"
    by_scenario = {item.input["scenarioId"]: item for item in client.items}
    expectation = by_scenario["first_date_select_and_confirm_pass_01"].expected_output[
        "expectation"
    ]
    assert expectation["expectedBeatVariant"] == "WITH_SELECTION"
    assert expectation["expectedSelectedCandidateId"] == "moonlight-library"
    assert expectation["requiresAffectionDisclosed"] is True
