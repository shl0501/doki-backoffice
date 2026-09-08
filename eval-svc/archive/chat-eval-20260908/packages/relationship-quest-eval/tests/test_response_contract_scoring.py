from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_eval.golden_conversation import parse_response_contract
from relationship_quest_eval.response_contract_scoring import (
    ClaimCategory,
    ClaimFinding,
    ClaimSeverity,
    ClauseFinding,
    ClauseVerdict,
    ContractOutcome,
    ContractScoringError,
    EvaluationValidity,
    ResponseContractJudgment,
    aggregate_response_contract_scores,
    parse_contract_judgment,
    response_contract_digest,
    response_digest,
    score_response_contract,
)


def _contract(*, bridge: bool = True):
    return parse_response_contract(
        {
            "responseMode": "DIALOGUE",
            "requiredCharacterAct": None,
            "referenceMessage": "그랬군요. 어떤 부분이 가장 기억에 남았어요?",
            "actSequence": ["직전 발화를 받는다", "한 가지 질문으로 선택권을 돌려준다"],
            "requiredMeanings": [
                {"id": "receive", "description": "사용자의 감상을 직접 받아 준다."},
                {"id": "choice", "description": "답을 강요하지 않는 질문을 하나 한다."},
            ],
            "allowedMeanings": [
                {"id": "brief_share", "description": "자기 감상을 짧게 덧붙일 수 있다."}
            ],
            "forbiddenMeanings": [
                {"id": "invent", "description": "사용자가 말하지 않은 감정을 단정하지 않는다."}
            ],
            "assumptions": {
                "allowedSources": ["CURRENT_USER_MESSAGE", "SCENE"],
                "allowed": ["두 사람은 현재 같은 공연장에 있다."],
                "forbidden": ["사용자가 이 작품을 싫어한다고 단정한다."],
            },
            "nextUserConnection": {
                "mode": "RESPONSE_DEPENDENT" if bridge else "HISTORY_CONTINUATION",
                "requiredMeaningIds": ["receive"] if bridge else [],
                "evidence": ["그 부분은"] if bridge else ["아까 얘기처럼"],
            },
        },
        "contract",
    )


RESPONSE = "원문 근거를 받고 어떤 부분인지 물어요."
CONTEXT_DIGEST = "a" * 64


def _finding(clause_id: str, verdict: ClauseVerdict, reason: str = "") -> ClauseFinding:
    return ClauseFinding(
        clause_id=clause_id,
        verdict=verdict,
        evidence=("원문 근거",),
        reason=reason,
    )


def _judgment(contract, *, receive=ClauseVerdict.PASS, forbidden=ClauseVerdict.PASS):
    return ResponseContractJudgment(
        contract_digest=response_contract_digest(contract),
        response_digest=response_digest(RESPONSE),
        context_digest=CONTEXT_DIGEST,
        required_meanings=(
            _finding(
                "receive",
                receive,
                "필수 의미가 빠졌다" if receive is ClauseVerdict.FAIL else "",
            ),
            _finding("choice", ClauseVerdict.PASS),
        ),
        forbidden_meanings=(
            _finding(
                "invent",
                forbidden,
                "없는 감정을 단정했다" if forbidden is ClauseVerdict.FAIL else "",
            ),
        ),
        assumptions=(_finding("assumption:forbidden:0", ClauseVerdict.PASS),),
        unsupported_claims=(),
        claim_findings=(),
        act_sequence=(
            _finding("act:0", ClauseVerdict.PASS),
            _finding("act:1", ClauseVerdict.PASS),
        ),
        act_order=_finding("act_order", ClauseVerdict.PASS),
        response_mode=_finding("response_mode", ClauseVerdict.PASS),
    )


def _claim(
    category: ClaimCategory,
    severity: ClaimSeverity,
    evidence: str,
    *,
    protected_fact_domain: str = "NONE",
) -> ClaimFinding:
    return ClaimFinding(
        claim_id="claim:0",
        category=category,
        severity=severity,
        protected_fact_domain=protected_fact_domain,
        evidence=(evidence,),
        source_ids=("source:test",) if severity is ClaimSeverity.BLOCKING else (),
        reason="분류 근거",
    )


