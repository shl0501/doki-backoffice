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
MEETING_CONTEXTS = frozenset({"ARRANGED_INTRODUCTION", "CHANCE_ENCOUNTER"})
SPEECH_LEVELS = frozenset({"POLITE_KOREAN", "CASUAL_KOREAN", "FLEXIBLE"})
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


def validate_quest_v4(body: Mapping[str, Any]) -> None:
    document = "QUEST"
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
        _exact(opening, {"text", "audioRef"}, document, "opening.fields")
        _text(opening["text"], document, "opening.text")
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
    _exact(
        state, {"familiarity", "trust", "comfort", "attraction"}, document, "runtime.initialState"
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
    _exact(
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
) -> None:
    document = "RELATIONSHIP_PROFILE"
    _exact(
        body,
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
            "disclosureCeiling",
            "affectionExpressionCeiling",
            "initiativePolicy",
            "enabledLoopRefs",
            "loopModifiers",
            "expressionDelta",
        },
        document,
        "fields",
    )
    if body.get("schemaVersion") != "chapter-relationship-profile-v2":
        _fail(document, "schemaVersion")
    if _text(body["revision"], document, "revision") != expected_revision:
        _fail(document, "revision")
    if body["personaId"] != persona_id or body["chapterId"] != chapter_id:
        _fail(document, "ownership")
    if body["appliesToStage"] != stage or body["appliesToStage"] not in STAGES:
        _fail(document, "appliesToStage")
    for name in (
        "profileId",
        "addresseeStance",
        "disclosureCeiling",
        "affectionExpressionCeiling",
        "initiativePolicy",
    ):
        _text(body[name], document, name)
    if body["speechLevel"] not in SPEECH_LEVELS:
        _fail(document, "speechLevel")
    _texts(body["entryPosture"], document, "entryPosture", nonempty=True)
    enabled = _texts(
        body["enabledLoopRefs"], document, "enabledLoopRefs", nonempty=True, unique=True
    )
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


def validate_chapter_asset(body: Mapping[str, Any], *, chapter_id: str) -> str:
    document = "CHAPTER_ASSET"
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
    schema = body.get("schemaVersion")
    if schema not in {"split-prompt-bundle-v1", "split-prompt-bundle-v2"}:
        _fail(document, "schemaVersion")
    expected = {
        "schemaVersion",
        "splitPromptBundleRevision",
        "dialogue",
        "assessment",
        "finalDialogue",
        "compilerOptions",
    }
    if schema == "split-prompt-bundle-v2":
        expected.add("frameRevision")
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
            schema != "split-prompt-bundle-v2"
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
    for name in optional_dialogue:
        if name in dialogue and "{character_name}" not in _text(
            dialogue[name], document, f"dialogue.{name}"
        ):
            _fail(document, f"dialogue.{name}")
    compiler = _object(body["compilerOptions"], document, "compilerOptions")
    _exact(compiler, {"writerRegister", "assessorVocabulary"}, document, "compilerOptions")
    if compiler["writerRegister"] not in {"v1", "v2", "v3"} or compiler[
        "assessorVocabulary"
    ] not in {
        "v2",
        "v3",
    }:
        _fail(document, "compilerOptions")
    if not free_chat:
        expected_rules = {"v2": "relationship-rules-v1", "v3": "relationship-rules-v2"}[
            compiler["assessorVocabulary"]
        ]
        if body["assessment"]["relationshipRuleSetVersion"] != expected_rules:
            _fail(document, "assessment.relationshipRuleSetVersion")
    return (
        _text(body["frameRevision"], document, "frameRevision")
        if schema == "split-prompt-bundle-v2"
        else "split-frame-r5-v1"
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
    _exact(
        roles,
        {"dialogue", "assessment", "finalDialogue", "compilerOptions"},
        document,
        "promptRoles",
    )
    expected_roles = {
        "dialogue": bundle["dialogue"],
        "assessment": bundle["assessment"],
        "finalDialogue": bundle["finalDialogue"],
        "compilerOptions": bundle["compilerOptions"],
    }
    if roles != expected_roles:
        _fail(document, "promptRoles")
    frame = _object(body["promptFrame"], document, "promptFrame")
    parsed_frame_revision = validate_prompt_frame(frame)
    if parsed_frame_revision != frame_revision:
        _fail(document, "promptFrame.promptFrameRevision")
    configs = _object(body["modelConfigs"], document, "modelConfigs")
    _exact(configs, {"dialogue", "assessor", "final", "user_final"}, document, "modelConfigs")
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
    _exact(
        body,
        {
            "schemaVersion",
            "promptFrameRevision",
            "writer",
            "context",
            "assessment",
            "finalDialogue",
            "repair",
            "userFinalMessage",
        },
        document,
        "promptFrame",
    )
    schema = body["schemaVersion"]
    if schema not in {"prompt-frame-v1", "prompt-frame-v2"}:
        _fail(document, "promptFrame.schemaVersion")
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
    if schema == "prompt-frame-v2":
        writer_fields.add("openingTurnBlock")
        _fields(
            writer,
            writer_fields,
            {"currentHistoryStatusBlocks", "currentResponsePriority", "speechEdit"},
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
        "loopApplicationRules": (set(), set()),
        "dialogueOutputContract": ({"schema_version"}, {"schema_version"}),
        "normalTurnBlock": ({"character_name"}, {"character_name"}),
    }
    if schema == "prompt-frame-v2":
        templates["openingTurnBlock"] = ({"character_name"}, {"character_name"})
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
    _fields(context, {"pastToCurrentRules"}, {"characterContext"}, document, "promptFrame.context")
    _template(
        context["pastToCurrentRules"],
        set(),
        set(),
        document,
        "promptFrame.context.pastToCurrentRules",
    )
    # v2 characterContext is optional in the canonical parser.  If present, reject
    # structurally incomplete blocks rather than silently ignoring them.
    if "characterContext" in context:
        _validate_character_context(context["characterContext"])
    assessment = _object(body["assessment"], document, "promptFrame.assessment")
    _fields(
        assessment,
        {"archiveBoundary", "reasonAxisMatrixIntro", "currentTurnTail"},
        {"reasonSemantics"},
        document,
        "promptFrame.assessment",
    )
    for name in assessment:
        _template(assessment[name], set(), set(), document, f"promptFrame.assessment.{name}")
    if not assessment["reasonAxisMatrixIntro"].endswith("\n"):
        _fail(document, "promptFrame.assessment.reasonAxisMatrixIntro")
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
        block, required, {"speechLevelBlocks"}, document, "promptFrame.context.characterContext"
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
        _exact(
            levels,
            set(SPEECH_LEVELS),
            document,
            "promptFrame.context.characterContext.speechLevelBlocks",
        )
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
    "validate_chapter_asset",
    "validate_chapter_definition",
    "validate_generation_profile",
    "validate_persona_v5",
    "validate_quest_v4",
    "validate_relationship_profile",
    "validate_split_bundle",
]
