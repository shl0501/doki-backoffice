"""Self-contained full-tree validation for the legacy git authoring source."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.services.canonical_content import (
    CanonicalContentError,
    is_affinity_gated,
    pack_locale,
    validate_chapter_asset,
    validate_chapter_definition,
    validate_model_config,
    validate_persona_v5,
    validate_prompt_frame,
    validate_quest_v4,
    validate_relationship_profile,
    validate_split_bundle,
    without_locale,
)

_QUEST_SCHEMAS = {
    "character-quest-v1",
    "character-quest-v2",
    "character-quest-v3",
    "character-quest-v4",
}
_QUEST_ROOT = {
    "schemaVersion",
    "questRevision",
    "characterId",
    "display",
    "personaRevision",
    "chapters",
}
_QUEST_ROOT_V3 = _QUEST_ROOT | {"characterUid"}
_QUEST_ROOT_V4_REQUIRED = {
    "schemaVersion",
    "questRevision",
    "characterUid",
    "display",
    "personaRevision",
    "chapters",
}
_QUEST_ROOT_V4_OPTIONAL = {"characterSlug"}
_QUEST_BINDING_V1 = {"chapterId", "profileRevision"}
_QUEST_BINDING_V2 = _QUEST_BINDING_V1 | {"chapterRevision"}
_QUEST_BINDING_V3 = _QUEST_BINDING_V2 | {"chapterUid"}
_QUEST_BINDING_V4_REQUIRED = {"chapterUid", "chapterRevision", "profileRevision"}
_QUEST_BINDING_V4_OPTIONAL = {"chapterSlug"}
_LEGACY_PERSONA_V1 = {
    "personaId",
    "revision",
    "displayName",
    "identityAndBackground",
    "valuesAndPreferences",
    "voiceSpec",
    "relationshipExpressionPolicy",
    "reactionRules",
    "forbiddenShortcuts",
    "qualityScenarioIds",
}
_LEGACY_PERSONA_V2 = _LEGACY_PERSONA_V1 | {
    "profileDetails",
    "latentConflicts",
    "conversationDrivers",
}
_LEGACY_PERSONA_V3 = _LEGACY_PERSONA_V2 | {"speechLevelByStage"}
_LEGACY_PERSONA_V4 = (_LEGACY_PERSONA_V3 - {"relationshipExpressionPolicy"}) | {
    "relationshipExpressionCommon",
    "relationshipExpressionByStage",
    "reactionRulesByStage",
}
_REACTION_FIELDS = {
    "trigger",
    "appraisal",
    "impulse",
    "expression",
    "softeningConditions",
    "forbiddenShortcut",
}
_ACTIVITY_FIELDS = {
    "schemaVersion",
    "activityRevision",
    "activityId",
    "displayName",
    "aliases",
    "participationTerms",
    "invitationEndings",
}


@dataclass(frozen=True, slots=True)
class _Binding:
    chapter_revision: str | None
    profile_revision: str
    chapter_uid: UUID | None


@dataclass(frozen=True, slots=True)
class _Quest:
    revision: str
    persona_revision: str
    character_uid: UUID | None
    bindings: tuple[_Binding, ...]


@dataclass(frozen=True, slots=True)
class _Chapter:
    chapter_id: str
    bundle_revision: str
    entry_stage: str
    target_stage: str | None
    asset_revisions: tuple[str, ...]
    activity_revisions: tuple[str, ...]
    free_chat: bool


def validate_git_definition_tree(
    definitions: Mapping[tuple[str, str], Mapping[str, Any]],
) -> None:
    """Validate every definition and all historical cross-references before selection."""

    quests: list[_Quest] = []
    persona_metadata: dict[str, tuple[str, frozenset[str]]] = {}
    chapter_metadata: dict[str, _Chapter] = {}
    profile_bodies: dict[str, Mapping[str, Any]] = {}
    asset_bodies: dict[str, Mapping[str, Any]] = {}
    bundle_bodies: dict[str, Mapping[str, Any]] = {}
    activity_ids: dict[str, str] = {}
    prompt_frames: set[str] = set()
    model_configs: set[str] = set()

    for (kind, revision), raw_body in sorted(definitions.items()):
        try:
            # 언어 팩 파일은 원문에 저작 언어를 적는다. 토큰을 확인하고 떼어 낸 사본으로 본다.
            body = without_locale(raw_body, kind.upper())
            if kind == "persona":
                if body.get("schemaVersion") in {
                    "character-persona-v5",
                    "character-persona-v6",
                }:
                    persona_metadata[revision] = validate_persona_v5(body)
                else:
                    _validate_legacy_persona(body, revision)
            elif kind == "quest":
                quests.append(_parse_quest(body, revision))
            elif kind == "chapter_definition":
                chapter_metadata[revision] = _validate_chapter(body, revision)
            elif kind == "chapter_asset":
                chapter_id = _text(body.get("chapterId"), "chapterId")
                if validate_chapter_asset(body, chapter_id=chapter_id) != revision:
                    raise ValueError("chapterAssetId differs from revision")
                asset_bodies[revision] = body
            elif kind == "relationship_profile":
                _validate_standalone_profile(body, revision)
                profile_bodies[revision] = body
            elif kind == "split_prompt_bundle":
                free_chat = body.get("assessment") is None
                normalized_body = dict(body)
                # The source parser explicitly accepts this migration-only field
                # and discards it before compilation.
                normalized_body.pop("beatInstructions", None)
                validate_split_bundle(
                    normalized_body,
                    expected_revision=revision,
                    free_chat=free_chat,
                )
                dialogue = _mapping(normalized_body.get("dialogue"), "dialogue")
                turn_block = dialogue.get("turnBlock")
                opening_block = dialogue.get("openingBlock")
                if free_chat and (turn_block is None or opening_block is None):
                    raise ValueError(
                        f"FREE_CHAT bundle {revision} needs dialogue.turnBlock and openingBlock"
                    )
                if not free_chat and (turn_block is not None or opening_block is not None):
                    raise ValueError(
                        f"bundle {revision} turn block overrides are FREE_CHAT only"
                    )
                bundle_bodies[revision] = body
            elif kind == "model_config":
                validate_model_config(body)
                if body.get("configVersion") != revision:
                    raise ValueError("configVersion differs from revision")
                model_configs.add(revision)
            elif kind == "prompt_frame":
                if validate_prompt_frame(body) != revision:
                    raise ValueError("promptFrameRevision differs from revision")
                prompt_frames.add(revision)
            elif kind == "activity":
                activity_ids[revision] = _validate_activity(body, revision)
            else:
                raise ValueError(f"unsupported definition kind: {kind}")
        except (CanonicalContentError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{kind.upper()} {revision}: {exc}") from exc

    _validate_definition_references(
        chapter_metadata=chapter_metadata,
        asset_bodies=asset_bodies,
        bundle_bodies=bundle_bodies,
        model_configs=model_configs,
        prompt_frames=prompt_frames,
        activity_ids=activity_ids,
    )
    _validate_historical_quests(
        quests,
        definitions=definitions,
        persona_metadata=persona_metadata,
        chapter_metadata=chapter_metadata,
        profile_bodies=profile_bodies,
    )


def validate_active_git_packs(
    active_quests: tuple[tuple[str, Mapping[str, Any]], ...],
    definitions: Mapping[tuple[str, str], Mapping[str, Any]],
) -> None:
    """Enforce source-wide invariants across already validated ACTIVE Quest packs.

    `active_quests`는 (포인터 언어, 퀘스트 원문) 쌍이다. 캐릭터와 챕터 UID는 언어마다 한 번씩
    나올 수 있고, frame은 언어마다 하나다(chat-svc도 언어별 팩이 각자의 frame을 쓴다).
    """

    chapter_metadata = {
        revision: _validate_chapter(without_locale(body, "CHAPTER_DEFINITION"), revision)
        for (kind, revision), body in definitions.items()
        if kind == "chapter_definition"
    }
    bundle_bodies = {
        revision: body
        for (kind, revision), body in definitions.items()
        if kind == "split_prompt_bundle"
    }
    seen_characters: dict[tuple[UUID, str], str] = {}
    seen_chapters: dict[tuple[UUID, str], str] = {}
    chapter_owners: dict[UUID, UUID] = {}
    active_frames: dict[str, set[str]] = {}
    for locale, raw_body in active_quests:
        body = without_locale(raw_body, "QUEST")
        revision = _text(body.get("questRevision"), "questRevision")
        # 퀘스트가 적은 언어(없으면 한국어)가 포인터 언어와 같아야 한다. 한국어가 아닌 팩은
        # 퀘스트에 언어를 적어야 발행기가 그 언어의 목록을 고를 수 있다.
        if pack_locale(raw_body) != locale:
            raise ValueError(f"active quest {revision} declares a locale other than {locale}")
        quest = _parse_quest(body, revision)
        if body.get("schemaVersion") != "character-quest-v4" or quest.character_uid is None:
            raise ValueError("active quest must use character-quest-v4")
        display = _mapping(body.get("display"), "display")
        if type(display.get("order")) is not int:
            raise ValueError(f"active quest {revision} is missing display.order")
        previous_character = seen_characters.get((quest.character_uid, locale))
        if previous_character is not None:
            raise ValueError(
                f"duplicate characterUid {quest.character_uid} ({locale}) in "
                f"{previous_character} and {revision}"
            )
        seen_characters[quest.character_uid, locale] = revision

        chapters: list[_Chapter] = []
        for binding in quest.bindings:
            if binding.chapter_uid is None or binding.chapter_revision is None:
                raise ValueError(f"active quest {revision} has an incomplete chapter")
            previous_quest = seen_chapters.get((binding.chapter_uid, locale))
            if previous_quest is not None:
                raise ValueError(
                    f"duplicate chapterUid {binding.chapter_uid} ({locale}) in "
                    f"{previous_quest} and {revision}"
                )
            seen_chapters[binding.chapter_uid, locale] = revision
            owner = chapter_owners.setdefault(binding.chapter_uid, quest.character_uid)
            if owner != quest.character_uid:
                raise ValueError(
                    f"chapterUid {binding.chapter_uid} belongs to two characters across locales"
                )
            chapter = chapter_metadata[binding.chapter_revision]
            chapters.append(chapter)
            bundle = bundle_bodies[chapter.bundle_revision]
            active_frames.setdefault(locale, set()).add(
                bundle.get("frameRevision", "split-frame-r5-v1")
            )

        if not chapters:
            raise ValueError(f"active quest {revision} must bind at least one chapter")

    for locale, frames in sorted(active_frames.items()):
        if len(frames) > 1:
            raise ValueError(
                f"active {locale} quest packs must use one prompt frame; found={sorted(frames)}"
            )


def _historical_opening_audio_ref(value: str) -> str | None:
    try:
        if str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    # Match the runtime's read-only handling of retired opening object keys.
    if (
        value != value.strip()
        or "://" in value
        or value.startswith("/")
        or "\\" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
    ):
        raise CanonicalContentError("CHAPTER_DEFINITION", "opening.audioRef")
    return None


def _validate_chapter(body: Mapping[str, Any], revision: str) -> _Chapter:
    runtime = _mapping(body.get("runtime"), "runtime")
    normalized_body = dict(body)
    if isinstance(body.get("opening"), dict):
        opening = dict(body["opening"])
        if isinstance(opening.get("audioRef"), str):
            opening["audioRef"] = _historical_opening_audio_ref(opening["audioRef"])
        normalized_body["opening"] = opening
    normalized_runtime = dict(runtime)
    normalized_runtime.pop("beats", None)
    normalized_runtime.pop("turnLimit", None)
    normalized_body["runtime"] = normalized_runtime
    stage = _text(runtime.get("entryStage"), "runtime.entryStage")
    free_chat = runtime.get("mode", "CHAPTER") == "FREE_CHAT"
    chapter_id, bundle_revision, default_asset, backgrounds = validate_chapter_definition(
        normalized_body,
        expected_revision=revision,
        expected_stage=stage,
        free_chat=free_chat,
    )
    activity_revisions = tuple(
        sorted(
            {item for item in _activity_references(body) if isinstance(item, str) and item.strip()}
        )
    )
    return _Chapter(
        chapter_id=chapter_id,
        bundle_revision=bundle_revision,
        entry_stage=stage,
        target_stage=runtime.get("targetStage"),
        asset_revisions=tuple(sorted({default_asset, *backgrounds.values()})),
        activity_revisions=activity_revisions,
        free_chat=free_chat,
    )


def _validate_definition_references(
    *,
    chapter_metadata: Mapping[str, _Chapter],
    asset_bodies: Mapping[str, Mapping[str, Any]],
    bundle_bodies: Mapping[str, Mapping[str, Any]],
    model_configs: set[str],
    prompt_frames: set[str],
    activity_ids: Mapping[str, str],
) -> None:
    for revision, chapter in sorted(chapter_metadata.items()):
        for asset_revision in chapter.asset_revisions:
            asset = asset_bodies.get(asset_revision)
            if asset is None:
                raise ValueError(
                    f"CHAPTER_DEFINITION {revision}: unknown chapterAssetRevision {asset_revision}"
                )
            try:
                validate_chapter_asset(asset, chapter_id=chapter.chapter_id)
            except CanonicalContentError as exc:
                raise ValueError(
                    f"CHAPTER_DEFINITION {revision}: asset {asset_revision} ownership differs"
                ) from exc
        bundle = bundle_bodies.get(chapter.bundle_revision)
        if bundle is None:
            raise ValueError(
                f"CHAPTER_DEFINITION {revision}: unknown splitPromptBundleRevision "
                f"{chapter.bundle_revision}"
            )
        if (bundle.get("assessment") is None) != chapter.free_chat:
            raise ValueError(f"CHAPTER_DEFINITION {revision}: mode and bundle roles disagree")
        for activity_revision in chapter.activity_revisions:
            activity_id = activity_ids.get(activity_revision)
            if activity_id is None:
                raise ValueError(
                    f"CHAPTER_DEFINITION {revision}: unknown activityRevision {activity_revision}"
                )
            if not activity_revision.lower().startswith(activity_id.lower() + "-"):
                raise ValueError(f"CHAPTER_DEFINITION {revision}: activity revision/id differ")

    for revision, bundle in sorted(bundle_bodies.items()):
        frame_revision = bundle.get("frameRevision", "split-frame-r5-v1")
        if frame_revision not in prompt_frames:
            raise ValueError(
                f"SPLIT_PROMPT_BUNDLE {revision}: unknown frameRevision {frame_revision}"
            )
        # 추천 role은 bundle-v3의 선택 항목이다. 키가 없거나 null이면(v1/v2 legacy 포함)
        # 여기서 검사하지 않고, 객체로 저작된 경우에만 다른 role과 같은 방식으로
        # modelConfigRevision 참조를 닫는다.
        for role_name in ("dialogue", "assessment", "finalDialogue", "replySuggestions"):
            role = bundle.get(role_name)
            if role is None:
                continue
            model_revision = _mapping(role, role_name).get("modelConfigRevision")
            if model_revision not in model_configs:
                raise ValueError(
                    f"SPLIT_PROMPT_BUNDLE {revision}: unknown modelConfigRevision {model_revision}"
                )


def _validate_historical_quests(
    quests: list[_Quest],
    *,
    definitions: Mapping[tuple[str, str], Mapping[str, Any]],
    persona_metadata: Mapping[str, tuple[str, frozenset[str]]],
    chapter_metadata: Mapping[str, _Chapter],
    profile_bodies: Mapping[str, Mapping[str, Any]],
) -> None:
    owners: dict[UUID, tuple[UUID, str]] = {}
    for quest in quests:
        persona = persona_metadata.get(quest.persona_revision)
        if persona is None:
            raise ValueError(
                f"QUEST {quest.revision}: unknown or legacy personaRevision "
                f"{quest.persona_revision}"
            )
        persona_id, loop_ids = persona
        has_predecessor = False
        previous_target: str | None = None
        for binding in quest.bindings:
            profile = profile_bodies.get(binding.profile_revision)
            if profile is None:
                raise ValueError(
                    f"QUEST {quest.revision}: unknown profileRevision {binding.profile_revision}"
                )
            if binding.chapter_revision is None:
                continue
            chapter = chapter_metadata.get(binding.chapter_revision)
            if chapter is None:
                raise ValueError(
                    f"QUEST {quest.revision}: unknown chapterRevision {binding.chapter_revision}"
                )
            chapter_body = definitions["chapter_definition", binding.chapter_revision]
            stage = _mapping(chapter_body.get("runtime"), "runtime").get("entryStage")
            validate_relationship_profile(
                profile,
                expected_revision=binding.profile_revision,
                persona_id=persona_id,
                chapter_id=chapter.chapter_id,
                stage=_text(stage, "runtime.entryStage"),
                loop_ids=loop_ids,
                affinity_gated=is_affinity_gated(chapter_body),
            )
            if has_predecessor and previous_target != stage:
                raise ValueError(
                    f"QUEST {quest.revision}: stage chain breaks before {binding.chapter_revision}"
                )
            has_predecessor = True
            previous_target = chapter.target_stage
            if quest.character_uid is not None and binding.chapter_uid is not None:
                previous = owners.get(binding.chapter_uid)
                if previous is not None and previous[0] != quest.character_uid:
                    raise ValueError(
                        f"chapter owner changed: chapter={binding.chapter_uid} "
                        f"owner={quest.character_uid} revision={quest.revision}; "
                        f"previous_owner={previous[0]} previous_revision={previous[1]}"
                    )
                owners[binding.chapter_uid] = (quest.character_uid, quest.revision)


def _parse_quest(body: Mapping[str, Any], revision: str) -> _Quest:
    schema = body.get("schemaVersion")
    if schema not in _QUEST_SCHEMAS:
        raise ValueError(f"unsupported quest schema: {schema}")
    if schema == "character-quest-v4":
        validate_quest_v4(body)
        _fields(body, _QUEST_ROOT_V4_REQUIRED, _QUEST_ROOT_V4_OPTIONAL, "quest")
    else:
        expected = _QUEST_ROOT_V3 if schema == "character-quest-v3" else _QUEST_ROOT
        _exact(body, expected, "quest")
    if body.get("questRevision") != revision:
        raise ValueError("questRevision differs from revision")
    display = _mapping(body.get("display"), "display")
    _exact(display, {"name", "tagline", "order"}, "display")
    _text(display.get("name"), "display.name")
    _text(display.get("tagline"), "display.tagline")
    order = display.get("order")
    if order is not None and type(order) is not int:
        raise ValueError("display.order must be null or an integer")
    character_uid = (
        _uuid(body.get("characterUid"), "characterUid")
        if schema in {"character-quest-v3", "character-quest-v4"}
        else None
    )
    raw_bindings = body.get("chapters")
    if not isinstance(raw_bindings, list) or not raw_bindings:
        raise ValueError("chapters must be a non-empty list")
    bindings: list[_Binding] = []
    seen_uids: set[UUID] = set()
    seen_slugs: set[str] = set()
    for index, raw in enumerate(raw_bindings):
        item = _mapping(raw, f"chapters.{index}")
        if schema == "character-quest-v4":
            _fields(
                item,
                _QUEST_BINDING_V4_REQUIRED,
                _QUEST_BINDING_V4_OPTIONAL,
                f"chapters.{index}",
            )
        else:
            expected = {
                "character-quest-v1": _QUEST_BINDING_V1,
                "character-quest-v2": _QUEST_BINDING_V2,
                "character-quest-v3": _QUEST_BINDING_V3,
            }[schema]
            _exact(item, expected, f"chapters.{index}")
        chapter_revision = (
            _text(item.get("chapterRevision"), f"chapters.{index}.chapterRevision")
            if schema != "character-quest-v1"
            else None
        )
        chapter_uid = (
            _uuid(item.get("chapterUid"), f"chapters.{index}.chapterUid")
            if schema in {"character-quest-v3", "character-quest-v4"}
            else None
        )
        if chapter_uid is not None:
            if chapter_uid in seen_uids:
                raise ValueError("quest chapters repeat chapterUid")
            seen_uids.add(chapter_uid)
        if schema in {"character-quest-v1", "character-quest-v2"}:
            slug = _text(item.get("chapterId"), f"chapters.{index}.chapterId")
            if slug in seen_slugs:
                raise ValueError("quest chapters repeat chapterId")
            seen_slugs.add(slug)
        bindings.append(
            _Binding(
                chapter_revision,
                _text(item.get("profileRevision"), f"chapters.{index}.profileRevision"),
                chapter_uid,
            )
        )
    return _Quest(
        revision,
        _text(body.get("personaRevision"), "personaRevision"),
        character_uid,
        tuple(bindings),
    )


def _validate_standalone_profile(body: Mapping[str, Any], revision: str) -> None:
    enabled = body.get("enabledLoopRefs")
    if not isinstance(enabled, list) or not all(isinstance(item, str) for item in enabled):
        raise ValueError("enabledLoopRefs must be a list of strings")
    validate_relationship_profile(
        body,
        expected_revision=revision,
        persona_id=_text(body.get("personaId"), "personaId"),
        chapter_id=_text(body.get("chapterId"), "chapterId"),
        stage=_text(body.get("appliesToStage"), "appliesToStage"),
        loop_ids=frozenset(enabled),
    )


def _validate_legacy_persona(body: Mapping[str, Any], revision: str) -> None:
    actual = set(body)
    allowed = (
        _LEGACY_PERSONA_V1,
        _LEGACY_PERSONA_V2,
        _LEGACY_PERSONA_V3,
        _LEGACY_PERSONA_V4,
    )
    if actual not in allowed:
        raise ValueError("legacy persona fields differ")
    if body.get("revision") != revision:
        raise ValueError("persona revision differs from file revision")
    for name in ("personaId", "displayName", "identityAndBackground"):
        _text(body.get(name), name)
    for name in (
        "valuesAndPreferences",
        "voiceSpec",
        "forbiddenShortcuts",
        "qualityScenarioIds",
    ):
        _text_list(body.get(name), name)
    for name in ("profileDetails", "latentConflicts", "conversationDrivers"):
        if name in body:
            _text_list(body[name], name)
    if "speechLevelByStage" in body:
        speech_levels = _mapping(body["speechLevelByStage"], "speechLevelByStage")
        for stage, level in speech_levels.items():
            _text(stage, "speechLevelByStage key")
            if level not in {"POLITE_KOREAN", "CASUAL_KOREAN", "FLEXIBLE"}:
                raise ValueError("speechLevelByStage contains an unsupported level")
    if "relationshipExpressionPolicy" in body:
        _text_list(body["relationshipExpressionPolicy"], "relationshipExpressionPolicy")
    if "relationshipExpressionCommon" in body:
        _text_list(body["relationshipExpressionCommon"], "relationshipExpressionCommon")
        _validate_stage_text_map(
            body["relationshipExpressionByStage"],
            "relationshipExpressionByStage",
        )
        stage_rules = _mapping(body["reactionRulesByStage"], "reactionRulesByStage")
        for stage, stage_body in stage_rules.items():
            _text(stage, "reactionRulesByStage key")
            _validate_reaction_rules(stage_body, f"reactionRulesByStage.{stage}")
    rules = body.get("reactionRules")
    if not isinstance(rules, list) or not 3 <= len(rules) <= 5:
        raise ValueError("legacy persona requires 3 to 5 reaction rules")
    _validate_reaction_rules(rules, "reactionRules")


def _validate_reaction_rules(value: object, field: str) -> None:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list")
    for index, raw in enumerate(value):
        rule = _mapping(raw, f"{field}.{index}")
        _exact(rule, _REACTION_FIELDS, f"{field}.{index}")
        for name in _REACTION_FIELDS - {"softeningConditions"}:
            _text(rule.get(name), f"{field}.{index}.{name}")
        _text_list(rule.get("softeningConditions"), f"{field}.{index}.softeningConditions")


def _validate_stage_text_map(value: object, field: str) -> None:
    stage_map = _mapping(value, field)
    for stage, stage_body in stage_map.items():
        _text(stage, f"{field} key")
        _text_list(stage_body, f"{field}.{stage}")


def _validate_activity(body: Mapping[str, Any], revision: str) -> str:
    _exact(body, _ACTIVITY_FIELDS, "activity")
    if body.get("schemaVersion") != "activity-v1" or body.get("activityRevision") != revision:
        raise ValueError("activity schema/revision differs")
    activity_id = _text(body.get("activityId"), "activityId")
    _text(body.get("displayName"), "displayName")
    for name in ("aliases", "participationTerms", "invitationEndings"):
        values = _text_list(body.get(name), name)
        if not values or len(values) != len(set(values)):
            raise ValueError(f"{name} must be non-empty and unique")
    return activity_id


def _activity_references(value: object) -> tuple[object, ...]:
    found: list[object] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key in {"activityRevision", "prerequisiteActivityRevision"} and item is not None:
                found.append(item)
            found.extend(_activity_references(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_activity_references(item))
    return tuple(found)


def _mapping(value: object, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field} must be an object")
    return value


def _exact(value: Mapping[str, Any], expected: set[str], field: str) -> None:
    if set(value) != expected:
        raise ValueError(f"{field} fields differ")


def _fields(value: Mapping[str, Any], required: set[str], optional: set[str], field: str) -> None:
    actual = set(value)
    if not required <= actual or actual - required - optional:
        raise ValueError(f"{field} fields differ")


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be non-empty text")
    return value


def _text_list(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list")
    return tuple(_text(item, field) for item in value)


def _uuid(value: object, field: str) -> UUID:
    text = _text(value, field)
    parsed = UUID(text)
    if str(parsed) != text:
        raise ValueError(f"{field} must be a canonical UUID")
    return parsed


__all__ = ["validate_active_git_packs", "validate_git_definition_tree"]
