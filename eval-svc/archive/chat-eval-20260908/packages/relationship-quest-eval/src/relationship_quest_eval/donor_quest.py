"""내려간 donor(한서윤)의 quest를 아카이브 revision으로 고정 해석한다.

PDF 정본 5인 승격으로 han-seoyun의 활성 quest pointer가 RETIRED로 내려갔다. 평가
데이터셋과 golden 자산은 전부 그 donor의 저작 시점 콘텐츠에 묶여 있으므로, 활성
pointer 대신 아카이브된 exact revision으로 해석해야 한다 — 서빙 테스트의
`tests/content_contracts.py`가 같은 규칙을 쓴다(설계 §3.2·§8-5).
"""

from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.domain.content.resolvers import (
    ResolvedChapterContent,
    resolve_activity,
    resolve_chapter_assets,
    resolve_chapter_definition,
    resolve_prompt_frame,
    resolve_quest,
    resolve_split_prompt_bundle,
)
from relationship_quest_chat.domain.quest.models import QuestSpec
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

from relationship_quest_eval.chapter_identity import evaluation_chapter_uid

ARCHIVED_HAN_SEOYUN_QUEST_REVISION = "han-seoyun-quest-v10"


def han_seoyun_quest(source: ContentDefinitionSource) -> QuestSpec:
    """donor 한서윤의 quest를 아카이브 revision 그대로 돌려준다."""

    return resolve_quest(source, ARCHIVED_HAN_SEOYUN_QUEST_REVISION)


def donor_chapter(
    source: ContentDefinitionSource,
    chapter_key: str,
    *,
    quest_revision: str = ARCHIVED_HAN_SEOYUN_QUEST_REVISION,
) -> ResolvedChapterContent:
    quest = resolve_quest(source, quest_revision)
    selected_index = None
    selected_binding = None
    for index, binding in enumerate(quest.chapters):
        if binding.chapter_revision is None:
            continue
        definition = resolve_chapter_definition(source, binding.chapter_revision)
        if definition.chapter_key == chapter_key:
            selected_index = index
            selected_binding = binding
            break
    if selected_binding is None or selected_index is None:
        raise LookupError(f"chapter key is not in donor quest: {quest_revision}/{chapter_key}")
    if selected_binding.chapter_revision is None:
        raise LookupError(f"chapter revision is missing: {quest_revision}/{chapter_key}")

    definition = resolve_chapter_definition(source, selected_binding.chapter_revision)
    assets = resolve_chapter_assets(source, definition.scene.chapter_asset_revision)
    prompt_bundle = resolve_split_prompt_bundle(source, definition.split_prompt_bundle_revision)
    prompt_frame = resolve_prompt_frame(source, prompt_bundle.effective_frame_revision)
    activity_revision = definition.scene.activity_revision or definition.terminal.activity_revision
    activity = (
        resolve_activity(source, activity_revision) if activity_revision is not None else None
    )
    next_chapter_key = None
    if selected_index + 1 < len(quest.chapters):
        next_revision = quest.chapters[selected_index + 1].chapter_revision
        if next_revision is not None:
            next_chapter_key = resolve_chapter_definition(source, next_revision).chapter_key
    return ResolvedChapterContent(
        binding=selected_binding,
        definition=definition,
        assets=assets,
        activity=activity,
        prompt_bundle=prompt_bundle,
        prompt_frame=prompt_frame,
        contract=definition.to_contract(
            starting_relationship_canon=assets.relationship_canon,
            next_chapter_id=next_chapter_key,
        ),
    )


def donor_predecessor_uids(
    source: ContentDefinitionSource,
    chapter_key: str,
    *,
    quest_revision: str = ARCHIVED_HAN_SEOYUN_QUEST_REVISION,
) -> tuple[UUID, ...]:
    quest = resolve_quest(source, quest_revision)
    predecessor_uids = []
    for binding in quest.chapters:
        if binding.chapter_revision is None:
            continue
        current_key = resolve_chapter_definition(source, binding.chapter_revision).chapter_key
        if current_key == chapter_key:
            return tuple(predecessor_uids)
        predecessor_uids.append(evaluation_chapter_uid(current_key))
    raise LookupError(f"chapter key is not in donor quest: {quest_revision}/{chapter_key}")


__all__ = [
    "ARCHIVED_HAN_SEOYUN_QUEST_REVISION",
    "donor_chapter",
    "donor_predecessor_uids",
    "han_seoyun_quest",
]
