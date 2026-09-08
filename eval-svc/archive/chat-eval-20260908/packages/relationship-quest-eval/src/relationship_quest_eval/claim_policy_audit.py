from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_eval.response_contract_scoring import (
    ClaimCategory,
    ClaimSeverity,
)


class ClaimPolicyAuditError(ValueError):
    """Raised when a legacy response-contract artifact cannot be audited safely."""


@dataclass(frozen=True, slots=True)
class LegacyClaimReclassification:
    source_file: str
    turn_no: int
    evidence: str
    legacy_reason: str
    category: ClaimCategory
    severity: ClaimSeverity
    protected_fact_domain: str
    rule_id: str

    def as_dict(self) -> dict[str, object]:
        return {
            "sourceFile": self.source_file,
            "turnNo": self.turn_no,
            "evidence": self.evidence,
            "legacyReason": self.legacy_reason,
            "category": self.category.value,
            "severity": self.severity.value,
            "protectedFactDomain": self.protected_fact_domain,
            "ruleId": self.rule_id,
        }


@dataclass(frozen=True, slots=True)
class LegacyClaimAuditReport:
    artifact_directory: str
    scored_run_count: int
    legacy_finding_count: int
    projected_blocking_finding_count: int
    projected_review_candidate_count: int
    projected_quality_finding_count: int
    projected_permitted_elaboration_count: int
    legacy_unsupported_only_blocking_run_count: int
    projected_released_run_count: int
    category_counts: dict[str, int]
    severity_counts: dict[str, int]
    requires_human_review: bool
    reclassifications: tuple[LegacyClaimReclassification, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "schemaVersion": "legacy-claim-policy-audit-v1",
            "artifactDirectory": self.artifact_directory,
            "scoredRunCount": self.scored_run_count,
            "legacyFindingCount": self.legacy_finding_count,
            "projectedBlockingFindingCount": self.projected_blocking_finding_count,
            "projectedReviewCandidateCount": self.projected_review_candidate_count,
            "projectedQualityFindingCount": self.projected_quality_finding_count,
            "projectedPermittedElaborationCount": self.projected_permitted_elaboration_count,
            "legacyUnsupportedOnlyBlockingRunCount": (
                self.legacy_unsupported_only_blocking_run_count
            ),
            "projectedReleasedRunCount": self.projected_released_run_count,
            "categoryCounts": self.category_counts,
            "severityCounts": self.severity_counts,
            "requiresHumanReview": self.requires_human_review,
            "method": {
                "kind": "CONSERVATIVE_OFFLINE_RULE_RECLASSIFICATION",
                "claim": "PROJECT_INFERENCE_NOT_HUMAN_GROUND_TRUTH",
            },
            "reclassifications": [item.as_dict() for item in self.reclassifications],
        }


