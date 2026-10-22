"""Authoring-side contract for the optional ``replySuggestions`` role.

split-prompt-bundle-v3 may carry a recommendation role, prompt-frame-v3 may carry the
matching frame block, and GENERATION_PROFILE must pin the authored revision.  The two
schemas disagree on one point on purpose: the bundle role accepts an explicit ``null``
(no recommendation for this chapter) while the frame block rejects ``null`` (absent or
an object).  These tests mirror the CHAT parser so the authoring gate accepts exactly
what the runtime accepts.
"""

from __future__ import annotations

import copy

import pytest

from app.domain.authoring import DocumentKey
from app.services.canonical_content import (
    CanonicalContentError,
    validate_chapter_definition,
    validate_generation_profile,
    validate_prompt_frame,
    validate_split_bundle,
)
from tests.test_pack_validation import (
    CHAPTER_UIDS,
    model_config,
    prompt_frame_body,
    prompt_frame_v2_body,
    revision_documents,
    split_bundle_body,
)

_ABSENT = object()
REPLY_MODEL_REVISION = "model-reply-suggester-r1"
REPLY_FRAME_REVISION = "split-frame-r5-v32"
AFFINITY_CATEGORIES = ("INTEREST", "CARE", "CHARM", "SINCERITY", "CERTAINTY")


def reply_role() -> dict:
    return {
        "promptVersion": "reply-suggestions-1-v1",
        "responseSchemaVersion": "reply-suggestions-v1",
        "modelConfigRevision": REPLY_MODEL_REVISION,
        "contract": "추천 답변 계약",
    }


def reply_frame_block() -> dict:
    return {
        "instruction": "사용자가 그대로 보낼 수 있는 답변 후보를 만든다",
        "inputPolicyVersion": "reply-suggestion-input-policy-v1",
    }


def frame_v3(*, reply: object = _ABSENT, revision: str = REPLY_FRAME_REVISION) -> dict:
    frame = prompt_frame_v2_body()
    frame["schemaVersion"] = "prompt-frame-v3"
    frame["promptFrameRevision"] = revision
    if reply is not _ABSENT:
        frame["replySuggestions"] = copy.deepcopy(reply)
    return frame


def bundle_v3(*, index: int = 1, free_chat: bool = False, reply: object = _ABSENT) -> dict:
    bundle = split_bundle_body(index, free_chat=free_chat)
    bundle["schemaVersion"] = "split-prompt-bundle-v3"
    bundle["frameRevision"] = REPLY_FRAME_REVISION
    if reply is not _ABSENT:
        bundle["replySuggestions"] = copy.deepcopy(reply)
    return bundle


def profile_v3(
    *,
    free_chat: bool = False,
    reply_role_present: bool = True,
    reply_block_present: bool = True,
    reply_config_present: bool = True,
    reply_pin_matches: bool = True,
) -> tuple[dict, dict]:
    bundle = bundle_v3(
        free_chat=free_chat,
        reply=reply_role() if reply_role_present else _ABSENT,
    )
    frame = frame_v3(reply=reply_frame_block() if reply_block_present else _ABSENT)
    roles = {
        "dialogue": bundle["dialogue"],
        "assessment": bundle["assessment"],
        "finalDialogue": bundle["finalDialogue"],
        "compilerOptions": bundle["compilerOptions"],
    }
    if reply_role_present:
        roles["replySuggestions"] = bundle["replySuggestions"]
    configs = {
        "dialogue": model_config("model-dialogue-r1"),
        "assessor": model_config("model-assessor-r1"),
        "final": model_config("model-final-r1"),
        "user_final": model_config("model-user-final-r1"),
    }
    if reply_config_present:
        configs["reply_suggester"] = model_config(
            REPLY_MODEL_REVISION if reply_pin_matches else "model-reply-other-r1"
        )
    return bundle, {
        "promptFrame": frame,
        "promptRoles": roles,
        "modelConfigs": configs,
    }


def validate_profile(bundle: dict, profile: dict, *, free_chat: bool = False) -> str:
    return validate_generation_profile(
        profile,
        bundle=bundle,
        frame_revision=bundle["frameRevision"],
        free_chat=free_chat,
    )