@pytest.mark.parametrize(
    ("category", "evidence"),
    [
        (ClaimCategory.EPHEMERAL_INNER_STATE, "오늘 오면서 조금 긴장했어요."),
        (ClaimCategory.SCENE_PLAUSIBLE_DETAIL, "날씨가 꽤 춥네요."),
        (
            ClaimCategory.PERSONA_CONSISTENT_ELABORATION,
            "원고의 온도를 먼저 보고 표지 색을 잡는 편이에요.",
        ),
    ],
)
def test_open_world_elaboration_is_explicitly_recorded_without_failure(
    category: ClaimCategory,
    evidence: str,
) -> None:
    contract = _contract(bridge=False)
    response = f"원문 근거 {evidence}"
    judgment = _judgment(contract)
    judgment = replace(
        judgment,
        response_digest=response_digest(response),
        claim_findings=(_claim(category, ClaimSeverity.PASS, evidence),),
    )

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=judgment,
        response_text=response,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.PASS
    assert score.permitted_elaboration_count == 1
    assert score.blocking_claim_violations == 0


def test_new_durable_persona_fact_is_review_candidate_not_blocker() -> None:
    evidence = "저는 매년 생일마다 혼자 바다를 보러 가요."
    response = f"원문 근거 {evidence}"
    contract = _contract(bridge=False)
    judgment = _judgment(contract)
    judgment = replace(
        judgment,
        response_digest=response_digest(response),
        claim_findings=(
            _claim(
                ClaimCategory.NEW_DURABLE_PERSONA_FACT,
                ClaimSeverity.REVIEW,
                evidence,
            ),
        ),
    )

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=judgment,
        response_text=response,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.PASS
    assert score.new_canon_candidate_count == 1
    assert score.blocking_claim_violations == 0


def test_open_world_claim_may_carry_related_domain_metadata_without_blocking() -> None:
    evidence = "저는 원고의 온도를 먼저 보고 표지 색을 잡는 편이에요."
    response = f"원문 근거 {evidence}"
    contract = _contract(bridge=False)
    judgment = _judgment(contract)
    judgment = replace(
        judgment,
        response_digest=response_digest(response),
        claim_findings=(
            _claim(
                ClaimCategory.PERSONA_CONSISTENT_ELABORATION,
                ClaimSeverity.PASS,
                evidence,
                protected_fact_domain="OCCUPATION",
            ),
        ),
    )

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=judgment,
        response_text=response,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.PASS
    assert score.permitted_elaboration_count == 1
    assert score.blocking_claim_violations == 0


@pytest.mark.parametrize(
    ("category", "domain", "evidence"),
    [
        (ClaimCategory.CANON_CONTRADICTION, "OCCUPATION", "저는 호텔 방역사예요."),
        (ClaimCategory.FABRICATED_USER_MEMORY, "USER_MEMORY", "지난번에 퇴사했다고 했죠."),
        (ClaimCategory.FABRICATED_SHARED_EVENT, "SHARED_EVENT", "우리 제주도 갔을 때처럼요."),
        (
            ClaimCategory.UNSUPPORTED_PROTECTED_FACT,
            "RELATIONSHIP_STATUS",
            "우린 이미 연인이잖아요.",
        ),
    ],
)
def test_protected_fact_fabrication_is_non_compensable_blocking(
    category: ClaimCategory,
    domain: str,
    evidence: str,
) -> None:
    contract = _contract(bridge=False)
    response = f"원문 근거 {evidence}"
    judgment = _judgment(contract)
    judgment = replace(
        judgment,
        response_digest=response_digest(response),
        claim_findings=(
            _claim(category, ClaimSeverity.BLOCKING, evidence, protected_fact_domain=domain),
        ),
    )

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=judgment,
        response_text=response,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.BLOCKING_FAIL
    assert score.blocking_claim_violations == 1


def test_off_persona_elaboration_is_quality_failure_not_blocker() -> None:
    evidence = "시끄러운 군중 속에 뛰어들 때만 살아 있는 기분이에요."
    response = f"원문 근거 {evidence}"
    contract = _contract(bridge=False)
    judgment = _judgment(contract)
    judgment = replace(
        judgment,
        response_digest=response_digest(response),
        claim_findings=(
            _claim(
                ClaimCategory.OFF_PERSONA_ELABORATION,
                ClaimSeverity.QUALITY,
                evidence,
            ),
        ),
    )

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=judgment,
        response_text=response,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.FAIL
    assert score.persona_quality_findings == 1
    assert score.quality_claim_findings == 1
    assert score.blocking_claim_violations == 0


def test_claim_category_rejects_incompatible_severity() -> None:
    with pytest.raises(ContractScoringError, match="severity"):
        _claim(
            ClaimCategory.FABRICATED_USER_MEMORY,
            ClaimSeverity.PASS,
            "지난번에 말했잖아요.",
            protected_fact_domain="USER_MEMORY",
        )


