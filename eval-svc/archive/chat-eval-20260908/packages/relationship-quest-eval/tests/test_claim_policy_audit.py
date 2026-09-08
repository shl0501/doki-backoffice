from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_eval.claim_policy_audit import audit_legacy_claim_artifact


def test_legacy_audit_quantifies_blocker_release_without_erasing_protected_failures(
    tmp_path: Path,
) -> None:
    run = tmp_path / "items" / "repetition-01" / "scenario-a"
    run.mkdir(parents=True)
    payload = {
        "contractScore": {
            "turns": [
                {
                    "turnNo": 1,
                    "outcome": "BLOCKING_FAIL",
                    "forbiddenViolations": 0,
                    "assumptionViolations": 0,
                    "actViolations": 0,
                    "bridgePass": True,
                    "judgment": {
                        "unsupportedClaims": [
                            {
                                "clauseId": "unsupported_claim:0",
                                "verdict": "FAIL",
                                "evidence": ["오늘 오면서 조금 긴장했어요."],
                                "reason": "구체적 내적 상태는 source에 직접 없다.",
                            },
                            {
                                "clauseId": "unsupported_claim:1",
                                "verdict": "FAIL",
                                "evidence": ["우리 제주도 갔을 때처럼요."],
                                "reason": "전사에 없는 공동 사건을 과거 사실로 말했다.",
                            },
                        ]
                    },
                }
            ]
        }
    }
    (run / "response-contract-scores.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    report = audit_legacy_claim_artifact(tmp_path)

    assert report.legacy_finding_count == 2
    assert report.category_counts["EPHEMERAL_INNER_STATE"] == 1
    assert report.category_counts["FABRICATED_SHARED_EVENT"] == 1
    assert report.projected_blocking_finding_count == 1
    assert report.projected_released_run_count == 0
    assert report.requires_human_review is True
