from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest
from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry

from relationship_quest_eval import causal_challenge_execution
from relationship_quest_eval.causal_challenge_langfuse import (
    CAUSAL_CHALLENGE_TASK_OUTPUT_SCHEMA_VERSION,
    CausalChallengeLangfuseError,
    CausalChallengeLangfuseGateway,
    build_causal_challenge_dataset_mirror,
    causal_challenge_scenario_evaluator,
    run_causal_challenge_experiment,
)
from relationship_quest_eval.causal_challenge_loader import (
    CausalChallengeDatasetLoader,
)
from relationship_quest_eval.completion_model_identity_policy import (
    CompletionModelIdentityPolicyError,
    load_completion_model_identity_policy,
)
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET = PROJECT_ROOT / "data" / "evaluation" / "character-chat-causal-challenge-v1.0.0"


class NotFoundError(Exception):
    pass


class _FakeClient:
    def __init__(self) -> None:
        self.dataset = None
        self.flush_count = 0

    def get_dataset(self, name):
        if self.dataset is None or self.dataset.name != name:
            raise NotFoundError(name)
        return self.dataset

    def create_dataset(self, *, name, description, metadata):
        self.dataset = SimpleNamespace(
            id="dataset-1",
            name=name,
            description=description,
            metadata=deepcopy(metadata),
            items=[],
        )
        return self.dataset

    def create_dataset_item(self, *, dataset_name, id, input, expected_output, metadata):
        assert self.dataset.name == dataset_name
        self.dataset.items.append(
            SimpleNamespace(
                id=id,
                input=deepcopy(input),
                expected_output=deepcopy(expected_output),
                metadata=deepcopy(metadata),
                status=SimpleNamespace(value="ACTIVE"),
            )
        )

    def flush(self):
        self.flush_count += 1


class _FakeExperimentGateway:
    def __init__(self, client) -> None:
        self.client = client
        self.kwargs = None

    def run_experiment(self, **kwargs):
        self.kwargs = kwargs
        return "experiment-result"


@pytest.fixture(scope="module")
def snapshot():
    return CausalChallengeDatasetLoader().load(DATASET)


def test_repository_mirror_has_exact_scenario_and_contract_coverage(snapshot) -> None:
    mirror = build_causal_challenge_dataset_mirror(snapshot)

    assert (
        mirror.dataset_name
        == "character-chat-causal-challenge-v1-0-0-claim-policy-v2-dev"
    )
    assert mirror.manifest_hash == snapshot.manifest_hash
    assert len(mirror.items) == 30
    assert len({item.item_id for item in mirror.items}) == 30
    assert sum(len(item.expected_output["responseContracts"]) for item in mirror.items) == 150
    assert all(item.metadata["split"] == "DEV" for item in mirror.items)


def test_sync_is_idempotent_and_rejects_hosted_drift(snapshot) -> None:
    mirror = build_causal_challenge_dataset_mirror(snapshot)
    client = _FakeClient()
    gateway = CausalChallengeLangfuseGateway(client)

    created = gateway.sync(mirror)
    unchanged = gateway.sync(mirror)

    assert created.status == "CREATED"
    assert unchanged.status == "UNCHANGED"
    assert created.item_count == 30
    assert client.flush_count == 1

    client.dataset.items[0].input["scenarioId"] = "drifted"
    with pytest.raises(CausalChallengeLangfuseError, match="contains drift"):
        gateway.sync(mirror)


def test_experiment_uses_hosted_items_one_at_a_time(snapshot) -> None:
    mirror = build_causal_challenge_dataset_mirror(snapshot)
    client = _FakeClient()
    CausalChallengeLangfuseGateway(client).sync(mirror)
    gateway = _FakeExperimentGateway(client)

    result = run_causal_challenge_experiment(
        gateway=gateway,
        mirror=mirror,
        repetition=2,
        run_name="causal-r02",
        task=lambda **_kwargs: {},
        scenario_ids=(snapshot.scenarios[0].scenario_id,),
    )

    assert result == "experiment-result"
    assert len(gateway.kwargs["data"]) == 1
    assert gateway.kwargs["max_concurrency"] == 3
    assert gateway.kwargs["metadata"]["repetition"] == "2"
    assert len(gateway.kwargs["evaluators"]) == 1


def test_langfuse_item_can_select_one_scenario_without_weakening_default(snapshot) -> None:
    scenario_id = snapshot.scenarios[0].scenario_id

    with pytest.raises(ValueError, match="include complete families"):
        causal_challenge_execution._selected_scenarios(snapshot, (scenario_id,))

    selected = causal_challenge_execution._selected_scenarios(
        snapshot,
        (scenario_id,),
        require_complete_families=False,
    )
    assert [scenario.scenario_id for scenario in selected] == [scenario_id]


def test_scenario_evaluator_emits_langfuse_scores() -> None:
    values = causal_challenge_scenario_evaluator(
        output={
            "schemaVersion": CAUSAL_CHALLENGE_TASK_OUTPUT_SCHEMA_VERSION,
            "hasDeterministicFailure": False,
            "hasJudgeFailure": True,
            "scenarioEvaluation": {
                "status": "FAIL",
                "requiredSatisfaction": 0.75,
                "criticalFailures": ["required meaning missing"],
                "reasons": ["contract failed"],
            },
        }
    )

    by_name = {value.name: value.value for value in values}
    assert by_name == {
        "causal_scenario_pass": 0.0,
        "causal_scenario_status": "FAIL",
        "causal_deterministic_failure": 0.0,
        "causal_judge_failure": 1.0,
        "causal_required_satisfaction": 0.75,
    }


def test_mutable_alias_escape_hatch_is_explicit_and_default_closed() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "dialogue-gemini-3-6-flash-minimal-v1"
    )
    binding = load_completion_model_identity_policy().binding_for(config)

    with pytest.raises(
        CompletionModelIdentityPolicyError,
        match="immutable resolved model snapshot",
    ):
        causal_challenge_execution._validate_immutable_completion_model(
            binding,
            model=config.model,
            context="test",
        )

    causal_challenge_execution._validate_immutable_completion_model(
        binding,
        model=config.model,
        context="test",
        allow_mutable_model_alias=True,
    )
