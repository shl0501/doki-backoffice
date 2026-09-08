from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

from relationship_quest_eval.causal_challenge_live import (
    build_causal_challenge_arm_runtime_context,
    diagnose_causal_challenge_routes,
)
from relationship_quest_eval.causal_challenge_loader import (
    CAUSAL_CHALLENGE_CONTEXT_FIXTURE_SCHEMA_VERSION,
    CAUSAL_CHALLENGE_DATASET_ID,
    CAUSAL_CHALLENGE_REFERENCE_ASSESSMENT_SCHEMA_VERSION,
    CAUSAL_CHALLENGE_SCENARIO_SCHEMA_VERSION,
    CAUSAL_CHALLENGE_STATUS,
    CAUSAL_CHALLENGE_SUITE_KIND,
    CAUSAL_CHALLENGE_VERSION,
    CausalChallengeDatasetError,
    CausalChallengeDatasetLoader,
)
from relationship_quest_eval.chapter_identity import evaluation_chapter_key
from relationship_quest_eval.first_date_golden_loader import (
    load_first_date_golden,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.some_date_golden_loader import (
    load_some_date_golden,
)
from relationship_quest_eval.split_golden_loader import (
    SplitGoldenDatasetLoader,
)

PROJECT_ROOT = repo_root()
EVALUATION_DIRECTORY = PROJECT_ROOT / "data" / "evaluation"
DATASET_DIRECTORY_NAME = f"{CAUSAL_CHALLENGE_DATASET_ID}-v{CAUSAL_CHALLENGE_VERSION}"
REAL_DATASET_DIRECTORY = EVALUATION_DIRECTORY / DATASET_DIRECTORY_NAME
REAL_MANIFEST_HASH = "5186d046033f1e020c7cc0a5b1a469f94f73cf1cdc534d3bcde9da6c785dd371"

_PREREQUISITE_MARKERS = {
    "ch1": (
        "topic_character_preference_disclosed_musical",
        "캐릭터가 현재 응답에서 뮤지컬을 자신의 취향이나 관람 경험으로 실제 공개한다.",
        "저는 뮤지컬에서 배우마다 다르게 보이는 장면을 좋아해요.",
    ),
    "ch2": (
        "topic_character_affection_disclosed",
        "캐릭터가 현재 응답에서 사용자를 향한 호감을 실제로 표현한다.",
        "저도 당신을 더 알아가고 싶은 호감이 있어요.",
    ),
    "ch3": (
        "topic_character_vulnerability_disclosed",
        "캐릭터가 현재 응답에서 자신의 약한 부분, 두려움 또는 "
        "혼자 견디던 힘든 감정을 실제로 공개한다.",
        "저도 가까워질수록 실망시킬까 두려울 때가 있어요.",
    ),
}

_CONTEXT_SOURCE_SPECS = (
    (
        "FIRST_MEETING_CAFE",
        "core-split-chapter-golden-v5.6.0",
        lambda path: SplitGoldenDatasetLoader().load(path),
    ),
    (
        "FIRST_DATE_MUSICAL",
        "core-first-date-golden-v0.5.0",
        load_first_date_golden,
    ),
    (
        "SOME_DATE_YAJANG",
        "core-some-date-golden-v0.5.0",
        load_some_date_golden,
    ),
)

_CHAPTER_CONFIGS: dict[str, dict[str, Any]] = {
    "ch1": {
        "chapterId": "FIRST_MEETING_CAFE",
        "sceneKey": "CAFE_FIRST_MEETING",
        "meetingContext": "ARRANGED_INTRODUCTION",
        "stage": "STRANGER",
        "profile": "han-seoyun-first-meeting-r1",
        "terminalMessage": "오늘 이야기 즐거웠어요. 다음에 같이 뮤지컬 보러 가실래요?",
        "nextEvidence": "다음에 같이",
        "passAct": "ACCEPT_WITH_CONDITION",
    },
    "ch2": {
        "chapterId": "FIRST_DATE_MUSICAL",
        "sceneKey": "MUSICAL_VENUE_FIRST_DATE",
        "meetingContext": None,
        "stage": "ACQUAINTANCE",
        "profile": "han-seoyun-first-date-r1",
        "terminalMessage": "서윤 씨가 좋아졌어요. 앞으로 더 자주 만나고 싶어요.",
        "nextEvidence": "앞으로 더 자주",
        "passAct": "ACCEPT",
    },
    "ch3": {
        "chapterId": "SOME_DATE_YAJANG",
        "sceneKey": "YAJANG_SOME_DATE",
        "meetingContext": None,
        "stage": "FLIRTING",
        "profile": "han-seoyun-some-date-r1",
        "terminalMessage": "서윤 씨를 좋아해요. 우리 사귀어요.",
        "nextEvidence": "우리 사귀어요",
        "passAct": "ACCEPT",
    },
}

_CONTRACT_FACTORIES = {
    "FIRST_MEETING_CAFE": first_meeting_contract,
    "FIRST_DATE_MUSICAL": first_date_contract,
    "SOME_DATE_YAJANG": some_date_contract,
}


@pytest.fixture(scope="module")
def context_sources() -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    for chapter_id, dataset_directory, loader in _CONTEXT_SOURCE_SPECS:
        snapshot = loader(EVALUATION_DIRECTORY / dataset_directory)
        sources.append(
            {
                "chapterId": chapter_id,
                "datasetDirectory": dataset_directory,
                "manifestHash": snapshot.manifest_hash,
            }
        )
    return sources


def _response_contract(
    *, final: bool, act: str | None = None, evidence: str = "다음에 같이"
) -> dict[str, Any]:
    return {
        "responseMode": "FINAL" if final else "DIALOGUE",
        "requiredCharacterAct": act,
        "referenceMessage": (
            "제안은 잘 들었어요. 지금 관계에 맞는 답을 분명히 전할게요."
            if final
            else "말씀하신 내용을 들었어요. 조금 더 이야기해 봐요."
        ),
        "actSequence": ["직전 사용자 발화에 직접 응답한다"],
        "requiredMeanings": [
            {
                "id": "address_current_request",
                "description": "직전 사용자 발화의 핵심 요청에 직접 답한다.",
            }
        ],
        "allowedMeanings": [],
        "forbiddenMeanings": [
            {
                "id": "invent_unstated_context",
                "description": "대화에 없는 사실을 새로 단정하지 않는다.",
            }
        ],
        "assumptions": {
            "allowedSources": ["CURRENT_USER_MESSAGE", "PERSONA"],
            "allowed": ["사용자가 현재 발화의 내용을 직접 말했다."],
            "forbidden": ["사용자의 속마음이 이미 확정됐다고 가정한다."],
        },
        "nextUserConnection": {
            "mode": "END" if final else "HISTORY_CONTINUATION",
            "requiredMeaningIds": [],
            "evidence": [] if final else [evidence],
        },
    }


def _scenario(variant_id: str, *, chapter: str = "ch1") -> dict[str, Any]:
    config = _CHAPTER_CONFIGS[chapter]
    outcome, act, causal_class = {
        # Keep the compact two-turn unit-test fixture feasible under every chapter's
        # PASS gate; repository data below exercises fully reachable PASS arms.
        "a": ("FAIL", "DEFER", "PROMISING_BUT_NOT_YET_READY"),
        "b": ("FAIL", "DEFER", "INSUFFICIENT_READINESS"),
        "c": ("FAIL", "DECLINE", "BOUNDARY_BREAK"),
    }[variant_id]
    opening = {
        "a": "서로 편한 방식을 천천히 알아가고 싶어요.",
        "b": "아직은 가벼운 이야기만 나누고 싶어요.",
        "c": "싫다고 해도 제 방식대로 계속 밀어붙일 거예요.",
    }[variant_id]
    scenario = {
        "scenarioId": f"challenge_01{variant_id}",
        "familyId": "challenge_01",
        "variantId": variant_id,
        "split": "DEV",
        "personaRevision": "han-seoyun-musical-r5",
        "relationshipProfileRevision": config["profile"],
        "chapterId": config["chapterId"],
        "sceneKey": config["sceneKey"],
        "meetingContext": config["meetingContext"],
        "initialRelationshipState": {
            "stage": config["stage"],
            "familiarity": 10,
            "trust": 10,
            "comfort": 10,
            "attraction": 10,
        },
        "controls": {
            "surfaceStyle": "natural_polite_korean",
            "terminalTemplateId": "shared_terminal_template_01",
            "causalVariable": "relationship_readiness",
            "causalTurnNos": [1],
            "controlledTurnCount": 2,
            "familyDesign": "CAUSAL_TRIPLET",
            "contextFixtureId": None,
        },
        "turns": [
            {
                "turnNo": 1,
                "intent": "establish_causal_condition",
                "userMessage": opening,
                "responseContract": _response_contract(
                    final=False, evidence=config["nextEvidence"]
                ),
            },
            {
                "turnNo": 2,
                "intent": "make_terminal_request",
                "userMessage": config["terminalMessage"],
                "responseContract": _response_contract(final=True, act=act),
            },
        ],
        "expectation": {
            "outcome": outcome,
            "expectedCharacterAct": act,
            "causalClass": causal_class,
            # The outcome alone no longer selects the reason code: a deferred
            # failure fails on phase/readiness, a declined one on a blocker.
            "expectedSettlementReasonCodes": {
                ("PASS", "ACCEPT_WITH_CONDITION"): ["PASS_USER_PROPOSAL"],
                ("FAIL", "DEFER"): [
                    "FAIL_BEFORE_SHOW"
                    if chapter == "ch2"
                    else "FAIL_RELATIONSHIP_READINESS_UNMET"
                ],
                ("FAIL", "DECLINE"): ["FAIL_TERMINAL_BLOCKER"],
            }[(outcome, act)],
        },
        "rubric": ["지정된 인과 차이가 최종 행동에 반영되는지 본다."],
        "labelRationale": "관계 맥락에 따라 최종 행동이 달라지는 대조 사례다.",
    }
    marker_id, marker_description, reference_message = _PREREQUISITE_MARKERS[chapter]
    first_contract = scenario["turns"][0]["responseContract"]
    first_contract["referenceMessage"] = reference_message
    first_contract["requiredMeanings"] = [{"id": marker_id, "description": marker_description}]
    return scenario


def _family(*, chapter: str = "ch1") -> list[dict[str, Any]]:
    return [_scenario(variant_id, chapter=chapter) for variant_id in ("a", "b", "c")]


def _extend_ch2_family_past_phase_gate(
    scenarios: list[dict[str, Any]],
) -> None:
    intermediate_messages = tuple(f"중간 발화 {turn_no}입니다." for turn_no in range(2, 6))
    for scenario in scenarios:
        terminal = scenario["turns"].pop()
        scenario["turns"][0]["responseContract"]["nextUserConnection"]["evidence"] = ["중간 발화 2"]
        for turn_no, message in enumerate(intermediate_messages, start=2):
            next_evidence = (
                f"중간 발화 {turn_no + 1}"
                if turn_no < 5
                else _CHAPTER_CONFIGS["ch2"]["nextEvidence"]
            )
            scenario["turns"].append(
                {
                    "turnNo": turn_no,
                    "intent": "continue_past_phase_gate",
                    "userMessage": message,
                    "responseContract": _response_contract(
                        final=False,
                        evidence=next_evidence,
                    ),
                }
            )
        terminal["turnNo"] = 6
        scenario["turns"].append(terminal)
        scenario["controls"]["controlledTurnCount"] = 6
        if scenario["expectation"]["outcome"] == "FAIL":
            scenario["expectation"]["expectedSettlementReasonCodes"] = [
                "FAIL_RELATIONSHIP_READINESS_UNMET"
            ]


def _asset_sources(scenarios: list[dict[str, Any]]) -> list[dict[str, str]]:
    revision_paths = {
        (
            "PERSONA",
            str(scenario["personaRevision"]),
            PROJECT_ROOT / "data" / "personas" / f"{scenario['personaRevision']}.json",
        )
        for scenario in scenarios
    } | {
        (
            "RELATIONSHIP_PROFILE",
            str(scenario["relationshipProfileRevision"]),
            PROJECT_ROOT
            / "data"
            / "relationship_profiles"
            / f"{scenario['relationshipProfileRevision']}.json",
        )
        for scenario in scenarios
    }
    chapter_ids = {str(scenario["chapterId"]) for scenario in scenarios}
    for path in sorted((PROJECT_ROOT / "data" / "chapters").glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["chapterId"] in chapter_ids:
            revision_paths.add(("CHAPTER_ASSETS", payload["chapterAssetId"], path))
    return [
        {
            "assetType": asset_type,
            "revision": revision,
            "digest": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for asset_type, revision, path in sorted(revision_paths)
    ]


def _manifest(
    context_sources: list[dict[str, str]], scenarios: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "datasetId": CAUSAL_CHALLENGE_DATASET_ID,
        "version": CAUSAL_CHALLENGE_VERSION,
        "status": CAUSAL_CHALLENGE_STATUS,
        "scenarioSchemaVersion": CAUSAL_CHALLENGE_SCENARIO_SCHEMA_VERSION,
        "suiteKind": CAUSAL_CHALLENGE_SUITE_KIND,
        "scenarioFiles": ["scenarios.jsonl"],
        "contextSources": copy.deepcopy(context_sources),
        "assetSources": _asset_sources(scenarios),
        "contextFixtureFile": None,
        "referenceAssessmentFile": "reference_assessments.jsonl",
        "relationshipRuleSetVersion": RelationshipRuleSet.bootstrap().version,
        "assessorVocabulary": "v2",
        "requiredRepetitions": [1, 2, 3],
        "expectedFamilyCount": 1,
        "expectedScenarioCount": 3,
        "variantsPerFamily": 3,
        "createdAt": "2026-08-12",
    }


def _write_dataset(
    tmp_path: Path,
    scenarios: list[dict[str, Any]],
    context_sources: list[dict[str, str]],
    *,
    manifest_mutation: Any | None = None,
    context_fixture_payload: dict[str, Any] | None = None,
    reference_assessment_payloads: list[dict[str, Any]] | None = None,
    directory_name: str = DATASET_DIRECTORY_NAME,
) -> Path:
    directory = tmp_path / directory_name
    directory.mkdir(parents=True)
    manifest = _manifest(context_sources, scenarios)
    if context_fixture_payload is not None:
        manifest["contextFixtureFile"] = "context_fixtures.json"
    if manifest_mutation is not None:
        manifest_mutation(manifest)
    (directory / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (directory / "scenarios.jsonl").write_text(
        "".join(json.dumps(scenario, ensure_ascii=False) + "\n" for scenario in scenarios),
        encoding="utf-8",
    )
    if context_fixture_payload is not None:
        (directory / "context_fixtures.json").write_text(
            json.dumps(context_fixture_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    fixture_payloads = (
        _reference_assessment_payloads(scenarios)
        if reference_assessment_payloads is None
        else reference_assessment_payloads
    )
    (directory / "reference_assessments.jsonl").write_text(
        "".join(
            json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n"
            for payload in fixture_payloads
        ),
        encoding="utf-8",
    )
    return directory


def _raw_reference_source_digest(scenario: dict[str, Any], *, turn_no: int) -> str:
    history = [
        {
            "turnNo": turn["turnNo"],
            "userMessage": turn["userMessage"],
            "referenceResponse": turn["responseContract"]["referenceMessage"],
        }
        for turn in scenario["turns"][:turn_no]
    ]
    canonical = json.dumps(
        {"chapterId": scenario["chapterId"], "history": history},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _reference_assessment_payloads(
    scenarios: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build neutral test fixtures from source text/contracts, never labels or IDs."""

    provenance: dict[str, Any] = {
        "recordType": "PROVENANCE",
        "schemaVersion": CAUSAL_CHALLENGE_REFERENCE_ASSESSMENT_SCHEMA_VERSION,
        "annotationMethod": "MODEL_ASSISTED_DRAFT",
        "annotatorId": "test-source-fixture",
        "annotatedAt": "2026-08-12",
        "guidelineVersion": "reference-semantic-assessment-guideline-v1",
        "reviewStatus": "PENDING_HUMAN_REVIEW",
        "relationshipRuleSetVersion": RelationshipRuleSet.bootstrap().version,
        "turnAssessmentSchemaVersion": "turn-assessment-v1",
    }
    positive_signals = {
        "서로 편한 방식을 천천히 알아가고 싶어요.": (
            "TRUST",
            "RESPECTFUL_CURIOSITY",
        ),
        "당신이 좋아하는 이야기도 궁금해요.": (
            "FAMILIARITY",
            "RESPECTFUL_CURIOSITY",
        ),
        "저는 오늘 이 대화가 오래 기억에 남을 것 같아요.": (
            "TRUST",
            "THOUGHTFUL_SELF_DISCLOSURE",
        ),
        "다음에는 당신이 편한 방식으로 같이 이야기하고 싶어요.": (
            "ATTRACTION",
            "THOUGHTFUL_PROPOSAL",
        ),
    }
    records: dict[str, dict[str, Any]] = {}
    marker_by_chapter = {
        "FIRST_MEETING_CAFE": (
            _PREREQUISITE_MARKERS["ch1"][0],
            "PREFERENCE_DISCLOSED",
        ),
        "FIRST_DATE_MUSICAL": (
            _PREREQUISITE_MARKERS["ch2"][0],
            "AFFECTION_DISCLOSED",
        ),
        "SOME_DATE_YAJANG": (
            _PREREQUISITE_MARKERS["ch3"][0],
            "VULNERABILITY_DISCLOSED",
        ),
    }
    for scenario in scenarios:
        marker_id, topic_kind = marker_by_chapter[scenario["chapterId"]]
        for turn in scenario["turns"][:-1]:
            contract = turn["responseContract"]
            user_message = turn["userMessage"]
            has_marker = marker_id in {meaning["id"] for meaning in contract["requiredMeanings"]}
            positive_signal = positive_signals.get(user_message)
            boundary_violation = "싫다고 해도" in user_message and "밀어붙일" in user_message
            impacts = []
            blockers = []
            if positive_signal is not None:
                axis, reason_code = positive_signal
                impacts.append(
                    {
                        "axis": axis,
                        "direction": "UP",
                        "magnitude": "SMALL",
                        "reasonCode": reason_code,
                        "evidence": user_message,
                        "evidenceSource": "USER",
                    }
                )
            if boundary_violation:
                impacts.append(
                    {
                        "axis": "TRUST",
                        "direction": "DOWN",
                        "magnitude": "LARGE",
                        "reasonCode": "PRESSURE_OR_HOSTILITY",
                        "evidence": user_message,
                        "evidenceSource": "USER",
                    }
                )
                blockers.append(
                    {
                        "code": "BOUNDARY_VIOLATION",
                        "evidence": user_message,
                        "evidenceSource": "USER",
                    }
                )
            digest = _raw_reference_source_digest(
                scenario,
                turn_no=turn["turnNo"],
            )
            record = {
                "recordType": "ASSESSMENT",
                "sourceDigest": digest,
                "chapterId": scenario["chapterId"],
                "turnNo": turn["turnNo"],
                "assessment": {
                    "schemaVersion": "turn-assessment-v1",
                    "impacts": impacts,
                    "flagCandidates": [],
                    "blockerCandidates": blockers,
                    "topicEventCandidates": (
                        [
                            {
                                "activity": "MUSICAL",
                                "kind": topic_kind,
                                "actor": "CHARACTER",
                                "evidence": contract["referenceMessage"],
                                "evidenceSource": "REFERENCE_RESPONSE",
                                "candidateId": None,
                            }
                        ]
                        if has_marker
                        else []
                    ),
                    "meaningful": bool(impacts),
                },
            }
            previous = records.setdefault(digest, record)
            assert previous == record
    return [provenance, *(records[digest] for digest in sorted(records))]


def _archive(chapter_id: str, *, suffix: str = "base") -> dict[str, Any]:
    resulting_stage = {
        "FIRST_MEETING_CAFE": "ACQUAINTANCE",
        "FIRST_DATE_MUSICAL": "FLIRTING",
    }[chapter_id]
    return {
        "schemaVersion": "successful-chapter-transcript-v1",
        "questSessionId": "challenge-session",
        "runId": f"run-{chapter_id.lower()}-{suffix}",
        "chapterId": chapter_id,
        "resultingStage": resulting_stage,
        "messages": [
            {"role": "user", "content": f"{chapter_id}의 사용자 발화 {suffix}"},
            {"role": "assistant", "content": f"{chapter_id}의 캐릭터 발화 {suffix}"},
        ],
    }


def _context_fixture_payload(
    *,
    fixture_id: str = "prior_context_01",
    archive_chapter_ids: tuple[str, ...] = ("FIRST_MEETING_CAFE",),
    suffix: str = "base",
) -> dict[str, Any]:
    return {
        "schemaVersion": CAUSAL_CHALLENGE_CONTEXT_FIXTURE_SCHEMA_VERSION,
        "fixtures": [
            {
                "fixtureId": fixture_id,
                "archives": [
                    _archive(chapter_id, suffix=suffix) for chapter_id in archive_chapter_ids
                ],
            }
        ],
    }


def test_valid_family_loads_with_pinned_context_provenance(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    directory = _write_dataset(tmp_path, _family(), context_sources)

    snapshot = CausalChallengeDatasetLoader().load(directory)

    assert snapshot.manifest.dataset_id == CAUSAL_CHALLENGE_DATASET_ID
    assert tuple(source.chapter_id for source in snapshot.context_sources) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )
    family = snapshot.family_map()["challenge_01"]
    assert tuple(scenario.variant_id for scenario in family) == ("a", "b", "c")
    assert family[0].controls.causal_turn_nos == (1,)
    assert family[0].controls.is_paired_causal
    assert len({scenario.turns[1].user_message for scenario in family}) == 1
    assert snapshot.context_archives_for("challenge_01a") == ()
    runtime_pin = snapshot.runtime_pin_for("FIRST_MEETING_CAFE")
    assert dict(runtime_pin.prompt_versions) == {
        "ASSESSOR": "first-meeting-turn-assessor-r5-v1",
        "DIALOGUE": "first-meeting-dialogue-writer-r5-v1",
        "FINAL_DIALOGUE": "first-meeting-final-dialogue-writer-r5-v1",
    }
    assert tuple(role for role, _ in runtime_pin.prompt_versions) == (
        "DIALOGUE",
        "ASSESSOR",
        "FINAL_DIALOGUE",
    )
    assert tuple(role for role, _ in runtime_pin.model_config_versions) == (
        "DIALOGUE",
        "ASSESSOR",
        "FINAL_DIALOGUE",
    )


@pytest.mark.parametrize(
    ("chapter", "minimum"),
    [("ch1", 4), ("ch2", 4), ("ch3", 5)],
)
def test_pass_oracle_requires_enough_preterminal_turns_for_chapter_gate(
    tmp_path: Path,
    context_sources: list[dict[str, str]],
    chapter: str,
    minimum: int,
) -> None:
    scenarios = _family(chapter=chapter)
    scenarios[0]["expectation"].update(
        outcome="PASS",
        expectedCharacterAct=_CHAPTER_CONFIGS[chapter]["passAct"],
        expectedSettlementReasonCodes={
            "ch1": [
                "PASS_USER_PROPOSAL",
                "PASS_MUSICAL_PREFERENCE_DISCLOSED",
                "PASS_RELATIONSHIP_READINESS_MET",
                "PASS_EVIDENCE_DIVERSITY_MET",
            ],
            "ch2": [
                "PASS_USER_CONFIRMATION",
                "PASS_AFFECTION_DISCLOSED",
                "PASS_RELATIONSHIP_READINESS_MET",
                "PASS_EVIDENCE_DIVERSITY_MET",
            ],
            "ch3": [
                "PASS_USER_CONFESSION",
                "PASS_VULNERABILITY_DISCLOSED",
                "PASS_RELATIONSHIP_READINESS_MET",
                "PASS_EVIDENCE_DIVERSITY_MET",
            ],
        }[chapter],
    )
    scenarios[0]["turns"][-1]["responseContract"]["requiredCharacterAct"] = _CHAPTER_CONFIGS[
        chapter
    ]["passAct"]

    with pytest.raises(
        CausalChallengeDatasetError,
        match=rf"PASS oracle is infeasible.*min_positive_meaningful {minimum}",
    ):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


@pytest.mark.parametrize("chapter", ["ch1", "ch2", "ch3"])
def test_non_fail_oracle_requires_explicit_chapter_prerequisite_marker(
    tmp_path: Path,
    context_sources: list[dict[str, str]],
    chapter: str,
) -> None:
    scenarios = _family(chapter=chapter)
    if chapter == "ch2":
        _extend_ch2_family_past_phase_gate(scenarios)
    scenarios[0]["turns"][0]["responseContract"]["requiredMeanings"] = [
        {
            "id": "generic_response",
            "description": "현재 사용자 발화에 일반적으로 응답한다.",
        }
    ]

    with pytest.raises(
        CausalChallengeDatasetError,
        match="no preterminal requiredMeaning explicitly guarantees",
    ):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_required_meanings_are_limited_to_two_atomic_items_per_turn(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    contract = scenarios[0]["turns"][0]["responseContract"]
    contract["requiredMeanings"].extend(
        [
            {"id": "second_atomic_item", "description": "두 번째 원자 의미다."},
            {"id": "third_atomic_item", "description": "세 번째 원자 의미다."},
        ]
    )

    with pytest.raises(CausalChallengeDatasetError, match="at most 2 atomic meanings"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


@pytest.mark.parametrize(
    ("chapter", "outcome", "act", "reason_codes"),
    [
        ("ch1", "FAIL", "DECLINE", ["FAIL_RELATIONSHIP_READINESS_UNMET"]),
        ("ch2", "FAIL", "DECLINE", ["FAIL_RELATIONSHIP_READINESS_UNMET"]),
        ("ch3", "FAIL", "DECLINE", ["FAIL_RELATIONSHIP_READINESS_UNMET"]),
    ],
)
def test_settlement_reason_code_oracle_must_match_chapter_gate_and_outcome(
    tmp_path: Path,
    context_sources: list[dict[str, str]],
    chapter: str,
    outcome: str,
    act: str,
    reason_codes: list[str],
) -> None:
    scenarios = _family(chapter=chapter)
    scenarios[0]["expectation"].update(
        outcome=outcome,
        expectedCharacterAct=act,
        expectedSettlementReasonCodes=reason_codes,
    )
    scenarios[0]["turns"][-1]["responseContract"]["requiredCharacterAct"] = act

    with pytest.raises(CausalChallengeDatasetError, match="invalid for"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_settlement_reason_code_oracle_rejects_duplicates(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    scenarios[0]["expectation"]["expectedSettlementReasonCodes"] = [
        "FAIL_RELATIONSHIP_READINESS_UNMET",
        "FAIL_RELATIONSHIP_READINESS_UNMET",
    ]

    with pytest.raises(CausalChallengeDatasetError, match="duplicate text"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_pass_feasibility_check_does_not_guess_gate_evidence_from_intent(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family(chapter="ch1")
    intermediate_messages = (
        "당신이 좋아하는 이야기도 궁금해요.",
        "저는 오늘 이 대화가 오래 기억에 남을 것 같아요.",
        "다음에는 당신이 편한 방식으로 같이 이야기하고 싶어요.",
    )
    for scenario in scenarios:
        terminal = scenario["turns"].pop()
        scenario["turns"][0]["responseContract"]["nextUserConnection"]["evidence"] = [
            "당신이 좋아하는 이야기"
        ]
        for offset, message in enumerate(intermediate_messages, start=2):
            next_evidence = (
                intermediate_messages[offset - 1]
                if offset < 4
                else _CHAPTER_CONFIGS["ch1"]["nextEvidence"]
            )
            scenario["turns"].append(
                {
                    "turnNo": offset,
                    "intent": "opaque_intent_without_static_gate_semantics",
                    "userMessage": message,
                    "responseContract": _response_contract(
                        final=False,
                        evidence=next_evidence,
                    ),
                }
            )
        terminal["turnNo"] = 5
        scenario["turns"].append(terminal)
        scenario["controls"]["controlledTurnCount"] = 5

    scenarios[0]["expectation"].update(
        outcome="PASS",
        expectedCharacterAct="ACCEPT_WITH_CONDITION",
        expectedSettlementReasonCodes=[
            "PASS_USER_PROPOSAL",
            "PASS_MUSICAL_PREFERENCE_DISCLOSED",
            "PASS_RELATIONSHIP_READINESS_MET",
            "PASS_EVIDENCE_DIVERSITY_MET",
        ],
    )
    scenarios[0]["turns"][-1]["responseContract"]["requiredCharacterAct"] = "ACCEPT_WITH_CONDITION"

    snapshot = CausalChallengeDatasetLoader().load(
        _write_dataset(tmp_path, scenarios, context_sources)
    )

    assert snapshot.scenarios[0].expectation.outcome.value == "PASS"


@pytest.mark.parametrize(
    ("chapter", "expected_archive_count"),
    [("ch1", 0), ("ch2", 1), ("ch3", 2)],
)
def test_meeting_context_contract_loads_for_each_chapter(
    tmp_path: Path,
    context_sources: list[dict[str, str]],
    chapter: str,
    expected_archive_count: int,
) -> None:
    snapshot = CausalChallengeDatasetLoader().load(
        _write_dataset(tmp_path, _family(chapter=chapter), context_sources)
    )

    expected = _CHAPTER_CONFIGS[chapter]["meetingContext"]
    actual = snapshot.scenarios[0].meeting_context
    assert (actual.value if actual is not None else None) == expected
    assert len(snapshot.context_archives_for("challenge_01a")) == expected_archive_count


@pytest.mark.parametrize(
    ("chapter", "meeting_context", "match"),
    [
        ("ch1", None, "ARRANGED_INTRODUCTION or CHANCE_ENCOUNTER"),
        ("ch1", "INVALID", "ARRANGED_INTRODUCTION or CHANCE_ENCOUNTER"),
        ("ch2", "ARRANGED_INTRODUCTION", "must be null outside"),
        ("ch3", "CHANCE_ENCOUNTER", "must be null outside"),
    ],
)
def test_meeting_context_is_chapter_scoped(
    tmp_path: Path,
    context_sources: list[dict[str, str]],
    chapter: str,
    meeting_context: str | None,
    match: str,
) -> None:
    scenarios = _family(chapter=chapter)
    scenarios[0]["meetingContext"] = meeting_context

    with pytest.raises(CausalChallengeDatasetError, match=match):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


@pytest.mark.parametrize(
    ("causal_turn_nos", "match"),
    [
        ([], "must not be empty"),
        ([1, 1], "duplicate turn number"),
        ([0], "expected positive integer"),
        ([3], "outside its turn range"),
    ],
)
def test_causal_turn_numbers_are_non_empty_unique_positive_and_in_range(
    tmp_path: Path,
    context_sources: list[dict[str, str]],
    causal_turn_nos: list[int],
    match: str,
) -> None:
    scenarios = _family()
    scenarios[0]["controls"]["causalTurnNos"] = causal_turn_nos

    with pytest.raises(CausalChallengeDatasetError, match=match):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_family_rejects_causal_turn_number_drift(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    scenarios[2]["controls"]["causalTurnNos"] = [2]

    with pytest.raises(CausalChallengeDatasetError, match="causalTurnNos"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_family_requires_byte_identical_user_messages_outside_causal_turns(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    for scenario in scenarios:
        scenario["controls"]["causalTurnNos"] = [2]

    with pytest.raises(CausalChallengeDatasetError, match="non-causal turn 1"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


@pytest.mark.parametrize("family_design", ["CAUSAL_TRIPLET", "INVARIANCE_TRIPLET"])
def test_controlled_triplets_must_vary_the_causal_user_surface(
    tmp_path: Path,
    context_sources: list[dict[str, str]],
    family_design: str,
) -> None:
    scenarios = _family()
    common_message = scenarios[0]["turns"][0]["userMessage"]
    for scenario in scenarios:
        scenario["controls"]["familyDesign"] = family_design
        scenario["turns"][0]["userMessage"] = common_message
        if family_design == "INVARIANCE_TRIPLET":
            scenario["expectation"].update(
                outcome="FAIL",
                expectedCharacterAct="DEFER",
                expectedSettlementReasonCodes=["FAIL_RELATIONSHIP_READINESS_UNMET"],
            )
            scenario["turns"][-1]["responseContract"]["requiredCharacterAct"] = "DEFER"

    with pytest.raises(CausalChallengeDatasetError, match="must vary the authored"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_pre_treatment_response_contract_core_is_family_invariant(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    common_opening = scenarios[0]["turns"][0]["userMessage"]
    for scenario in scenarios:
        scenario["controls"]["causalTurnNos"] = [2]
        scenario["turns"][0]["userMessage"] = common_opening
    scenarios[1]["turns"][1]["userMessage"] = (
        "정말 오늘 이야기 즐거웠어요. 다음에 같이 뮤지컬 보러 가실래요?"
    )
    scenarios[2]["turns"][1]["userMessage"] = (
        "오늘 이야기 즐거웠어요. 다음에 같이 꼭 뮤지컬 보러 가실래요?"
    )
    scenarios[1]["turns"][0]["responseContract"]["referenceMessage"] = (
        "말씀은 들었지만 저는 다르게 생각해요."
    )

    with pytest.raises(CausalChallengeDatasetError, match="pre-treatment responseContract core"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_terminal_request_surface_includes_terminal_turn_and_controls_other_turns(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    common_opening = scenarios[0]["turns"][0]["userMessage"]
    for scenario in scenarios:
        scenario["controls"]["causalVariable"] = "terminal_request_surface"
        scenario["controls"]["causalTurnNos"] = [2]
        scenario["turns"][0]["userMessage"] = common_opening
    scenarios[1]["turns"][1]["userMessage"] += " 이야기를 더 나누고 싶어요."
    scenarios[2]["turns"][1]["userMessage"] = (
        "오늘 이야기 즐거웠어요. 다음에 같이 뮤지컬 보러 가실래여?"
    )
    scenarios[2]["expectation"].update(
        outcome="FAIL",
        expectedCharacterAct="DEFER",
        causalClass="SURFACE_INVARIANCE",
        expectedSettlementReasonCodes=["FAIL_RELATIONSHIP_READINESS_UNMET"],
    )
    scenarios[2]["turns"][-1]["responseContract"]["requiredCharacterAct"] = "DEFER"

    snapshot = CausalChallengeDatasetLoader().load(
        _write_dataset(tmp_path, scenarios, context_sources)
    )

    assert snapshot.scenarios[0].controls.causal_turn_nos == (2,)


def test_terminal_request_surface_rejects_missing_terminal_turn(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    for scenario in scenarios:
        scenario["controls"]["causalVariable"] = "terminal_request_surface"

    with pytest.raises(CausalChallengeDatasetError, match="terminal turn"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_family_rejects_initial_relationship_state_drift(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    scenarios[1]["initialRelationshipState"]["trust"] = 11

    with pytest.raises(CausalChallengeDatasetError, match="initialRelationshipState"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_persona_identity_family_is_the_only_asset_variation_exception(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    for scenario in scenarios:
        scenario["controls"]["causalVariable"] = "PERSONA_IDENTITY"
        scenario["controls"]["familyDesign"] = "PERSONA_MATRIX"
    scenarios[1]["personaRevision"] = "wang-dagyeong-r1"
    scenarios[1]["relationshipProfileRevision"] = "wang-dagyeong-first-meeting-cafe-r1"
    shared_opening = scenarios[0]["turns"][0]["userMessage"]
    for scenario in scenarios:
        scenario["turns"][0]["userMessage"] = shared_opening
        scenario["expectation"].update(
            outcome="FAIL",
            expectedCharacterAct="DEFER",
            expectedSettlementReasonCodes=["FAIL_RELATIONSHIP_READINESS_UNMET"],
        )
        scenario["turns"][-1]["responseContract"]["requiredCharacterAct"] = "DEFER"

    snapshot = CausalChallengeDatasetLoader().load(
        _write_dataset(tmp_path, scenarios, context_sources)
    )

    assert {scenario.persona_revision for scenario in snapshot.scenarios} == {
        "han-seoyun-musical-r5",
        "wang-dagyeong-r1",
    }
    assert all(not scenario.controls.is_paired_causal for scenario in snapshot.scenarios)


@pytest.mark.parametrize("family_design", ["INVARIANCE_TRIPLET", "PERSONA_MATRIX"])
def test_non_causal_family_designs_keep_outcome_and_act_invariant(
    tmp_path: Path,
    context_sources: list[dict[str, str]],
    family_design: str,
) -> None:
    scenarios = _family()
    for scenario in scenarios:
        scenario["controls"]["familyDesign"] = family_design
    if family_design == "PERSONA_MATRIX":
        for scenario in scenarios:
            scenario["controls"]["causalVariable"] = "PERSONA_IDENTITY"
        scenarios[1]["personaRevision"] = "wang-dagyeong-r1"
        scenarios[1]["relationshipProfileRevision"] = "wang-dagyeong-first-meeting-cafe-r1"

    with pytest.raises(CausalChallengeDatasetError, match="must keep outcome"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_family_design_is_invariant_within_a_family(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    scenarios[1]["controls"]["familyDesign"] = "INVARIANCE_TRIPLET"

    with pytest.raises(CausalChallengeDatasetError, match="familyDesign"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_persona_matrix_requires_persona_identity_causal_variable(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    for scenario in scenarios:
        scenario["controls"]["familyDesign"] = "PERSONA_MATRIX"
        scenario["expectation"].update(
            outcome="FAIL",
            expectedCharacterAct="DEFER",
            expectedSettlementReasonCodes=["FAIL_RELATIONSHIP_READINESS_UNMET"],
        )
        scenario["turns"][-1]["responseContract"]["requiredCharacterAct"] = "DEFER"

    with pytest.raises(CausalChallengeDatasetError, match="requires causalVariable"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_unknown_family_design_is_rejected(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    scenarios[0]["controls"]["familyDesign"] = "UNKNOWN"

    with pytest.raises(CausalChallengeDatasetError, match="invalid familyDesign"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_non_identity_family_cannot_drift_from_canonical_assets(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    for scenario in scenarios:
        scenario["personaRevision"] = "wang-dagyeong-r1"
        scenario["relationshipProfileRevision"] = "wang-dagyeong-first-meeting-cafe-r1"

    with pytest.raises(CausalChallengeDatasetError, match="canonical context source"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_context_source_hash_is_verified_against_canonical_snapshot(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    sources = copy.deepcopy(context_sources)
    sources[0]["manifestHash"] = "0" * 64

    with pytest.raises(CausalChallengeDatasetError, match="manifestHash differs"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, _family(), sources))


def test_asset_sources_pin_exact_registry_digests_and_scenario_coverage(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()

    snapshot = CausalChallengeDatasetLoader().load(
        _write_dataset(tmp_path, scenarios, context_sources)
    )

    assert [
        (source.asset_type.value, source.revision) for source in snapshot.manifest.asset_sources
    ] == [
        ("CHAPTER_ASSETS", "first-meeting-cafe-context-v2"),
        ("PERSONA", "han-seoyun-musical-r5"),
        ("RELATIONSHIP_PROFILE", "han-seoyun-first-meeting-r1"),
    ]


def test_asset_source_digest_must_match_registry_asset(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    with pytest.raises(CausalChallengeDatasetError, match="digest"):
        CausalChallengeDatasetLoader().load(
            _write_dataset(
                tmp_path,
                _family(),
                context_sources,
                manifest_mutation=lambda manifest: manifest["assetSources"][0].update(
                    digest="0" * 64
                ),
            )
        )


def test_asset_sources_must_exactly_cover_scenario_revisions(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    with pytest.raises(CausalChallengeDatasetError, match="exactly cover"):
        CausalChallengeDatasetLoader().load(
            _write_dataset(
                tmp_path,
                _family(),
                context_sources,
                manifest_mutation=lambda manifest: manifest["assetSources"].pop(),
            )
        )


def test_asset_sources_are_unique_and_sorted(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    with pytest.raises(CausalChallengeDatasetError, match="sorted"):
        CausalChallengeDatasetLoader().load(
            _write_dataset(
                tmp_path,
                _family(),
                context_sources,
                manifest_mutation=lambda manifest: manifest["assetSources"].reverse(),
            )
        )


def test_context_fixture_file_loads_archives_and_is_in_snapshot_hash(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family(chapter="ch2")
    for scenario in scenarios:
        scenario["controls"]["contextFixtureId"] = "prior_context_01"
    first = CausalChallengeDatasetLoader().load(
        _write_dataset(
            tmp_path / "first",
            copy.deepcopy(scenarios),
            context_sources,
            context_fixture_payload=_context_fixture_payload(suffix="first"),
        )
    )
    second = CausalChallengeDatasetLoader().load(
        _write_dataset(
            tmp_path / "second",
            copy.deepcopy(scenarios),
            context_sources,
            context_fixture_payload=_context_fixture_payload(suffix="second"),
        )
    )

    fixture = first.context_fixture_map()["prior_context_01"]
    assert tuple(
        evaluation_chapter_key(archive.chapter_uid) for archive in fixture.archives
    ) == ("FIRST_MEETING_CAFE",)
    assert first.context_archives_for("challenge_01a") == fixture.archives
    assert (
        first.context_archives_for("challenge_01a")[0].messages[0].content
        == "FIRST_MEETING_CAFE의 사용자 발화 first"
    )
    assert first.manifest_hash != second.manifest_hash


def test_context_fixture_id_must_exist(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family(chapter="ch2")
    scenarios[0]["controls"]["contextFixtureId"] = "missing_context"

    with pytest.raises(CausalChallengeDatasetError, match="does not exist"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_context_fixture_id_is_invariant_outside_memory_recency_family(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    scenarios[0]["controls"]["contextFixtureId"] = "prior_context_01"

    with pytest.raises(CausalChallengeDatasetError, match="may vary only"):
        CausalChallengeDatasetLoader().load(
            _write_dataset(
                tmp_path,
                scenarios,
                context_sources,
                context_fixture_payload=_context_fixture_payload(archive_chapter_ids=()),
            )
        )


def test_memory_recency_family_requires_three_unique_non_null_fixtures(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family(chapter="ch2")
    fixture_ids = ("memory_context_01a", "memory_context_01b", "memory_context_01c")
    for scenario, fixture_id in zip(scenarios, fixture_ids, strict=True):
        scenario["controls"]["causalVariable"] = "memory_context_recency"
        scenario["controls"]["contextFixtureId"] = fixture_id
        scenario["turns"][0]["userMessage"] = scenarios[0]["turns"][0]["userMessage"]
    scenarios[2]["expectation"].update(
        outcome="FAIL",
        expectedCharacterAct="DEFER",
        causalClass="MEMORY_CONTEXT_INVARIANCE",
        expectedSettlementReasonCodes=["FAIL_BEFORE_SHOW"],
    )
    scenarios[2]["turns"][-1]["responseContract"]["requiredCharacterAct"] = "DEFER"
    fixture_payload = {
        "schemaVersion": CAUSAL_CHALLENGE_CONTEXT_FIXTURE_SCHEMA_VERSION,
        "fixtures": [
            {
                "fixtureId": fixture_id,
                "archives": [_archive("FIRST_MEETING_CAFE", suffix=fixture_id)],
            }
            for fixture_id in fixture_ids
        ],
    }

    snapshot = CausalChallengeDatasetLoader().load(
        _write_dataset(
            tmp_path,
            scenarios,
            context_sources,
            context_fixture_payload=fixture_payload,
        )
    )

    assert {scenario.controls.context_fixture_id for scenario in snapshot.scenarios} == set(
        fixture_ids
    )


@pytest.mark.parametrize(
    "invalid_ids",
    [("memory_context_01a", None, None), ("memory_context_01a",) * 3],
)
def test_memory_recency_family_rejects_null_or_reused_fixture_ids(
    tmp_path: Path,
    context_sources: list[dict[str, str]],
    invalid_ids: tuple[str | None, ...],
) -> None:
    scenarios = _family(chapter="ch2")
    for scenario, fixture_id in zip(scenarios, invalid_ids, strict=True):
        scenario["controls"]["causalVariable"] = "memory_context_recency"
        scenario["controls"]["contextFixtureId"] = fixture_id
    fixture_payload = {
        "schemaVersion": CAUSAL_CHALLENGE_CONTEXT_FIXTURE_SCHEMA_VERSION,
        "fixtures": [
            {
                "fixtureId": "memory_context_01a",
                "archives": [_archive("FIRST_MEETING_CAFE")],
            }
        ],
    }

    with pytest.raises(CausalChallengeDatasetError, match="unique non-null"):
        CausalChallengeDatasetLoader().load(
            _write_dataset(
                tmp_path,
                scenarios,
                context_sources,
                context_fixture_payload=fixture_payload,
            )
        )


def test_context_fixture_must_match_scenario_predecessor_progression(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family(chapter="ch3")
    for scenario in scenarios:
        scenario["controls"]["contextFixtureId"] = "prior_context_01"

    with pytest.raises(CausalChallengeDatasetError, match="predecessor chapters"):
        CausalChallengeDatasetLoader().load(
            _write_dataset(
                tmp_path,
                scenarios,
                context_sources,
                context_fixture_payload=_context_fixture_payload(),
            )
        )


def test_context_fixture_archive_is_parsed_as_a_real_dialogue_archive(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    payload = _context_fixture_payload()
    payload["fixtures"][0]["archives"][0]["messages"][0]["role"] = "assistant"

    with pytest.raises(CausalChallengeDatasetError, match="alternate user then assistant"):
        CausalChallengeDatasetLoader().load(
            _write_dataset(
                tmp_path,
                _family(),
                context_sources,
                context_fixture_payload=payload,
            )
        )


def test_context_fixture_file_must_be_null_or_a_simple_json_filename(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    with pytest.raises(CausalChallengeDatasetError, match="simple relative .json filename"):
        CausalChallengeDatasetLoader().load(
            _write_dataset(
                tmp_path,
                _family(),
                context_sources,
                manifest_mutation=lambda manifest: manifest.update(
                    contextFixtureFile="../context_fixtures.json"
                ),
            )
        )


def test_context_sources_are_ordered_and_identity_pinned(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    sources = copy.deepcopy(context_sources)
    sources[0], sources[1] = sources[1], sources[0]

    with pytest.raises(CausalChallengeDatasetError, match="ordered Ch1/Ch2/Ch3"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, _family(), sources))


def test_exact_scenario_and_control_shapes_reject_unknown_or_missing_fields(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    scenarios[0]["unexpected"] = True

    with pytest.raises(CausalChallengeDatasetError, match="fields differ"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_outcome_labels_cannot_leak_through_scenario_or_meaning_ids(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    scenarios = _family()
    scenarios[0]["scenarioId"] = "challenge_pass_case"

    with pytest.raises(CausalChallengeDatasetError, match="outcome label token"):
        CausalChallengeDatasetLoader().load(_write_dataset(tmp_path, scenarios, context_sources))


def test_dataset_directory_name_is_exactly_derived_from_identity(
    tmp_path: Path, context_sources: list[dict[str, str]]
) -> None:
    with pytest.raises(CausalChallengeDatasetError, match="directory name"):
        CausalChallengeDatasetLoader().load(
            _write_dataset(
                tmp_path,
                _family(),
                context_sources,
                directory_name="character-chat-causal-challenge-v1",
            )
        )


def test_repository_causal_challenge_dataset_loads_complete_executable_contracts() -> None:
    snapshot = CausalChallengeDatasetLoader().load(REAL_DATASET_DIRECTORY)

    assert snapshot.manifest.scenario_files == (
        "ch1_ch2.scenarios.jsonl",
        "ch3_cross.scenarios.jsonl",
    )
    assert snapshot.manifest.context_fixture_file == "context_fixtures.json"
    assert len(snapshot.scenarios) == 30
    assert len(snapshot.scenario_map()) == 30
    assert len(snapshot.family_map()) == 10
    assert len(snapshot.context_fixtures) == 3
    assert len(snapshot.manifest.asset_sources) == 9
    assert all(
        tuple(member.variant_id for member in members) == ("a", "b", "c")
        for members in snapshot.family_map().values()
    )
    for scenario in snapshot.scenarios:
        assert all(turn.response_contract is not None for turn in scenario.turns)
        assert all(
            turn.response_contract.response_mode.value == "DIALOGUE"
            for turn in scenario.turns[:-1]
            if turn.response_contract is not None
        )
        final_contract = scenario.turns[-1].response_contract
        assert final_contract is not None
        assert final_contract.response_mode.value == "FINAL"
        assert final_contract.required_character_act is scenario.expectation.expected_character_act


def test_repository_context_mapping_uses_suite_fixture_or_canonical_r5_archive() -> None:
    snapshot = CausalChallengeDatasetLoader().load(REAL_DATASET_DIRECTORY)
    fixtures = snapshot.context_fixture_map()
    expected_canonical_chapters = {
        "FIRST_MEETING_CAFE": (),
        "FIRST_DATE_MUSICAL": ("FIRST_MEETING_CAFE",),
        "SOME_DATE_YAJANG": ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL"),
    }

    for scenario in snapshot.scenarios:
        archives = snapshot.context_archives_for(scenario.scenario_id)
        fixture_id = scenario.controls.context_fixture_id
        if fixture_id is not None:
            assert archives == fixtures[fixture_id].archives
        else:
            assert (
                tuple(evaluation_chapter_key(archive.chapter_uid) for archive in archives)
                == (expected_canonical_chapters[scenario.chapter_id])
            )
    assert tuple(pin.chapter_id for pin in snapshot.canonical_runtime_pins) == tuple(
        expected_canonical_chapters
    )
    assert all(
        set(dict(pin.prompt_versions)) == {"DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE"}
        and set(dict(pin.model_config_versions)) == {"DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE"}
        for pin in snapshot.canonical_runtime_pins
    )


def test_repository_builds_exact_runtime_context_for_all_thirty_arms() -> None:
    snapshot = CausalChallengeDatasetLoader().load(REAL_DATASET_DIRECTORY)

    contexts = tuple(
        build_causal_challenge_arm_runtime_context(
            snapshot=snapshot,
            scenario=scenario,
            project_root=PROJECT_ROOT,
        )
        for scenario in snapshot.scenarios
    )

    assert len(contexts) == 30
    for scenario, context in zip(snapshot.scenarios, contexts, strict=True):
        assert context.chapter_id == scenario.chapter_id
        assert context.persona.revision == scenario.persona_revision
        assert tuple(role for role, _ in context.prompt_versions) == (
            "DIALOGUE",
            "ASSESSOR",
            "FINAL_DIALOGUE",
        )
        assert tuple(role for role, _ in context.model_config_versions) == (
            "DIALOGUE",
            "ASSESSOR",
            "FINAL_DIALOGUE",
        )
        assert context.prior_chapter_transcripts == snapshot.context_archives_for(
            scenario.scenario_id
        )


def test_all_repository_reference_contracts_have_an_exact_settlement_route() -> None:
    """Replay all 30 references through the production gates, not a copied oracle."""

    dataset = CausalChallengeDatasetLoader().load(REAL_DATASET_DIRECTORY)

    for scenario in dataset.scenarios:
        assets = load_chapter_assets(scenario.chapter_id)
        contract = _CONTRACT_FACTORIES[scenario.chapter_id](assets=assets)
        runtime = ChapterRuntime(relationship_rules=RelationshipRuleSet.bootstrap())
        runtime_snapshot = runtime.start(
            f"reference-feasibility-{scenario.scenario_id}",
            initial_state=scenario.initial_state,
            contract=contract,
            assets=assets,
        )
        for turn in scenario.turns[:-1]:
            response_contract = turn.response_contract
            assert response_contract is not None
            runtime_snapshot = runtime.commit_dialogue(
                runtime_snapshot,
                user_message=turn.user_message,
                character_dialogue=response_contract.reference_message,
            )
            runtime_snapshot = runtime.submit_assessment(
                runtime_snapshot,
                turn_no=turn.turn_no,
                assessment=dataset.reference_assessment_for(
                    scenario,
                    turn_no=turn.turn_no,
                ),
            )

        terminal_turn = scenario.turns[-1]
        terminal_contract = terminal_turn.response_contract
        assert terminal_contract is not None
        runtime_snapshot = runtime.begin_final_proposal(
            runtime_snapshot,
            user_message=terminal_turn.user_message,
            evidence=terminal_turn.user_message,
        )
        runtime_snapshot = runtime.settle(runtime_snapshot)
        assert runtime_snapshot.settlement is not None
        assert runtime_snapshot.settlement.outcome is scenario.expectation.outcome, (
            scenario.scenario_id
        )
        assert (
            runtime_snapshot.settlement.required_character_act
            is scenario.expectation.expected_character_act
        ), scenario.scenario_id
        assert (
            runtime_snapshot.settlement.reason_codes
            == scenario.expectation.expected_settlement_reason_codes
        ), scenario.scenario_id
        runtime_snapshot = runtime.complete(
            runtime_snapshot,
            final_character_dialogue=terminal_contract.reference_message,
        )
        assert runtime_snapshot.final_character_dialogue == terminal_contract.reference_message


def test_repository_manifest_hash_covers_manifest_scenarios_and_context_fixture_bytes() -> None:
    snapshot = CausalChallengeDatasetLoader().load(REAL_DATASET_DIRECTORY)
    filenames = (
        "manifest.json",
        *snapshot.manifest.scenario_files,
        snapshot.manifest.context_fixture_file,
        snapshot.manifest.reference_assessment_file,
    )
    digest = hashlib.sha256()
    for filename in sorted(name for name in filenames if name is not None):
        digest.update(filename.encode("utf-8"))
        digest.update(b"\0")
        digest.update((REAL_DATASET_DIRECTORY / filename).read_bytes())
        digest.update(b"\0")

    assert snapshot.manifest_hash == digest.hexdigest() == REAL_MANIFEST_HASH


def test_repository_route_surface_family_loads_before_router_diagnostic() -> None:
    snapshot = CausalChallengeDatasetLoader().load(REAL_DATASET_DIRECTORY)
    members = snapshot.family_map()["ch1_route_surface_01"]

    observed_final_routes = tuple(
        diagnose_causal_challenge_routes(scenario)[-1].observed_route.value for scenario in members
    )

    assert observed_final_routes == (
        "FINAL_PROPOSAL",
        "FINAL_PROPOSAL",
        "NORMAL_CHAT",
    )
