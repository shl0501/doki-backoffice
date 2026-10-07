from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import replace

import pytest

from app.domain.authoring import (
    AuthoringLedger,
    AuthoringProject,
    AuthoringRevisionNotFound,
    ChapterSlot,
    DocumentKey,
    PlatformLedgerMismatch,
)
from app.services.canonical_content import (
    CanonicalContentError,
    validate_chapter_definition,
    validate_prompt_frame,
)
from app.services.revisions import (
    AuthoringRevision,
    ChangeScope,
    ChangeType,
    RevisionDocument,
    snapshot_digest,
)
from app.services.validation import ValidationService, _validate_ledger_shape

CHARACTER_UID = uuid.UUID("6db654b7-7f2f-4658-98a6-ff52af2dca57")
CHAPTER_UIDS = (
    uuid.UUID("10bb5d14-7ed0-4e84-bc87-a80c39442a61"),
    uuid.UUID("20bb5d14-7ed0-4e84-bc87-a80c39442a61"),
    uuid.UUID("30bb5d14-7ed0-4e84-bc87-a80c39442a61"),
    uuid.UUID("40bb5d14-7ed0-4e84-bc87-a80c39442a61"),
)


def digest(body: dict) -> str:
    encoded = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


def document(document_type: str, document_key: str, body: dict) -> RevisionDocument:
    return RevisionDocument(DocumentKey(document_type, document_key), body, digest(body))


def persona_body() -> dict:
    return {
        "schemaVersion": "character-persona-v5",
        "personaId": "persona-nari",
        "revision": "persona-r1",
        "displayName": "나리",
        "identity": {"age": 27, "occupation": "작가", "homeBase": "서울"},
        "canon": {
            "facts": ["글을 쓴다"],
            "timeline": ["서울로 이사했다"],
            "competencies": ["관찰력이 좋다"],
            "limitations": ["낯을 가린다"],
        },
        "corePsyche": {
            "needs": [{"id": "need-trust", "text": "신뢰가 필요하다"}],
            "fears": [{"id": "fear-rejection", "text": "거절을 두려워한다"}],
            "selfStories": ["천천히 가까워진다"],
            "values": ["정직"],
            "blindSpots": ["혼자 판단한다"],
            "nonNegotiables": ["무례함은 거절한다"],
        },
        "relationshipBehavior": {
            "loops": [
                {
                    "id": "loop-caution",
                    "trigger": "상대가 서두른다",
                    "activatedNeedRefs": ["need-trust"],
                    "activatedFearRefs": ["fear-rejection"],
                    "appraisal": "속도를 늦춰야 한다",
                    "approachImpulse": "질문한다",
                    "defenseImpulse": "거리를 둔다",
                    "defaultChoice": "차분히 확인한다",
                    "expressionRefs": ["expression-pause"],
                    "shortTermGain": "안전하다",
                    "longTermCost": "친밀감이 늦어진다",
                    "flipConditions": "상대가 일관되다",
                    "repair": "솔직히 이유를 설명한다",
                    "forbiddenShortcut": "갑자기 마음을 연다",
                }
            ]
        },
        "expression": {
            "voice": ["차분한 존댓말"],
            "patterns": [{"id": "expression-pause", "description": "잠시 생각한다"}],
        },
        "lifeMaterial": {
            "routines": ["아침 산책"],
            "responsibilities": ["마감"],
            "socialTies": ["편집자"],
            "interests": ["독서"],
            "conversationMaterial": ["최근 읽은 책"],
        },
        "qualityScenarioIds": ["baseline"],
    }


def prompt_frame_body() -> dict:
    return {
        "schemaVersion": "prompt-frame-v1",
        "promptFrameRevision": "frame-r1",
        "writer": {
            "authorFrame": "{character_name}의 목소리로 쓴다",
            "acceptance": {"author": "저자", "service": "서비스", "output": "출력"},
            "spokenRegisterNorm": "대화체를 쓴다",
            "partnerNameBlock": "상대 이름: {user_display_name}",
            "loopApplicationRules": "행동 루프를 적용한다",
            "dialogueOutputContract": "스키마: {schema_version}",
            "normalTurnBlock": "{character_name}의 다음 말을 쓴다",
        },
        "context": {"pastToCurrentRules": "과거 대화를 현재 맥락에 연결한다"},
        "assessment": {
            "archiveBoundary": "아카이브 경계를 지킨다",
            "reasonAxisMatrixIntro": "판정표:\n",
            "currentTurnTail": "현재 턴만 판정한다",
        },
        "finalDialogue": {
            "loopPriority": "행동 루프를 우선한다",
            "outputContract": "{character_name}의 {required_act}를 {schema_version}으로 쓴다",
            "responseFocusTemplate": "초점: {response_focus}",
            "writeFinalTurn": "마지막 턴을 쓴다",
        },
        "repair": {"oneShotOutputRepair": "{codes}: {violation_details}"},
        "userFinalMessage": {
            "system": "사용자 마지막 메시지를 생성한다",
            "userTemplate": "{character_display_name} / {action_instruction} / {transcript_json}",
            "repair": "한 번만 고친다",
            "actionInstructions": {
                "USER_PROPOSE_ACTIVITY": "{character_display_name}에게 활동을 제안한다",
                "USER_CONFIRM_MUTUAL_INTEREST": "{character_display_name}와 호감을 확인한다",
                "USER_CONFESS": "{character_display_name}에게 고백한다",
            },
            "defaultActivityDisplayName": "산책",
        },
    }


