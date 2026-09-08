from __future__ import annotations

from types import SimpleNamespace

from relationship_quest_eval.langfuse_gateway import (
    LangfuseEvaluationGateway,
)
from relationship_quest_eval.loader import GoldenDatasetLoader
from relationship_quest_eval.models import GoldenSplit
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-seed-product-candidate-v1.1.0"


class NotFoundError(Exception):
    pass


class FakeLangfuseClient:
    def __init__(self) -> None:
        self.dataset = None
        self.items = []
        self.flush_count = 0

    def get_dataset(self, name: str):
        if self.dataset is None:
            raise NotFoundError(name)
        return self.dataset

    def create_dataset(self, *, name: str, description: str, metadata: dict):
        self.dataset = SimpleNamespace(
            id="dataset-1",
            name=name,
            description=description,
            metadata=metadata,
            items=self.items,
        )
        return self.dataset

    def create_dataset_item(self, **kwargs):
        self.items.append(SimpleNamespace(**kwargs))
        return self.items[-1]

    def flush(self) -> None:
        self.flush_count += 1


def test_sync_mirrors_only_dev_cases_with_stable_ids() -> None:
    snapshot = GoldenDatasetLoader().load(DATASET_DIR)
    client = FakeLangfuseClient()
    gateway = LangfuseEvaluationGateway(client)

    result = gateway.sync_dev_dataset(snapshot)

    dev_cases = snapshot.cases_for_split(GoldenSplit.DEV)
    assert result.dataset_name == "core-seed-product-candidate-v1-1-0-dev"
    assert result.item_count == len(dev_cases) == 27
    assert client.flush_count == 1
    assert {item.metadata["split"] for item in client.items} == {"DEV"}
    assert {item.metadata["caseId"] for item in client.items} == {
        case.case_id for case in dev_cases
    }
    assert len({item.id for item in client.items}) == len(client.items)
    assert all(item.expected_output["rubric"] for item in client.items)