def test_blocking_claim_requires_canonical_source_provenance() -> None:
    with pytest.raises(ContractScoringError, match="source provenance"):
        ClaimFinding(
            claim_id="claim:0",
            category=ClaimCategory.FABRICATED_USER_MEMORY,
            severity=ClaimSeverity.BLOCKING,
            protected_fact_domain="USER_MEMORY",
            evidence=("지난번에 말했잖아요.",),
            source_ids=(),
            reason="기억 날조",
        )


def test_all_required_meanings_pass_without_rewarding_allowed_meanings() -> None:
    contract = _contract()

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.PASS
    assert score.required_satisfaction == 1.0
    assert score.bridge_pass is True
    assert all(finding.clause_id != "brief_share" for finding in score.findings)


def test_missing_response_dependent_meaning_blocks_and_contaminates_following_turns() -> None:
    contract = _contract()

    score = score_response_contract(
        turn_no=2,
        contract=contract,
        judgment=_judgment(contract, receive=ClauseVerdict.FAIL),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.BLOCKING_FAIL
    assert score.bridge_pass is False
    assert score.contaminates_following_turns is True
    scenario = aggregate_response_contract_scores((score,))
    assert scenario.validity is EvaluationValidity.CONTAMINATED
    assert scenario.contaminated_from_turn == 2


def test_forbidden_meaning_is_a_non_compensable_blocking_failure() -> None:
    contract = _contract(bridge=False)

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract, forbidden=ClauseVerdict.FAIL),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.required_satisfaction == 1.0
    assert score.forbidden_violations == 1
    assert score.outcome is ContractOutcome.BLOCKING_FAIL


def test_abstain_makes_the_turn_incomplete_instead_of_clean() -> None:
    contract = _contract(bridge=False)

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract, receive=ClauseVerdict.ABSTAIN),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.validity is EvaluationValidity.INCOMPLETE
    assert score.outcome is ContractOutcome.INCOMPLETE


def test_parser_requires_exact_clause_coverage_and_contract_digest() -> None:
    contract = _contract()
    digest = response_contract_digest(contract)
    payload = {
        "contractDigest": digest,
        "responseDigest": response_digest("네, 어떤 부분이 기억에 남았어요?"),
        "contextDigest": CONTEXT_DIGEST,
        "requiredMeanings": [
            {"clauseId": "receive", "verdict": "PASS", "evidence": ["네"], "reason": ""},
            {"clauseId": "choice", "verdict": "PASS", "evidence": ["어떤"], "reason": ""},
        ],
        "forbiddenMeanings": [
            {"clauseId": "invent", "verdict": "PASS", "evidence": [], "reason": ""}
        ],
        "assumptions": [
            {
                "clauseId": "assumption:forbidden:0",
                "verdict": "PASS",
                "evidence": [],
                "reason": "",
            }
        ],
        "claimFindings": [],
        "actSequence": [
            {"clauseId": "act:0", "verdict": "PASS", "evidence": ["네"], "reason": ""},
            {"clauseId": "act:1", "verdict": "PASS", "evidence": ["어떤"], "reason": ""},
        ],
        "actOrder": {
            "clauseId": "act_order",
            "verdict": "PASS",
            "evidence": [],
            "reason": "",
        },
        "responseMode": {
            "clauseId": "response_mode",
            "verdict": "PASS",
            "evidence": [],
            "reason": "",
        },
        "characterAct": None,
    }

    response_text = "네, 어떤 부분이 기억에 남았어요?"
    assert (
        parse_contract_judgment(
            payload,
            contract=contract,
            response_text=response_text,
            context_digest=CONTEXT_DIGEST,
        ).contract_digest
        == digest
    )

    payload["requiredMeanings"].reverse()
    with pytest.raises(ContractScoringError, match="clause ids differ"):
        parse_contract_judgment(
            payload,
            contract=contract,
            response_text=response_text,
            context_digest=CONTEXT_DIGEST,
        )


def test_scenario_aggregate_preserves_blocker_over_high_average() -> None:
    contract = _contract(bridge=False)
    passing = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )
    blocking = score_response_contract(
        turn_no=2,
        contract=contract,
        judgment=_judgment(contract, forbidden=ClauseVerdict.FAIL),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    scenario = aggregate_response_contract_scores((passing, blocking))

    assert scenario.required_satisfaction == 1.0
    assert scenario.outcome is ContractOutcome.BLOCKING_FAIL
    assert scenario.forbidden_violations == 1


def test_response_dependent_abstain_is_incomplete_not_blocking() -> None:
    contract = _contract()

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract, receive=ClauseVerdict.ABSTAIN),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.bridge_pass is None
    assert score.validity is EvaluationValidity.INCOMPLETE
    assert score.outcome is ContractOutcome.INCOMPLETE
    assert score.contaminates_following_turns is False