def prompt_frame_v2_body(*, speech_level_blocks: bool = False) -> dict:
    frame = json.loads(json.dumps(prompt_frame_body()))
    frame["schemaVersion"] = "prompt-frame-v2"
    frame["promptFrameRevision"] = "split-frame-r5-v12"
    frame["writer"]["openingTurnBlock"] = "{character_name}의 첫 말을 쓴다"
    character_context = {
        "personaHeader": "이름={display_name}",
        "personaSections": {
            name: "{items}"
            for name in (
                "canonFacts",
                "canonTimeline",
                "canonCompetencies",
                "canonLimitations",
                "corePsycheNeeds",
                "corePsycheFears",
                "corePsycheSelfStories",
                "corePsycheValues",
                "corePsycheBlindSpots",
                "corePsycheNonNegotiables",
                "baseExpressionVoice",
                "baseExpressionPatterns",
                "lifeRoutines",
                "lifeResponsibilities",
                "lifeSocialTies",
                "lifeInterests",
                "lifeConversationMaterial",
            )
        },
        "relationshipProfile": "profile={profile_id}; speech={speech_level}",
        "chapterStartRelationship": "stage={relationship_stage}",
        "enabledBehaviorLoops": "loops={loops}",
        "behaviorLoop": "loop={id}",
        "behaviorLoopAdjustments": "adjustments={adjustments}",
        "currentScene": "chapter={chapter_id}; scene={scene_key}",
        "meetingContext": "context={meeting_context}; fact={meeting_fact}",
        "sceneBoundaries": "rules={rules}",
        "activityCandidates": "candidates={candidates}",
        "activityCandidate": "title={title}; canon={canon}",
    }
    if speech_level_blocks:
        character_context["relationshipProfile"] = (
            "profile={profile_id}; speech={speech_level_block}"
        )
        character_context["speechLevelBlocks"] = {
            name: "{character_name}: {addressee_stance}"
            for name in ("POLITE_KOREAN", "FLEXIBLE", "CASUAL_KOREAN")
        }
    frame["context"]["characterContext"] = character_context
    return frame


def model_config(version: str) -> dict:
    return {
        "configVersion": version,
        "provider": "openai",
        "endpoint": "responses",
        "baseUrl": None,
        "apiKeyEnv": "OPENAI_API_KEY",
        "model": "gpt-test",
        "reasoningEffort": "low",
        "temperature": None,
        "maxOutputTokens": 500,
        "timeoutSeconds": 30,
        "maxRetries": 1,
        "store": False,
    }


def split_bundle_body(index: int, *, free_chat: bool) -> dict:
    dialogue = {
        "promptVersion": f"dialogue-{index}-v1",
        "responseSchemaVersion": "dialogue-response-v1",
        "modelConfigRevision": "model-dialogue-r1",
        "contract": "대화 계약",
    }
    if free_chat:
        dialogue |= {
            "turnBlock": "{character_name}의 자유 대화를 이어간다",
            "openingBlock": "{character_name}의 자유 대화를 시작한다",
        }
    assessment = None
    final_dialogue = None
    if not free_chat:
        assessment = {
            "promptVersion": f"assessment-{index}-v1",
            "responseSchemaVersion": "assessment-response-v1",
            "modelConfigRevision": "model-assessor-r1",
            "contract": "판정 계약",
            "relationshipRuleSetVersion": "relationship-rules-v2",
        }
        final_dialogue = {
            "promptVersion": f"final-{index}-v1",
            "responseSchemaVersion": "dialogue-response-v1",
            "modelConfigRevision": "model-final-r1",
            "contract": "마지막 대화 계약",
            "responseFocus": "관계 변화",
            "responseContexts": {"ACCEPT": "수락한다"},
        }
    return {
        "schemaVersion": "split-prompt-bundle-v2",
        "splitPromptBundleRevision": f"bundle-{index}-r1",
        "frameRevision": "frame-r1",
        "dialogue": dialogue,
        "assessment": assessment,
        "finalDialogue": final_dialogue,
        "compilerOptions": {"writerRegister": "v2", "assessorVocabulary": "v3"},
    }


def generation_profile_body(bundle: dict) -> dict:
    return {
        "promptFrame": prompt_frame_body(),
        "promptRoles": {
            "dialogue": bundle["dialogue"],
            "assessment": bundle["assessment"],
            "finalDialogue": bundle["finalDialogue"],
            "compilerOptions": bundle["compilerOptions"],
        },
        "modelConfigs": {
            "dialogue": model_config("model-dialogue-r1"),
            "assessor": model_config("model-assessor-r1"),
            "final": model_config("model-final-r1"),
            "user_final": model_config("model-user-final-r1"),
        },
    }


def ledger() -> AuthoringLedger:
    return AuthoringLedger(
        42,
        CHARACTER_UID,
        False,
        False,
        (
            ChapterSlot(1, CHAPTER_UIDS[0], "CHAPTER", "STRANGER", 30, "one"),
            ChapterSlot(2, CHAPTER_UIDS[1], "CHAPTER", "ACQUAINTANCE", 30, "two"),
            ChapterSlot(3, CHAPTER_UIDS[2], "CHAPTER", "FLIRTING", 30, "three"),
            ChapterSlot(4, CHAPTER_UIDS[3], "FREE_CHAT", "DATING", None, "free"),
        ),
    )


def test_ledger_shape_does_not_encode_editorial_positions():
    slots = (
        ChapterSlot(1, uuid.uuid4(), "CHAPTER", "DATING", 8, None),
        ChapterSlot(2, uuid.uuid4(), "FREE_CHAT", "ACQUAINTANCE", None, None),
    )
    flexible_ledger = AuthoringLedger(1, uuid.uuid4(), False, False, slots)

    _validate_ledger_shape(flexible_ledger)


@pytest.mark.parametrize(
    "slots",
    [
        (ChapterSlot(2, uuid.uuid4(), "CHAPTER", "STRANGER", 8, None),),
        (ChapterSlot(1, uuid.uuid4(), "FREE_CHAT", "STRANGER", 8, None),),
        (ChapterSlot(1, uuid.uuid4(), "CHAPTER", "STRANGER", None, None),),
    ],
)
def test_ledger_shape_rejects_number_gaps_and_mode_turn_limit_disagreement(slots):
    invalid = AuthoringLedger(1, uuid.uuid4(), False, False, slots)

    with pytest.raises(PlatformLedgerMismatch):
        _validate_ledger_shape(invalid)


