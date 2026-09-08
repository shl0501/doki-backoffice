from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.chapter.models import ObjectiveOfferDirective
from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import CoreTurnProposal
from relationship_quest_chat.domain.turn_proposal_validation import (
    SUPPORTED_CORE_TURN_PROPOSAL_SCHEMA_VERSIONS,
    CoreTurnProposalValidator,
    ProposalValidationError,
    ProposalValidationIssue,
    core_turn_proposal_json_schema,
)
from relationship_quest_chat.ports.author import (
    AuthorClientError,
    StructuredAuthorClient,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
)

from relationship_quest_eval.legacy.frames import render_repair_instruction
from relationship_quest_eval.legacy.local_prompt_registry import LocalPromptRegistry
from relationship_quest_eval.legacy.managed_prompt import ManagedPromptVerifier
from relationship_quest_eval.legacy.prompt_builder import PromptBuilder
from relationship_quest_eval.legacy.prompt_compiler import PromptCompiler, build_prompt_compiler
from relationship_quest_eval.legacy.prompt_models import CompiledPrompt, PromptBuildInput


class AuthorOutputInvalidAfterRepair(RuntimeError):
    code = "AUTHOR_OUTPUT_INVALID_AFTER_REPAIR"

    def __init__(
        self,
        first_issues: tuple[ProposalValidationIssue, ...],
        second_issues: tuple[ProposalValidationIssue, ...],
        completions: tuple[StructuredAuthorCompletion, ...],
        attempt_prompt_hashes: tuple[str, ...],
        attempt_validation_codes: tuple[tuple[str, ...], ...],
        compiled_prompt: CompiledPrompt,
    ) -> None:
        self.first_issues = first_issues
        self.second_issues = second_issues
        self.completions = completions
        self.attempt_prompt_hashes = attempt_prompt_hashes
        self.attempt_validation_codes = attempt_validation_codes
        self.compiled_prompt = compiled_prompt
        super().__init__(self.code)


class AuthorProviderFailure(AuthorClientError):
    code = "AUTHOR_PROVIDER_FAILURE"

    def __init__(
        self,
        *,
        compiled_prompt: CompiledPrompt,
        completions: tuple[StructuredAuthorCompletion, ...],
        attempt_prompt_hashes: tuple[str, ...],
        attempt_validation_codes: tuple[tuple[str, ...], ...],
        cause: AuthorClientError,
    ) -> None:
        self.compiled_prompt = compiled_prompt
        self.completions = completions
        self.attempt_prompt_hashes = attempt_prompt_hashes
        self.attempt_validation_codes = attempt_validation_codes
        self.cause = cause
        super().__init__(f"{self.code}: {cause}")


@dataclass(frozen=True, slots=True)
class GeneratedAuthorTurn:
    proposal: CoreTurnProposal
    compiled_prompt: CompiledPrompt
    attempt_count: int
    repaired: bool
    attempt_prompt_hashes: tuple[str, ...]
    provider: str
    model: str
    usage: dict[str, Any] | None
    completions: tuple[StructuredAuthorCompletion, ...]
    attempt_validation_codes: tuple[tuple[str, ...], ...]


