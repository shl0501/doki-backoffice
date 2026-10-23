"""Self-contained validators for immutable character authoring contracts.

This module intentionally has no dependency on the chat runtime repository.  It mirrors
the canonical wire contracts used by Quest v4 / character-persona-v5 compilation so the
backoffice validates the bytes it owns instead of accepting a weaker local dialect.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

STAGES = frozenset({"STRANGER", "ACQUAINTANCE", "FLIRTING", "DATING"})
# 콘텐츠 언어. chat-svc `aggregates.SUPPORTED_CONTENT_LOCALES`와 같은 목록·문법이다. 발행 가능한
# 언어는 이 목록이고, 토큰 문법은 DB check(`ck_content_release_*_locale`)와 같다.
DEFAULT_CONTENT_LOCALE = "ko"
SUPPORTED_CONTENT_LOCALES = frozenset({"ko", "en", "ja", "hi", "es"})
_LOCALE_TOKEN = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})?")
MEETING_CONTEXTS = frozenset({"ARRANGED_INTRODUCTION", "CHANCE_ENCOUNTER"})
# 관계 설정의 말투 값. `_KOREAN` 접미 값은 과거에 pin된 revision의 표기이고, 새 자산은
# 접미 없는 값을 쓴다. chat-svc는 어느 쪽이든 frame의 두 블록 키 집합 모두에서 해소한다.
SPEECH_LEVELS = frozenset({"POLITE", "CASUAL", "POLITE_KOREAN", "CASUAL_KOREAN", "FLEXIBLE"})
# frame의 말투 블록은 둘 중 한 키 집합과 정확히 같아야 한다.
SPEECH_LEVEL_BLOCK_KEY_SETS = (
    frozenset({"POLITE", "FLEXIBLE", "CASUAL"}),
    frozenset({"POLITE_KOREAN", "FLEXIBLE", "CASUAL_KOREAN"}),
)
RELATIONSHIP_PROFILE_V2 = "chapter-relationship-profile-v2"
# 고정 공개·애정 한도 대신 매 턴 움직이는 지금 마음을 싣는 세대(chat-svc 2026-09-25).
RELATIONSHIP_PROFILE_V3 = "chapter-relationship-profile-v3"
_PROFILE_COMMON_FIELDS = frozenset(
    {
        "schemaVersion",
        "profileId",
        "revision",
        "personaId",
        "chapterId",
        "appliesToStage",
        "entryPosture",
        "addresseeStance",
        "speechLevel",
        "initiativePolicy",
        "enabledLoopRefs",
        "loopModifiers",
        "expressionDelta",
    }
)
_PROFILE_FIELDS = {
    RELATIONSHIP_PROFILE_V2: _PROFILE_COMMON_FIELDS
    | {"disclosureCeiling", "affectionExpressionCeiling"},
    RELATIONSHIP_PROFILE_V3: _PROFILE_COMMON_FIELDS
    | {"sceneWant", "presenceReason", "speakingWay", "moodRange", "trustedStory"},
}
# 게이트 없는 챕터(자유 통화)는 start 한 단계만, 공략도 게이트가 있는 챕터는 네 단계를 모두 갖는다.
MOOD_STEPS = ("down", "start", "middle", "top")
# frame의 관계 설정 템플릿이 세대별로만 채울 수 있는 자리표시자.
_PROFILE_V2_ONLY_PLACEHOLDERS = frozenset({"disclosure_ceiling", "affection_expression_ceiling"})
_PROFILE_V3_ONLY_PLACEHOLDERS = frozenset({"presence_reason"})
TERMINAL_ACTIONS = (
    "USER_PROPOSE_ACTIVITY",
    "USER_CONFIRM_MUTUAL_INTEREST",
    "USER_CONFESS",
)
ROUTER_STRATEGIES = (
    "ACTIVITY_INVITATION",
    "MUTUAL_INTEREST_CONFIRMATION",
    "CONFESSION",
)
TOPIC_KINDS = frozenset(
    {
        "PREFERENCE_DISCLOSED",
        "AFFECTION_DISCLOSED",
        "OPTION_SELECTED",
        "VULNERABILITY_DISCLOSED",
    }
)
OBJECTIVE_ACTS = frozenset({"PROPOSE", "ACCEPT", "ACCEPT_WITH_CONDITION", "DEFER", "DECLINE"})
_REASON_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_ENV = re.compile(r"[A-Z][A-Z0-9_]*")
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")

SPLIT_PROMPT_BUNDLE_SCHEMA_VERSIONS = frozenset(
    {"split-prompt-bundle-v1", "split-prompt-bundle-v2", "split-prompt-bundle-v3"}
)
PROMPT_FRAME_SCHEMA_VERSIONS = frozenset({"prompt-frame-v1", "prompt-frame-v2", "prompt-frame-v3"})
# A v1 bundle carries no frameRevision and compiles the frozen legacy frame.
LEGACY_IMPLICIT_FRAME_REVISION = "split-frame-r5-v1"
# The reply-suggestion role has exactly one output schema.  A bundle that pins another
# version would disagree with the model schema and with the runner's storage contract.
REPLY_SUGGESTION_RESPONSE_SCHEMA_VERSION = "reply-suggestions-v1"
ASSESSOR_VOCABULARIES = frozenset({"v2", "v3", "v4", "v5"})
# 평가기가 프롬프트 앞머리에 싣는 관찰 범위. "character"는 r5 기본값(persona canon +
# 지난 대화 + 관계 맥락), "scene"는 장면 사실만 남긴다.
ASSESSMENT_CONTEXT_MODES = frozenset({"character", "scene"})
# 공략도 게이트는 4축을 대체한다. 값의 표는 코드가 소유하고 챕터 정의는 버전만 pin한다.
AFFINITY_RULES_VERSIONS = frozenset({"affinity-rules-v1", "affinity-rules-v2"})
AFFINITY_CATEGORIES = ("INTEREST", "CARE", "CHARM", "SINCERITY", "CERTAINTY")
# 목표 1~100, 카테고리 가중치는 basis points 5_000~15_000(=50%~150%).
AFFINITY_TARGET_BOUNDS = (1, 100)
AFFINITY_WEIGHT_BOUNDS = (5_000, 15_000)
# Vocabulary labels and rule-set numbers are offset: "v2" = rule-set v1, "v3" = rule-set
# v2, and both "v4" and "v5" = rule-set v3.  This table is the only place that pairs the
# two authored fields.
RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY = {
    "v2": "relationship-rules-v1",
    "v3": "relationship-rules-v2",
    "v4": "relationship-rules-v3",
    "v5": "relationship-rules-v3",
}


class CanonicalContentError(ValueError):
    def __init__(self, document: str, field: str) -> None:
        self.document = document
        self.field = field
        super().__init__(f"{document}:{field}")


def _fail(document: str, field: str) -> None:
    raise CanonicalContentError(document, field)


def _object(value: object, document: str, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(document, field)
    return value


def _exact(
    value: Mapping[str, Any], expected: set[str] | frozenset[str], document: str, field: str
) -> None:
    if set(value) != set(expected):
        _fail(document, field)


def _fields(
    value: Mapping[str, Any],
    required: set[str] | frozenset[str],
    optional: set[str] | frozenset[str],
    document: str,
    field: str,
) -> None:
    actual = set(value)
    if not set(required) <= actual or actual - set(required) - set(optional):
        _fail(document, field)


def _text(value: object, document: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(document, field)
    return value


def _optional_text(value: object, document: str, field: str) -> str | None:
    return None if value is None else _text(value, document, field)


def supported_locale(value: object) -> str:
    """발행할 수 있는 콘텐츠 언어인지 본다. 아니면 `ValueError`."""

    if not isinstance(value, str) or value not in SUPPORTED_CONTENT_LOCALES:
        raise ValueError("unsupported content locale")
    return value


def declared_locale(body: Mapping[str, Any], document: str) -> str | None:
    """문서 원문이 적어 둔 저작 언어. 적지 않았으면 None이다.

    chat-svc 언어 팩 파일은 원문에 `"locale"`을 싣고, 발행 payload에도 그 원문이 그대로
    들어간다. 옛 자산과 언어 중립 자산(모델 설정 등)은 이 필드가 없다.
    """

    if "locale" not in body:
        return None
    value = body["locale"]
    if not isinstance(value, str) or _LOCALE_TOKEN.fullmatch(value) is None:
        _fail(document, "locale")
    return value


def without_locale(
    body: Mapping[str, Any], document: str, *, expected: str | None = None
) -> dict[str, Any]:
    """언어 메타데이터를 확인하고 뗀 사본. 도메인 필드 검증은 이 사본으로 한다.

    적힌 언어가 있으면 `expected`(묶음의 언어)와 같아야 한다. chat-svc 컴파일러의
    `_validate_declared_locale`와 같은 규칙이다 — 적지 않은 문서는 통과한다.
    """

    declared = declared_locale(body, document)
    if declared is not None and expected is not None and declared != expected:
        _fail(document, "locale")
    return {key: value for key, value in body.items() if key != "locale"}


def pack_locale(quest: Mapping[str, Any]) -> str:
    """캐릭터 묶음의 언어. 퀘스트 문서가 적은 언어이고, 적지 않았으면 한국어다."""

    return declared_locale(quest, "QUEST") or DEFAULT_CONTENT_LOCALE


def _media_key(value: str, document: str, field: str) -> None:
    if value != value.strip() or "://" in value or value.startswith("/") or "\\" in value:
        _fail(document, field)
    if any(part in {"", ".", ".."} for part in value.split("/")):
        _fail(document, field)


def _texts(
    value: object,
    document: str,
    field: str,
    *,
    nonempty: bool = False,
    unique: bool = False,
) -> tuple[str, ...]:
    if not isinstance(value, list):
        _fail(document, field)
    result = tuple(_text(item, document, field) for item in value)
    if (nonempty and not result) or (unique and len(result) != len(set(result))):
        _fail(document, field)
    return result


def content_locale(body: Mapping[str, Any], document: str) -> str:
    locale = body.get("locale", "ko")
    if not isinstance(locale, str) or locale not in SUPPORTED_CONTENT_LOCALES:
        _fail(document, "locale")
    return locale


def _localized_body(body: Mapping[str, Any], document: str) -> dict[str, Any]:
    content_locale(body, document)
    return {key: value for key, value in body.items() if key != "locale"}


def validate_quest_v4(body: Mapping[str, Any]) -> None:
    document = "QUEST"
    body = _localized_body(body, document)
    _fields(
        body,
        {
            "schemaVersion",
            "questRevision",
            "characterUid",
            "display",
            "personaRevision",
            "chapters",
        },
        {"characterSlug"},
        document,
        "fields",
    )
    if body.get("schemaVersion") != "character-quest-v4":
        _fail(document, "schemaVersion")
    _text(body.get("questRevision"), document, "questRevision")
    _text(body.get("personaRevision"), document, "personaRevision")
    if "characterSlug" in body and body["characterSlug"] is not None:
        _text(body["characterSlug"], document, "characterSlug")
    display = _object(body.get("display"), document, "display")
    _exact(display, {"name", "tagline", "order"}, document, "display")
    _text(display["name"], document, "display.name")
    _text(display["tagline"], document, "display.tagline")
    if display["order"] is not None and type(display["order"]) is not int:
        _fail(document, "display.order")
    chapters = body.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        _fail(document, "chapters")
    for index, raw in enumerate(chapters):
        binding = _object(raw, document, f"chapters.{index}")
        _fields(
            binding,
            {"chapterUid", "chapterRevision", "profileRevision"},
            {"chapterSlug"},
            document,
            f"chapters.{index}",
        )
        _text(binding["chapterRevision"], document, f"chapters.{index}.chapterRevision")
        _text(binding["profileRevision"], document, f"chapters.{index}.profileRevision")
        if "chapterSlug" in binding and binding["chapterSlug"] is not None:
            _text(binding["chapterSlug"], document, f"chapters.{index}.chapterSlug")


def validate_persona_v5(body: Mapping[str, Any]) -> tuple[str, frozenset[str]]:
    document = "PERSONA"
    body = _localized_body(body, document)
    if body.get("schemaVersion") == "character-persona-v6":
        return _validate_persona_v6(body)
    _exact(
        body,
        {
            "schemaVersion",
            "personaId",
            "revision",
            "displayName",
            "identity",
            "canon",
            "corePsyche",
            "relationshipBehavior",
            "expression",
            "lifeMaterial",
            "qualityScenarioIds",
        },
        document,
        "fields",
    )
    if body.get("schemaVersion") != "character-persona-v5":
        _fail(document, "schemaVersion")
    persona_id = _text(body["personaId"], document, "personaId")
    _text(body["revision"], document, "revision")
    _text(body["displayName"], document, "displayName")
    identity = _object(body["identity"], document, "identity")
    _exact(identity, {"age", "occupation", "homeBase"}, document, "identity")
    if type(identity["age"]) is not int or identity["age"] <= 0:
        _fail(document, "identity.age")
    _text(identity["occupation"], document, "identity.occupation")
    _text(identity["homeBase"], document, "identity.homeBase")
    canon = _object(body["canon"], document, "canon")
    _exact(canon, {"facts", "timeline", "competencies", "limitations"}, document, "canon")
    for name in ("facts", "timeline", "competencies", "limitations"):
        _texts(canon[name], document, f"canon.{name}")
    psyche = _object(body["corePsyche"], document, "corePsyche")
    _exact(
        psyche,
        {"needs", "fears", "selfStories", "values", "blindSpots", "nonNegotiables"},
        document,
        "corePsyche",
    )
    ids: list[str] = []
    need_ids = _referenced_texts(psyche["needs"], document, "corePsyche.needs", ids)
    fear_ids = _referenced_texts(psyche["fears"], document, "corePsyche.fears", ids)
    for name in ("selfStories", "values", "blindSpots", "nonNegotiables"):
        _texts(psyche[name], document, f"corePsyche.{name}")
    expression = _object(body["expression"], document, "expression")
    _exact(expression, {"voice", "patterns"}, document, "expression")
    _texts(expression["voice"], document, "expression.voice")
    patterns = expression["patterns"]
    if not isinstance(patterns, list):
        _fail(document, "expression.patterns")
    expression_ids: set[str] = set()
    for raw in patterns:
        item = _object(raw, document, "expression.patterns")
        _exact(item, {"id", "description"}, document, "expression.patterns")
        item_id = _text(item["id"], document, "expression.patterns.id")
        _text(item["description"], document, "expression.patterns.description")
        ids.append(item_id)
        expression_ids.add(item_id)
    behavior = _object(body["relationshipBehavior"], document, "relationshipBehavior")
    _exact(behavior, {"loops"}, document, "relationshipBehavior")
    loops = behavior["loops"]
    if not isinstance(loops, list) or not loops:
        _fail(document, "relationshipBehavior.loops")
    loop_ids: set[str] = set()
    loop_fields = {
        "id",
        "trigger",
        "activatedNeedRefs",
        "activatedFearRefs",
        "appraisal",
        "approachImpulse",
        "defenseImpulse",
        "defaultChoice",
        "expressionRefs",
        "shortTermGain",
        "longTermCost",
        "flipConditions",
        "repair",
        "forbiddenShortcut",
    }
    for raw in loops:
        loop = _object(raw, document, "relationshipBehavior.loops")
        _exact(loop, loop_fields, document, "relationshipBehavior.loops")
        loop_id = _text(loop["id"], document, "relationshipBehavior.loops.id")
        ids.append(loop_id)
        loop_ids.add(loop_id)
        for name in loop_fields - {
            "id",
            "activatedNeedRefs",
            "activatedFearRefs",
            "expressionRefs",
        }:
            _text(loop[name], document, f"relationshipBehavior.loops.{name}")
        refs = {
            "activatedNeedRefs": need_ids,
            "activatedFearRefs": fear_ids,
            "expressionRefs": expression_ids,
        }
        for name, known in refs.items():
            values = _texts(loop[name], document, f"relationshipBehavior.loops.{name}", unique=True)
            if set(values) - known:
                _fail(document, f"relationshipBehavior.loops.{name}")
    if len(ids) != len(set(ids)) or len(loop_ids) != len(loops):
        _fail(document, "ids")
    life = _object(body["lifeMaterial"], document, "lifeMaterial")
    _exact(
        life,
        {"routines", "responsibilities", "socialTies", "interests", "conversationMaterial"},
        document,
        "lifeMaterial",
    )
    for name in life:
        _texts(life[name], document, f"lifeMaterial.{name}")
    _texts(body["qualityScenarioIds"], document, "qualityScenarioIds", unique=True)
    return persona_id, frozenset(loop_ids)


def _validate_persona_v6(body: Mapping[str, Any]) -> tuple[str, frozenset[str]]:
    document = "PERSONA"
    sections = {
        "facts",
        "lifeAndTastes",
        "disposition",
        "wantsAndFears",
        "readingAndTension",
        "choices",
        "voice",
        "boundaries",
    }
    _exact(
        body,
        sections
        | {
            "schemaVersion",
            "personaId",
            "revision",
            "displayName",
            "identity",
            "qualityScenarioIds",
        },
        document,
        "fields",
    )
    for name in ("personaId", "revision", "displayName"):
        _text(body[name], document, name)
    identity = _object(body["identity"], document, "identity")
    _exact(identity, {"age", "occupation", "homeBase"}, document, "identity")
    if type(identity["age"]) is not int or identity["age"] <= 0:
        _fail(document, "identity.age")
    for name in ("occupation", "homeBase"):
        _text(identity[name], document, f"identity.{name}")
    for name in sections:
        _texts(body[name], document, name, nonempty=True)
    _texts(body["qualityScenarioIds"], document, "qualityScenarioIds", unique=True)
    return body["personaId"], frozenset()


def _referenced_texts(value: object, document: str, field: str, all_ids: list[str]) -> set[str]:
    if not isinstance(value, list):
        _fail(document, field)
    result: set[str] = set()
    for raw in value:
        item = _object(raw, document, field)
        _exact(item, {"id", "text"}, document, field)
        item_id = _text(item["id"], document, f"{field}.id")
        _text(item["text"], document, f"{field}.text")
        all_ids.append(item_id)
        result.add(item_id)
    return result


def validate_chapter_definition(
    body: Mapping[str, Any],
    *,
    expected_revision: str,
    expected_stage: str,
    free_chat: bool,
) -> tuple[str, str, str, dict[str, str]]:
    document = "CHAPTER_DEFINITION"
    body = _localized_body(body, document)
    _fields(
        body,
        {
            "schemaVersion",
            "chapterRevision",
            "chapterId",
            "display",
            "scene",
            "runtime",
            "splitPromptBundleRevision",
        },
        {"opening"},
        document,
        "fields",
    )
    if body.get("schemaVersion") != "chapter-definition-v2":
        _fail(document, "schemaVersion")
    if _text(body["chapterRevision"], document, "chapterRevision") != expected_revision:
        _fail(document, "chapterRevision")
    chapter_id = _text(body["chapterId"], document, "chapterId")
    if "opening" in body:
        opening = _object(body["opening"], document, "opening")
        # 정본은 {"text"}이고, 음성 참조 키는 세대별로 이름이 바뀌었다
        # (audioRef → openingAssetId → 제거). 옛 리비전은 키를 하나까지 허용하되
        # audioRef만 값까지 본다 — CHAT 파서가 legacy 키 값을 읽지 않는 것과 같다.
        legacy = {"openingAssetId", "audioRef"} & set(opening)
        if len(legacy) > 1:
            _fail(document, "opening.fields")
        _exact(set(opening) - legacy, {"text"}, document, "opening.fields")
        _text(opening["text"], document, "opening.text")
        if "audioRef" in opening:
            audio_ref = _optional_text(opening["audioRef"], document, "opening.audioRef")
            if audio_ref is not None:
                try:
                    asset_id = UUID(audio_ref)
                except ValueError:
                    _fail(document, "opening.audioRef")
                if str(asset_id) != audio_ref:
                    _fail(document, "opening.audioRef")
    bundle_revision = _text(
        body["splitPromptBundleRevision"], document, "splitPromptBundleRevision"
    )
    display = _object(body["display"], document, "display")
    _exact(display, {"title", "goalSummary", "inputHint", "kernelReady"}, document, "display")
    for name in ("title", "goalSummary", "inputHint"):
        _text(display[name], document, f"display.{name}")
    if type(display["kernelReady"]) is not bool:
        _fail(document, "display.kernelReady")
    scene = _object(body["scene"], document, "scene")
    scene_expected = {"sceneKey", "chapterAssetRevision", "activityRevision", "meetingContexts"}
    if free_chat:
        scene_expected.add("backgrounds")
    _exact(scene, scene_expected, document, "scene")
    _text(scene["sceneKey"], document, "scene.sceneKey")
    default_asset = _text(scene["chapterAssetRevision"], document, "scene.chapterAssetRevision")
    _optional_text(scene["activityRevision"], document, "scene.activityRevision")
    meeting_contexts = _text_map(scene["meetingContexts"], document, "scene.meetingContexts")
    if not set(meeting_contexts) <= MEETING_CONTEXTS or (
        meeting_contexts and "CHANCE_ENCOUNTER" not in meeting_contexts
    ):
        _fail(document, "scene.meetingContexts")
    runtime = _object(body["runtime"], document, "runtime")
    runtime_fields = {
        "entryStage",
        "targetStage",
        "initialState",
        "dialoguePolicyId",
        "terminalAction",
        "gate",
        "completionEvents",
        "settlementRuleSetVersion",
        "metricCatalogVersion",
    }
    if "mode" in runtime:
        runtime_fields.add("mode")
    _exact(runtime, runtime_fields, document, "runtime")
    mode = runtime.get("mode", "CHAPTER")
    expected_mode = "FREE_CHAT" if free_chat else "CHAPTER"
    entry_stage = _text(runtime["entryStage"], document, "runtime.entryStage")
    target_stage = _optional_text(runtime["targetStage"], document, "runtime.targetStage")
    if mode != expected_mode:
        _fail(document, "runtime.mode")
    if entry_stage != expected_stage or entry_stage not in STAGES:
        _fail(document, "runtime.entryStage")
    if target_stage is not None and target_stage not in STAGES:
        _fail(document, "runtime.targetStage")
    if free_chat and "mode" not in runtime:
        _fail(document, "runtime.mode")
    _text(runtime["dialoguePolicyId"], document, "runtime.dialoguePolicyId")
    if free_chat:
        for name in (
            "initialState",
            "terminalAction",
            "gate",
            "settlementRuleSetVersion",
            "metricCatalogVersion",
        ):
            if runtime[name] is not None:
                _fail(document, f"runtime.{name}")
        if runtime["completionEvents"] != []:
            _fail(document, "runtime.completionEvents")
        backgrounds = _text_map(scene["backgrounds"], document, "scene.backgrounds")
        if not backgrounds or default_asset not in backgrounds.values():
            _fail(document, "scene.backgrounds")
        return chapter_id, bundle_revision, default_asset, backgrounds
    state = _object(runtime["initialState"], document, "runtime.initialState")
    # 4축은 폐기됐다(0024_drop_relationship_axes). 정본은 빈 객체이고, 그 전 리비전은
    # 네 축을 전부 싣거나 아예 싣지 않는다 — 일부만 있으면 어느 세대인지 알 수 없다.
    if state:
        _exact(
            state,
            {"familiarity", "trust", "comfort", "attraction"},
            document,
            "runtime.initialState",
        )
        for name, value in state.items():
            if type(value) is not int or value < 0:
                _fail(document, f"runtime.initialState.{name}")
    terminal = _object(runtime["terminalAction"], document, "runtime.terminalAction")
    _exact(
        terminal,
        {"type", "routerStrategy", "routerVersion", "activityRevision"},
        document,
        "runtime.terminalAction",
    )
    if terminal["type"] not in TERMINAL_ACTIONS:
        _fail(document, "runtime.terminalAction.type")
    if terminal["routerStrategy"] not in ROUTER_STRATEGIES:
        _fail(document, "runtime.terminalAction.routerStrategy")
    _text(terminal["routerVersion"], document, "runtime.terminalAction.routerVersion")
    _optional_text(
        terminal["activityRevision"], document, "runtime.terminalAction.activityRevision"
    )
    _validate_gate(runtime["gate"])
    _texts(
        runtime["completionEvents"],
        document,
        "runtime.completionEvents",
        nonempty=True,
        unique=True,
    )
    _text(runtime["settlementRuleSetVersion"], document, "runtime.settlementRuleSetVersion")
    _text(runtime["metricCatalogVersion"], document, "runtime.metricCatalogVersion")
    return chapter_id, bundle_revision, default_asset, {}


def _validate_gate(value: object) -> None:
    document = "CHAPTER_DEFINITION"
    gate = _object(value, document, "runtime.gate")
    _fields(
        gate,
        {
            "terminalBlockers",
            "failBlockerCode",
            "phaseGate",
            "prerequisiteKind",
            "prerequisiteActivityRevision",
            "failPrerequisiteCode",
            "minPositiveMeaningful",
            "minDistinctReasons",
            "requiredReasonCode",
            "readinessFailureCode",
            "noProposalFailureCode",
            "passCodes",
            "passAct",
        },
        {"affinity"},
        document,
        "runtime.gate",
    )
    _texts(
        gate["terminalBlockers"],
        document,
        "runtime.gate.terminalBlockers",
        nonempty=True,
        unique=True,
    )
    for name in (
        "failBlockerCode",
        "failPrerequisiteCode",
        "readinessFailureCode",
        "noProposalFailureCode",
    ):
        _reason(gate[name], f"runtime.gate.{name}")
    _optional_reason(gate["requiredReasonCode"], "runtime.gate.requiredReasonCode")
    pass_codes = _texts(
        gate["passCodes"], document, "runtime.gate.passCodes", nonempty=True, unique=True
    )
    if len(pass_codes) > 32 or any(_REASON_CODE.fullmatch(code) is None for code in pass_codes):
        _fail(document, "runtime.gate.passCodes")
    if gate["passAct"] not in OBJECTIVE_ACTS:
        _fail(document, "runtime.gate.passAct")
    for name in ("minPositiveMeaningful", "minDistinctReasons"):
        if type(gate[name]) is not int or gate[name] < 0:
            _fail(document, f"runtime.gate.{name}")
    kind = gate["prerequisiteKind"]
    if kind is not None and kind not in TOPIC_KINDS:
        _fail(document, "runtime.gate.prerequisiteKind")
    activity = _optional_text(
        gate["prerequisiteActivityRevision"], document, "runtime.gate.prerequisiteActivityRevision"
    )
    if kind is None and activity is not None:
        _fail(document, "runtime.gate.prerequisiteActivityRevision")
    phase = gate["phaseGate"]
    if phase is not None:
        item = _object(phase, document, "runtime.gate.phaseGate")
        _exact(item, {"maxProposalTurn", "failureReasonCode"}, document, "runtime.gate.phaseGate")
        if type(item["maxProposalTurn"]) is not int or item["maxProposalTurn"] <= 0:
            _fail(document, "runtime.gate.phaseGate.maxProposalTurn")
        _reason(item["failureReasonCode"], "runtime.gate.phaseGate.failureReasonCode")
    if "affinity" in gate:
        _validate_affinity_gate(gate["affinity"], required_reason_code=gate["requiredReasonCode"])


def _validate_affinity_gate(value: object, *, required_reason_code: object) -> None:
    """공략도 게이트. 점수표가 minPositiveMeaningful/minDistinctReasons를 대체한다."""

    document = "CHAPTER_DEFINITION"
    field = "runtime.gate.affinity"
    block = _object(value, document, field)
    _exact(block, {"target", "categoryWeights", "rulesVersion"}, document, field)
    if required_reason_code is not None:
        # 두 판정이 동시에 살아 있으면 어느 쪽이 통과를 결정하는지 정의되지 않는다.
        _fail(document, field)
    if block["rulesVersion"] not in AFFINITY_RULES_VERSIONS:
        _fail(document, f"{field}.rulesVersion")
    low, high = AFFINITY_TARGET_BOUNDS
    if type(block["target"]) is not int or not low <= block["target"] <= high:
        _fail(document, f"{field}.target")
    weights = _object(block["categoryWeights"], document, f"{field}.categoryWeights")
    _exact(weights, set(AFFINITY_CATEGORIES), document, f"{field}.categoryWeights")
    low, high = AFFINITY_WEIGHT_BOUNDS
    for name, raw in weights.items():
        if type(raw) is not int or not low <= raw <= high:
            _fail(document, f"{field}.categoryWeights.{name}")


def _reason(value: object, field: str) -> None:
    if not isinstance(value, str) or _REASON_CODE.fullmatch(value) is None:
        _fail("CHAPTER_DEFINITION", field)


def _optional_reason(value: object, field: str) -> None:
    if value is not None:
        _reason(value, field)


def _text_map(value: object, document: str, field: str) -> dict[str, str]:
    item = _object(value, document, field)
    result: dict[str, str] = {}
    for key, raw in item.items():
        result[_text(key, document, field)] = _text(raw, document, field)
    return result


def validate_relationship_profile(
    body: Mapping[str, Any],
    *,
    expected_revision: str,
    persona_id: str,
    chapter_id: str,
    stage: str,
    loop_ids: frozenset[str],
    affinity_gated: bool = False,
) -> None:
    """관계 설정 v2·v3를 chat-svc 파서와 같은 규칙으로 본다.

    `affinity_gated`는 공략도 게이트가 있는 챕터인지다. v3는 그런 챕터에서 네 단계
    지금 마음을 모두 가져야 한다(chat-svc `validate_for`와 같다).
    """
    document = "RELATIONSHIP_PROFILE"
    body = _localized_body(body, document)
    schema = body.get("schemaVersion")
    if schema not in _PROFILE_FIELDS:
        _fail(document, "schemaVersion")
    _exact(body, _PROFILE_FIELDS[schema], document, "fields")
    if _text(body["revision"], document, "revision") != expected_revision:
        _fail(document, "revision")
    if body["personaId"] != persona_id or body["chapterId"] != chapter_id:
        _fail(document, "ownership")
    if body["appliesToStage"] != stage or body["appliesToStage"] not in STAGES:
        _fail(document, "appliesToStage")
    for name in ("profileId", "addresseeStance", "initiativePolicy"):
        _text(body[name], document, name)
    if schema == RELATIONSHIP_PROFILE_V3:
        for name in ("sceneWant", "presenceReason", "speakingWay"):
            _text(body[name], document, name)
        _validate_mood_range(body["moodRange"], affinity_gated=affinity_gated)
        _optional_text(body["trustedStory"], document, "trustedStory")
    else:
        for name in ("disclosureCeiling", "affectionExpressionCeiling"):
            _text(body[name], document, name)
    if body["speechLevel"] not in SPEECH_LEVELS:
        _fail(document, "speechLevel")
    _texts(body["entryPosture"], document, "entryPosture", nonempty=True)
    enabled = _texts(body["enabledLoopRefs"], document, "enabledLoopRefs", unique=True)
    if set(enabled) - loop_ids:
        _fail(document, "enabledLoopRefs")
    _texts(body["expressionDelta"], document, "expressionDelta", nonempty=True)
    modifiers = body["loopModifiers"]
    if not isinstance(modifiers, list):
        _fail(document, "loopModifiers")
    seen: set[str] = set()
    for raw in modifiers:
        modifier = _object(raw, document, "loopModifiers")
        _exact(modifier, {"loopRef", "adjustments"}, document, "loopModifiers")
        loop_ref = _text(modifier["loopRef"], document, "loopModifiers.loopRef")
        if loop_ref in seen or loop_ref not in enabled:
            _fail(document, "loopModifiers.loopRef")
        seen.add(loop_ref)
        _texts(modifier["adjustments"], document, "loopModifiers.adjustments", nonempty=True)


def _validate_mood_range(value: object, *, affinity_gated: bool) -> None:
    document = "RELATIONSHIP_PROFILE"
    mood = _object(value, document, "moodRange")
    if "start" not in mood or set(mood) - set(MOOD_STEPS):
        _fail(document, "moodRange")
    for name in mood:
        _text(mood[name], document, f"moodRange.{name}")
    if len(mood) not in (1, len(MOOD_STEPS)):
        _fail(document, "moodRange")
    if affinity_gated and len(mood) != len(MOOD_STEPS):
        _fail(document, "moodRange")


def is_affinity_gated(definition: Mapping[str, Any]) -> bool:
    """공략도 게이트가 있는 챕터인가.

    chat-svc는 `runtime.gate.affinity`가 있을 때만 게이트로 본다.
    """

    runtime = definition.get("runtime")
    gate = runtime.get("gate") if isinstance(runtime, Mapping) else None
    return isinstance(gate, Mapping) and gate.get("affinity") is not None


def validate_profile_frame_pairing(profile: Mapping[str, Any], frame: Mapping[str, Any]) -> None:
    """관계 설정과 frame이 같은 세대인지 본다.

    chat-svc는 이 짝을 발행 때가 아니라 대사를 만들 때 확인한다. 어긋나면 그 챕터의 모든
    턴이 실패하므로 저작 단계에서 막는다. v3 관계 설정은 매 턴 지금 마음 블록
    (`writer.moodTurnBlock`)을 가진 frame과만 짝이 되고, v2는 그 블록이 없는 frame과만
    짝이 된다. frame의 관계 설정 템플릿도 그 세대가 채울 수 있는 자리표시자만 써야 한다.
    """

    document = "GENERATION_PROFILE"
    v3 = profile.get("schemaVersion") == RELATIONSHIP_PROFILE_V3
    writer = _object(frame.get("writer"), document, "promptFrame.writer")
    if ("moodTurnBlock" in writer) != v3:
        _fail(document, "promptFrame.writer.moodTurnBlock")
    context = _object(frame.get("context"), document, "promptFrame.context")
    character_context = context.get("characterContext")
    if character_context is None:
        return
    template = _object(character_context, document, "promptFrame.context.characterContext").get(
        "relationshipProfile"
    )
    names = set(_PLACEHOLDER.findall(_text(template, document, "relationshipProfile")))
    unavailable = _PROFILE_V2_ONLY_PLACEHOLDERS if v3 else _PROFILE_V3_ONLY_PLACEHOLDERS
    if names & unavailable:
        _fail(document, "promptFrame.context.characterContext.relationshipProfile")


def validate_chapter_asset(body: Mapping[str, Any], *, chapter_id: str) -> str:
    document = "CHAPTER_ASSET"
    body = _localized_body(body, document)
    _fields(
        body,
        {"chapterAssetId", "chapterId", "sceneFacts", "relationshipCanon", "activityCandidates"},
        {"sceneBoundaries"},
        document,
        "fields",
    )
    asset_id = _text(body.get("chapterAssetId"), document, "chapterAssetId")
    if body.get("chapterId") != chapter_id:
        _fail(document, "ownership")
    _texts(body["sceneFacts"], document, "sceneFacts")
    _texts(body.get("sceneBoundaries", []), document, "sceneBoundaries")
    _texts(body["relationshipCanon"], document, "relationshipCanon")
    candidates = body["activityCandidates"]
    if not isinstance(candidates, list):
        _fail(document, "activityCandidates")
    defaults = 0
    ids: set[str] = set()
    for raw in candidates:
        item = _object(raw, document, "activityCandidates")
        _exact(item, {"candidateId", "title", "canon", "isDefault"}, document, "activityCandidates")
        candidate_id = _text(item["candidateId"], document, "activityCandidates.candidateId")
        if candidate_id in ids or type(item["isDefault"]) is not bool:
            _fail(document, "activityCandidates")
        ids.add(candidate_id)
        _text(item["title"], document, "activityCandidates.title")
        _text(item["canon"], document, "activityCandidates.canon")
        defaults += int(item["isDefault"])
    if candidates and defaults != 1:
        _fail(document, "activityCandidates.isDefault")
    return asset_id


def validate_split_bundle(
    body: Mapping[str, Any], *, expected_revision: str, free_chat: bool
) -> str:
    document = "SPLIT_PROMPT_BUNDLE"
    body = _localized_body(body, document)
    schema = body.get("schemaVersion")
    if schema not in SPLIT_PROMPT_BUNDLE_SCHEMA_VERSIONS:
        _fail(document, "schemaVersion")
    is_v2 = schema == "split-prompt-bundle-v2"
    is_v3 = schema == "split-prompt-bundle-v3"
    expected = {
        "schemaVersion",
        "splitPromptBundleRevision",
        "dialogue",
        "assessment",
        "finalDialogue",
        "compilerOptions",
    }
    if is_v2 or is_v3:
        expected.add("frameRevision")
    # v3의 선택 role이다. 키가 없거나 값이 null이면 추천 기능이 없는 것으로 본다.
    if is_v3 and "replySuggestions" in body:
        expected.add("replySuggestions")
    _exact(body, expected, document, "fields")
    if body["splitPromptBundleRevision"] != expected_revision:
        _fail(document, "splitPromptBundleRevision")
    dialogue = _object(body["dialogue"], document, "dialogue")
    role_fields = {"promptVersion", "responseSchemaVersion", "modelConfigRevision", "contract"}
    optional_dialogue = {"turnBlock", "openingBlock"}
    expected_dialogue = role_fields | {name for name in optional_dialogue if name in dialogue}
    _exact(dialogue, expected_dialogue, document, "dialogue")
    _role(dialogue, document, "dialogue")
    if free_chat:
        if (
            not (is_v2 or is_v3)
            or body["assessment"] is not None
            or body["finalDialogue"] is not None
        ):
            _fail(document, "roles")
    else:
        assessment = _object(body["assessment"], document, "assessment")
        final = _object(body["finalDialogue"], document, "finalDialogue")
        _exact(assessment, role_fields | {"relationshipRuleSetVersion"}, document, "assessment")
        _exact(
            final, role_fields | {"responseFocus", "responseContexts"}, document, "finalDialogue"
        )
        _role(assessment, document, "assessment")
        _role(final, document, "finalDialogue")
        _optional_text(final["responseFocus"], document, "finalDialogue.responseFocus")
        _text_map(final["responseContexts"], document, "finalDialogue.responseContexts")
    # 추천 답변 role은 assessment/finalDialogue의 null 여부와 독립이다. FREE_CHAT 번들이
    # 두 role을 비워 둔 채 추천 role만 실어 보내는 조합이 실제 콘텐츠에 존재한다.
    if is_v3 and body.get("replySuggestions") is not None:
        reply = _object(body["replySuggestions"], document, "replySuggestions")
        _exact(reply, role_fields, document, "replySuggestions")
        _role(reply, document, "replySuggestions")
        if reply["responseSchemaVersion"] != REPLY_SUGGESTION_RESPONSE_SCHEMA_VERSION:
            _fail(document, "replySuggestions.responseSchemaVersion")
    for name in optional_dialogue:
        if name in dialogue and "{character_name}" not in _text(
            dialogue[name], document, f"dialogue.{name}"
        ):
            _fail(document, f"dialogue.{name}")
    compiler = _object(body["compilerOptions"], document, "compilerOptions")
    _exact(compiler, {"writerRegister", "assessorVocabulary"}, document, "compilerOptions")
    if (
        compiler["writerRegister"] not in {"v1", "v2", "v3"}
        or compiler["assessorVocabulary"] not in ASSESSOR_VOCABULARIES
    ):
        _fail(document, "compilerOptions")
    if not free_chat:
        expected_rules = RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY[compiler["assessorVocabulary"]]
        if body["assessment"]["relationshipRuleSetVersion"] != expected_rules:
            _fail(document, "assessment.relationshipRuleSetVersion")
    return (
        _text(body["frameRevision"], document, "frameRevision")
        if is_v2 or is_v3
        else LEGACY_IMPLICIT_FRAME_REVISION
    )


def _role(body: Mapping[str, Any], document: str, field: str) -> None:
    for name in ("promptVersion", "responseSchemaVersion", "modelConfigRevision", "contract"):
        _text(body[name], document, f"{field}.{name}")


def validate_generation_profile(
    body: Mapping[str, Any],
    *,
    bundle: Mapping[str, Any],
    frame_revision: str,
    free_chat: bool,
) -> str:
    document = "GENERATION_PROFILE"
    _exact(body, {"promptFrame", "promptRoles", "modelConfigs"}, document, "fields")
    roles = _object(body["promptRoles"], document, "promptRoles")
    _fields(
        roles,
        {"dialogue", "assessment", "finalDialogue", "compilerOptions"},
        {"replySuggestions"},
        document,
        "promptRoles",
    )
    expected_roles = {
        "dialogue": bundle["dialogue"],
        "assessment": bundle["assessment"],
        "finalDialogue": bundle["finalDialogue"],
        "compilerOptions": bundle["compilerOptions"],
    }
    # 번들이 null이 아닌 추천 role을 실었을 때만 profile에 항목이 생긴다.
    recommendation = bundle.get("replySuggestions")
    if recommendation is not None:
        expected_roles["replySuggestions"] = recommendation
    if roles != expected_roles:
        _fail(document, "promptRoles")
    frame = _object(body["promptFrame"], document, "promptFrame")
    parsed_frame_revision = validate_prompt_frame(frame)
    if parsed_frame_revision != frame_revision:
        _fail(document, "promptFrame.promptFrameRevision")
    if recommendation is not None and "replySuggestions" not in frame:
        _fail(document, "promptFrame.replySuggestions")
    configs = _object(body["modelConfigs"], document, "modelConfigs")
    _fields(
        configs,
        {"dialogue", "assessor", "final", "user_final"},
        {"reply_suggester"},
        document,
        "modelConfigs",
    )
    for role, raw in configs.items():
        config = _object(raw, document, f"modelConfigs.{role}")
        validate_model_config(config)
    references = {"dialogue": "dialogue", "assessment": "assessor", "finalDialogue": "final"}
    for role, config_role in references.items():
        role_body = roles[role]
        if role_body is None:
            if not free_chat:
                _fail(document, f"promptRoles.{role}")
            continue
        if role_body["modelConfigRevision"] != configs[config_role]["configVersion"]:
            _fail(document, f"promptRoles.{role}.modelConfigRevision")
    # 추천 role의 model pin은 저작된 revision 하나로만 정해진다. 전역 기본값을 끼워
    # 넣지 않으므로, role이 없으면 reply_suggester도 없어야 한다.
    suggestion = roles.get("replySuggestions")
    if suggestion is None:
        if "reply_suggester" in configs:
            _fail(document, "modelConfigs.reply_suggester")
    else:
        if "reply_suggester" not in configs:
            _fail(document, "modelConfigs.reply_suggester")
        if suggestion["modelConfigRevision"] != configs["reply_suggester"]["configVersion"]:
            _fail(document, "promptRoles.replySuggestions.modelConfigRevision")
    return parsed_frame_revision


def validate_model_config(body: Mapping[str, Any]) -> None:
    document = "GENERATION_PROFILE"
    _exact(
        body,
        {
            "configVersion",
            "provider",
            "endpoint",
            "baseUrl",
            "apiKeyEnv",
            "model",
            "reasoningEffort",
            "temperature",
            "maxOutputTokens",
            "timeoutSeconds",
            "maxRetries",
            "store",
        },
        document,
        "modelConfig",
    )
    for name in ("configVersion", "provider", "endpoint", "apiKeyEnv", "model"):
        _text(body[name], document, f"modelConfig.{name}")
    if _ENV.fullmatch(body["apiKeyEnv"]) is None:
        _fail(document, "modelConfig.apiKeyEnv")
    if body["endpoint"] not in {"responses", "openai-chat-completions", "generate-content"}:
        _fail(document, "modelConfig.endpoint")
    if body["endpoint"] == "generate-content" and body["provider"] != "google-gemini":
        _fail(document, "modelConfig.provider")
    base_url = body["baseUrl"]
    if base_url is not None:
        value = _text(base_url, document, "modelConfig.baseUrl")
        parsed = urlparse(value)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            _fail(document, "modelConfig.baseUrl")
    if body["reasoningEffort"] not in {"none", "minimal", "low", "medium", "high", "xhigh"}:
        _fail(document, "modelConfig.reasoningEffort")
    temperature = body["temperature"]
    if temperature is not None and (
        isinstance(temperature, bool)
        or not isinstance(temperature, (int, float))
        or not 0 <= temperature <= 2
    ):
        _fail(document, "modelConfig.temperature")
    if type(body["maxOutputTokens"]) is not int or body["maxOutputTokens"] < 1:
        _fail(document, "modelConfig.maxOutputTokens")
    timeout = body["timeoutSeconds"]
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        _fail(document, "modelConfig.timeoutSeconds")
    if type(body["maxRetries"]) is not int or body["maxRetries"] < 0:
        _fail(document, "modelConfig.maxRetries")
    if type(body["store"]) is not bool:
        _fail(document, "modelConfig.store")


def validate_prompt_frame(body: Mapping[str, Any]) -> str:
    document = "GENERATION_PROFILE"
    body = _localized_body(body, document)
    schema = body.get("schemaVersion")
    if schema not in PROMPT_FRAME_SCHEMA_VERSIONS:
        _fail(document, "promptFrame.schemaVersion")
    root_fields = {
        "schemaVersion",
        "promptFrameRevision",
        "writer",
        "context",
        "assessment",
        "finalDialogue",
        "repair",
        "userFinalMessage",
    }
    # v3의 선택 블록이다. 키 자체가 없으면 블록 없는 frame이고, 키가 있으면 반드시
    # 객체여야 한다 — 명시적 null은 거부한다(bundle-v3의 null 허용과 다른 계약).
    if schema == "prompt-frame-v3":
        _fields(body, root_fields, {"replySuggestions"}, document, "promptFrame")
    else:
        _exact(body, root_fields, document, "promptFrame")
    revision = _text(body["promptFrameRevision"], document, "promptFrame.promptFrameRevision")
    writer = _object(body["writer"], document, "promptFrame.writer")
    writer_fields = {
        "authorFrame",
        "acceptance",
        "spokenRegisterNorm",
        "partnerNameBlock",
        "loopApplicationRules",
        "dialogueOutputContract",
        "normalTurnBlock",
    }
    v2_or_later = schema in {"prompt-frame-v2", "prompt-frame-v3"}
    if v2_or_later:
        writer_fields.add("openingTurnBlock")
        _fields(
            writer,
            writer_fields,
            {
                "currentHistoryStatusBlocks",
                "currentResponsePriority",
                "speechEdit",
                "moodTurnBlock",
            },
            document,
            "promptFrame.writer",
        )
    else:
        _exact(writer, writer_fields, document, "promptFrame.writer")
    acceptance = _object(writer["acceptance"], document, "promptFrame.writer.acceptance")
    _exact(acceptance, {"author", "service", "output"}, document, "promptFrame.writer.acceptance")
    for name in acceptance:
        _template(acceptance[name], set(), set(), document, f"promptFrame.writer.acceptance.{name}")
    templates = {
        "authorFrame": ({"character_name"}, {"character_name"}),
        "spokenRegisterNorm": (set(), set()),
        "partnerNameBlock": ({"user_display_name"}, {"user_display_name"}),
        "dialogueOutputContract": ({"schema_version"}, {"schema_version"}),
        "normalTurnBlock": ({"character_name"}, {"character_name"}),
    }
    # 대화가 반응 고리를 쓰지 않는 frame(chat-svc v35~)은 이 규칙을 null로 둔다.
    if writer["loopApplicationRules"] is not None:
        templates["loopApplicationRules"] = (set(), set())
    if v2_or_later:
        templates["openingTurnBlock"] = ({"character_name"}, {"character_name"})
    if "moodTurnBlock" in writer:
        # 사용자 마지막 말 바로 앞에 매 턴 붙는 지금 마음 블록(chat-svc v36~). v39부터
        # 지금 마음만 싣고, v36~v38은 장면 틀(scene_frame)을 함께 실었다.
        templates["moodTurnBlock"] = (
            {"current_mood"},
            {"character_name", "scene_frame", "current_mood"},
        )
    for name, (required, allowed) in templates.items():
        _template(writer[name], required, allowed, document, f"promptFrame.writer.{name}")
    if "currentHistoryStatusBlocks" in writer:
        history = _object(
            writer["currentHistoryStatusBlocks"],
            document,
            "promptFrame.writer.currentHistoryStatusBlocks",
        )
        _exact(
            history,
            {"EMPTY", "PRESENT"},
            document,
            "promptFrame.writer.currentHistoryStatusBlocks",
        )
        for status in ("EMPTY", "PRESENT"):
            _template(
                history[status],
                set(),
                set(),
                document,
                f"promptFrame.writer.currentHistoryStatusBlocks.{status}",
            )
    if "currentResponsePriority" in writer:
        _template(
            writer["currentResponsePriority"],
            set(),
            {"character_name", "character_voice"},
            document,
            "promptFrame.writer.currentResponsePriority",
        )
    if "speechEdit" in writer:
        _validate_speech_edit_policy(writer["speechEdit"])
    context = _object(body["context"], document, "promptFrame.context")
    _fields(
        context,
        {"pastToCurrentRules"},
        {"archivedDialogueReference", "characterContext"},
        document,
        "promptFrame.context",
    )
    _template(
        context["pastToCurrentRules"],
        set(),
        set(),
        document,
        "promptFrame.context.pastToCurrentRules",
    )
    # v2에서 추가된 선택 블록이다. 있으면 구조를 보고, 없으면 프레임이 그대로 렌더된다.
    if "archivedDialogueReference" in context:
        _template(
            context["archivedDialogueReference"],
            {"archive_json"},
            {"archive_json"},
            document,
            "promptFrame.context.archivedDialogueReference",
        )
    # v2 characterContext is optional in the canonical parser.  If present, reject
    # structurally incomplete blocks rather than silently ignoring them.
    if "characterContext" in context:
        _validate_character_context(context["characterContext"])
    assessment = _object(body["assessment"], document, "promptFrame.assessment")
    _fields(
        assessment,
        {"archiveBoundary", "reasonAxisMatrixIntro", "currentTurnTail"},
        {"reasonSemantics", "contextMode", "sceneContextIntro", "reasonCodeListIntro"},
        document,
        "promptFrame.assessment",
    )
    for name in assessment:
        _template(assessment[name], set(), set(), document, f"promptFrame.assessment.{name}")
    if not assessment["reasonAxisMatrixIntro"].endswith("\n"):
        _fail(document, "promptFrame.assessment.reasonAxisMatrixIntro")
    if "contextMode" in assessment and assessment["contextMode"] not in ASSESSMENT_CONTEXT_MODES:
        _fail(document, "promptFrame.assessment.contextMode")
    if "reasonCodeListIntro" in assessment:
        reason_code_list_intro = _text(
            assessment["reasonCodeListIntro"],
            document,
            "promptFrame.assessment.reasonCodeListIntro",
        )
        if not reason_code_list_intro.endswith("\n"):
            _fail(document, "promptFrame.assessment.reasonCodeListIntro")
    final = _object(body["finalDialogue"], document, "promptFrame.finalDialogue")
    _exact(
        final,
        {"loopPriority", "outputContract", "responseFocusTemplate", "writeFinalTurn"},
        document,
        "promptFrame.finalDialogue",
    )
    _template(
        final["loopPriority"], set(), set(), document, "promptFrame.finalDialogue.loopPriority"
    )
    _template(
        final["writeFinalTurn"], set(), set(), document, "promptFrame.finalDialogue.writeFinalTurn"
    )
    _template(
        final["outputContract"],
        {"schema_version", "required_act", "character_name"},
        {"schema_version", "required_act", "character_name"},
        document,
        "promptFrame.finalDialogue.outputContract",
    )
    _template(
        final["responseFocusTemplate"],
        {"response_focus"},
        {"response_focus"},
        document,
        "promptFrame.finalDialogue.responseFocusTemplate",
    )
    repair = _object(body["repair"], document, "promptFrame.repair")
    _exact(repair, {"oneShotOutputRepair"}, document, "promptFrame.repair")
    _template(
        repair["oneShotOutputRepair"],
        {"codes", "violation_details"},
        {"codes", "violation_details"},
        document,
        "promptFrame.repair.oneShotOutputRepair",
    )
    user = _object(body["userFinalMessage"], document, "promptFrame.userFinalMessage")
    _exact(
        user,
        {"system", "userTemplate", "repair", "actionInstructions", "defaultActivityDisplayName"},
        document,
        "promptFrame.userFinalMessage",
    )
    for name in ("system", "repair", "defaultActivityDisplayName"):
        _template(user[name], set(), set(), document, f"promptFrame.userFinalMessage.{name}")
    _template(
        user["userTemplate"],
        {"character_display_name", "action_instruction", "transcript_json"},
        {"character_display_name", "action_instruction", "transcript_json"},
        document,
        "promptFrame.userFinalMessage.userTemplate",
    )
    actions = _object(
        user["actionInstructions"], document, "promptFrame.userFinalMessage.actionInstructions"
    )
    _exact(
        actions, set(TERMINAL_ACTIONS), document, "promptFrame.userFinalMessage.actionInstructions"
    )
    _template(
        actions["USER_PROPOSE_ACTIVITY"],
        {"character_display_name"},
        {"character_display_name", "activity_display_name"},
        document,
        "promptFrame.userFinalMessage.actionInstructions.USER_PROPOSE_ACTIVITY",
    )
    for name in TERMINAL_ACTIONS[1:]:
        _template(
            actions[name],
            {"character_display_name"},
            {"character_display_name"},
            document,
            f"promptFrame.userFinalMessage.actionInstructions.{name}",
        )
    if schema == "prompt-frame-v3" and "replySuggestions" in body:
        reply = _object(body["replySuggestions"], document, "promptFrame.replySuggestions")
        _exact(
            reply,
            {"instruction", "inputPolicyVersion"},
            document,
            "promptFrame.replySuggestions",
        )
        # CHAT의 PLACEHOLDERS 표에 이 두 경로가 없으므로 중괄호를 쓰면 거부된다.
        _template(
            reply["instruction"],
            set(),
            set(),
            document,
            "promptFrame.replySuggestions.instruction",
        )
        _template(
            reply["inputPolicyVersion"],
            set(),
            set(),
            document,
            "promptFrame.replySuggestions.inputPolicyVersion",
        )
    return revision


def _validate_speech_edit_policy(value: object) -> None:
    document = "GENERATION_PROFILE"
    field = "promptFrame.writer.speechEdit"
    policy = _object(value, document, field)
    _exact(
        policy,
        {
            "instruction",
            "targetSentenceCount",
            "targetCharacters",
            "maxSentenceCount",
            "maxCharacters",
        },
        document,
        field,
    )
    _text(policy["instruction"], document, f"{field}.instruction")
    for name in (
        "targetSentenceCount",
        "targetCharacters",
        "maxSentenceCount",
        "maxCharacters",
    ):
        if type(policy[name]) is not int or policy[name] <= 0:
            _fail(document, f"{field}.{name}")
    if policy["targetSentenceCount"] > policy["maxSentenceCount"]:
        _fail(document, f"{field}.targetSentenceCount")
    if policy["targetCharacters"] > policy["maxCharacters"]:
        _fail(document, f"{field}.targetCharacters")
    if policy["maxSentenceCount"] > 4:
        _fail(document, f"{field}.maxSentenceCount")
    if policy["maxCharacters"] > 400:
        _fail(document, f"{field}.maxCharacters")


def _validate_character_context(value: object) -> None:
    document = "GENERATION_PROFILE"
    block = _object(value, document, "promptFrame.context.characterContext")
    required = {
        "personaHeader",
        "personaSections",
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
    }
    _fields(
        block,
        required,
        {"speechLevelBlocks", "personaSectionsV6"},
        document,
        "promptFrame.context.characterContext",
    )
    sections = _object(
        block["personaSections"], document, "promptFrame.context.characterContext.personaSections"
    )
    section_keys = {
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
    }
    _exact(sections, section_keys, document, "promptFrame.context.characterContext.personaSections")
    for name, template in sections.items():
        _template(
            template,
            {"items"},
            {"items"},
            document,
            f"promptFrame.context.characterContext.personaSections.{name}",
        )
    if "personaSectionsV6" in block:
        v6 = _object(
            block["personaSectionsV6"],
            document,
            "promptFrame.context.characterContext.personaSectionsV6",
        )
        _exact(
            v6,
            {
                "facts",
                "lifeAndTastes",
                "disposition",
                "wantsAndFears",
                "readingAndTension",
                "choices",
                "voice",
                "boundaries",
            },
            document,
            "promptFrame.context.characterContext.personaSectionsV6",
        )
        for name, template in v6.items():
            _template(
                template,
                {"items"},
                {"items"},
                document,
                f"promptFrame.context.characterContext.personaSectionsV6.{name}",
            )
    _template(
        block["personaHeader"],
        {"display_name"},
        {"display_name", "revision", "persona_id", "age", "occupation", "home_base"},
        document,
        "promptFrame.context.characterContext.personaHeader",
    )
    template_rules = {
        "relationshipProfile": (
            {"profile_id"},
            {
                "revision",
                "profile_id",
                "applies_to_stage",
                "speech_level",
                "entry_posture",
                "disclosure_ceiling",
                "affection_expression_ceiling",
                "initiative_policy",
                "expression_delta",
                "speech_level_block",
                # 관계 설정 v3의 "이 자리에 있는 이유". 매 턴 블록 대신 앞쪽 고정 프롬프트에 둔다.
                "presence_reason",
            },
        ),
        "chapterStartRelationship": ({"relationship_stage"}, {"relationship_stage"}),
        "enabledBehaviorLoops": ({"loops"}, {"loops"}),
        "behaviorLoop": (
            {"id"},
            {
                "id",
                "trigger",
                "activated_need_refs",
                "activated_fear_refs",
                "appraisal",
                "approach_impulse",
                "defense_impulse",
                "default_choice",
                "expression_refs",
                "short_term_gain",
                "long_term_cost",
                "flip_conditions",
                "repair",
                "forbidden_shortcut",
            },
        ),
        "behaviorLoopAdjustments": ({"adjustments"}, {"adjustments"}),
        "currentScene": ({"chapter_id", "scene_key"}, {"chapter_id", "scene_key"}),
        "meetingContext": (
            {"meeting_context", "meeting_fact"},
            {"meeting_context", "meeting_fact"},
        ),
        "sceneBoundaries": ({"rules"}, {"rules"}),
        "activityCandidates": ({"candidates"}, {"candidates"}),
        "activityCandidate": ({"title", "canon"}, {"title", "canon"}),
    }
    for name, (required_names, allowed_names) in template_rules.items():
        _template(
            block[name],
            required_names,
            allowed_names,
            document,
            f"promptFrame.context.characterContext.{name}",
        )
    if "speechLevelBlocks" in block:
        levels = _object(
            block["speechLevelBlocks"],
            document,
            "promptFrame.context.characterContext.speechLevelBlocks",
        )
        if frozenset(levels) not in SPEECH_LEVEL_BLOCK_KEY_SETS:
            _fail(document, "promptFrame.context.characterContext.speechLevelBlocks")
        for name, template in levels.items():
            _template(
                template,
                {"character_name", "addressee_stance"},
                {"character_name", "addressee_stance"},
                document,
                f"promptFrame.context.characterContext.speechLevelBlocks.{name}",
            )
    profile_names = set(_PLACEHOLDER.findall(block["relationshipProfile"]))
    if "speechLevelBlocks" in block:
        required_profile_token, forbidden_profile_token = "speech_level_block", "speech_level"
    else:
        required_profile_token, forbidden_profile_token = "speech_level", "speech_level_block"
    if required_profile_token not in profile_names or forbidden_profile_token in profile_names:
        _fail(document, "promptFrame.context.characterContext.relationshipProfile")


def _template(
    value: object,
    required: set[str],
    allowed: set[str],
    document: str,
    field: str,
) -> None:
    text = _text(value, document, field)
    names = set(_PLACEHOLDER.findall(text))
    if required - names or names - allowed:
        _fail(document, field)
    stripped = _PLACEHOLDER.sub("", text)
    if "{" in stripped or "}" in stripped:
        _fail(document, field)


__all__ = [
    "CanonicalContentError",
    "DEFAULT_CONTENT_LOCALE",
    "SUPPORTED_CONTENT_LOCALES",
    "declared_locale",
    "pack_locale",
    "supported_locale",
    "validate_chapter_asset",
    "validate_chapter_definition",
    "validate_generation_profile",
    "validate_persona_v5",
    "validate_profile_frame_pairing",
    "validate_quest_v4",
    "validate_relationship_profile",
    "validate_split_bundle",
    "without_locale",
]
