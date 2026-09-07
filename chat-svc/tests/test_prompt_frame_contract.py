from __future__ import annotations

import copy

import pytest

from app.services.canonical_content import (
    CanonicalContentError,
    validate_prompt_frame,
    validate_split_bundle,
)
from app.services.validation import ValidationService
from tests.test_pack_validation import (
    FakeLedgerClient,
    FakeRepository,
    document,
    prompt_frame_body,
    prompt_frame_v2_body,
    revision,
    revision_documents,
    split_bundle_body,
)


def speech_edit_body() -> dict[str, object]:
    return {
        "instruction": "초안의 의미를 유지하고 짧게 고른다",
        "targetSentenceCount": 2,
        "targetCharacters": 120,
        "maxSentenceCount": 4,
        "maxCharacters": 400,
    }


def extended_frame() -> dict:
    frame = prompt_frame_v2_body()
    frame["writer"]["currentHistoryStatusBlocks"] = {
        "EMPTY": "현재 이력이 없다",
        "PRESENT": "현재 이력을 따른다",
    }
    frame["writer"]["currentResponsePriority"] = "{character_name} / {character_voice}"
    return frame


def test_current_frame_writer_contract_is_accepted():
    frame = extended_frame()

    assert validate_prompt_frame(frame) == frame["promptFrameRevision"]


def test_writer_register_v3_is_accepted():
    bundle = split_bundle_body(1, free_chat=False)
    bundle["compilerOptions"]["writerRegister"] = "v3"

    assert validate_split_bundle(
        bundle,
        expected_revision=bundle["splitPromptBundleRevision"],
        free_chat=False,
    ) == bundle.get("frameRevision", "split-frame-r5-v1")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (
            "currentHistoryStatusBlocks",
            {"EMPTY": "현재 이력이 없다", "PRESENT": "현재 이력을 따른다"},
        ),
        ("currentResponsePriority", "{character_name}의 {character_voice}를 우선한다"),
        ("speechEdit", speech_edit_body()),
    ],
)
def test_v2_accepts_each_optional_writer_field_independently(field: str, value: object):
    frame = prompt_frame_v2_body()
    frame["writer"][field] = copy.deepcopy(value)

    assert validate_prompt_frame(frame) == frame["promptFrameRevision"]


def test_v2_still_accepts_optional_writer_fields_absent():
    frame = prompt_frame_v2_body()

    assert validate_prompt_frame(frame) == frame["promptFrameRevision"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (
            "currentHistoryStatusBlocks",
            {"EMPTY": "현재 이력이 없다", "PRESENT": "현재 이력을 따른다"},
        ),
        ("currentResponsePriority", "현재 응답을 우선한다"),
        ("speechEdit", speech_edit_body()),
    ],
)
def test_v1_still_rejects_v2_optional_writer_fields(field: str, value: object):
    frame = prompt_frame_body()
    frame["writer"][field] = copy.deepcopy(value)

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "blocks",
    [
        {"EMPTY": "현재 이력이 없다"},
        {"EMPTY": "현재 이력이 없다", "PRESENT": "현재 이력을 따른다", "UNKNOWN": "안 됨"},
    ],
    ids=("missing-status", "unknown-status"),
)
def test_history_status_blocks_require_exact_statuses(blocks: dict[str, str]):
    frame = prompt_frame_v2_body()
    frame["writer"]["currentHistoryStatusBlocks"] = blocks

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize("blocks", [None, [], "text"])
def test_history_status_blocks_must_be_an_object(blocks: object):
    frame = prompt_frame_v2_body()
    frame["writer"]["currentHistoryStatusBlocks"] = blocks

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize("status", ["EMPTY", "PRESENT"])
@pytest.mark.parametrize(
    "value",
    ["", "   ", None, 1, "{character_name}", "stray { brace"],
    ids=("empty", "blank", "null", "nontext", "placeholder", "stray-brace"),
)
def test_history_status_text_rejects_invalid_values(status: str, value: object):
    frame = prompt_frame_v2_body()
    frame["writer"]["currentHistoryStatusBlocks"] = {
        "EMPTY": "현재 이력이 없다",
        "PRESENT": "현재 이력을 따른다",
    }
    frame["writer"]["currentHistoryStatusBlocks"][status] = value

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "value",
    ["", "   ", None, 1, "{user_display_name}", "stray } brace"],
    ids=("empty", "blank", "null", "nontext", "forbidden-placeholder", "stray-brace"),
)
def test_current_response_priority_rejects_invalid_values(value: object):
    frame = prompt_frame_v2_body()
    frame["writer"]["currentResponsePriority"] = value

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