# --------------------------------------------------------------------------- frame v3


def test_frame_v3_accepts_an_absent_reply_block():
    frame = frame_v3(reply=_ABSENT)
    assert "replySuggestions" not in frame

    assert validate_prompt_frame(frame) == REPLY_FRAME_REVISION


def test_frame_v3_accepts_a_wellformed_reply_block():
    assert validate_prompt_frame(frame_v3(reply=reply_frame_block())) == REPLY_FRAME_REVISION


def test_frame_v3_rejects_an_explicit_null_reply_block():
    frame = frame_v3(reply=None)

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize("block", [[], "text", 1, True], ids=("list", "text", "int", "bool"))
def test_frame_v3_reply_block_must_be_an_object(block: object):
    frame = frame_v3(reply=block)

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "block",
    [
        {key: value for key, value in reply_frame_block().items() if key != "inputPolicyVersion"},
        {key: value for key, value in reply_frame_block().items() if key != "instruction"},
        reply_frame_block() | {"unknownField": "알 수 없는 필드"},
    ],
    ids=("missing-input-policy", "missing-instruction", "unknown-field"),
)
def test_frame_v3_reply_block_requires_exact_fields(block: dict):
    frame = frame_v3(reply=block)

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize("field", ["instruction", "inputPolicyVersion"])
@pytest.mark.parametrize("value", [None, 1, "", "   "], ids=("null", "int", "empty", "blank"))
def test_frame_v3_reply_block_text_must_be_nonempty(field: str, value: object):
    block = reply_frame_block()
    block[field] = value
    frame = frame_v3(reply=block)

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize("field", ["instruction", "inputPolicyVersion"])
@pytest.mark.parametrize(
    "value",
    ["{character_name}을 참고한다", "stray } brace", "stray { brace"],
    ids=("unknown-placeholder", "stray-close", "stray-open"),
)
def test_frame_v3_reply_block_text_rejects_placeholders(field: str, value: str):
    # The CHAT placeholder table has no entry for these two paths, so every brace is
    # an unknown placeholder rather than a substitution site.
    block = reply_frame_block()
    block[field] = value
    frame = frame_v3(reply=block)

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "frame",
    [prompt_frame_body(), prompt_frame_v2_body()],
    ids=("v1", "v2"),
)
def test_v1_and_v2_frames_reject_the_reply_block(frame: dict):
    frame["replySuggestions"] = reply_frame_block()

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


def test_frame_v3_still_enforces_the_v2_writer_contract():
    frame = frame_v3(reply=reply_frame_block())
    frame["writer"].pop("openingTurnBlock")

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


# ------------------------------------------------------------------------- bundle v3


def test_bundle_v3_returns_the_authored_frame_revision():
    bundle = bundle_v3(reply=reply_role())

    assert validate_split_bundle(
        bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=False
    ) == REPLY_FRAME_REVISION


@pytest.mark.parametrize("reply", [None, _ABSENT], ids=("explicit-null", "absent"))
def test_bundle_v3_treats_a_missing_reply_role_as_no_recommendation(reply: object):
    bundle = bundle_v3(free_chat=True, reply=reply)

    assert validate_split_bundle(
        bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=True
    ) == REPLY_FRAME_REVISION


def test_bundle_v3_free_chat_keeps_null_roles_and_the_reply_role_independent():
    bundle = bundle_v3(free_chat=True, reply=reply_role())

    assert bundle["assessment"] is None and bundle["finalDialogue"] is None
    assert validate_split_bundle(
        bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=True
    ) == REPLY_FRAME_REVISION


def test_bundle_v3_requires_the_frame_revision():
    bundle = bundle_v3(reply=reply_role())
    bundle.pop("frameRevision")

    with pytest.raises(CanonicalContentError):
        validate_split_bundle(
            bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=False
        )


def test_bundle_v3_rejects_a_foreign_response_schema_version():
    bundle = bundle_v3(reply=reply_role() | {"responseSchemaVersion": "dialogue-response-v1"})

    with pytest.raises(CanonicalContentError):
        validate_split_bundle(
            bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=False
        )


