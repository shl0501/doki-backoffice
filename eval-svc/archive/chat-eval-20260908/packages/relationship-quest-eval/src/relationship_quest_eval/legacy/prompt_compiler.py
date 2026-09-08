from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Protocol

from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole

from relationship_quest_eval.legacy.frames import acceptance_prefills
from relationship_quest_eval.legacy.prompt_models import CompiledPrompt, PromptBundle, PromptIR

COMPILER_VERSION = "openai-compatible-prompt-v1"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class OpenAICompatiblePromptCompiler:
    """Maps PromptIR ownership blocks to the single supported provider wire shape."""

    def compile(self, ir: PromptIR, bundle: PromptBundle) -> CompiledPrompt:
        if bundle.compiler_version != COMPILER_VERSION:
            raise ValueError("prompt bundle and provider compiler versions differ")
        character_and_facts = "\n\n".join(
            part.strip() for part in (ir.character_instruction, ir.canonical_facts) if part.strip()
        )
        author_acceptance, service_acceptance, output_acceptance = acceptance_prefills(
            bundle.author_frame_version
        )
        messages = (
            ChatMessage(ChatRole.USER, ir.author_frame),
            ChatMessage(ChatRole.ASSISTANT, author_acceptance),
            ChatMessage(ChatRole.SYSTEM, character_and_facts),
            ChatMessage(ChatRole.USER, ir.service_contract),
            ChatMessage(ChatRole.ASSISTANT, service_acceptance),
            ChatMessage(ChatRole.USER, ir.output_contract),
            ChatMessage(ChatRole.ASSISTANT, output_acceptance),
            *ir.history,
            ChatMessage(ChatRole.SYSTEM, ir.turn_instruction),
            ChatMessage(ChatRole.USER, ir.current_user_message),
        )
        component_hashes = tuple(
            (name, _digest(value))
            for name, value in (
                ("author_frame", ir.author_frame),
                ("character_instruction", ir.character_instruction),
                ("canonical_facts", ir.canonical_facts),
                ("service_contract", ir.service_contract),
                ("output_contract", ir.output_contract),
                ("turn_instruction", ir.turn_instruction),
            )
        )
        return CompiledPrompt(
            messages=messages,
            component_hashes=component_hashes,
            full_prompt_hash=hash_messages(messages),
            bundle_version=bundle.bundle_version,
            author_frame_version=bundle.author_frame_version,
            service_contract_version=bundle.service_contract_version,
            relationship_policy_version=bundle.relationship_policy_version,
            response_schema_version=bundle.response_schema_version,
            compiler_version=bundle.compiler_version,
            model_config_version=bundle.model_config_version,
            rule_set_version=bundle.rule_set_version,
        )


class PromptCompiler(Protocol):
    def compile(self, ir: PromptIR, bundle: PromptBundle) -> CompiledPrompt: ...


PromptCompilerBuilder = Callable[[], PromptCompiler]

_PROMPT_COMPILERS: dict[str, PromptCompilerBuilder] = {
    COMPILER_VERSION: OpenAICompatiblePromptCompiler,
}


def build_prompt_compiler(version: str) -> PromptCompiler:
    """Resolve the compiler named by an immutable PromptBundle."""

    try:
        builder = _PROMPT_COMPILERS[version]
    except KeyError as error:
        raise ValueError(f"no prompt compiler registered for version={version}") from error
    return builder()
