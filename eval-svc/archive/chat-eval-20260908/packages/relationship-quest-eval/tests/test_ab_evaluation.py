from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient

from relationship_quest_eval.ab import (
    build_ab_comparison,
    write_ab_artifacts,
)
from relationship_quest_eval.live import (
    LiveEvaluationRequest,
    LiveEvaluationRunner,
)
from relationship_quest_eval.loader import GoldenDatasetLoader
from relationship_quest_eval.models import GoldenSplit
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-seed-product-candidate-v1.1.0"


def _payload(dialogue: str) -> dict[str, object]:
    return {
        "schemaVersion": "core-turn-proposal-v1",
        "dialogue": dialogue,
        "assessment": {
            "impacts": [],
            "flagCandidates": [],
            "blockerCandidates": [],
            "meaningful": False,
        },
    }


def _run_arm(*, tmp_path: Path, arm: str, bundle: str, payloads: list[dict[str, object]]):
    snapshot = GoldenDatasetLoader().load(DATASET_DIR)
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )
    return LiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        client=StubStructuredAuthorClient(payloads),
        model_config=config,
        output_directory=tmp_path / arm,
    ).run(
        LiveEvaluationRequest(
            run_id=f"ab-test-{arm}",
            split=GoldenSplit.DEV,
            bundle_version=bundle,
            case_ids=("first_meeting_musical_tease_01",),
            experiment_id="ab-test",
            arm=arm,
        )
    )


def test_ab_comparison_advances_candidate_that_removes_rule_leakage_repair_without_regression(
    tmp_path: Path,
) -> None:
    baseline = _run_arm(
        tmp_path=tmp_path,
        arm="baseline",
        bundle="core-dating-product-combined-v2",
        payloads=[
            # 첫 응답은 내부 규칙 누출(호감도 언급)로 검증에 걸려 repair를 유발한다.
            # speech level 검증이 프롬프트 계약으로 옮겨진 뒤에도 살아 있는 규칙이다.
            _payload("호감도가 올라갔네요. 취향은 다르니까요."),
            _payload("그럴 수도 있죠. 취향은 다르니까요."),
        ],
    )
    candidate = _run_arm(
        tmp_path=tmp_path,
        arm="candidate",
        bundle="core-dating-product-combined-v3",
        payloads=[_payload("그럴 수도 있죠. 취향은 다르니까요.")],
    )

    comparison = build_ab_comparison(
        experiment_id="ab-test",
        hypothesis="내부 규칙 노출 금지를 명시하면 repair가 줄어든다.",
        baseline=baseline,
        candidate=candidate,
    )
    write_ab_artifacts(
        output_directory=tmp_path,
        comparison=comparison,
        snapshot=GoldenDatasetLoader().load(DATASET_DIR),
        baseline=baseline,
        candidate=candidate,
        blind_seed=7,
    )

    assert comparison["automaticRecommendation"] == "ADVANCE_TO_FULL_DEV"
    assert comparison["promotionEligible"] is False
    assert comparison["arms"]["baseline"]["summary"]["repairAttemptCount"] == 1
    assert comparison["arms"]["candidate"]["summary"]["repairAttemptCount"] == 0
    blind = json.loads((tmp_path / "blind-review.jsonl").read_text())
    assert set(blind) >= {"responseA", "responseB", "rubric"}
    assert "baseline" not in json.dumps(blind)
    assert (tmp_path / "review-key.json").exists()

    baseline.run_config["observability"] = {"datasetItemCount": 1}
    candidate.run_config["observability"] = {"datasetItemCount": 1}
    full_dev_comparison = build_ab_comparison(
        experiment_id="ab-test-full-dev",
        hypothesis="내부 상태 노출 금지를 명시하면 repair가 줄어든다.",
        baseline=baseline,
        candidate=candidate,
    )
    assert full_dev_comparison["automaticRecommendation"] == "ADVANCE_TO_DEV_X3"
