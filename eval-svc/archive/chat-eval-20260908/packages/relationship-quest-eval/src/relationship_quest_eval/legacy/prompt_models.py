from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from relationship_quest_chat.domain.chapter.models import MeetingContext, ObjectiveOfferDirective
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import RelationshipState

from relationship_quest_eval.historical_budgets import HISTORICAL_EVAL_TURN_LIMIT


@dataclass(frozen=True, slots=True)
class PromptBundle:
    bundle_version: str
    author_frame_version: str
    service_contract_version: str
    persona_revision: str
    relationship_policy_version: str
    response_schema_version: str
    compiler_version: str
    model_config_version: str
    rule_set_version: str
    source_digest: str


@dataclass(frozen=True, slots=True)
class PromptBuildInput:
    chapter_id: str
    scene_key: str
    relationship_state: RelationshipState
    recent_history: tuple[ChatMessage, ...]
    current_user_message: str
    turn_no: int
    # Legacy evaluation prompt input. Every caller is a historical evaluation
    # path (`live.py` legacy Golden replay, `chapter_live.py` which passes the
    # dataset's own template budget explicitly), so the default is the historical
    # eval budget — deliberately *not* the current serving `CHAPTER_TURN_LIMIT`.
    turn_limit: int = HISTORICAL_EVAL_TURN_LIMIT
    objective_offer_directive: ObjectiveOfferDirective = ObjectiveOfferDirective.NONE
    meeting_context: MeetingContext | None = None

    def __post_init__(self) -> None:
        if not self.chapter_id.strip() or not self.scene_key.strip():
            raise ValueError("chapter_id and scene_key must not be empty")
        if not self.current_user_message.strip():
            raise ValueError("current user message must not be empty")
        if not 1 <= self.turn_no <= self.turn_limit:
            raise ValueError("turn_no is outside the chapter turn limit")
        if any(message.role is ChatRole.SYSTEM for message in self.recent_history):
            raise ValueError("recent chat history cannot contain system messages")


@dataclass(frozen=True, slots=True)
class PromptIR:
    author_frame: str
    character_instruction: str
    canonical_facts: str
    service_contract: str
    output_contract: str
    history: tuple[ChatMessage, ...]
    turn_instruction: str
    current_user_message: str


@dataclass(frozen=True, slots=True)
class CompiledPrompt:
    messages: tuple[ChatMessage, ...]
    component_hashes: tuple[tuple[str, str], ...]
    full_prompt_hash: str
    bundle_version: str
    author_frame_version: str
    service_contract_version: str
    relationship_policy_version: str
    response_schema_version: str
    compiler_version: str
    model_config_version: str
    rule_set_version: str

    def component_hash_map(self) -> dict[str, str]:
        return dict(self.component_hashes)


JsonObject = dict[str, Any]