@pytest.mark.parametrize(
    "reply",
    [
        reply_role() | {"unknownField": "알 수 없는 필드"},
        {key: value for key, value in reply_role().items() if key != "contract"},
        "text",
    ],
    ids=("unknown-field", "missing-field", "non-object"),
)
def test_bundle_v3_reply_role_requires_exact_fields(reply: object):
    bundle = bundle_v3(reply=reply)

    with pytest.raises(CanonicalContentError):
        validate_split_bundle(
            bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=False
        )


def test_bundle_v2_rejects_the_reply_role():
    bundle = bundle_v3(reply=reply_role())
    bundle["schemaVersion"] = "split-prompt-bundle-v2"

    with pytest.raises(CanonicalContentError):
        validate_split_bundle(
            bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=False
        )


def test_bundle_v1_still_compiles_the_legacy_implicit_frame():
    bundle = split_bundle_body(1, free_chat=False)
    bundle.pop("frameRevision")
    bundle["schemaVersion"] = "split-prompt-bundle-v1"

    assert validate_split_bundle(
        bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=False
    ) == "split-frame-r5-v1"


@pytest.mark.parametrize(
    ("vocabulary", "rule_set"),
    [
        ("v2", "relationship-rules-v1"),
        ("v3", "relationship-rules-v2"),
        ("v4", "relationship-rules-v3"),
        ("v5", "relationship-rules-v3"),
    ],
)
def test_bundle_v3_pairs_the_authoring_vocabulary_with_its_rule_set(
    vocabulary: str, rule_set: str
):
    bundle = bundle_v3(reply=reply_role())
    bundle["compilerOptions"] = {"writerRegister": "v3", "assessorVocabulary": vocabulary}
    bundle["assessment"]["relationshipRuleSetVersion"] = rule_set

    assert validate_split_bundle(
        bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=False
    ) == REPLY_FRAME_REVISION


@pytest.mark.parametrize(
    ("vocabulary", "rule_set"),
    [
        ("v4", "relationship-rules-v2"),
        ("v5", "relationship-rules-v2"),
        ("v6", "relationship-rules-v3"),
    ],
)
def test_bundle_v3_rejects_a_mismatched_or_unknown_vocabulary_pair(
    vocabulary: str, rule_set: str
):
    bundle = bundle_v3(reply=reply_role())
    bundle["compilerOptions"] = {"writerRegister": "v3", "assessorVocabulary": vocabulary}
    bundle["assessment"]["relationshipRuleSetVersion"] = rule_set

    with pytest.raises(CanonicalContentError):
        validate_split_bundle(
            bundle, expected_revision=bundle["splitPromptBundleRevision"], free_chat=False
        )


# ---------------------------------------------------------------- generation profile


def test_generation_profile_pins_the_authored_reply_model_revision():
    bundle, profile = profile_v3()

    assert profile["modelConfigs"]["reply_suggester"]["configVersion"] == REPLY_MODEL_REVISION
    assert validate_profile(bundle, profile) == REPLY_FRAME_REVISION


def test_generation_profile_accepts_a_free_chat_pack_with_the_reply_role_alone():
    bundle, profile = profile_v3(free_chat=True)

    assert profile["promptRoles"]["assessment"] is None
    assert profile["promptRoles"]["finalDialogue"] is None
    assert validate_profile(bundle, profile, free_chat=True) == REPLY_FRAME_REVISION


def test_generation_profile_rejects_a_reply_role_without_its_model_config():
    bundle, profile = profile_v3(reply_config_present=False)

    with pytest.raises(CanonicalContentError):
        validate_profile(bundle, profile)


def test_generation_profile_rejects_a_reply_model_config_without_its_role():
    bundle, profile = profile_v3(reply_role_present=False, reply_block_present=False)

    with pytest.raises(CanonicalContentError):
        validate_profile(bundle, profile)


def test_generation_profile_rejects_a_reply_model_pin_that_differs_from_the_role():
    bundle, profile = profile_v3(reply_pin_matches=False)

    with pytest.raises(CanonicalContentError):
        validate_profile(bundle, profile)