def revision_documents() -> tuple[RevisionDocument, ...]:
    docs = [
        document(
            "PERSONA",
            "character",
            persona_body(),
        ),
        document(
            "QUEST",
            "main",
            {
                "schemaVersion": "character-quest-v4",
                "questRevision": "quest-r1",
                "characterUid": str(CHARACTER_UID),
                "display": {"name": "나리", "tagline": "테스트", "order": 1},
                "personaRevision": "persona-r1",
                "chapters": [
                    {
                        "chapterUid": str(uid),
                        "chapterRevision": f"chapter-{index}-r1",
                        "profileRevision": f"profile-{index}-r1",
                    }
                    for index, uid in enumerate(CHAPTER_UIDS, 1)
                ],
            },
        ),
    ]
    stages = ("STRANGER", "ACQUAINTANCE", "FLIRTING", "DATING")
    targets = ("ACQUAINTANCE", "FLIRTING", "DATING", None)
    terminal_actions = (
        "USER_PROPOSE_ACTIVITY",
        "USER_CONFIRM_MUTUAL_INTEREST",
        "USER_CONFESS",
    )
    router_strategies = (
        "ACTIVITY_INVITATION",
        "MUTUAL_INTEREST_CONFIRMATION",
        "CONFESSION",
    )
    for index, (uid, stage) in enumerate(zip(CHAPTER_UIDS, stages, strict=True), 1):
        free_chat = index == 4
        scene: dict[str, object] = {
            "sceneKey": f"scene-{index}",
            "chapterAssetRevision": f"asset-{index}-default",
            "activityRevision": None,
            "meetingContexts": {"CHANCE_ENCOUNTER": "처음 만난 장면"},
        }
        if free_chat:
            scene["backgrounds"] = {
                "CAFE": "asset-4-cafe",
                "PARK": "asset-4-park",
            }
            scene["chapterAssetRevision"] = "asset-4-cafe"
        runtime: dict[str, object] = {
            "mode": "FREE_CHAT" if free_chat else "CHAPTER",
            "entryStage": stage,
            "targetStage": targets[index - 1],
            "dialoguePolicyId": "dialogue-policy-v1",
        }
        if free_chat:
            runtime |= {
                "targetStage": "DATING",
                "initialState": None,
                "terminalAction": None,
                "gate": None,
                "completionEvents": [],
                "settlementRuleSetVersion": None,
                "metricCatalogVersion": None,
            }
        else:
            runtime |= {
                "initialState": {
                    "familiarity": 0,
                    "trust": 0,
                    "comfort": 0,
                    "attraction": 0,
                },
                "terminalAction": {
                    "type": terminal_actions[index - 1],
                    "routerStrategy": router_strategies[index - 1],
                    "routerVersion": "router-v1",
                    "activityRevision": None,
                },
                "gate": {
                    "terminalBlockers": ["TOO_EARLY"],
                    "failBlockerCode": "BLOCKED",
                    "phaseGate": None,
                    "prerequisiteKind": None,
                    "prerequisiteActivityRevision": None,
                    "failPrerequisiteCode": "PREREQUISITE_MISSING",
                    "minPositiveMeaningful": 1,
                    "minDistinctReasons": 1,
                    "requiredReasonCode": None,
                    "readinessFailureCode": "NOT_READY",
                    "noProposalFailureCode": "NO_PROPOSAL",
                    "passCodes": ["PASS"],
                    "passAct": "ACCEPT",
                },
                "completionEvents": ["chapter.completed"],
                "settlementRuleSetVersion": "settlement-r1",
                "metricCatalogVersion": "metrics-r1",
            }
        definition = {
            "schemaVersion": "chapter-definition-v2",
            "chapterRevision": f"chapter-{index}-r1",
            "chapterId": f"chapter-{index}",
            "display": {
                "title": f"챕터 {index}",
                "goalSummary": "관계를 발전시킨다",
                "inputHint": "대화를 입력하세요",
                "kernelReady": True,
            },
            "scene": scene,
            "runtime": runtime,
            "splitPromptBundleRevision": f"bundle-{index}-r1",
        }
        if not free_chat:
            definition["opening"] = {
                "text": f"챕터 {index}의 저작된 첫 인사예요.",
                "audioRef": None,
            }
        bundle = split_bundle_body(index, free_chat=free_chat)
        docs.extend(
            (
                document("CHAPTER_DEFINITION", str(uid), definition),
                document(
                    "RELATIONSHIP_PROFILE",
                    str(uid),
                    {
                        "schemaVersion": "chapter-relationship-profile-v2",
                        "profileId": f"profile-{index}",
                        "revision": f"profile-{index}-r1",
                        "personaId": "persona-nari",
                        "chapterId": f"chapter-{index}",
                        "appliesToStage": stage,
                        "entryPosture": ["천천히 대화한다"],
                        "addresseeStance": "상대를 존중한다",
                        "speechLevel": "POLITE_KOREAN",
                        "disclosureCeiling": "현재 단계만큼 공개한다",
                        "affectionExpressionCeiling": "현재 단계만큼 표현한다",
                        "initiativePolicy": "상황에 맞게 제안한다",
                        "enabledLoopRefs": ["loop-caution"],
                        "loopModifiers": [
                            {"loopRef": "loop-caution", "adjustments": ["조금 완화한다"]}
                        ],
                        "expressionDelta": ["조금 더 따뜻하게 말한다"],
                    },
                ),
                document("SPLIT_PROMPT_BUNDLE", str(uid), bundle),
                document(
                    "GENERATION_PROFILE",
                    str(uid),
                    generation_profile_body(bundle),
                ),
            )
        )
        asset_names = ("cafe", "park") if free_chat else ("default",)
        docs.extend(
            document(
                "CHAPTER_ASSET",
                f"{uid}:{name}",
                {
                    "chapterAssetId": f"asset-{index}-{name}",
                    "chapterId": f"chapter-{index}",
                    "sceneFacts": ["조용한 공간이다"],
                    "relationshipCanon": ["두 사람은 대화 중이다"],
                    "activityCandidates": [],
                },
            )
            for name in asset_names
        )
    return tuple(sorted(docs, key=lambda item: (item.key.document_type, item.key.document_key)))