def test_v2_rejects_unknown_writer_fields():
    frame = prompt_frame_v2_body()
    frame["writer"]["unknownField"] = "알 수 없는 필드"

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


def test_speech_edit_instruction_allows_plain_braces():
    frame = prompt_frame_v2_body()
    policy = speech_edit_body()
    policy["instruction"] = "{draft}를 보고 {원문}의 뜻을 유지한다"
    frame["writer"]["speechEdit"] = policy

    assert validate_prompt_frame(frame) == frame["promptFrameRevision"]


@pytest.mark.parametrize("policy", [None, [], "text"])
def test_speech_edit_must_be_an_object(policy: object):
    frame = prompt_frame_v2_body()
    frame["writer"]["speechEdit"] = policy

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "policy",
    [
        {key: value for key, value in speech_edit_body().items() if key != "instruction"},
        speech_edit_body() | {"unknown": 1},
    ],
    ids=("missing-key", "unknown-key"),
)
def test_speech_edit_requires_exact_fields(policy: dict[str, object]):
    frame = prompt_frame_v2_body()
    frame["writer"]["speechEdit"] = policy

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize("instruction", [None, 1, "", "   "])
def test_speech_edit_instruction_must_be_nonempty_text(instruction: object):
    frame = prompt_frame_v2_body()
    policy = speech_edit_body()
    policy["instruction"] = instruction
    frame["writer"]["speechEdit"] = policy

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "field",
    ["targetSentenceCount", "targetCharacters", "maxSentenceCount", "maxCharacters"],
)
@pytest.mark.parametrize("value", [None, True, 1.5, "1"])
def test_speech_edit_counts_must_be_plain_integers(field: str, value: object):
    frame = prompt_frame_v2_body()
    policy = speech_edit_body()
    policy[field] = value
    frame["writer"]["speechEdit"] = policy

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "field",
    ["targetSentenceCount", "targetCharacters", "maxSentenceCount", "maxCharacters"],
)
@pytest.mark.parametrize("value", [0, -1])
def test_speech_edit_counts_must_be_positive(field: str, value: int):
    frame = prompt_frame_v2_body()
    policy = speech_edit_body()
    policy[field] = value
    frame["writer"]["speechEdit"] = policy

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "updates",
    [
        {"targetSentenceCount": 4, "maxSentenceCount": 3},
        {"targetCharacters": 121, "maxCharacters": 120},
        {"maxSentenceCount": 5},
        {"maxCharacters": 401},
    ],
    ids=(
        "sentence-target-over-max",
        "character-target-over-max",
        "sentence-ceiling",
        "character-ceiling",
    ),
)
def test_speech_edit_rejects_invalid_relations_and_ceilings(updates: dict[str, int]):
    frame = prompt_frame_v2_body()
    policy = speech_edit_body()
    policy.update(updates)
    frame["writer"]["speechEdit"] = policy

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.asyncio
async def test_validation_service_accepts_current_writer_contract_and_v3_register():
    current_frame = extended_frame()
    current_frame["promptFrameRevision"] = "frame-r1"
    docs = []
    for item in revision_documents():
        body = copy.deepcopy(item.body)
        if item.key.document_type == "SPLIT_PROMPT_BUNDLE":
            body["compilerOptions"]["writerRegister"] = "v3"
        elif item.key.document_type == "GENERATION_PROFILE":
            body["promptRoles"]["compilerOptions"]["writerRegister"] = "v3"
            body["promptFrame"] = copy.deepcopy(current_frame)
        docs.append(document(item.key.document_type, item.key.document_key, body))
    repository = FakeRepository(revision(documents=tuple(docs)))

    report = await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")

    assert report.character_uid is not None
    assert repository.saved is not None
    assert repository.saved[1] == "VALIDATED"
