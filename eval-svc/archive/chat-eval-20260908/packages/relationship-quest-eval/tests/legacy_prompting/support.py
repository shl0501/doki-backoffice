"""Shared fixture builders for the legacy PromptIR compiler tests.

Not a test module itself (no `test_` prefix) so pytest never collects it, but importable
bare-name by sibling test files in this flat directory (no `__init__.py` — see
`packages/relationship-quest-eval/tests/test_package_layout.py::test_eval_tests_directory_is_not_a_package`).
"""

from __future__ import annotations

from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import RelationshipState

from relationship_quest_eval.legacy.local_prompt_registry import LocalPromptRegistry
from relationship_quest_eval.legacy.prompt_builder import PromptBuilder
from relationship_quest_eval.legacy.prompt_compiler import OpenAICompatiblePromptCompiler
from relationship_quest_eval.legacy.prompt_models import CompiledPrompt, PromptBuildInput
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()


def compile_fixture() -> CompiledPrompt:
    bundle = LocalPromptRegistry(PROJECT_ROOT / "data" / "prompts").resolve("core-dating-v1")
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        bundle.persona_revision
    )
    prompt_input = PromptBuildInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        relationship_state=RelationshipState(),
        recent_history=(
            ChatMessage(ChatRole.USER, "공연은 자주 봐?"),
            ChatMessage(ChatRole.ASSISTANT, "가끔. 마음에 들면 같은 작품도 다시 봐."),
        ),
        current_user_message="뮤지컬은 좀 지루하지 않아?",
        turn_no=3,
    )
    ir = PromptBuilder().build(bundle=bundle, persona=persona, prompt_input=prompt_input)
    return OpenAICompatiblePromptCompiler().compile(ir, bundle)


def compile_product_fixture(
    bundle_version: str = "core-dating-product-combined-v2",
) -> CompiledPrompt:
    bundle = LocalPromptRegistry(PROJECT_ROOT / "data" / "prompts").resolve(bundle_version)
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        bundle.persona_revision
    )
    prompt_input = PromptBuildInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        relationship_state=RelationshipState(),
        recent_history=(),
        current_user_message="공연을 고를 때 배우를 먼저 보는 편이에요?",
        turn_no=1,
    )
    ir = PromptBuilder().build(bundle=bundle, persona=persona, prompt_input=prompt_input)
    return OpenAICompatiblePromptCompiler().compile(ir, bundle)