def documents_for_layout(
    slots_and_targets: tuple[tuple[ChapterSlot, str | None], ...],
) -> tuple[RevisionDocument, ...]:
    base = {item.key: item.body for item in revision_documents()}
    quest = json.loads(json.dumps(base[DocumentKey("QUEST", "main")]))
    quest["chapters"] = []
    docs = [
        document(
            "PERSONA",
            "character",
            json.loads(json.dumps(base[DocumentKey("PERSONA", "character")])),
        ),
        document("QUEST", "main", quest),
    ]
    for index, (slot, target_stage) in enumerate(slots_and_targets, 1):
        free_chat = slot.turn_limit is None
        source_uid = CHAPTER_UIDS[3] if free_chat else CHAPTER_UIDS[0]
        chapter_revision = f"flex-chapter-{index}-r1"
        chapter_id = f"flex-chapter-{index}"
        profile_revision = f"flex-profile-{index}-r1"
        bundle = split_bundle_body(index, free_chat=free_chat)
        definition = json.loads(
            json.dumps(base[DocumentKey("CHAPTER_DEFINITION", str(source_uid))])
        )
        definition["chapterRevision"] = chapter_revision
        definition["chapterId"] = chapter_id
        definition["splitPromptBundleRevision"] = bundle["splitPromptBundleRevision"]
        definition["scene"]["sceneKey"] = f"flex-scene-{index}"
        definition["scene"]["chapterAssetRevision"] = f"flex-asset-{index}-default"
        definition["runtime"]["entryStage"] = slot.entry_stage
        definition["runtime"]["targetStage"] = target_stage
        if free_chat:
            definition["scene"]["backgrounds"] = {
                "CAFE": f"flex-asset-{index}-default",
                "PARK": f"flex-asset-{index}-park",
            }
        profile = json.loads(json.dumps(base[DocumentKey("RELATIONSHIP_PROFILE", str(source_uid))]))
        profile["profileId"] = f"flex-profile-{index}"
        profile["revision"] = profile_revision
        profile["chapterId"] = chapter_id
        profile["appliesToStage"] = slot.entry_stage
        quest["chapters"].append(
            {
                "chapterUid": str(slot.chapter_uid),
                "chapterRevision": chapter_revision,
                "profileRevision": profile_revision,
            }
        )
        docs.extend(
            (
                document("CHAPTER_DEFINITION", str(slot.chapter_uid), definition),
                document("RELATIONSHIP_PROFILE", str(slot.chapter_uid), profile),
                document("SPLIT_PROMPT_BUNDLE", str(slot.chapter_uid), bundle),
                document(
                    "GENERATION_PROFILE",
                    str(slot.chapter_uid),
                    generation_profile_body(bundle),
                ),
            )
        )
        asset_names = ("default", "park") if free_chat else ("default",)
        for asset_name in asset_names:
            source_asset_name = "cafe" if free_chat else "default"
            asset = json.loads(
                json.dumps(base[DocumentKey("CHAPTER_ASSET", f"{source_uid}:{source_asset_name}")])
            )
            asset["chapterAssetId"] = f"flex-asset-{index}-{asset_name}"
            asset["chapterId"] = chapter_id
            docs.append(document("CHAPTER_ASSET", f"{slot.chapter_uid}:{asset_name}", asset))
    docs[1] = document("QUEST", "main", quest)
    return tuple(sorted(docs, key=lambda item: (item.key.document_type, item.key.document_key)))


def revision(*, documents: tuple[RevisionDocument, ...] | None = None) -> AuthoringRevision:
    resolved_documents = documents or revision_documents()
    return AuthoringRevision(
        id="revision-1",
        project_id="project-1",
        revision_number=1,
        previous_revision_id=None,
        change_type=ChangeType.INITIAL_CHARACTER,
        target_key=None,
        snapshot_digest=snapshot_digest(resolved_documents),
        validation_state="PENDING",
        validation_report=None,
        created_by="author-1",
        documents=resolved_documents,
        scope=ChangeScope(ChangeType.INITIAL_CHARACTER, True, CHAPTER_UIDS, True),
    )


class FakeRepository:
    def __init__(self, candidate: AuthoringRevision) -> None:
        self.candidate = candidate
        self.project = AuthoringProject(
            "project-1",
            42,
            CHARACTER_UID,
            "ACTIVE",
            1,
            "revision-1",
            "author-1",
            "author-1",
            ledger(),
        )
        self.saved: tuple[str, str, dict] | None = None

    async def get_revision(self, revision_id: str):
        assert revision_id == self.candidate.id
        return self.candidate

    async def get_project(self, project_id: str):
        assert project_id == self.project.id
        return self.project

    async def set_revision_validation(
        self, revision_id: str, snapshot_digest: str, state: str, report: dict
    ) -> None:
        assert snapshot_digest == self.candidate.snapshot_digest
        self.saved = (revision_id, state, report)


class FakeLedgerClient:
    def __init__(self, current: AuthoringLedger | None = None) -> None:
        self.current = current or ledger()
        self.calls = 0

    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger:
        assert platform_character_id == 42
        self.calls += 1
        return self.current


class MissingLedgerClient:
    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger:
        assert platform_character_id == 42
        raise PlatformLedgerMismatch()


@pytest.mark.asyncio
async def test_evaluate_missing_revision_uses_revision_not_found_error():
    class MissingRevisionRepository:
        async def get_revision(self, _revision_id: str):
            return None

    repository = MissingRevisionRepository()
    service = ValidationService(repository, FakeLedgerClient())

    with pytest.raises(AuthoringRevisionNotFound) as exc_info:
        await service.evaluate_revision("revision-missing")

    assert exc_info.value.code == "AUTHORING_REVISION_NOT_FOUND"


@pytest.mark.asyncio
async def test_validate_revision_uses_immutable_documents_and_refreshes_exact_ledger_closure():
    repository = FakeRepository(revision())
    client = FakeLedgerClient()
    service = ValidationService(repository, client)

    report = await service.validate_revision("revision-1")

    assert client.calls == 1
    assert report.character_uid == CHARACTER_UID
    assert report.progression_chapter_uids == CHAPTER_UIDS[:3]
    assert report.free_chat_chapter_uids == CHAPTER_UIDS[3:]
    assert report.free_chat_backgrounds == ((CHAPTER_UIDS[3], ("CAFE", "PARK")),)
    assert len(report.closure_digest) == 64
    assert repository.saved is not None
    assert repository.saved[1] == "VALIDATED"
    assert repository.saved[2]["closureDigest"] == report.closure_digest


