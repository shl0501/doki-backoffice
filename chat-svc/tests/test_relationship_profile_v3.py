"""관계 설정 v3와 지금 마음 frame을 chat-svc와 같은 규칙으로 받는지 본다.

chat-svc(2026-09-25)는 챕터마다 고정돼 있던 공개·애정 한도를 걷어내고, 공략도에 따라 움직이는
"지금 마음" 한 문장을 매 턴 사용자 마지막 말 바로 앞에 싣는다. 관계 설정은
`chapter-relationship-profile-v3`가 되고, frame은 `writer.moodTurnBlock`을 가지며 대화에서
반응 고리를 쓰지 않으면 `writer.loopApplicationRules`를 null로 둔다. 새 자산의 말투 값은
`_KOREAN` 접미가 없는 `POLITE`·`CASUAL`이다.

chat-svc는 frame과 관계 설정의 세대가 어긋나면 발행은 통과시키고 대사를 만들 때마다 실패한다.
백오피스는 한 캐릭터 묶음을 검증할 때 그 짝을 미리 막는다.
"""

from __future__ import annotations

import copy

import pytest

from app.domain.authoring import DocumentKey
from app.services.canonical_content import (
    CanonicalContentError,
    validate_profile_frame_pairing,
    validate_prompt_frame,
    validate_relationship_profile,
)
from app.services.revisions import CharacterPackInvalid
from app.services.validation import ValidationService
from tests.test_pack_validation import (
    CHAPTER_UIDS,
    FakeLedgerClient,
    FakeRepository,
    document,
    prompt_frame_body,
    prompt_frame_v2_body,
    revision,
    revision_documents,
)

FULL_STEPS = ("down", "start", "middle", "top")
FREE_CHAT_UID = str(CHAPTER_UIDS[3])
AFFINITY_CATEGORIES = ("INTEREST", "CARE", "CHARM", "SINCERITY", "CERTAINTY")


def mood_frame() -> dict:
    """chat-svc split-frame-r5-v39와 같은 모양: 지금 마음 블록, 반응 고리 없음, 새 말투 키."""

    frame = prompt_frame_v2_body(speech_level_blocks=True)
    frame["promptFrameRevision"] = "frame-r1"
    frame["writer"]["loopApplicationRules"] = None
    frame["writer"]["moodTurnBlock"] = (
        "[지금 마음]\n{current_mood}\n\n[길이]\n3문장을 넘기지 않는다."
    )
    context = frame["context"]["characterContext"]
    context["speechLevelBlocks"] = {
        name: "{character_name}: {addressee_stance}" for name in ("POLITE", "FLEXIBLE", "CASUAL")
    }
    context["relationshipProfile"] = (
        "profile={profile_id}; speech={speech_level_block}; why_here={presence_reason}"
    )
    return frame


def to_v3(profile: dict, *, steps: tuple[str, ...] = FULL_STEPS) -> dict:
    body = copy.deepcopy(profile)
    del body["disclosureCeiling"], body["affectionExpressionCeiling"]
    body["schemaVersion"] = "chapter-relationship-profile-v3"
    body["speechLevel"] = "POLITE"
    body |= {
        "sceneWant": "나리는 이 사람이 어떤 사람인지 알고 싶다.",
        "presenceReason": "나리는 오늘 약속이 비어 이 카페에 들렀다.",
        "speakingWay": "나리는 말이 짧고, 좋아하는 이야기에서만 조금 길어진다.",
        "moodRange": {step: f"지금 나리는 {step} 단계 마음이다." for step in steps},
        "trustedStory": None,
    }
    return body


def affinity_block() -> dict:
    return {
        "target": 50,
        "categoryWeights": dict.fromkeys(AFFINITY_CATEGORIES, 10_000),
        "rulesVersion": "affinity-rules-v1",
    }


def pack(
    *,
    v3: bool = True,
    frame: dict | None = None,
    affinity_gate: bool = True,
    gated_steps: tuple[str, ...] = FULL_STEPS,
) -> tuple:
    """v3 관계 설정과 지금 마음 frame으로 바꾼 4챕터 묶음. 자유 통화는 start 한 단계다."""

    frame = mood_frame() if frame is None else frame
    documents = []
    for item in revision_documents():
        body = copy.deepcopy(item.body)
        kind, key = item.key.document_type, item.key.document_key
        if kind == "RELATIONSHIP_PROFILE" and v3:
            body = to_v3(body, steps=("start",) if key == FREE_CHAT_UID else gated_steps)
        elif kind == "GENERATION_PROFILE":
            body["promptFrame"] = copy.deepcopy(frame)
        elif kind == "CHAPTER_DEFINITION" and affinity_gate and body["runtime"]["gate"]:
            body["runtime"]["gate"]["affinity"] = affinity_block()
        documents.append(document(kind, key, body))
    return tuple(documents)