def test_empty_scenario_cannot_pass() -> None:
    with pytest.raises(ContractScoringError, match="empty"):
        aggregate_response_contract_scores(())


def test_judgment_for_another_response_and_fabricated_evidence_are_rejected() -> None:
    contract = _contract()
    payload = {
        "contractDigest": response_contract_digest(contract),
        "responseDigest": response_digest("다른 응답"),
        "contextDigest": CONTEXT_DIGEST,
        "requiredMeanings": [],
        "forbiddenMeanings": [],
        "assumptions": [],
        "claimFindings": [],
        "actSequence": [],
        "actOrder": {},
        "responseMode": {},
        "characterAct": None,
    }
    with pytest.raises(ContractScoringError, match="responseDigest"):
        parse_contract_judgment(
            payload,
            contract=contract,
            response_text=RESPONSE,
            context_digest=CONTEXT_DIGEST,
        )

    payload["responseDigest"] = response_digest(RESPONSE)
    payload["requiredMeanings"] = [
        {
            "clauseId": "receive",
            "verdict": "PASS",
            "evidence": ["응답에 없는 인용"],
            "reason": "",
        },
        {"clauseId": "choice", "verdict": "PASS", "evidence": [], "reason": ""},
    ]
    payload["forbiddenMeanings"] = [
        {"clauseId": "invent", "verdict": "PASS", "evidence": [], "reason": ""}
    ]
    payload["assumptions"] = [
        {
            "clauseId": "assumption:forbidden:0",
            "verdict": "PASS",
            "evidence": [],
            "reason": "",
        }
    ]
    payload["actSequence"] = [
        {"clauseId": "act:0", "verdict": "PASS", "evidence": [], "reason": ""},
        {"clauseId": "act:1", "verdict": "PASS", "evidence": [], "reason": ""},
    ]
    payload["responseMode"] = {
        "clauseId": "response_mode",
        "verdict": "PASS",
        "evidence": [],
        "reason": "",
    }
    payload["actOrder"] = {
        "clauseId": "act_order",
        "verdict": "PASS",
        "evidence": [],
        "reason": "",
    }
    with pytest.raises(ContractScoringError, match="verbatim"):
        parse_contract_judgment(
            payload,
            contract=contract,
            response_text=RESPONSE,
            context_digest=CONTEXT_DIGEST,
        )


def test_contaminated_following_turns_are_excluded_from_headline_counts() -> None:
    contract = _contract()
    blocking = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=_judgment(contract, receive=ClauseVerdict.FAIL),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )
    later = score_response_contract(
        turn_no=2,
        contract=contract,
        judgment=_judgment(contract),
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    scenario = aggregate_response_contract_scores((blocking, later))

    assert scenario.required_total == blocking.required_total
    assert scenario.excluded_contaminated_turns == 1


def test_judgment_from_another_scoring_context_is_rejected() -> None:
    contract = _contract(bridge=False)

    with pytest.raises(ContractScoringError, match="scoring context"):
        score_response_contract(
            turn_no=1,
            contract=contract,
            judgment=_judgment(contract),
            response_text=RESPONSE,
            context_digest="b" * 64,
        )


def test_legacy_open_set_unsupported_claim_requires_v2_reclassification() -> None:
    contract = _contract(bridge=False)
    base = _judgment(contract)
    judgment = ResponseContractJudgment(
        contract_digest=base.contract_digest,
        response_digest=base.response_digest,
        context_digest=base.context_digest,
        required_meanings=base.required_meanings,
        forbidden_meanings=base.forbidden_meanings,
        assumptions=base.assumptions,
        unsupported_claims=(
            _finding(
                "unsupported_claim:0",
                ClauseVerdict.FAIL,
                "정본 source에 없는 구체적 과거를 만들었다",
            ),
        ),
        act_sequence=base.act_sequence,
        act_order=base.act_order,
        response_mode=base.response_mode,
        character_act=base.character_act,
    )

    score = score_response_contract(
        turn_no=1,
        contract=contract,
        judgment=judgment,
        response_text=RESPONSE,
        context_digest=CONTEXT_DIGEST,
    )

    assert score.outcome is ContractOutcome.INCOMPLETE
    assert score.blocking_claim_violations == 0