@pytest.mark.asyncio
async def test_validation_accepts_hindi_prose_and_a_new_persona_revision():
    bodies = {item.key: json.loads(json.dumps(item.body)) for item in revision_documents()}
    persona = bodies[DocumentKey("PERSONA", "character")]
    persona["revision"] = "persona-nari-hi-r1"
    persona["displayName"] = "नारी"
    persona["expression"]["voice"] = ["शांत और स्वाभाविक बातचीत"]
    persona["corePsyche"]["values"] = ["ईमानदारी", "विश्वास"]
    bodies[DocumentKey("QUEST", "main")]["personaRevision"] = persona["revision"]
    docs = tuple(
        document(key.document_type, key.document_key, body) for key, body in bodies.items()
    )
    repository = FakeRepository(revision(documents=docs))
    report = await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")
    assert report.character_uid == CHARACTER_UID
    assert repository.saved is not None and repository.saved[1] == "VALIDATED"


def test_canonical_chapter_contract_accepts_known_runtime_enums_independent_of_position():
    body = json.loads(
        json.dumps(
            next(
                item.body
                for item in revision_documents()
                if item.key == DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0]))
            )
        )
    )
    body["runtime"]["entryStage"] = "DATING"
    body["runtime"]["targetStage"] = "STRANGER"
    body["runtime"]["terminalAction"]["type"] = "USER_CONFESS"
    body["runtime"]["terminalAction"]["routerStrategy"] = "ACTIVITY_INVITATION"

    validate_chapter_definition(
        body,
        expected_revision="chapter-1-r1",
        expected_stage="DATING",
        free_chat=False,
    )


@pytest.mark.parametrize(
    ("field_path", "replacement", "expected_field"),
    [
        (("runtime", "entryStage"), "UNKNOWN_STAGE", "runtime.entryStage"),
        (("runtime", "entryStage"), [], "runtime.entryStage"),
        (("runtime", "targetStage"), "UNKNOWN_STAGE", "runtime.targetStage"),
        (("runtime", "targetStage"), [], "runtime.targetStage"),
        (
            ("runtime", "terminalAction", "type"),
            "UNKNOWN_TERMINAL_ACTION",
            "runtime.terminalAction.type",
        ),
        (
            ("runtime", "terminalAction", "routerStrategy"),
            "UNKNOWN_ROUTER",
            "runtime.terminalAction.routerStrategy",
        ),
    ],
)
def test_canonical_chapter_contract_rejects_unknown_runtime_enums_independent_of_position(
    field_path, replacement, expected_field
):
    body = json.loads(
        json.dumps(
            next(
                item.body
                for item in revision_documents()
                if item.key == DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0]))
            )
        )
    )
    cursor = body
    for name in field_path[:-1]:
        cursor = cursor[name]
    cursor[field_path[-1]] = replacement

    with pytest.raises(CanonicalContentError) as exc_info:
        validate_chapter_definition(
            body,
            expected_revision="chapter-1-r1",
            expected_stage=(replacement if field_path == ("runtime", "entryStage") else "STRANGER"),
            free_chat=False,
        )

    assert exc_info.value.field == expected_field


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "slots_and_targets",
    [
        (
            (
                ChapterSlot(1, CHAPTER_UIDS[0], "CHAPTER", "DATING", 30, None),
                None,
            ),
        ),
        tuple(
            (
                ChapterSlot(number, uid, "CHAPTER", stage, 30, None),
                target,
            )
            for number, uid, stage, target in zip(
                range(1, 5),
                CHAPTER_UIDS,
                ("DATING", "STRANGER", "FLIRTING", "ACQUAINTANCE"),
                ("STRANGER", "FLIRTING", "ACQUAINTANCE", None),
                strict=True,
            )
        ),
        (
            (
                ChapterSlot(1, CHAPTER_UIDS[0], "FREE_CHAT", "STRANGER", None, None),
                "DATING",
            ),
            (
                ChapterSlot(2, CHAPTER_UIDS[1], "CHAPTER", "DATING", 30, None),
                "ACQUAINTANCE",
            ),
            (
                ChapterSlot(3, CHAPTER_UIDS[2], "FREE_CHAT", "ACQUAINTANCE", None, None),
                "FLIRTING",
            ),
            (
                ChapterSlot(4, CHAPTER_UIDS[3], "FREE_CHAT", "FLIRTING", None, None),
                None,
            ),
        ),
        (
            (
                ChapterSlot(1, CHAPTER_UIDS[0], "FREE_CHAT", "STRANGER", None, None),
                None,
            ),
        ),
    ],
    ids=("one-progression", "four-progression", "mixed-multiple-free-chat", "free-chat-only"),
)
async def test_validate_revision_accepts_variable_authoring_layouts(slots_and_targets):
    flexible_ledger = replace(ledger(), chapter_slots=tuple(item[0] for item in slots_and_targets))
    docs = documents_for_layout(slots_and_targets)
    candidate = revision(documents=docs)
    repository = FakeRepository(candidate)

    report = await ValidationService(
        repository, FakeLedgerClient(flexible_ledger)
    ).validate_revision("revision-1")

    expected_progression = tuple(
        slot.chapter_uid for slot, _target in slots_and_targets if slot.turn_limit is not None
    )
    expected_free_chat = tuple(
        slot.chapter_uid for slot, _target in slots_and_targets if slot.turn_limit is None
    )
    assert report.progression_chapter_uids == expected_progression
    assert report.free_chat_chapter_uids == expected_free_chat


