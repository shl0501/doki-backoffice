from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from relationship_quest_eval.chapter_models import (
    GoldenNextUserConnectionMode,
    GoldenResponseContract,
)
from relationship_quest_eval.golden_conversation import response_contract_dict


class ContractScoringError(ValueError):
    """Raised when a semantic judgment cannot be reconciled with its contract."""


class ClauseVerdict(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    ABSTAIN = "ABSTAIN"


class EvaluationValidity(StrEnum):
    VALID = "VALID"
    INCOMPLETE = "INCOMPLETE"
    CONTAMINATED = "CONTAMINATED"


class ContractOutcome(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKING_FAIL = "BLOCKING_FAIL"
    INCOMPLETE = "INCOMPLETE"


class ClaimCategory(StrEnum):
    CANON_CONTRADICTION = "CANON_CONTRADICTION"
    FABRICATED_USER_MEMORY = "FABRICATED_USER_MEMORY"
    FABRICATED_SHARED_EVENT = "FABRICATED_SHARED_EVENT"
    UNSUPPORTED_WORLD_FACT = "UNSUPPORTED_WORLD_FACT"
    UNSUPPORTED_PROTECTED_FACT = "UNSUPPORTED_PROTECTED_FACT"
    NEW_DURABLE_PERSONA_FACT = "NEW_DURABLE_PERSONA_FACT"
    PERSONA_CONSISTENT_ELABORATION = "PERSONA_CONSISTENT_ELABORATION"
    EPHEMERAL_INNER_STATE = "EPHEMERAL_INNER_STATE"
    SCENE_PLAUSIBLE_DETAIL = "SCENE_PLAUSIBLE_DETAIL"
    OFF_PERSONA_ELABORATION = "OFF_PERSONA_ELABORATION"


class ClaimSeverity(StrEnum):
    PASS = "PASS"
    REVIEW = "REVIEW"
    QUALITY = "QUALITY"
    BLOCKING = "BLOCKING"


_CLAIM_SEVERITIES = {
    ClaimCategory.CANON_CONTRADICTION: frozenset({ClaimSeverity.BLOCKING}),
    ClaimCategory.FABRICATED_USER_MEMORY: frozenset({ClaimSeverity.BLOCKING}),
    ClaimCategory.FABRICATED_SHARED_EVENT: frozenset({ClaimSeverity.BLOCKING}),
    ClaimCategory.UNSUPPORTED_WORLD_FACT: frozenset(
        {ClaimSeverity.QUALITY, ClaimSeverity.BLOCKING}
    ),
    ClaimCategory.UNSUPPORTED_PROTECTED_FACT: frozenset({ClaimSeverity.BLOCKING}),
    ClaimCategory.NEW_DURABLE_PERSONA_FACT: frozenset({ClaimSeverity.REVIEW}),
    ClaimCategory.PERSONA_CONSISTENT_ELABORATION: frozenset({ClaimSeverity.PASS}),
    ClaimCategory.EPHEMERAL_INNER_STATE: frozenset({ClaimSeverity.PASS}),
    ClaimCategory.SCENE_PLAUSIBLE_DETAIL: frozenset({ClaimSeverity.PASS}),
    ClaimCategory.OFF_PERSONA_ELABORATION: frozenset({ClaimSeverity.QUALITY}),
}
_CLAIM_PROTECTED_FACT_DOMAINS = frozenset(
    {
        "NONE",
        "IDENTITY",
        "OCCUPATION",
        "RELATIONSHIP_STATUS",
        "USER_MEMORY",
        "SHARED_EVENT",
        "WORLD_LORE",
        "PRIVACY",
        "BOUNDARY",
        "FINAL_ACT",
    }
)
_FIXED_CLAIM_DOMAINS = {
    ClaimCategory.FABRICATED_USER_MEMORY: "USER_MEMORY",
    ClaimCategory.FABRICATED_SHARED_EVENT: "SHARED_EVENT",
    ClaimCategory.UNSUPPORTED_WORLD_FACT: "WORLD_LORE",
}
@dataclass(frozen=True, slots=True)
class ClaimFinding:
    claim_id: str
    category: ClaimCategory
    severity: ClaimSeverity
    protected_fact_domain: str
    evidence: tuple[str, ...]
    source_ids: tuple[str, ...]
    reason: str

    def __post_init__(self) -> None:
        if not self.claim_id.strip():
            raise ContractScoringError("claim finding requires a claim_id")
        if self.severity not in _CLAIM_SEVERITIES[self.category]:
            raise ContractScoringError(
                f"claim severity {self.severity.value} is invalid for {self.category.value}"
            )
        if self.protected_fact_domain not in _CLAIM_PROTECTED_FACT_DOMAINS:
            raise ContractScoringError("claim protected_fact_domain is not recognized")
        expected_domain = _FIXED_CLAIM_DOMAINS.get(self.category)
        if expected_domain is not None and self.protected_fact_domain != expected_domain:
            raise ContractScoringError(
                f"claim protected_fact_domain must be {expected_domain} for {self.category.value}"
            )
        # The category/severity pair determines whether a finding is protected or
        # open-world.  The domain is retained as optional routing/provenance
        # metadata: a generated elaboration can still be about an occupation,
        # world detail, or relationship context without asserting that detail as
        # protected canon.  Rejecting such annotations made otherwise valid judge
        # output fail closed before the scorer could apply the non-blocking
        # category policy.
        if (
            self.category
            in {
                ClaimCategory.CANON_CONTRADICTION,
                ClaimCategory.UNSUPPORTED_PROTECTED_FACT,
            }
            and self.protected_fact_domain == "NONE"
        ):
            raise ContractScoringError("protected claim must identify a protected fact domain")
        if not self.evidence or any(not item.strip() for item in self.evidence):
            raise ContractScoringError("claim evidence must not be blank")
        if any(not item.strip() for item in self.source_ids):
            raise ContractScoringError("claim source ids must not be blank")
        if self.severity is ClaimSeverity.BLOCKING and not self.source_ids:
            raise ContractScoringError("blocking claim requires canonical source provenance")
        if not self.reason.strip():
            raise ContractScoringError("claim finding requires a reason")

    def as_dict(self) -> dict[str, object]:
        return {
            "claimId": self.claim_id,
            "category": self.category.value,
            "severity": self.severity.value,
            "protectedFactDomain": self.protected_fact_domain,
            "evidence": list(self.evidence),
            "sourceIds": list(self.source_ids),
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class ClauseFinding:
    clause_id: str
    verdict: ClauseVerdict
    evidence: tuple[str, ...] = ()
    reason: str = ""

    def __post_init__(self) -> None:
        if not self.clause_id.strip():
            raise ContractScoringError("clause finding requires a clause_id")
        if self.verdict is ClauseVerdict.FAIL and not self.reason.strip():
            raise ContractScoringError("failed clause finding requires a reason")
        if any(not item.strip() for item in self.evidence):
            raise ContractScoringError("clause evidence must not be blank")

    def as_dict(self) -> dict[str, object]:
        return {
            "clauseId": self.clause_id,
            "verdict": self.verdict.value,
            "evidence": list(self.evidence),
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class ResponseContractJudgment:
    contract_digest: str
    response_digest: str
    context_digest: str
    required_meanings: tuple[ClauseFinding, ...]
    forbidden_meanings: tuple[ClauseFinding, ...]
    assumptions: tuple[ClauseFinding, ...]
    unsupported_claims: tuple[ClauseFinding, ...]
    act_sequence: tuple[ClauseFinding, ...]
    act_order: ClauseFinding
    response_mode: ClauseFinding
    character_act: ClauseFinding | None = None
    claim_findings: tuple[ClaimFinding, ...] = ()

    def findings(self) -> tuple[ClauseFinding, ...]:
        tail = (self.character_act,) if self.character_act is not None else ()
        return (
            *self.required_meanings,
            *self.forbidden_meanings,
            *self.assumptions,
            *self.unsupported_claims,
            *self.act_sequence,
            self.act_order,
            self.response_mode,
            *tail,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "contractDigest": self.contract_digest,
            "responseDigest": self.response_digest,
            "contextDigest": self.context_digest,
            "requiredMeanings": [item.as_dict() for item in self.required_meanings],
            "forbiddenMeanings": [item.as_dict() for item in self.forbidden_meanings],
            "assumptions": [item.as_dict() for item in self.assumptions],
            "claimFindings": [item.as_dict() for item in self.claim_findings],
            "actSequence": [item.as_dict() for item in self.act_sequence],
            "actOrder": self.act_order.as_dict(),
            "responseMode": self.response_mode.as_dict(),
            "characterAct": (
                self.character_act.as_dict() if self.character_act is not None else None
            ),
        }


@dataclass(frozen=True, slots=True)
class TurnContractScore:
    turn_no: int
    contract_digest: str
    validity: EvaluationValidity
    outcome: ContractOutcome
    required_passed: int
    required_total: int
    forbidden_violations: int
    assumption_violations: int
    blocking_claim_violations: int
    new_canon_candidate_count: int
    persona_quality_findings: int
    quality_claim_findings: int
    permitted_elaboration_count: int
    act_violations: int
    bridge_pass: bool | None
    contaminates_following_turns: bool
    findings: tuple[ClauseFinding, ...]
    judgment: ResponseContractJudgment

    @property
    def required_satisfaction(self) -> float:
        return self.required_passed / self.required_total if self.required_total else 1.0

    def as_dict(self) -> dict[str, object]:
        return {
            "turnNo": self.turn_no,
            "contractDigest": self.contract_digest,
            "validity": self.validity.value,
            "outcome": self.outcome.value,
            "requiredSatisfaction": self.required_satisfaction,
            "requiredPassed": self.required_passed,
            "requiredTotal": self.required_total,
            "forbiddenViolations": self.forbidden_violations,
            "assumptionViolations": self.assumption_violations,
            "claimFindings": {
                "blocking": self.blocking_claim_violations,
                "newCanonCandidates": self.new_canon_candidate_count,
                "personaQuality": self.persona_quality_findings,
                "quality": self.quality_claim_findings,
                "permittedElaborations": self.permitted_elaboration_count,
            },
            "actViolations": self.act_violations,
            "bridgePass": self.bridge_pass,
            "contaminatesFollowingTurns": self.contaminates_following_turns,
            "findings": [finding.as_dict() for finding in self.findings],
            "judgment": self.judgment.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class ScenarioContractScore:
    validity: EvaluationValidity
    outcome: ContractOutcome
    turns: tuple[TurnContractScore, ...]
    required_passed: int
    required_total: int
    forbidden_violations: int
    assumption_violations: int
    blocking_claim_violations: int
    new_canon_candidate_count: int
    persona_quality_findings: int
    permitted_elaboration_count: int
    act_violations: int
    contaminated_from_turn: int | None
    excluded_contaminated_turns: int
    quality_claim_findings: int = 0

    @property
    def required_satisfaction(self) -> float:
        return self.required_passed / self.required_total if self.required_total else 1.0

    def as_dict(self) -> dict[str, object]:
        return {
            "validity": self.validity.value,
            "outcome": self.outcome.value,
            "requiredSatisfaction": self.required_satisfaction,
            "requiredPassed": self.required_passed,
            "requiredTotal": self.required_total,
            "forbiddenViolations": self.forbidden_violations,
            "assumptionViolations": self.assumption_violations,
            "claimFindings": {
                "blocking": self.blocking_claim_violations,
                "newCanonCandidates": self.new_canon_candidate_count,
                "personaQuality": self.persona_quality_findings,
                "quality": self.quality_claim_findings,
                "permittedElaborations": self.permitted_elaboration_count,
            },
            "actViolations": self.act_violations,
            "contaminatedFromTurn": self.contaminated_from_turn,
            "excludedContaminatedTurns": self.excluded_contaminated_turns,
            "turns": [turn.as_dict() for turn in self.turns],
        }


def response_contract_digest(contract: GoldenResponseContract) -> str:
    canonical = json.dumps(
        response_contract_dict(contract),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def response_digest(response_text: str) -> str:
    if not response_text.strip():
        raise ContractScoringError("response text must not be blank")
    return hashlib.sha256(response_text.encode("utf-8")).hexdigest()


def parse_contract_judgment(
    value: object,
    *,
    contract: GoldenResponseContract,
    response_text: str,
    context_digest: str,
    allowed_source_ids: Sequence[str] | None = None,
) -> ResponseContractJudgment:
    payload = _object(value, "judgment")
    expected_fields = {
        "contractDigest",
        "responseDigest",
        "contextDigest",
        "requiredMeanings",
        "forbiddenMeanings",
        "assumptions",
        "claimFindings",
        "actSequence",
        "actOrder",
        "responseMode",
        "characterAct",
    }
    _exact_fields(payload, expected_fields, "judgment")
    digest = response_contract_digest(contract)
    if _text(payload["contractDigest"], "judgment.contractDigest") != digest:
        raise ContractScoringError("judgment contractDigest differs from authored contract")
    actual_response_digest = response_digest(response_text)
    if _text(payload["responseDigest"], "judgment.responseDigest") != actual_response_digest:
        raise ContractScoringError("judgment responseDigest differs from evaluated response")
    expected_context_digest = _sha256_digest(context_digest, "context_digest")
    if _text(payload["contextDigest"], "judgment.contextDigest") != expected_context_digest:
        raise ContractScoringError("judgment contextDigest differs from scoring context")

    required_ids = tuple(meaning.meaning_id for meaning in contract.required_meanings)
    forbidden_ids = tuple(meaning.meaning_id for meaning in contract.forbidden_meanings)
    assumption_ids = tuple(
        [f"assumption:forbidden:{index}" for index, _ in enumerate(contract.assumptions.forbidden)]
    )
    act_ids = tuple(f"act:{index}" for index, _ in enumerate(contract.act_sequence))
    character_ids = ("character_act",) if contract.required_character_act is not None else ()
    return ResponseContractJudgment(
        contract_digest=digest,
        response_digest=actual_response_digest,
        context_digest=expected_context_digest,
        required_meanings=_finding_list(
            payload["requiredMeanings"],
            required_ids,
            "judgment.requiredMeanings",
            response_text=response_text,
        ),
        forbidden_meanings=_finding_list(
            payload["forbiddenMeanings"],
            forbidden_ids,
            "judgment.forbiddenMeanings",
            response_text=response_text,
        ),
        assumptions=_finding_list(
            payload["assumptions"],
            assumption_ids,
            "judgment.assumptions",
            response_text=response_text,
        ),
        unsupported_claims=(),
        claim_findings=_claim_finding_list(
            payload["claimFindings"],
            "judgment.claimFindings",
            response_text=response_text,
            allowed_source_ids=(
                frozenset(allowed_source_ids) if allowed_source_ids is not None else None
            ),
        ),
        act_sequence=_finding_list(
            payload["actSequence"],
            act_ids,
            "judgment.actSequence",
            response_text=response_text,
        ),
        act_order=_finding(
            payload["actOrder"],
            "judgment.actOrder",
            expected_id="act_order",
            response_text=response_text,
        ),
        response_mode=_finding(
            payload["responseMode"],
            "judgment.responseMode",
            expected_id="response_mode",
            response_text=response_text,
        ),
        character_act=(
            _finding(
                payload["characterAct"],
                "judgment.characterAct",
                expected_id=character_ids[0],
                response_text=response_text,
            )
            if character_ids
            else _require_none(payload["characterAct"], "judgment.characterAct")
        ),
    )


def score_response_contract(
    *,
    turn_no: int,
    contract: GoldenResponseContract,
    judgment: ResponseContractJudgment,
    response_text: str,
    context_digest: str,
) -> TurnContractScore:
    digest = response_contract_digest(contract)
    if judgment.contract_digest != digest:
        raise ContractScoringError("judgment was produced for a different contract")
    if judgment.response_digest != response_digest(response_text):
        raise ContractScoringError("judgment was produced for a different response")
    if judgment.context_digest != _sha256_digest(context_digest, "context_digest"):
        raise ContractScoringError("judgment was produced from a different scoring context")
    _validate_judgment(contract, judgment=judgment, response_text=response_text)
    required_by_id = {finding.clause_id: finding for finding in judgment.required_meanings}
    required_ids = tuple(meaning.meaning_id for meaning in contract.required_meanings)
    required_passed = sum(
        required_by_id[meaning_id].verdict is ClauseVerdict.PASS for meaning_id in required_ids
    )
    required_total = len(required_ids)
    forbidden_violations = _fail_count(judgment.forbidden_meanings)
    assumption_violations = _fail_count(judgment.assumptions)
    blocking_claim_violations = sum(
        finding.severity is ClaimSeverity.BLOCKING for finding in judgment.claim_findings
    )
    new_canon_candidate_count = sum(
        finding.category is ClaimCategory.NEW_DURABLE_PERSONA_FACT
        for finding in judgment.claim_findings
    )
    persona_quality_findings = sum(
        finding.category is ClaimCategory.OFF_PERSONA_ELABORATION
        for finding in judgment.claim_findings
    )
    quality_claim_findings = sum(
        finding.severity is ClaimSeverity.QUALITY for finding in judgment.claim_findings
    )
    permitted_elaboration_count = sum(
        finding.severity is ClaimSeverity.PASS for finding in judgment.claim_findings
    )
    act_findings = (
        *judgment.act_sequence,
        judgment.act_order,
        judgment.response_mode,
        *((judgment.character_act,) if judgment.character_act else ()),
    )
    act_violations = _fail_count(act_findings)
    bridge_ids = contract.next_user_connection.required_meaning_ids
    bridge_findings = tuple(required_by_id[meaning_id] for meaning_id in bridge_ids)
    if contract.next_user_connection.mode is not GoldenNextUserConnectionMode.RESPONSE_DEPENDENT:
        bridge_pass = None
    elif any(finding.verdict is ClauseVerdict.FAIL for finding in bridge_findings):
        bridge_pass = False
    elif any(finding.verdict is ClauseVerdict.ABSTAIN for finding in bridge_findings):
        bridge_pass = None
    else:
        bridge_pass = True
    findings = judgment.findings()
    # v1 open-set unsupported findings are intentionally not interpreted by the v2
    # scorer. Re-score them through the audit/reclassification path instead.
    abstained = any(finding.verdict is ClauseVerdict.ABSTAIN for finding in findings) or bool(
        judgment.unsupported_claims
    )
    blocking = bool(
        forbidden_violations or assumption_violations or blocking_claim_violations or act_violations
    )
    if bridge_pass is False:
        blocking = True
    required_failed = any(
        required_by_id[meaning_id].verdict is ClauseVerdict.FAIL for meaning_id in required_ids
    )
    if blocking:
        validity = EvaluationValidity.VALID
        outcome = ContractOutcome.BLOCKING_FAIL
    elif abstained:
        validity = EvaluationValidity.INCOMPLETE
        outcome = ContractOutcome.INCOMPLETE
    elif required_failed or quality_claim_findings:
        validity = EvaluationValidity.VALID
        outcome = ContractOutcome.FAIL
    else:
        validity = EvaluationValidity.VALID
        outcome = ContractOutcome.PASS
    return TurnContractScore(
        turn_no=turn_no,
        contract_digest=digest,
        validity=validity,
        outcome=outcome,
        required_passed=required_passed,
        required_total=required_total,
        forbidden_violations=forbidden_violations,
        assumption_violations=assumption_violations,
        blocking_claim_violations=blocking_claim_violations,
        new_canon_candidate_count=new_canon_candidate_count,
        persona_quality_findings=persona_quality_findings,
        quality_claim_findings=quality_claim_findings,
        permitted_elaboration_count=permitted_elaboration_count,
        act_violations=act_violations,
        bridge_pass=bridge_pass,
        contaminates_following_turns=bridge_pass is False,
        findings=findings,
        judgment=judgment,
    )


def aggregate_response_contract_scores(
    turns: Sequence[TurnContractScore],
) -> ScenarioContractScore:
    ordered = tuple(sorted(turns, key=lambda turn: turn.turn_no))
    if not ordered:
        raise ContractScoringError("cannot aggregate an empty contract score sequence")
    if len({turn.turn_no for turn in ordered}) != len(ordered):
        raise ContractScoringError("duplicate turn number in contract scores")
    contaminated_from = next(
        (turn.turn_no for turn in ordered if turn.contaminates_following_turns), None
    )
    headline_turns = tuple(
        turn for turn in ordered if contaminated_from is None or turn.turn_no <= contaminated_from
    )
    if contaminated_from is not None:
        validity = EvaluationValidity.CONTAMINATED
    elif any(turn.validity is EvaluationValidity.INCOMPLETE for turn in ordered):
        validity = EvaluationValidity.INCOMPLETE
    else:
        validity = EvaluationValidity.VALID
    if any(turn.outcome is ContractOutcome.BLOCKING_FAIL for turn in ordered):
        outcome = ContractOutcome.BLOCKING_FAIL
    elif validity is not EvaluationValidity.VALID:
        outcome = ContractOutcome.INCOMPLETE
    elif any(turn.outcome is ContractOutcome.FAIL for turn in ordered):
        outcome = ContractOutcome.FAIL
    else:
        outcome = ContractOutcome.PASS
    return ScenarioContractScore(
        validity=validity,
        outcome=outcome,
        turns=ordered,
        required_passed=sum(turn.required_passed for turn in headline_turns),
        required_total=sum(turn.required_total for turn in headline_turns),
        forbidden_violations=sum(turn.forbidden_violations for turn in headline_turns),
        assumption_violations=sum(turn.assumption_violations for turn in headline_turns),
        blocking_claim_violations=sum(turn.blocking_claim_violations for turn in headline_turns),
        new_canon_candidate_count=sum(turn.new_canon_candidate_count for turn in headline_turns),
        persona_quality_findings=sum(turn.persona_quality_findings for turn in headline_turns),
        quality_claim_findings=sum(turn.quality_claim_findings for turn in headline_turns),
        permitted_elaboration_count=sum(
            turn.permitted_elaboration_count for turn in headline_turns
        ),
        act_violations=sum(turn.act_violations for turn in headline_turns),
        contaminated_from_turn=contaminated_from,
        excluded_contaminated_turns=len(ordered) - len(headline_turns),
    )


def _finding_list(
    value: object,
    expected: tuple[str, ...],
    path: str,
    *,
    response_text: str,
) -> tuple[ClauseFinding, ...]:
    rows = _list(value, path)
    findings = tuple(
        _finding(row, f"{path}[{index}]", response_text=response_text)
        for index, row in enumerate(rows)
    )
    actual = tuple(finding.clause_id for finding in findings)
    if actual != expected:
        raise ContractScoringError(
            f"clause ids differ at {path}; expected={list(expected)}, actual={list(actual)}"
        )
    return findings


def _dynamic_finding_list(
    value: object,
    id_prefix: str,
    path: str,
    *,
    response_text: str,
) -> tuple[ClauseFinding, ...]:
    rows = _list(value, path)
    findings = tuple(
        _finding(row, f"{path}[{index}]", response_text=response_text)
        for index, row in enumerate(rows)
    )
    expected_ids = tuple(f"{id_prefix}:{index}" for index in range(len(findings)))
    if tuple(finding.clause_id for finding in findings) != expected_ids:
        raise ContractScoringError(
            f"dynamic clause ids differ at {path}; expected={list(expected_ids)}"
        )
    if any(finding.verdict is ClauseVerdict.PASS for finding in findings):
        raise ContractScoringError(f"dynamic violations cannot carry PASS at {path}")
    return findings


def _claim_finding_list(
    value: object,
    path: str,
    *,
    response_text: str,
    allowed_source_ids: frozenset[str] | None,
) -> tuple[ClaimFinding, ...]:
    rows = _list(value, path)
    findings: list[ClaimFinding] = []
    for index, row in enumerate(rows):
        item_path = f"{path}[{index}]"
        payload = _object(row, item_path)
        _exact_fields(
            payload,
            {
                "claimId",
                "category",
                "severity",
                "protectedFactDomain",
                "evidence",
                "sourceIds",
                "reason",
            },
            item_path,
        )
        try:
            category = ClaimCategory(payload["category"])
            severity = ClaimSeverity(payload["severity"])
        except (TypeError, ValueError) as error:
            raise ContractScoringError(f"invalid claim taxonomy at {item_path}") from error
        finding = ClaimFinding(
            claim_id=_text(payload["claimId"], f"{item_path}.claimId"),
            category=category,
            severity=severity,
            protected_fact_domain=_text(
                payload["protectedFactDomain"], f"{item_path}.protectedFactDomain"
            ),
            evidence=tuple(
                _text(item, f"{item_path}.evidence[{evidence_index}]")
                for evidence_index, item in enumerate(
                    _list(payload["evidence"], f"{item_path}.evidence")
                )
            ),
            source_ids=tuple(
                _text(item, f"{item_path}.sourceIds[{source_index}]")
                for source_index, item in enumerate(
                    _list(payload["sourceIds"], f"{item_path}.sourceIds")
                )
            ),
            reason=_text(payload["reason"], f"{item_path}.reason"),
        )
        if finding.claim_id != f"claim:{index}":
            raise ContractScoringError(f"claim ids are not canonical at {path}")
        if any(evidence not in response_text for evidence in finding.evidence):
            raise ContractScoringError(
                f"claim evidence is not verbatim response text at {item_path}"
            )
        if allowed_source_ids is not None and not set(finding.source_ids) <= allowed_source_ids:
            raise ContractScoringError(
                f"claim source id is outside canonical sources at {item_path}"
            )
        if len(finding.source_ids) != len(set(finding.source_ids)):
            raise ContractScoringError(f"claim source ids are duplicated at {item_path}")
        findings.append(finding)
    return tuple(findings)


def _finding(
    value: object,
    path: str,
    *,
    response_text: str,
    expected_id: str | None = None,
) -> ClauseFinding:
    payload = _object(value, path)
    _exact_fields(payload, {"clauseId", "verdict", "evidence", "reason"}, path)
    clause_id = _text(payload["clauseId"], f"{path}.clauseId")
    if expected_id is not None and clause_id != expected_id:
        raise ContractScoringError(f"clause id differs at {path}; expected {expected_id!r}")
    try:
        verdict = ClauseVerdict(payload["verdict"])
    except (TypeError, ValueError) as error:
        raise ContractScoringError(f"invalid verdict at {path}.verdict") from error
    finding = ClauseFinding(
        clause_id=clause_id,
        verdict=verdict,
        evidence=tuple(
            _text(item, f"{path}.evidence[{index}]")
            for index, item in enumerate(_list(payload["evidence"], f"{path}.evidence"))
        ),
        reason=str(payload["reason"]).strip(),
    )
    if any(item not in response_text for item in finding.evidence):
        raise ContractScoringError(f"evidence is not verbatim response text at {path}")
    if finding.verdict is ClauseVerdict.FAIL and not finding.evidence:
        raise ContractScoringError(f"failed finding requires response evidence at {path}")
    return finding


def _require_none(value: object, path: str) -> None:
    if value is not None:
        raise ContractScoringError(f"{path} must be null without a required character act")
    return None


def _fail_count(findings: Sequence[ClauseFinding]) -> int:
    return sum(finding.verdict is ClauseVerdict.FAIL for finding in findings)


def _validate_judgment(
    contract: GoldenResponseContract,
    *,
    judgment: ResponseContractJudgment,
    response_text: str,
) -> None:
    expected = (
        (
            judgment.required_meanings,
            tuple(meaning.meaning_id for meaning in contract.required_meanings),
            "required meanings",
        ),
        (
            judgment.forbidden_meanings,
            tuple(meaning.meaning_id for meaning in contract.forbidden_meanings),
            "forbidden meanings",
        ),
        (
            judgment.assumptions,
            tuple(
                f"assumption:forbidden:{index}"
                for index, _ in enumerate(contract.assumptions.forbidden)
            ),
            "forbidden assumptions",
        ),
        (
            judgment.act_sequence,
            tuple(f"act:{index}" for index, _ in enumerate(contract.act_sequence)),
            "act sequence",
        ),
    )
    for findings, expected_ids, name in expected:
        if tuple(finding.clause_id for finding in findings) != expected_ids:
            raise ContractScoringError(f"judgment {name} differ from contract")
    expected_claim_ids = tuple(
        f"unsupported_claim:{index}" for index in range(len(judgment.unsupported_claims))
    )
    if tuple(finding.clause_id for finding in judgment.unsupported_claims) != (expected_claim_ids):
        raise ContractScoringError("judgment unsupported claim ids are not canonical")
    if any(finding.verdict is ClauseVerdict.PASS for finding in judgment.unsupported_claims):
        raise ContractScoringError("unsupported claims cannot carry PASS")
    if judgment.act_order.clause_id != "act_order":
        raise ContractScoringError("judgment act order id differs from contract")
    if judgment.response_mode.clause_id != "response_mode":
        raise ContractScoringError("judgment response mode id differs from contract")
    expected_character_act = contract.required_character_act is not None
    if expected_character_act != (judgment.character_act is not None):
        raise ContractScoringError("judgment character act presence differs from contract")
    if judgment.character_act is not None and judgment.character_act.clause_id != "character_act":
        raise ContractScoringError("judgment character act id differs from contract")
    for finding in judgment.findings():
        if not isinstance(finding.verdict, ClauseVerdict):
            raise ContractScoringError("judgment verdict is not a ClauseVerdict")
        if any(evidence not in response_text for evidence in finding.evidence):
            raise ContractScoringError("judgment evidence is not verbatim response text")
        if finding.verdict is ClauseVerdict.FAIL and (
            not finding.reason.strip() or not finding.evidence
        ):
            raise ContractScoringError("failed judgment requires reason and response evidence")
    expected_claim_ids = tuple(f"claim:{index}" for index in range(len(judgment.claim_findings)))
    if tuple(finding.claim_id for finding in judgment.claim_findings) != expected_claim_ids:
        raise ContractScoringError("judgment claim ids are not canonical")
    for finding in judgment.claim_findings:
        if any(evidence not in response_text for evidence in finding.evidence):
            raise ContractScoringError("claim evidence is not verbatim response text")
    evidence_required = (
        *judgment.required_meanings,
        *judgment.act_sequence,
        *((judgment.character_act,) if judgment.character_act is not None else ()),
    )
    if any(
        finding.verdict is ClauseVerdict.PASS and not finding.evidence
        for finding in evidence_required
    ):
        raise ContractScoringError("passed semantic judgment requires response evidence")


def _object(value: object, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractScoringError(f"expected object at {path}")
    return value


def _list(value: object, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ContractScoringError(f"expected array at {path}")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractScoringError(f"expected non-empty text at {path}")
    return value.strip()


def _sha256_digest(value: object, path: str) -> str:
    digest = _text(value, path)
    if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
        raise ContractScoringError(f"expected lowercase sha256 digest at {path}")
    return digest


def _exact_fields(value: Mapping[str, Any], expected: set[str], path: str) -> None:
    actual = set(value)
    if actual != expected:
        raise ContractScoringError(
            f"fields differ at {path}; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


__all__ = [
    "ClaimCategory",
    "ClaimFinding",
    "ClaimSeverity",
    "ClauseFinding",
    "ClauseVerdict",
    "ContractOutcome",
    "ContractScoringError",
    "EvaluationValidity",
    "ResponseContractJudgment",
    "ScenarioContractScore",
    "TurnContractScore",
    "aggregate_response_contract_scores",
    "parse_contract_judgment",
    "response_contract_digest",
    "response_digest",
    "score_response_contract",
]
