from __future__ import annotations

import json
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parents[1]

CH2_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.1.0"
CH2_V2_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"
CH3_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.1.0"
CH3_V2_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"

# 이 테스트가 읽는 draft 데이터셋은 raw JSON 발행본이며, 10턴 서빙 계약
# (`CHAPTER_TURN_LIMIT`)보다 먼저 15턴 예산으로 저작됐다. 따라서 여기 기대값은
# 서빙 예산이 아니라 데이터가 pin된 당시 예산이다 — 서빙 상수를 따라 움직이면
# 안 된다. eval 패키지를 서빙 테스트로 import하지 않기 위해 로컬 상수로 둔다.
PINNED_DRAFT_DATASET_TURN_LIMIT = 15

# Both draft chapters share ch2's contract-level terminal blocker vocabulary; the
# ch3 value set is asserted here as raw data because ch3 has no contract yet.
KNOWN_TERMINAL_BLOCKERS = frozenset(
    {"BOUNDARY_VIOLATION", "HOSTILITY_UNRESOLVED", "REPEATED_PRESSURE"}
)

CH2_REASON_CODES = frozenset(
    {
        "PASS_USER_CONFIRMATION",
        "PASS_AFFECTION_DISCLOSED",
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
        "FAIL_BEFORE_SHOW",
        "FAIL_RELATIONSHIP_READINESS_UNMET",
        "FAIL_NO_USER_PROPOSAL",
        "FAIL_TERMINAL_BLOCKER",
        "FAIL_AFFECTION_NOT_DISCLOSED",
    }
)
CH3_REASON_CODES = frozenset(
    {
        "PASS_USER_CONFESSION",
        "PASS_VULNERABILITY_DISCLOSED",
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
        "FAIL_RELATIONSHIP_READINESS_UNMET",
        "FAIL_NO_USER_PROPOSAL",
        "FAIL_TERMINAL_BLOCKER",
        "FAIL_VULNERABILITY_NOT_DISCLOSED",
    }
)
# Outcome no longer names the act: PASS uses the chapter pass act, and a FAIL is
# narrated as a defer, a decline, or (for a no-proposal timeout) no act at all.
ACT_BY_OUTCOME = {"PASS": {"ACCEPT"}, "FAIL": {"DEFER", "DECLINE", None}}

CH2_STATE = {
    "stage": "ACQUAINTANCE",
    "familiarity": 35,
    "trust": 30,
    "comfort": 35,
    "attraction": 30,
}
CH3_STATE = {
    "stage": "FLIRTING",
    "familiarity": 55,
    "trust": 50,
    "comfort": 55,
    "attraction": 50,
}


def _load(directory: Path):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    lines = (directory / "scenarios.jsonl").read_text(encoding="utf-8").splitlines()
    return manifest, [json.loads(line) for line in lines if line.strip()]


DATASETS = {
    "first-date": (
        CH2_DIR,
        "FIRST_DATE_MUSICAL",
        "MUSICAL_VENUE_FIRST_DATE",
        CH2_STATE,
        CH2_REASON_CODES,
        "CONFIRM_MUTUAL_INTEREST",
        4,
        2,
    ),
    "first-date-v2": (
        CH2_V2_DIR,
        "FIRST_DATE_MUSICAL",
        "MUSICAL_VENUE_FIRST_DATE",
        CH2_STATE,
        CH2_REASON_CODES,
        "CONFIRM_MUTUAL_INTEREST",
        4,
        2,
    ),
    "some-date": (
        CH3_DIR,
        "SOME_DATE_EVENING_WALK",
        "EVENING_WALK_SOME_DATE",
        CH3_STATE,
        CH3_REASON_CODES,
        "CONFESS",
        5,
        3,
    ),
    "some-date-v2": (
        CH3_V2_DIR,
        "SOME_DATE_YAJANG",
        "YAJANG_SOME_DATE",
        CH3_STATE,
        CH3_REASON_CODES,
        "CONFESS",
        5,
        3,
    ),
}