@pytest.mark.asyncio
@pytest.mark.parametrize("first_target", ["DATING", None])
async def test_validate_revision_rejects_broken_stage_chain_including_null_predecessor(
    first_target,
):
    slots = (
        ChapterSlot(1, CHAPTER_UIDS[0], "CHAPTER", "STRANGER", 30, None),
        ChapterSlot(2, CHAPTER_UIDS[1], "CHAPTER", "ACQUAINTANCE", 30, None),
    )
    slots_and_targets = ((slots[0], first_target), (slots[1], None))

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            FakeRepository(revision(documents=documents_for_layout(slots_and_targets))),
            FakeLedgerClient(replace(ledger(), chapter_slots=slots)),
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize("audio_ref", [None, "d9c24e85-e626-4623-a812-3b378e30f99a"])
async def test_validate_revision_accepts_canonical_authored_chapter_opening(audio_ref):
    docs = list(revision_documents())
    target = DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0]))
    index = next(i for i, item in enumerate(docs) if item.key == target)
    body = json.loads(json.dumps(docs[index].body))
    body["opening"] = {
        "text": "어… 혹시 오늘 만나기로 한 분 맞죠?",
        "audioRef": audio_ref,
    }
    docs[index] = document(target.document_type, target.document_key, body)
    repository = FakeRepository(revision(documents=tuple(docs)))

    result = await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")

    assert result.character_uid == CHARACTER_UID
    assert repository.saved is not None
    assert repository.saved[1] == "VALIDATED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "audio_ref",
    [
        "characters/nari/chapter-1/opening.mp3",
        "api-svc/characters/42/openings/stage-1.mp3",
        "d9c24e85-e626-4623-a812-3b378e30f99a".upper(),
        "{d9c24e85-e626-4623-a812-3b378e30f99a}",
        "d9c24e85e6264623a8123b378e30f99a",
        "urn:uuid:d9c24e85-e626-4623-a812-3b378e30f99a",
        "opening-asset-id",
    ],
)
async def test_validate_revision_rejects_opening_audio_that_runtime_would_discard(audio_ref):
    docs = list(revision_documents())
    target = DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0]))
    index = next(i for i, item in enumerate(docs) if item.key == target)
    body = json.loads(json.dumps(docs[index].body))
    body["opening"] = {"text": "안녕하세요", "audioRef": audio_ref}
    docs[index] = document(target.document_type, target.document_key, body)
    repository = FakeRepository(revision(documents=tuple(docs)))

    with pytest.raises(Exception) as exc_info:
        await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"
    assert repository.saved is not None
    assert any(
        finding["field"] == "opening.audioRef" for finding in repository.saved[2]["findings"]
    )


def _single_progression_documents_with_opening_source(
    source: str,
) -> tuple[RevisionDocument, ...]:
    slot = ChapterSlot(1, CHAPTER_UIDS[0], "CHAPTER", "STRANGER", 30, None)
    docs = list(documents_for_layout(((slot, None),)))
    by_key = {item.key: index for index, item in enumerate(docs)}
    definition_key = DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0]))
    bundle_key = DocumentKey("SPLIT_PROMPT_BUNDLE", str(CHAPTER_UIDS[0]))
    generation_key = DocumentKey("GENERATION_PROFILE", str(CHAPTER_UIDS[0]))

    definition = json.loads(json.dumps(docs[by_key[definition_key]].body))
    bundle = json.loads(json.dumps(docs[by_key[bundle_key]].body))
    generation = json.loads(json.dumps(docs[by_key[generation_key]].body))
    definition.pop("opening", None)
    bundle["dialogue"].pop("openingBlock", None)

    if source == "authored":
        definition["opening"] = {"text": "저작된 첫 인사예요.", "audioRef": None}
    elif source == "chapter":
        bundle["dialogue"]["openingBlock"] = "{character_name}의 챕터 첫 말을 쓴다"
    elif source == "shared":
        bundle["frameRevision"] = "split-frame-r5-v12"
        generation["promptFrame"] = prompt_frame_v2_body()
    elif source != "absent":
        raise AssertionError(f"unsupported opening source: {source}")

    generation["promptRoles"]["dialogue"] = bundle["dialogue"]
    docs[by_key[definition_key]] = document(
        definition_key.document_type, definition_key.document_key, definition
    )
    docs[by_key[bundle_key]] = document(bundle_key.document_type, bundle_key.document_key, bundle)
    docs[by_key[generation_key]] = document(
        generation_key.document_type, generation_key.document_key, generation
    )
    return tuple(docs)


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ("authored", "chapter", "shared"))
async def test_validate_revision_accepts_each_runtime_opening_source(source: str):
    candidate = revision(documents=_single_progression_documents_with_opening_source(source))
    repository = FakeRepository(candidate)
    one_chapter_ledger = replace(
        ledger(),
        chapter_slots=(
            ChapterSlot(1, CHAPTER_UIDS[0], "CHAPTER", "STRANGER", 30, None),
        ),
    )

    report = await ValidationService(
        repository, FakeLedgerClient(one_chapter_ledger)
    ).validate_revision("revision-1")

    assert report.progression_chapter_uids == (CHAPTER_UIDS[0],)
    assert repository.saved is not None
    assert repository.saved[1] == "VALIDATED"


@pytest.mark.asyncio
async def test_validate_revision_accepts_authored_free_chat_without_bundle_blocks():
    slot = ChapterSlot(1, CHAPTER_UIDS[0], "FREE_CHAT", "STRANGER", None, None)
    docs = list(documents_for_layout(((slot, None),)))
    by_key = {item.key: index for index, item in enumerate(docs)}
    definition_key = DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0]))
    bundle_key = DocumentKey("SPLIT_PROMPT_BUNDLE", str(CHAPTER_UIDS[0]))
    generation_key = DocumentKey("GENERATION_PROFILE", str(CHAPTER_UIDS[0]))
    definition = json.loads(json.dumps(docs[by_key[definition_key]].body))
    bundle = json.loads(json.dumps(docs[by_key[bundle_key]].body))
    generation = json.loads(json.dumps(docs[by_key[generation_key]].body))
    definition["opening"] = {"text": "저작된 자유 대화 첫 인사예요.", "audioRef": None}
    bundle["dialogue"].pop("turnBlock", None)
    bundle["dialogue"].pop("openingBlock", None)
    generation["promptRoles"]["dialogue"] = bundle["dialogue"]
    docs[by_key[definition_key]] = document(
        definition_key.document_type, definition_key.document_key, definition
    )
    docs[by_key[bundle_key]] = document(bundle_key.document_type, bundle_key.document_key, bundle)
    docs[by_key[generation_key]] = document(
        generation_key.document_type, generation_key.document_key, generation
    )
    repository = FakeRepository(revision(documents=tuple(docs)))
    free_chat_ledger = replace(ledger(), chapter_slots=(slot,))

    result = await ValidationService(
        repository, FakeLedgerClient(free_chat_ledger)
    ).validate_revision("revision-1")

    assert result.free_chat_chapter_uids == (CHAPTER_UIDS[0],)
    assert repository.saved is not None
    assert repository.saved[1] == "VALIDATED"