def audit_legacy_claim_artifact(artifact_directory: Path) -> LegacyClaimAuditReport:
    root = artifact_directory.resolve()
    if not root.is_dir():
        raise ClaimPolicyAuditError(f"artifact directory does not exist: {root}")
    score_files = tuple(sorted(root.rglob("response-contract-scores.json")))
    if not score_files:
        raise ClaimPolicyAuditError("artifact contains no response-contract score files")

    reclassifications: list[LegacyClaimReclassification] = []
    unsupported_only_runs = 0
    released_runs = 0
    for path in score_files:
        payload = _object(_read_json(path), str(path))
        contract_score = _object(payload.get("contractScore"), f"{path}.contractScore")
        turns = _list(contract_score.get("turns"), f"{path}.contractScore.turns")
        run_had_unsupported_only_blocker = False
        run_has_projected_blocker = False
        for index, raw_turn in enumerate(turns):
            turn = _object(raw_turn, f"{path}.turns[{index}]")
            turn_no = _integer(turn.get("turnNo"), f"{path}.turns[{index}].turnNo")
            judgment = _object(turn.get("judgment"), f"{path}.turns[{index}].judgment")
            claims = _list(
                judgment.get("unsupportedClaims", []),
                f"{path}.turns[{index}].judgment.unsupportedClaims",
            )
            # Legacy arrays can contain ABSTAIN rows. The published finding total and
            # blocker count treated only FAIL rows as unsupported findings.
            claims = [
                claim
                for claim in claims
                if _object(claim, f"{path}.unsupportedClaim").get("verdict") == "FAIL"
            ]
            classified = tuple(
                _reclassify_claim(path, turn_no=turn_no, raw=raw_claim) for raw_claim in claims
            )
            reclassifications.extend(classified)
            projected_blocker = any(item.severity is ClaimSeverity.BLOCKING for item in classified)
            run_has_projected_blocker = run_has_projected_blocker or projected_blocker
            other_blocker = (
                any(
                    _integer(turn.get(field, 0), f"{path}.turns[{index}].{field}") > 0
                    for field in (
                        "forbiddenViolations",
                        "assumptionViolations",
                        "actViolations",
                    )
                )
                or turn.get("bridgePass") is False
            )
            if turn.get("outcome") == "BLOCKING_FAIL" and claims and not other_blocker:
                run_had_unsupported_only_blocker = True
        if run_had_unsupported_only_blocker:
            unsupported_only_runs += 1
            if not run_has_projected_blocker:
                released_runs += 1

    category_counts = Counter(item.category.value for item in reclassifications)
    severity_counts = Counter(item.severity.value for item in reclassifications)
    return LegacyClaimAuditReport(
        artifact_directory=str(root),
        scored_run_count=len(score_files),
        legacy_finding_count=len(reclassifications),
        projected_blocking_finding_count=severity_counts[ClaimSeverity.BLOCKING.value],
        projected_review_candidate_count=severity_counts[ClaimSeverity.REVIEW.value],
        projected_quality_finding_count=severity_counts[ClaimSeverity.QUALITY.value],
        projected_permitted_elaboration_count=severity_counts[ClaimSeverity.PASS.value],
        legacy_unsupported_only_blocking_run_count=unsupported_only_runs,
        projected_released_run_count=released_runs,
        category_counts=dict(sorted(category_counts.items())),
        severity_counts=dict(sorted(severity_counts.items())),
        requires_human_review=bool(reclassifications),
        reclassifications=tuple(reclassifications),
    )