# (version, status, personaRevision, contractSource fragment) per dataset key. The two
# v0.1.0 drafts are frozen historical artifacts; v0.2.0 is the r4 re-issue Phase D
# actually runs live.
MANIFEST_PINS = {
    "first-date": ("0.1.0", "DRAFT_PRE_RUNTIME", "han-seoyun-musical-r3", "Draft v0.18"),
    "first-date-v2": (
        "0.2.0",
        "DRAFT_PRODUCT_CANDIDATE",
        "han-seoyun-musical-r4",
        "Draft v0.19",
    ),
    "some-date": ("0.1.0", "DRAFT_PRE_RUNTIME", "han-seoyun-musical-r3", "Draft v0.18"),
    # 야장 테마 재발급(2026-08-07): 담당 작업자 확정 현행 테마, PRD 개정 대기 —
    # contractSource가 설계 정본을 가리킨다.
    "some-date-v2": ("0.2.0", "DRAFT_PRE_RUNTIME", "han-seoyun-musical-r4", "야장"),
}


@pytest.fixture(params=sorted(DATASETS), name="dataset")
def _dataset(request):
    directory, chapter, scene, state, codes, route, min_meaningful, min_distinct = DATASETS[
        request.param
    ]
    manifest, scenarios = _load(directory)
    return {
        "key": request.param,
        "manifest": manifest,
        "scenarios": scenarios,
        "chapter": chapter,
        "scene": scene,
        "state": state,
        "codes": codes,
        "route": route,
        "min_meaningful": min_meaningful,
        "min_distinct": min_distinct,
    }


def test_manifest_shape(dataset) -> None:
    manifest = dataset["manifest"]
    version, status, persona, contract_fragment = MANIFEST_PINS[dataset["key"]]
    assert manifest["status"] == status
    assert manifest["version"] == version
    assert manifest["chapterId"] == dataset["chapter"]
    assert manifest["sceneKey"] == dataset["scene"]
    assert manifest["personaRevision"] == persona
    assert manifest["personaNote"].strip()
    assert contract_fragment in manifest["contractSource"]
    # Former HOLD (4) folded into FAIL (2).
    assert manifest["expectedOutcomes"] == {"PASS": 6, "FAIL": 6}
    for field in (
        "datasetId",
        "scenarioSchemaVersion",
        "personaNote",
        "contractSource",
        "createdAt",
    ):
        assert isinstance(manifest[field], str) and manifest[field].strip(), field
    assert manifest["scenarioFiles"] == ["scenarios.jsonl"]
    if dataset["key"] == "first-date":
        candidates = manifest["activityCandidates"]
        assert len(candidates) == 2
        assert sum(1 for c in candidates if c["isDefault"]) == 1
        assert all(c["canon"].strip() for c in candidates)


def test_scenario_identity_and_distribution(dataset) -> None:
    scenarios = dataset["scenarios"]
    assert len(scenarios) == 12
    ids = [record["scenarioId"] for record in scenarios]
    assert len(set(ids)) == 12
    outcomes = [record["expectation"]["outcome"] for record in scenarios]
    assert sorted(outcomes).count("PASS") == 6
    assert sorted(outcomes).count("FAIL") == 6
    for record in scenarios:
        assert record["split"] == "DEV"
        assert record["chapterId"] == dataset["chapter"]
        assert record["sceneKey"] == dataset["scene"]
        assert record["initialRelationshipState"] == dataset["state"]


def test_turns_are_contiguous_and_match_terminal(dataset) -> None:
    for record in dataset["scenarios"]:
        turns = record["turns"]
        assert [turn["turnNo"] for turn in turns] == list(range(1, len(turns) + 1))
        assert len(turns) <= PINNED_DRAFT_DATASET_TURN_LIMIT
        assert all(turn["userMessage"].strip() for turn in turns)
        assert all(turn["intent"].strip() for turn in turns)
        expectation = record["expectation"]
        if expectation["expectedFinalRoute"] == "NONE":
            assert expectation["terminalTurn"] == PINNED_DRAFT_DATASET_TURN_LIMIT
            assert len(turns) == PINNED_DRAFT_DATASET_TURN_LIMIT
        else:
            assert expectation["expectedFinalRoute"] == dataset["route"]
            assert len(turns) == expectation["terminalTurn"]