async def validate(documents: tuple) -> FakeRepository:
    repository = FakeRepository(revision(documents=documents))
    await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")
    return repository


async def rejected_finding(documents: tuple) -> dict:
    repository = FakeRepository(revision(documents=documents))
    with pytest.raises(CharacterPackInvalid):
        await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")
    assert repository.saved is not None and repository.saved[1] == "INVALID"
    return repository.saved[2]["findings"][0]


def gated_profile() -> dict:
    item = next(
        item
        for item in revision_documents()
        if item.key == DocumentKey("RELATIONSHIP_PROFILE", str(CHAPTER_UIDS[0]))
    )
    return to_v3(item.body)


def validate_profile(body: dict, *, affinity_gated: bool = True) -> None:
    validate_relationship_profile(
        body,
        expected_revision="profile-1-r1",
        persona_id="persona-nari",
        chapter_id="chapter-1",
        stage="STRANGER",
        loop_ids=frozenset({"loop-caution"}),
        affinity_gated=affinity_gated,
    )


@pytest.mark.asyncio
async def test_v3_pack_with_the_mood_frame_validates():
    repository = await validate(pack())

    assert repository.saved is not None and repository.saved[1] == "VALIDATED"


@pytest.mark.asyncio
async def test_affinity_gated_chapter_needs_all_four_mood_steps():
    finding = await rejected_finding(pack(gated_steps=("start",)))

    assert finding == {
        "code": "CANONICAL_SCHEMA_INVALID",
        "document": "RELATIONSHIP_PROFILE",
        "field": "moodRange",
    }


@pytest.mark.asyncio
async def test_chapter_without_an_affinity_gate_may_carry_start_only():
    """chat-svc는 `runtime.gate.affinity`가 있을 때만 네 단계를 요구한다."""

    repository = await validate(pack(affinity_gate=False, gated_steps=("start",)))

    assert repository.saved is not None and repository.saved[1] == "VALIDATED"


@pytest.mark.asyncio
async def test_v3_profile_with_a_frame_lacking_the_mood_block_is_rejected():
    frame = mood_frame()
    del frame["writer"]["moodTurnBlock"]

    finding = await rejected_finding(pack(frame=frame))

    assert finding == {
        "code": "FRAME_GENERATION_MISMATCH",
        "document": "GENERATION_PROFILE",
        "field": "promptFrame.writer.moodTurnBlock",
    }


@pytest.mark.asyncio
async def test_v2_profile_with_the_mood_frame_is_rejected():
    finding = await rejected_finding(pack(v3=False))

    assert finding["code"] == "FRAME_GENERATION_MISMATCH"
    assert finding["field"] == "promptFrame.writer.moodTurnBlock"


@pytest.mark.asyncio
async def test_v3_profile_cannot_fill_a_fixed_ceiling_placeholder():
    frame = mood_frame()
    frame["context"]["characterContext"]["relationshipProfile"] = (
        "profile={profile_id}; speech={speech_level_block}; limit={disclosure_ceiling}"
    )

    finding = await rejected_finding(pack(frame=frame))

    assert finding == {
        "code": "FRAME_GENERATION_MISMATCH",
        "document": "GENERATION_PROFILE",
        "field": "promptFrame.context.characterContext.relationshipProfile",
    }


def test_v2_profile_cannot_fill_the_presence_reason_placeholder():
    frame = prompt_frame_v2_body(speech_level_blocks=True)
    frame["context"]["characterContext"]["relationshipProfile"] += " why={presence_reason}"
    profile = next(
        item.body
        for item in revision_documents()
        if item.key.document_type == "RELATIONSHIP_PROFILE"
    )

    with pytest.raises(CanonicalContentError) as error:
        validate_profile_frame_pairing(profile, frame)

    assert error.value.field == "promptFrame.context.characterContext.relationshipProfile"


def test_v3_profile_accepts_a_trusted_story_and_the_new_speech_levels():
    for level in ("POLITE", "CASUAL", "FLEXIBLE", "POLITE_KOREAN", "CASUAL_KOREAN"):
        body = gated_profile()
        body["speechLevel"] = level
        body["trustedStory"] = "나리는 믿게 되면 예전 일을 꺼낼 수도 있다."
        validate_profile(body)