class AuthorTurnGenerator:
    """Runs the pinned author prompt, validates output, and permits one repair."""

    def __init__(
        self,
        *,
        client: StructuredAuthorClient,
        prompt_registry: LocalPromptRegistry,
        persona_registry: LocalPersonaRegistry,
        prompt_builder: PromptBuilder | None = None,
        compiler: PromptCompiler | None = None,
        validator: CoreTurnProposalValidator | None = None,
        managed_prompt_verifier: ManagedPromptVerifier | None = None,
    ) -> None:
        self._client = client
        self._prompt_registry = prompt_registry
        self._persona_registry = persona_registry
        self._prompt_builder = prompt_builder or PromptBuilder()
        self._compiler = compiler
        self._validator = validator or CoreTurnProposalValidator()
        self._managed_prompt_verifier = managed_prompt_verifier

    @classmethod
    def from_project_root(
        cls,
        *,
        client: StructuredAuthorClient,
        project_root: Path,
        managed_prompt_verifier: ManagedPromptVerifier | None = None,
    ) -> AuthorTurnGenerator:
        return cls(
            client=client,
            prompt_registry=LocalPromptRegistry(project_root / "data" / "prompts"),
            persona_registry=LocalPersonaRegistry(project_root / "data" / "personas"),
            managed_prompt_verifier=managed_prompt_verifier,
        )

    def generate(
        self,
        *,
        prompt_input: PromptBuildInput,
        bundle_version: str = "core-dating-product-combined-v2",
    ) -> GeneratedAuthorTurn:
        bundle = self._prompt_registry.resolve(bundle_version)
        if bundle.response_schema_version not in SUPPORTED_CORE_TURN_PROPOSAL_SCHEMA_VERSIONS:
            raise ValueError("prompt bundle uses an unsupported CoreTurnProposal schema")
        if bundle.rule_set_version != self._validator.rule_set_version:
            raise ValueError("prompt bundle and validator rule set versions differ")
        persona = self._persona_registry.resolve(bundle.persona_revision)
        ir = self._prompt_builder.build(
            bundle=bundle,
            persona=persona,
            prompt_input=prompt_input,
        )
        compiler = self._compiler or build_prompt_compiler(bundle.compiler_version)
        compiled = compiler.compile(ir, bundle)
        if self._managed_prompt_verifier is not None:
            self._managed_prompt_verifier.verify(
                prompt_input=prompt_input,
                compiled_prompt=compiled,
            )
        first_request = self._request(compiled.messages, compiled)
        try:
            first_completion = self._client.complete_structured(first_request)
        except AuthorClientError as error:
            raise AuthorProviderFailure(
                compiled_prompt=compiled,
                completions=(),
                attempt_prompt_hashes=(compiled.full_prompt_hash,),
                attempt_validation_codes=((),),
                cause=error,
            ) from error
        try:
            proposal = self._validator.validate(
                first_completion.payload,
                expected_schema_version=bundle.response_schema_version,
                objective_offer_directive=prompt_input.objective_offer_directive,
            )
        except ProposalValidationError as first_error:
            return self._repair_once(
                compiled=compiled,
                first_completion=first_completion,
                first_error=first_error,
                response_schema_version=bundle.response_schema_version,
                objective_offer_directive=prompt_input.objective_offer_directive,
            )
        return self._result(
            proposal=proposal,
            compiled=compiled,
            completions=(first_completion,),
            attempt_prompt_hashes=(compiled.full_prompt_hash,),
            attempt_validation_codes=((),),
            repaired=False,
        )

    def _repair_once(
        self,
        *,
        compiled: CompiledPrompt,
        first_completion: StructuredAuthorCompletion,
        first_error: ProposalValidationError,
        response_schema_version: str,
        objective_offer_directive: ObjectiveOfferDirective,
    ) -> GeneratedAuthorTurn:
        invalid_payload = json.dumps(
            first_completion.payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        repair_messages = (
            *compiled.messages,
            ChatMessage(ChatRole.ASSISTANT, invalid_payload),
            ChatMessage(
                ChatRole.USER,
                render_repair_instruction(
                    first_error.codes,
                    service_contract_version=compiled.service_contract_version,
                    frame_version=compiled.author_frame_version,
                    validation_details=tuple(
                        f"{issue.code} @ {issue.path}: {issue.message}"
                        for issue in first_error.issues
                    ),
                ),
            ),
        )
        attempt_prompt_hashes = (
            compiled.full_prompt_hash,
            hash_messages(repair_messages),
        )
        try:
            second_completion = self._client.complete_structured(
                self._request(repair_messages, compiled)
            )
        except AuthorClientError as error:
            raise AuthorProviderFailure(
                compiled_prompt=compiled,
                completions=(first_completion,),
                attempt_prompt_hashes=attempt_prompt_hashes,
                attempt_validation_codes=(first_error.codes, ()),
                cause=error,
            ) from error
        try:
            proposal = self._validator.validate(
                second_completion.payload,
                expected_schema_version=response_schema_version,
                objective_offer_directive=objective_offer_directive,
            )
        except ProposalValidationError as second_error:
            raise AuthorOutputInvalidAfterRepair(
                first_error.issues,
                second_error.issues,
                (first_completion, second_completion),
                attempt_prompt_hashes,
                (first_error.codes, second_error.codes),
                compiled,
            ) from second_error
        return self._result(
            proposal=proposal,
            compiled=compiled,
            completions=(first_completion, second_completion),
            attempt_prompt_hashes=attempt_prompt_hashes,
            attempt_validation_codes=(first_error.codes, ()),
            repaired=True,
        )

    @staticmethod
    def _request(
        messages: tuple[ChatMessage, ...], compiled: CompiledPrompt
    ) -> StructuredAuthorRequest:
        return StructuredAuthorRequest(
            messages=messages,
            response_schema_version=compiled.response_schema_version,
            response_schema=core_turn_proposal_json_schema(compiled.response_schema_version),
            model_config_version=compiled.model_config_version,
        )

    @staticmethod
    def _result(
        *,
        proposal: CoreTurnProposal,
        compiled: CompiledPrompt,
        completions: tuple[StructuredAuthorCompletion, ...],
        attempt_prompt_hashes: tuple[str, ...],
        attempt_validation_codes: tuple[tuple[str, ...], ...],
        repaired: bool,
    ) -> GeneratedAuthorTurn:
        completion = completions[-1]
        return GeneratedAuthorTurn(
            proposal=proposal,
            compiled_prompt=compiled,
            attempt_count=len(attempt_prompt_hashes),
            repaired=repaired,
            attempt_prompt_hashes=attempt_prompt_hashes,
            provider=completion.provider,
            model=completion.model,
            usage=completion.usage,
            completions=completions,
            attempt_validation_codes=attempt_validation_codes,
        )