@pytest.mark.asyncio
async def test_validate_revision_rejects_when_all_runtime_opening_sources_are_absent():
    candidate = revision(documents=_single_progression_documents_with_opening_source("absent"))
    repository = FakeRepository(candidate)
    one_chapter_ledger = replace(
        ledger(),
        chapter_slots=(
            ChapterSlot(1, CHAPTER_UIDS[0], "CHAPTER", "STRANGER", 30, None),
        ),
    )

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            repository, FakeLedgerClient(one_chapter_ledger)
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"
    assert repository.saved is not None
    assert any(finding["field"] == "opening" for finding in repository.saved[2]["findings"])


@pytest.mark.parametrize(
    ("opening", "field"),
    [
        ({"text": "", "audioRef": None}, "text"),
        ({"text": "안녕하세요", "audioRef": "https://cdn.example/opening.mp3"}, "audioRef"),
        ({"text": "안녕하세요", "audioRef": "../opening.mp3"}, "audioRef"),
        ({"text": "안녕하세요", "audioRef": None, "extra": True}, "fields"),
    ],
)
@pytest.mark.asyncio
async def test_validate_revision_rejects_invalid_canonical_authored_opening(
    opening: dict, field: str
):
    docs = list(revision_documents())
    target = DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0]))
    index = next(i for i, item in enumerate(docs) if item.key == target)
    body = json.loads(json.dumps(docs[index].body))
    body["opening"] = opening
    docs[index] = document(target.document_type, target.document_key, body)
    repository = FakeRepository(revision(documents=tuple(docs)))

    with pytest.raises(Exception) as exc_info:
        await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"
    assert repository.saved is not None
    assert any(field in finding["field"] for finding in repository.saved[2]["findings"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "meeting_contexts",
    (
        {"DEFAULT": "runtime has no such context"},
        {"ARRANGED_INTRODUCTION": "runtime defaults to the missing chance context"},
    ),
)
async def test_validate_revision_rejects_meeting_context_runtime_cannot_resolve(
    meeting_contexts: dict[str, str],
):
    docs = list(revision_documents())
    target = DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0]))
    index = next(i for i, item in enumerate(docs) if item.key == target)
    body = json.loads(json.dumps(docs[index].body))
    body["scene"]["meetingContexts"] = meeting_contexts
    docs[index] = document(target.document_type, target.document_key, body)
    repository = FakeRepository(revision(documents=tuple(docs)))

    with pytest.raises(Exception) as exc_info:
        await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"
    assert repository.saved is not None
    assert any(
        finding["field"] == "scene.meetingContexts" for finding in repository.saved[2]["findings"]
    )


@pytest.mark.asyncio
async def test_validate_revision_accepts_empty_meeting_context_map():
    docs = list(revision_documents())
    target = DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0]))
    index = next(i for i, item in enumerate(docs) if item.key == target)
    body = json.loads(json.dumps(docs[index].body))
    body["scene"]["meetingContexts"] = {}
    docs[index] = document(target.document_type, target.document_key, body)
    repository = FakeRepository(revision(documents=tuple(docs)))

    result = await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")

    assert result.character_uid == CHARACTER_UID
    assert repository.saved is not None
    assert repository.saved[1] == "VALIDATED"


def test_prompt_frame_accepts_canonical_split_frame_r5_v12_character_context():
    assert validate_prompt_frame(prompt_frame_v2_body(speech_level_blocks=True)) == (
        "split-frame-r5-v12"
    )


@pytest.mark.parametrize(
    ("field", "invalid_template"),
    [
        ("relationshipProfile", "non-empty text with {speech_level}"),
        ("chapterStartRelationship", "non-empty text"),
        ("enabledBehaviorLoops", "non-empty text"),
        ("behaviorLoop", "non-empty text"),
        ("behaviorLoopAdjustments", "non-empty text"),
        ("currentScene", "chapter={chapter_id}"),
        ("meetingContext", "context={meeting_context}"),
        ("sceneBoundaries", "non-empty text"),
        ("activityCandidates", "non-empty text"),
        ("activityCandidate", "title={title}"),
    ],
)
def test_prompt_frame_rejects_missing_character_context_placeholders(
    field: str, invalid_template: str
):
    frame = prompt_frame_v2_body()
    frame["context"]["characterContext"][field] = invalid_template

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "field",
    [
        "relationshipProfile",
        "chapterStartRelationship",
        "enabledBehaviorLoops",
        "behaviorLoop",
        "behaviorLoopAdjustments",
        "currentScene",
        "meetingContext",
        "sceneBoundaries",
        "activityCandidates",
        "activityCandidate",
    ],
)
def test_prompt_frame_rejects_unknown_character_context_placeholders(field: str):
    frame = prompt_frame_v2_body()
    frame["context"]["characterContext"][field] += " {unknown}"

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    ("speech_level_blocks", "profile_template"),
    [
        (False, "profile={profile_id}; speech={speech_level_block}"),
        (True, "profile={profile_id}; speech={speech_level}"),
    ],
)
def test_prompt_frame_relationship_profile_speech_placeholder_matches_frame_shape(
    speech_level_blocks: bool, profile_template: str
):
    frame = prompt_frame_v2_body(speech_level_blocks=speech_level_blocks)
    frame["context"]["characterContext"]["relationshipProfile"] = profile_template

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.asyncio
async def test_validate_revision_rejects_non_v4_quest_and_persists_invalid_finding():
    docs = list(revision_documents())
    quest_index = next(i for i, item in enumerate(docs) if item.key == DocumentKey("QUEST", "main"))
    bad = dict(docs[quest_index].body)
    bad["schemaVersion"] = "character-quest-v3"
    docs[quest_index] = document("QUEST", "main", bad)
    repository = FakeRepository(revision(documents=tuple(docs)))

    with pytest.raises(Exception) as exc_info:
        await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"
    assert repository.saved is not None
    assert repository.saved[1] == "INVALID"