def test_generation_profile_rejects_an_unpinned_reply_role_in_prompt_roles():
    bundle, profile = profile_v3(reply_role_present=False, reply_block_present=False)
    profile["promptRoles"]["replySuggestions"] = reply_role()
    profile["modelConfigs"]["reply_suggester"] = model_config(REPLY_MODEL_REVISION)

    with pytest.raises(CanonicalContentError):
        validate_profile(bundle, profile)


def test_generation_profile_rejects_a_reply_role_without_a_frame_block():
    bundle, profile = profile_v3(reply_block_present=False)

    with pytest.raises(CanonicalContentError):
        validate_profile(bundle, profile)


# ------------------------------------------------- chapter definition compatibility


def chapter_body() -> dict:
    body = next(
        item.body
        for item in revision_documents()
        if item.key == DocumentKey("CHAPTER_DEFINITION", str(CHAPTER_UIDS[0]))
    )
    return copy.deepcopy(body)


def validate_chapter(body: dict) -> None:
    validate_chapter_definition(
        body,
        expected_revision=body["chapterRevision"],
        expected_stage=body["runtime"]["entryStage"],
        free_chat=False,
    )


@pytest.mark.parametrize(
    "opening",
    [
        {"text": "첫 인사예요"},
        {"text": "첫 인사예요", "audioRef": None},
        {"text": "첫 인사예요", "audioRef": "d9c24e85-e626-4623-a812-3b378e30f99a"},
        {"text": "첫 인사예요", "openingAssetId": "opening-asset-r1"},
    ],
    ids=("canonical-text-only", "null-audio-ref", "uuid-audio-ref", "retired-opening-asset-id"),
)
def test_opening_accepts_the_canonical_key_and_one_retired_key(opening: dict):
    body = chapter_body()
    body["opening"] = opening

    validate_chapter(body)


@pytest.mark.parametrize(
    "opening",
    [
        {},
        {"audioRef": None},
        {"text": "첫 인사예요", "audioRef": None, "openingAssetId": "opening-asset-r1"},
        {"text": "첫 인사예요", "unknown": "필드"},
        {"text": "첫 인사예요", "audioRef": "not-a-uuid"},
        {"text": "   "},
    ],
    ids=(
        "missing-text",
        "audio-ref-only",
        "two-retired-keys",
        "unknown-key",
        "malformed-audio-ref",
        "blank-text",
    ),
)
def test_opening_rejects_incomplete_or_conflicting_shapes(opening: dict):
    body = chapter_body()
    body["opening"] = opening

    with pytest.raises(CanonicalContentError):
        validate_chapter(body)


def test_initial_state_accepts_an_empty_object_after_the_axes_were_dropped():
    body = chapter_body()
    body["runtime"]["initialState"] = {}

    validate_chapter(body)


@pytest.mark.parametrize(
    "state",
    [
        None,
        {"familiarity": 0},
        {"familiarity": 0, "trust": 0, "comfort": 0},
        {
            "familiarity": 0,
            "trust": 0,
            "comfort": 0,
            "attraction": 0,
            "extra": 0,
        },
        {"familiarity": -1, "trust": 0, "comfort": 0, "attraction": 0},
        {"familiarity": 0.5, "trust": 0, "comfort": 0, "attraction": 0},
    ],
    ids=("null", "one-axis", "three-axes", "unknown-axis", "negative", "float"),
)
def test_initial_state_rejects_partial_or_malformed_legacy_axes(state: object):
    body = chapter_body()
    body["runtime"]["initialState"] = state

    with pytest.raises(CanonicalContentError):
        validate_chapter(body)


def affinity_block() -> dict:
    return {
        "target": 55,
        "categoryWeights": dict.fromkeys(AFFINITY_CATEGORIES, 10_000),
        "rulesVersion": "affinity-rules-v1",
    }


@pytest.mark.parametrize("rules_version", ["affinity-rules-v1", "affinity-rules-v2"])
def test_affinity_gate_accepts_the_authored_score_table(rules_version: str):
    # v2는 chat-svc #28(JEV 공략도)의 규칙이다. 표 구조와 범위는 v1과 같다.
    body = chapter_body()
    body["runtime"]["gate"]["affinity"] = affinity_block() | {"rulesVersion": rules_version}

    validate_chapter(body)


