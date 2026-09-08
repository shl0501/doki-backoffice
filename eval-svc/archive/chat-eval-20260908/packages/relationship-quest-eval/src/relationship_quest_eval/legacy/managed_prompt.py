from __future__ import annotations

from typing import Protocol

from relationship_quest_eval.legacy.prompt_models import CompiledPrompt, PromptBuildInput


class ManagedPromptVerifier(Protocol):
    """Verifies that a managed prompt compiles to the repository-owned provider wire."""

    name: str
    version: int
    label: str

    def verify(
        self,
        *,
        prompt_input: PromptBuildInput,
        compiled_prompt: CompiledPrompt,
    ) -> None: ...
