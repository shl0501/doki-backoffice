from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient

from relationship_quest_eval.live import (
    LiveEvaluationRequest,
    LiveEvaluationRunner,
)
from relationship_quest_eval.loader import GoldenDatasetLoader
from relationship_quest_eval.model_ab import (
    build_model_ab_comparison,
    write_model_ab_artifacts,
)
from relationship_quest_eval.models import GoldenSplit
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-seed-product-candidate-v1.1.0"


def _payload() -> dict[str, object]:
    return {
        "schemaVersion": "core-turn-proposal-v1",
        "dialogue": "그런 작품이면 배우에 따라 인상이 꽤 달라지긴 하겠네요.",
        "assessment": {
            "impacts": [],
            "flagCandidates": [],
            "blockerCandidates": [],
            "meaningful": False,
        },
    }


def _run_arm(
    *,
    tmp_path: Path,
    arm: str,
    bundle: str,
    model_config: str,
    ttft_ms: int,
):
    snapshot = GoldenDatasetLoader().load(DATASET_DIR)
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(model_config)
    return LiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        client=StubStructuredAuthorClient(
            [_payload()],
            streamed=True,
            time_to_first_token_ms=ttft_ms,
            provider_latency_ms=ttft_ms + 300,
        ),
        model_config=config,
        output_directory=tmp_path / arm,
    ).run(
        LiveEvaluationRequest(
            run_id=f"model-ab-test-{arm}",
            split=GoldenSplit.DEV,
            bundle_version=bundle,
            case_ids=("first_meeting_musical_tease_01",),
            experiment_id="model-ab-test",
            arm=arm,
        )
    )


def test_model_ab_requires_identical_wire_prompt_and_applies_latency_gate(tmp_path: Path) -> None:
    baseline = _run_arm(
        tmp_path=tmp_path,
        arm="baseline",
        bundle="core-dating-product-combined-v2",
        model_config="writer-gemini-3-6-flash-low-v1",
        ttft_ms=3000,
    )
    candidate = _run_arm(
        tmp_path=tmp_path,
        arm="candidate",
        bundle="core-dating-product-v2-minimal-v1",
        model_config="writer-gemini-3-6-flash-minimal-v1",
        ttft_ms=2000,
    )

    comparison = build_model_ab_comparison(
        experiment_id="model-ab-test",
        hypothesis="minimal은 품질을 유지하며 TTFT를 줄인다.",
        baseline=baseline,
        candidate=candidate,
    )
    write_model_ab_artifacts(
        output_directory=tmp_path,
        comparison=comparison,
        snapshot=GoldenDatasetLoader().load(DATASET_DIR),
        baseline=baseline,
        candidate=candidate,
    )

    assert comparison["promptControl"]["providerWirePromptHashesEqual"] is True
    assert comparison["gates"]["ttftP50Improvement"]["actual"] == 1 / 3
    assert comparison["automaticRecommendation"] == "READY_FOR_HUMAN_QUALITY_REVIEW"
    review = json.loads((tmp_path / "quality-review.jsonl").read_text())
    assert set(review) >= {"baseline", "candidate", "rubric"}