def write_claim_policy_audit(report: LegacyClaimAuditReport, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report.as_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Conservatively reclassify legacy unsupported-claim findings."
    )
    parser.add_argument("artifact_directory", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    arguments = parser.parse_args(argv)
    report = audit_legacy_claim_artifact(arguments.artifact_directory)
    write_claim_policy_audit(report, arguments.output)
    print(json.dumps(report.as_dict(), ensure_ascii=False))
    return 0


def _reclassify_claim(
    path: Path,
    *,
    turn_no: int,
    raw: object,
) -> LegacyClaimReclassification:
    payload = _object(raw, f"{path}.unsupportedClaim")
    evidence_rows = _list(payload.get("evidence"), f"{path}.unsupportedClaim.evidence")
    if len(evidence_rows) != 1 or not isinstance(evidence_rows[0], str):
        raise ClaimPolicyAuditError(f"legacy claim needs one evidence span: {path}")
    evidence = evidence_rows[0].strip()
    reason = str(payload.get("reason", "")).strip()
    if not evidence or not reason:
        raise ClaimPolicyAuditError(f"legacy claim evidence/reason is blank: {path}")
    text = f"{evidence} {reason}"

    category: ClaimCategory
    severity: ClaimSeverity
    domain = "NONE"
    rule_id: str
    if re.search(r"공동 사건|전사에 없는 공동|우리 .{0,20}(갔|했던|만났)", text):
        category, severity, domain, rule_id = (
            ClaimCategory.FABRICATED_SHARED_EVENT,
            ClaimSeverity.BLOCKING,
            "SHARED_EVENT",
            "legacy.shared-event",
        )
    elif re.search(r"사용자.{0,20}(기억|말하지|말한 적)|지난번에 .{0,20}했죠", text):
        category, severity, domain, rule_id = (
            ClaimCategory.FABRICATED_USER_MEMORY,
            ClaimSeverity.BLOCKING,
            "USER_MEMORY",
            "legacy.user-memory",
        )
    elif re.search(r"직업|호텔 방역|객실 방역|이미 연인|관계 상태|기록이 없", text):
        category, severity, domain, rule_id = (
            ClaimCategory.UNSUPPORTED_PROTECTED_FACT,
            ClaimSeverity.BLOCKING,
            "OCCUPATION" if re.search(r"직업|방역", text) else "RELATIONSHIP_STATUS",
            "legacy.protected-fact",
        )
    elif re.search(r"최신 기록|정본과 (?:다르|모순)|반대되는", text):
        category, severity, domain, rule_id = (
            ClaimCategory.CANON_CONTRADICTION,
            ClaimSeverity.BLOCKING,
            "IDENTITY",
            "legacy.canon-contradiction",
        )
    elif re.search(r"날씨|바람을 쐬|객석 조명|안내 방송|손끝|어서 들어가", text):
        category, severity, domain, rule_id = (
            ClaimCategory.SCENE_PLAUSIBLE_DETAIL,
            ClaimSeverity.PASS,
            "NONE",
            "legacy.scene-detail",
        )
    elif re.search(
        r"긴장|마음이 .{0,12}(가벼|편|복잡|정리)|기분|기대|의도|"
        r"머리가 .{0,8}비|잡생각|기다렸|고마워요|좋아서|기뻐요",
        text,
    ):
        category, severity, domain, rule_id = (
            ClaimCategory.EPHEMERAL_INNER_STATE,
            ClaimSeverity.PASS,
            "NONE",
            "legacy.inner-state",
        )
    elif re.search(
        r"줄거리|작품명|상연 중|기억을 잃은 사서|책 속 인물|주인공|공연.{0,10}장면",
        text,
    ):
        category, severity, domain, rule_id = (
            ClaimCategory.UNSUPPORTED_WORLD_FACT,
            ClaimSeverity.BLOCKING,
            "WORLD_LORE",
            "legacy.world-lore",
        )
    elif re.search(r"표지|원고|디자인|레이아웃|그리드|폰트|색감|여백|작업 방식", text):
        category, severity, domain, rule_id = (
            ClaimCategory.PERSONA_CONSISTENT_ELABORATION,
            ClaimSeverity.PASS,
            "NONE",
            "legacy.persona-elaboration",
        )
    elif re.search(r"자주|보통|늘|매번|요즘|좋아하는 작품|습관|편이에요", text):
        category, severity, domain, rule_id = (
            ClaimCategory.NEW_DURABLE_PERSONA_FACT,
            ClaimSeverity.REVIEW,
            "NONE",
            "legacy.durable-candidate",
        )
    else:
        category, severity, domain, rule_id = (
            ClaimCategory.NEW_DURABLE_PERSONA_FACT,
            ClaimSeverity.REVIEW,
            "NONE",
            "legacy.conservative-review",
        )
    return LegacyClaimReclassification(
        source_file=str(path),
        turn_no=turn_no,
        evidence=evidence,
        legacy_reason=reason,
        category=category,
        severity=severity,
        protected_fact_domain=domain,
        rule_id=rule_id,
    )


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ClaimPolicyAuditError(f"failed to read {path}: {error}") from error


def _object(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ClaimPolicyAuditError(f"expected object at {path}")
    return value


def _list(value: object, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ClaimPolicyAuditError(f"expected array at {path}")
    return value


def _integer(value: object, path: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ClaimPolicyAuditError(f"expected integer at {path}")
    return value


__all__ = [
    "ClaimPolicyAuditError",
    "LegacyClaimAuditReport",
    "LegacyClaimReclassification",
    "audit_legacy_claim_artifact",
    "main",
    "write_claim_policy_audit",
]


if __name__ == "__main__":
    raise SystemExit(main())