def test_affinity_gate_rejects_coexistence_with_a_required_reason_code():
    body = chapter_body()
    body["runtime"]["gate"]["requiredReasonCode"] = "SINCERE_LISTENING"
    body["runtime"]["gate"]["affinity"] = affinity_block()

    with pytest.raises(CanonicalContentError):
        validate_chapter(body)


@pytest.mark.parametrize(
    "updates",
    [
        {"target": 0},
        {"target": 101},
        {"target": "55"},
        {"target": True},
        {"rulesVersion": "affinity-rules-v3"},
        {"unknownField": 1},
    ],
    ids=(
        "target-low",
        "target-high",
        "target-text",
        "target-bool",
        "unknown-rules",
        "unknown-field",
    ),
)
def test_affinity_gate_rejects_out_of_range_or_unknown_fields(updates: dict):
    block = affinity_block() | updates
    body = chapter_body()
    body["runtime"]["gate"]["affinity"] = block

    with pytest.raises(CanonicalContentError):
        validate_chapter(body)


@pytest.mark.parametrize(
    "weights",
    [
        {name: 10_000 for name in AFFINITY_CATEGORIES if name != "CHARM"},
        dict.fromkeys(AFFINITY_CATEGORIES, 10_000) | {"UNKNOWN": 10_000},
        dict.fromkeys(AFFINITY_CATEGORIES, 4_999),
        dict.fromkeys(AFFINITY_CATEGORIES, 15_001),
        dict.fromkeys(AFFINITY_CATEGORIES, "10000"),
    ],
    ids=("missing-category", "unknown-category", "weight-low", "weight-high", "weight-text"),
)
def test_affinity_gate_rejects_incomplete_or_out_of_range_category_weights(weights: dict):
    body = chapter_body()
    body["runtime"]["gate"]["affinity"] = affinity_block() | {"categoryWeights": weights}

    with pytest.raises(CanonicalContentError):
        validate_chapter(body)


@pytest.mark.parametrize("value", [None, [], "affinity"], ids=("null", "list", "text"))
def test_affinity_gate_must_be_an_object(value: object):
    body = chapter_body()
    body["runtime"]["gate"]["affinity"] = value

    with pytest.raises(CanonicalContentError):
        validate_chapter(body)


# --------------------------------------------- optional frame blocks carried by v3


def test_frame_accepts_an_archived_dialogue_reference_template():
    frame = prompt_frame_v2_body()
    frame["context"]["archivedDialogueReference"] = "지난 대화:\n{archive_json}\n"

    assert validate_prompt_frame(frame) == frame["promptFrameRevision"]


@pytest.mark.parametrize(
    "template",
    ["지난 대화를 참고한다", "지난 대화: {archive_json} {unknown}", "stray } brace {archive_json}"],
    ids=("missing-placeholder", "unknown-placeholder", "stray-brace"),
)
def test_frame_rejects_a_malformed_archived_dialogue_reference(template: str):
    frame = prompt_frame_v2_body()
    frame["context"]["archivedDialogueReference"] = template

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


def test_frame_accepts_reason_code_list_intro_and_scene_context_intro():
    frame = prompt_frame_v2_body()
    frame["assessment"]["contextMode"] = "scene"
    frame["assessment"]["sceneContextIntro"] = "장면 사실만 준다\n"
    frame["assessment"]["reasonCodeListIntro"] = "사유 코드:\n"

    assert validate_prompt_frame(frame) == frame["promptFrameRevision"]


def test_frame_rejects_a_reason_code_list_intro_without_a_trailing_newline():
    frame = prompt_frame_v2_body()
    frame["assessment"]["reasonCodeListIntro"] = "사유 코드:"

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize("mode", ["character", "scene"])
def test_frame_accepts_known_assessment_context_modes(mode: str):
    frame = prompt_frame_v2_body()
    frame["assessment"]["contextMode"] = mode

    assert validate_prompt_frame(frame) == frame["promptFrameRevision"]


@pytest.mark.parametrize("mode", ["unknown", "CHARACTER", "", None])
def test_frame_rejects_unknown_assessment_context_modes(mode: object):
    frame = prompt_frame_v2_body()
    frame["assessment"]["contextMode"] = mode

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)