@pytest.mark.asyncio
async def test_validate_revision_rejects_new_or_reordered_platform_slots():
    current = replace(
        ledger(),
        chapter_slots=(
            ledger().chapter_slots[1],
            ledger().chapter_slots[0],
            *ledger().chapter_slots[2:],
        ),
    )
    repository = FakeRepository(revision())

    with pytest.raises(Exception) as exc_info:
        await ValidationService(repository, FakeLedgerClient(current)).validate_revision(
            "revision-1"
        )

    assert getattr(exc_info.value, "code", None) == "PLATFORM_LEDGER_MISMATCH"
    assert repository.saved is not None
    assert repository.saved[1] == "INVALID"


@pytest.mark.asyncio
async def test_validate_revision_persists_invalid_when_platform_ledger_disappears():
    repository = FakeRepository(revision())

    with pytest.raises(PlatformLedgerMismatch):
        await ValidationService(repository, MissingLedgerClient()).validate_revision("revision-1")

    assert repository.saved is not None
    assert repository.saved[1] == "INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field_path", "replacement"),
    [
        (("runtime", "entryStage"), "FLIRTING"),
        (("runtime", "turnLimit"), 30),
        (("generationProfileRevision",), "missing-generation"),
    ],
)
async def test_validate_revision_rejects_stage_free_chat_budget_and_generation_reference_drift(
    field_path: tuple[str, ...], replacement: object
):
    docs = list(revision_documents())
    target = DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[3]))
    index = next(i for i, item in enumerate(docs) if item.key == target)
    body = json.loads(json.dumps(docs[index].body))
    cursor = body
    for name in field_path[:-1]:
        cursor = cursor[name]
    cursor[field_path[-1]] = replacement
    docs[index] = document(target.document_type, target.document_key, body)

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            FakeRepository(revision(documents=tuple(docs))), FakeLedgerClient()
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"


@pytest.mark.asyncio
async def test_validate_revision_rejects_tampered_stored_document_digest():
    docs = list(revision_documents())
    docs[0] = replace(docs[0], body_sha256="0" * 64)

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            FakeRepository(revision(documents=tuple(docs))), FakeLedgerClient()
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"


@pytest.mark.asyncio
async def test_validate_revision_rejects_tampered_snapshot_digest():
    candidate = replace(revision(), snapshot_digest="0" * 64)

    with pytest.raises(Exception) as exc_info:
        await ValidationService(FakeRepository(candidate), FakeLedgerClient()).validate_revision(
            "revision-1"
        )

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"


@pytest.mark.asyncio
async def test_validate_revision_rejects_missing_referenced_split_prompt_bundle():
    target = DocumentKey("SPLIT_PROMPT_BUNDLE", str(CHAPTER_UIDS[0]))
    docs = tuple(item for item in revision_documents() if item.key != target)

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            FakeRepository(revision(documents=docs)), FakeLedgerClient()
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"


@pytest.mark.asyncio
async def test_validate_revision_rejects_foreign_chapter_document_uid():
    foreign_uid = uuid.UUID("50bb5d14-7ed0-4e84-bc87-a80c39442a61")
    docs = revision_documents() + (
        document(
            "CHAPTER_ASSET",
            f"{foreign_uid}:default",
            {
                "chapterAssetId": "foreign-asset-r1",
                "chapterId": "foreign",
                "sceneFacts": ["foreign"],
                "relationshipCanon": ["foreign"],
                "activityCandidates": [],
            },
        ),
    )

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            FakeRepository(revision(documents=docs)), FakeLedgerClient()
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "PLATFORM_LEDGER_MISMATCH"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("document_key", "path", "replacement"),
    [
        (DocumentKey("PERSONA", "character"), ("schemaVersion",), "definitely-not-persona-v5"),
        (
            DocumentKey("PERSONA", "character"),
            ("relationshipBehavior", "loops", 0, "activatedNeedRefs", 0),
            "missing-need",
        ),
        (DocumentKey("QUEST", "main"), ("display", "unexpected"), "field"),
        (
            DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0])),
            ("runtime", "terminalAction", "type"),
            "UNKNOWN_TERMINAL_ACTION",
        ),
        (
            DocumentKey("RELATIONSHIP_PROFILE", str(CHAPTER_UIDS[0])),
            ("personaId",),
            "other-persona",
        ),
        (
            DocumentKey("RELATIONSHIP_PROFILE", str(CHAPTER_UIDS[0])),
            ("enabledLoopRefs", 0),
            "missing-loop",
        ),
        (
            DocumentKey("CHAPTER_ASSET", f"{CHAPTER_UIDS[0]}:default"),
            ("chapterId",),
            "chapter-2",
        ),
        (
            DocumentKey("SPLIT_PROMPT_BUNDLE", str(CHAPTER_UIDS[0])),
            ("assessment", "modelConfigRevision"),
            "missing-model",
        ),
        (
            DocumentKey("GENERATION_PROFILE", str(CHAPTER_UIDS[0])),
            ("modelConfigs", "dialogue", "maxRetries"),
            -1,
        ),
        (
            DocumentKey("GENERATION_PROFILE", str(CHAPTER_UIDS[0])),
            ("promptFrame", "writer", "authorFrame"),
            "missing placeholder",
        ),
        (
            DocumentKey("GENERATION_PROFILE", str(CHAPTER_UIDS[1])),
            ("promptFrame", "writer", "spokenRegisterNorm"),
            "같은 revision에 다른 프레임 본문",
        ),
    ],
)
async def test_validate_revision_rejects_canonical_schema_and_closure_mutations(
    document_key: DocumentKey, path: tuple[object, ...], replacement: object
):
    docs = list(revision_documents())
    index = next(i for i, item in enumerate(docs) if item.key == document_key)
    body = json.loads(json.dumps(docs[index].body))
    cursor: object = body
    for part in path[:-1]:
        cursor = cursor[part]  # type: ignore[index]
    cursor[path[-1]] = replacement  # type: ignore[index]
    docs[index] = document(document_key.document_type, document_key.document_key, body)

    with pytest.raises(Exception) as exc_info:
        await ValidationService(
            FakeRepository(revision(documents=tuple(docs))), FakeLedgerClient()
        ).validate_revision("revision-1")

    assert getattr(exc_info.value, "code", None) == "CHARACTER_PACK_INVALID"
