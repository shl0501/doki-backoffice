from __future__ import annotations

from relationship_quest_chat.domain.prompting.models import PersonaSpec
from relationship_quest_chat.domain.prompting.policy import meeting_context_fact

from relationship_quest_eval.legacy import frames
from relationship_quest_eval.legacy.behavior_policy import (
    RELATIONSHIP_POLICY_VERSION,
    BehaviorPolicyCompiler,
)
from relationship_quest_eval.legacy.prompt_models import PromptBuildInput, PromptBundle, PromptIR


class PromptBuilder:
    """The only path that renders product prose into a PromptIR."""

    def __init__(self, behavior_policy: BehaviorPolicyCompiler | None = None) -> None:
        self._behavior_policy = behavior_policy or BehaviorPolicyCompiler()

    def build(
        self,
        *,
        bundle: PromptBundle,
        persona: PersonaSpec,
        prompt_input: PromptBuildInput,
    ) -> PromptIR:
        if bundle.persona_revision != persona.revision:
            raise ValueError("prompt bundle and PersonaSpec revisions differ")
        if bundle.author_frame_version not in frames.SUPPORTED_PROMPT_FRAME_VERSIONS:
            raise ValueError("prompt bundle and frame versions differ")
        if bundle.service_contract_version not in frames.SUPPORTED_SERVICE_CONTRACT_VERSIONS:
            raise ValueError("prompt bundle and service contract versions differ")
        if bundle.relationship_policy_version != RELATIONSHIP_POLICY_VERSION:
            raise ValueError("prompt bundle and relationship policy versions differ")
        relationship_facts = self._behavior_policy.compile(prompt_input.relationship_state)
        if prompt_input.meeting_context is not None:
            relationship_facts = (
                meeting_context_fact(prompt_input.meeting_context),
                *relationship_facts,
            )
        return PromptIR(
            author_frame=frames.render_author_frame(
                persona.display_name,
                version=bundle.author_frame_version,
            ),
            character_instruction=frames.render_persona(
                persona,
                stage="STRANGER",
                frame_version=bundle.author_frame_version,
            ),
            canonical_facts=frames.render_canonical_facts(
                scene_key=prompt_input.scene_key,
                relationship_facts=relationship_facts,
                frame_version=bundle.author_frame_version,
            ),
            service_contract=frames.render_service_contract(
                version=bundle.service_contract_version,
                chapter_id=prompt_input.chapter_id,
                scene_key=prompt_input.scene_key,
                frame_version=bundle.author_frame_version,
            ),
            output_contract=frames.render_output_contract(
                frame_version=bundle.author_frame_version,
                response_schema_version=bundle.response_schema_version,
            ),
            history=prompt_input.recent_history,
            turn_instruction=frames.render_turn_instruction(
                turn_no=prompt_input.turn_no,
                turn_limit=prompt_input.turn_limit,
                frame_version=bundle.author_frame_version,
                objective_offer_directive=prompt_input.objective_offer_directive,
            ),
            current_user_message=prompt_input.current_user_message,
        )