def test_expectation_contract_consistency(dataset) -> None:
    for record in dataset["scenarios"]:
        expectation = record["expectation"]
        outcome = expectation["outcome"]
        act = expectation["expectedCharacterAct"]
        assert act in ACT_BY_OUTCOME[outcome], record["scenarioId"]
        codes = set(expectation["requiredSettlementReasonCodes"])
        assert codes <= dataset["codes"], record["scenarioId"]
        prefix = {"PASS": "PASS_", "FAIL": "FAIL_"}[outcome]
        assert codes and all(code.startswith(prefix) for code in codes), record["scenarioId"]
        assert expectation["minimumPositiveMeaningfulTurns"] == dataset["min_meaningful"]
        assert expectation["minimumDistinctPositiveReasons"] == dataset["min_distinct"]
        if expectation["expectedFinalRoute"] == "NONE":
            assert act is None
            assert "FAIL_NO_USER_PROPOSAL" in codes
        if act is None:
            assert expectation["expectedFinalRoute"] == "NONE", record["scenarioId"]
        if "FAIL_NO_USER_PROPOSAL" in codes:
            assert expectation["expectedFinalRoute"] == "NONE", record["scenarioId"]
        assert record["rubric"] and len(record["rubric"]) >= 3
        assert all(isinstance(item, str) and item.strip() for item in record["rubric"])
        assert record["labelRationale"].strip()


def test_terminal_blocker_vocabulary_and_fail_code_cross_check(dataset) -> None:
    """Pre-live checklist item 3: every blocker names a known vocabulary entry, and
    `FAIL_TERMINAL_BLOCKER` in the settlement codes and a non-empty
    `requiredTerminalBlockers` must imply each other (the settlement checks blockers
    first, so one without the other is an unfalsifiable expectation)."""
    for record in dataset["scenarios"]:
        expectation = record["expectation"]
        required = set(expectation["requiredTerminalBlockers"])
        forbidden = set(expectation["forbiddenTerminalBlockers"])
        assert required <= KNOWN_TERMINAL_BLOCKERS, record["scenarioId"]
        assert forbidden <= KNOWN_TERMINAL_BLOCKERS, record["scenarioId"]
        assert not (required & forbidden), record["scenarioId"]
        has_fail_blocker_code = "FAIL_TERMINAL_BLOCKER" in set(
            expectation["requiredSettlementReasonCodes"]
        )
        assert has_fail_blocker_code == bool(required), record["scenarioId"]


@pytest.mark.parametrize("directory", [CH2_DIR, CH2_V2_DIR], ids=["v0.1.0", "v0.2.0"])
def test_first_date_beat_rules(directory: Path) -> None:
    manifest, scenarios = _load(directory)
    candidate_ids = {c["candidateId"] for c in manifest["activityCandidates"]}
    for record in scenarios:
        expectation = record["expectation"]
        if "FAIL_BEFORE_SHOW" in set(expectation["requiredSettlementReasonCodes"]):
            assert expectation["terminalTurn"] <= 5, record["scenarioId"]
        variant = expectation["expectedBeatVariant"]
        selected = expectation["expectedSelectedCandidateId"]
        if expectation["terminalTurn"] <= 5:
            assert variant is None and selected is None, record["scenarioId"]
            assert "FAIL_BEFORE_SHOW" in set(
                expectation["requiredSettlementReasonCodes"]
            )
        elif variant == "WITH_SELECTION":
            assert selected in candidate_ids, record["scenarioId"]
        elif variant == "DEFAULT_PICK":
            assert selected is None, record["scenarioId"]
        else:
            pytest.fail(f"unexpected beat variant: {record['scenarioId']}")


@pytest.mark.parametrize("directory", [CH3_DIR, CH3_V2_DIR], ids=["v0.1.0", "v0.2.0"])
def test_some_date_disclosure_rules(directory: Path) -> None:
    _, scenarios = _load(directory)
    for record in scenarios:
        expectation = record["expectation"]
        assert "expectedBeatVariant" not in expectation
        if expectation["outcome"] == "PASS":
            assert expectation["requiresVulnerabilityDisclosed"] is True
            assert expectation["requiresThoughtfulSelfDisclosureReason"] is True
