from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient

from relationship_quest_eval.live import (
    LiveEvaluationRequest,
    LiveEvaluationRunner,
)
from relationship_quest_eval.loader import GoldenDatasetLoader
from relationship_quest_eval.models import GoldenSplit
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-seed-product-candidate-v1.1.0"


def _no_impact_payload() -> dict[str, object]:
    return {
        "schemaVersion": "core-turn-proposal-v1",
        "dialogue": "그렇게 느낄 수도 있죠. 어떤 작품을 보셨어요?",
        "assessment": {
            "impacts": [],
            "flagCandidates": [],
            "blockerCandidates": [],
            "meaningful": False,
        },
    }


def test_live_runner_writes_immutable_reproducible_artifacts(tmp_path: Path) -> None:
    snapshot = GoldenDatasetLoader().load(DATASET_DIR)
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )
    times = iter(
        (
            datetime(2026, 8, 1, 1, 0, tzinfo=UTC),
            datetime(2026, 8, 1, 1, 1, tzinfo=UTC),
        )
    )
    ticks = iter((1_000_000, 6_000_000))
    output = tmp_path / "run-001"
    runner = LiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        client=StubStructuredAuthorClient(
            [_no_impact_payload()],
            streamed=True,
            time_to_first_token_ms=2,
            provider_latency_ms=4,
        ),
        model_config=config,
        output_directory=output,
        now=lambda: next(times),
        monotonic_ns=lambda: next(ticks),
    )

    outcome = runner.run(
        LiveEvaluationRequest(
            run_id="run-001",
            split=GoldenSplit.DEV,
            repetitions=1,
            case_ids=("first_meeting_musical_tease_01",),
        )
    )

    assert outcome.summary["runStatus"] == "COMPLETED"
    assert outcome.summary["deterministicPassed"] == 1
    assert outcome.summary["latencyMs"]["p95"] == 5
    assert outcome.summary["timeToFirstTokenMs"] == {
        "sampleCount": 1,
        "missingCount": 0,
        "min": 2,
        "p50": 2,
        "p95": 2,
        "max": 2,
    }
    assert outcome.case_results[0]["streamed"] is True
    assert outcome.case_results[0]["providerLatencyMs"] == 4
    assert set(path.name for path in output.iterdir()) == {
        "run-config.json",
        "raw-generations.jsonl",
        "case-results.jsonl",
        "summary.json",
    }
    run_config = json.loads((output / "run-config.json").read_text())
    raw = json.loads((output / "raw-generations.jsonl").read_text())
    assert run_config["dataset"]["manifestHash"] == snapshot.manifest_hash
    assert run_config["prompt"]["bundleVersion"] == "core-dating-product-combined-v2"
    assert run_config["prompt"]["authorFrameVersion"] == "relationship-author-frames-v2"
    assert run_config["prompt"]["serviceContractVersion"] == "core-service-contract-v6"
    assert run_config["prompt"]["modelConfigVersion"] == "writer-gemini-3-6-flash-low-v1"
    assert run_config["evaluator"]["deterministicEvaluatorVersion"] == (
        "core-turn-deterministic-evaluator-v2"
    )
    assert run_config["model"]["provider"] == "google-gemini"
    assert run_config["model"]["configuredModel"] == "gemini-3.6-flash"
    assert run_config["model"]["reasoningEffort"] == "low"
    assert run_config["model"]["responseDelivery"] == "STREAM"
    assert len(raw["promptHash"]) == 64
    assert raw["payload"] == _no_impact_payload()
    assert raw["timeToFirstTokenMs"] == 2