@pytest.mark.parametrize(
    ("mutate", "field"),
    [
        (lambda body: body.update(disclosureCeiling="한도"), "fields"),
        (lambda body: body.pop("presenceReason"), "fields"),
        (lambda body: body.update(sceneWant="  "), "sceneWant"),
        (lambda body: body.update(moodRange={"start": "a", "top": "b"}), "moodRange"),
        (lambda body: body.update(moodRange={"down": "a", "middle": "b", "top": "c"}), "moodRange"),
        (
            lambda body: body.update(
                moodRange={"down": "a", "start": "b", "middle": "c", "top": "d", "peak": "e"}
            ),
            "moodRange",
        ),
        (lambda body: body["moodRange"].update(middle=""), "moodRange.middle"),
        (lambda body: body.update(moodRange=["start"]), "moodRange"),
        (lambda body: body.update(trustedStory=""), "trustedStory"),
        (lambda body: body.update(speechLevel="HONORIFIC"), "speechLevel"),
        (
            lambda body: body.update(schemaVersion="chapter-relationship-profile-v4"),
            "schemaVersion",
        ),
    ],
    ids=(
        "v2-ceiling-left-behind",
        "missing-presence-reason",
        "blank-scene-want",
        "two-steps",
        "no-start",
        "unknown-step",
        "blank-step",
        "mood-not-object",
        "blank-trusted-story",
        "unknown-speech-level",
        "unknown-schema",
    ),
)
def test_v3_profile_rejects_what_chat_svc_rejects(mutate, field: str):
    body = gated_profile()
    mutate(body)

    with pytest.raises(CanonicalContentError) as error:
        validate_profile(body)

    assert error.value.field == field


def test_free_chat_profile_may_carry_start_only():
    body = gated_profile()
    body["moodRange"] = {"start": "지금 나리는 이 사람 목소리가 반갑다."}

    validate_profile(body, affinity_gated=False)


def test_v2_profile_still_validates_and_rejects_mood_fields():
    body = next(
        copy.deepcopy(item.body)
        for item in revision_documents()
        if item.key == DocumentKey("RELATIONSHIP_PROFILE", str(CHAPTER_UIDS[0]))
    )
    validate_profile(body)

    body["moodRange"] = {"start": "지금"}
    with pytest.raises(CanonicalContentError) as error:
        validate_profile(body)
    assert error.value.field == "fields"


def test_mood_frame_is_accepted():
    frame = mood_frame()

    assert validate_prompt_frame(frame) == "frame-r1"


@pytest.mark.parametrize(
    "template",
    [
        "{current_mood}",
        "{character_name}: {scene_frame}\n{current_mood}",
    ],
    ids=("v39-mood-only", "v36-with-scene-frame"),
)
def test_mood_block_accepts_the_published_placeholder_sets(template: str):
    frame = mood_frame()
    frame["writer"]["moodTurnBlock"] = template

    validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "template",
    ["[지금 마음] 없음", "{current_mood} {partner_name}", "{current_mood} {", None, ""],
    ids=("missing-current-mood", "unknown-placeholder", "stray-brace", "null", "empty"),
)
def test_mood_block_rejects_what_chat_svc_rejects(template: object):
    frame = mood_frame()
    frame["writer"]["moodTurnBlock"] = template

    with pytest.raises(CanonicalContentError) as error:
        validate_prompt_frame(frame)
    assert error.value.field == "promptFrame.writer.moodTurnBlock"


def test_v1_frame_rejects_the_mood_block():
    frame = prompt_frame_body()
    frame["writer"]["moodTurnBlock"] = "{current_mood}"

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


def test_loop_application_rules_may_be_null_but_not_blank():
    frame = prompt_frame_v2_body()
    frame["writer"]["loopApplicationRules"] = None
    validate_prompt_frame(frame)

    frame["writer"]["loopApplicationRules"] = " "
    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "keys",
    [("POLITE", "FLEXIBLE", "CASUAL"), ("POLITE_KOREAN", "FLEXIBLE", "CASUAL_KOREAN")],
    ids=("current", "legacy"),
)
def test_speech_level_blocks_accept_either_key_set(keys: tuple[str, ...]):
    frame = prompt_frame_v2_body(speech_level_blocks=True)
    frame["context"]["characterContext"]["speechLevelBlocks"] = {
        name: "{character_name}: {addressee_stance}" for name in keys
    }

    validate_prompt_frame(frame)


@pytest.mark.parametrize(
    "keys",
    [
        ("POLITE", "FLEXIBLE", "CASUAL_KOREAN"),
        ("POLITE", "FLEXIBLE", "CASUAL", "POLITE_KOREAN"),
        ("POLITE", "CASUAL"),
    ],
    ids=("mixed", "both", "missing-flexible"),
)
def test_speech_level_blocks_reject_other_key_sets(keys: tuple[str, ...]):
    frame = prompt_frame_v2_body(speech_level_blocks=True)
    frame["context"]["characterContext"]["speechLevelBlocks"] = {
        name: "{character_name}: {addressee_stance}" for name in keys
    }

    with pytest.raises(CanonicalContentError):
        validate_prompt_frame(frame)
