from __future__ import annotations

import re

import pytest
from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.chapter.models import (
    MeetingContext,
    ObjectiveOfferDirective,
)
from relationship_quest_chat.domain.relationship.models import RelationshipState

from relationship_quest_eval.legacy.local_prompt_registry import LocalPromptRegistry
from relationship_quest_eval.legacy.prompt_builder import PromptBuilder
from relationship_quest_eval.legacy.prompt_compiler import OpenAICompatiblePromptCompiler
from relationship_quest_eval.legacy.prompt_models import PromptBuildInput
from relationship_quest_eval.observability.langfuse_prompt import (
    LANGFUSE_CHARACTER_TURN_PROMPT_NAME,
    LangfusePromptError,
    LangfusePromptGateway,
    build_repository_prompt_definition,
)
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()
BUNDLE_VERSION = "core-dating-product-combined-v2"


class NotFoundError(Exception):
    pass


class FakeChatPrompt:
    def __init__(self, **kwargs) -> None:
        self.name = kwargs["name"]
        self.version = kwargs.get("version", 1)
        self.prompt = kwargs["prompt"]
        self.labels = kwargs["labels"]
        self.config = kwargs["config"]

    def compile(self, **kwargs):
        result = []
        for message in self.prompt:
            if message.get("type") == "placeholder":
                result.extend(kwargs[message["name"]])
                continue
            content = re.sub(
                r"{{(\w+)}}",
                lambda match: str(kwargs[match.group(1)]),
                message["content"],
            )
            result.append({"role": message["role"], "content": content})
        return result


class FakeLangfusePromptClient:
    def __init__(self) -> None:
        self.remote = None
        self.remotes = []
        self.by_label = {}
        self.create_calls = []
        self.flush_count = 0

    def get_prompt(self, *_args, **kwargs):
        label = kwargs.get("label", "production")
        try:
            return self.by_label[label]
        except KeyError as error:
            raise NotFoundError from error

    def create_prompt(self, **kwargs):
        self.create_calls.append(kwargs)
        self.remote = FakeChatPrompt(version=len(self.create_calls), **kwargs)
        self.remotes.append(self.remote)
        for label in kwargs["labels"]:
            self.by_label[label] = self.remote
        return self.remote

    def flush(self) -> None:
        self.flush_count += 1


def _compiled_prompt(
    bundle_version: str = BUNDLE_VERSION,
    *,
    meeting_context: MeetingContext | None = None,
):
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
        meeting_context=meeting_context,
    )
    ir = PromptBuilder().build(bundle=bundle, persona=persona, prompt_input=prompt_input)
    return prompt_input, OpenAICompatiblePromptCompiler().compile(ir, bundle)


def test_repository_bundle_becomes_one_complete_chat_prompt() -> None:
    definition = build_repository_prompt_definition(
        project_root=PROJECT_ROOT,
        bundle_version=BUNDLE_VERSION,
    )

    assert definition.name == LANGFUSE_CHARACTER_TURN_PROMPT_NAME
    assert definition.labels == ("production", BUNDLE_VERSION)
    assert len(definition.template_digest) == 64
    assert definition.config["sourceOfTruth"] == "repository"
    assert definition.config["promptBundleVersion"] == BUNDLE_VERSION
    assert definition.config["personaRevision"] == "han-seoyun-musical-r2"
    assert definition.prompt[0]["content"].startswith("You may be called Iris here.")
    assert "[관계 단계별 말높임]" in definition.prompt[2]["content"]
    assert "{{chapter_id}}" in definition.prompt[3]["content"]
    assert {"type": "placeholder", "name": "history"} in definition.prompt


def test_sync_is_idempotent_and_remote_compilation_matches_provider_wire() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfusePromptGateway(client)

    created = gateway.sync_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=BUNDLE_VERSION,
    )
    unchanged = gateway.sync_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=BUNDLE_VERSION,
    )
    binding = gateway.resolve_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=BUNDLE_VERSION,
    )
    prompt_input, compiled = _compiled_prompt()
    binding.verify(prompt_input=prompt_input, compiled_prompt=compiled)

    assert created.status == "CREATED"
    assert unchanged.status == "UNCHANGED"
    assert len(client.create_calls) == 1
    assert client.flush_count == 2
    assert binding.name == LANGFUSE_CHARACTER_TURN_PROMPT_NAME
    assert binding.version == 1


def test_managed_prompt_compilation_preserves_meeting_context_fact() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfusePromptGateway(client)
    gateway.sync_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=BUNDLE_VERSION,
    )
    binding = gateway.resolve_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=BUNDLE_VERSION,
    )
    prompt_input, compiled = _compiled_prompt(
        meeting_context=MeetingContext.CHANCE_ENCOUNTER
    )

    binding.verify(prompt_input=prompt_input, compiled_prompt=compiled)

    assert "이 카페에서 우연히 처음 대화를 시작했다" in compiled.messages[2].content


def test_existing_production_prompt_drift_is_rejected() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfusePromptGateway(client)
    gateway.sync_bundle(project_root=PROJECT_ROOT, bundle_version=BUNDLE_VERSION)
    client.remote.prompt[0]["content"] = "drifted prompt"

    with pytest.raises(LangfusePromptError, match="differs"):
        gateway.sync_bundle(project_root=PROJECT_ROOT, bundle_version=BUNDLE_VERSION)


def test_a_different_repository_bundle_creates_a_new_prompt_version() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfusePromptGateway(client)
    gateway.sync_bundle(project_root=PROJECT_ROOT, bundle_version=BUNDLE_VERSION)

    result = gateway.sync_bundle(
        project_root=PROJECT_ROOT,
        bundle_version="core-dating-product-combined-v1",
    )

    assert result.status == "CREATED"
    assert result.version == 2
    assert result.bundle_version == "core-dating-product-combined-v1"


def test_candidate_label_does_not_move_the_production_prompt() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfusePromptGateway(client)
    gateway.sync_bundle(project_root=PROJECT_ROOT, bundle_version=BUNDLE_VERSION)

    candidate = gateway.sync_bundle(
        project_root=PROJECT_ROOT,
        bundle_version="core-dating-product-combined-v3",
        label="core-dating-product-combined-v3",
    )
    production_binding = gateway.resolve_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=BUNDLE_VERSION,
        label="production",
    )
    candidate_binding = gateway.resolve_bundle(
        project_root=PROJECT_ROOT,
        bundle_version="core-dating-product-combined-v3",
        label="core-dating-product-combined-v3",
    )

    assert candidate.version == 2
    assert "production" not in candidate.labels
    assert production_binding.version == 1
    assert candidate_binding.version == 2


def test_english_section_candidate_keeps_production_and_matches_provider_wire() -> None:
    candidate_bundle = "core-dating-product-combined-v4"
    client = FakeLangfusePromptClient()
    gateway = LangfusePromptGateway(client)
    gateway.sync_bundle(project_root=PROJECT_ROOT, bundle_version=BUNDLE_VERSION)

    candidate = gateway.sync_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=candidate_bundle,
        label=candidate_bundle,
    )
    production_binding = gateway.resolve_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=BUNDLE_VERSION,
        label="production",
    )
    candidate_binding = gateway.resolve_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=candidate_bundle,
        label=candidate_bundle,
    )
    prompt_input, compiled = _compiled_prompt(candidate_bundle)
    candidate_binding.verify(prompt_input=prompt_input, compiled_prompt=compiled)

    assert candidate.version == 2
    assert production_binding.version == 1
    assert "[CHARACTER_CANON:" in candidate_binding.prompt_client.prompt[2]["content"]
    assert "[CURRENT_TURN]" in candidate_binding.prompt_client.prompt[8]["content"]


def test_objective_bundle_managed_prompt_preserves_required_offer_directive() -> None:
    bundle_version = "core-dating-product-objective-v2"
    client = FakeLangfusePromptClient()
    gateway = LangfusePromptGateway(client)
    gateway.sync_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=bundle_version,
        label=bundle_version,
    )
    binding = gateway.resolve_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=bundle_version,
        label=bundle_version,
    )
    bundle = LocalPromptRegistry(PROJECT_ROOT / "data" / "prompts").resolve(
        bundle_version
    )
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        bundle.persona_revision
    )
    prompt_input = PromptBuildInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        relationship_state=RelationshipState(),
        recent_history=(),
        current_user_message="오늘 대화 즐거웠어요.",
        turn_no=15,
        objective_offer_directive=ObjectiveOfferDirective.OFFER_REQUIRED,
    )
    compiled = OpenAICompatiblePromptCompiler().compile(
        PromptBuilder().build(
            bundle=bundle,
            persona=persona,
            prompt_input=prompt_input,
        ),
        bundle,
    )

    binding.verify(prompt_input=prompt_input, compiled_prompt=compiled)

    assert binding.objective_offer_enabled is True
    assert "{{objective_offer_instruction}}" in binding.prompt_client.prompt[8]["content"]
    assert "OFFER_REQUIRED" in compiled.messages[-2].content


def test_early_clear_bundle_managed_prompt_preserves_encouraged_directive() -> None:
    bundle_version = "core-dating-early-clear-v1"
    client = FakeLangfusePromptClient()
    gateway = LangfusePromptGateway(client)
    gateway.sync_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=bundle_version,
        label=bundle_version,
    )
    binding = gateway.resolve_bundle(
        project_root=PROJECT_ROOT,
        bundle_version=bundle_version,
        label=bundle_version,
    )
    bundle = LocalPromptRegistry(PROJECT_ROOT / "data" / "prompts").resolve(
        bundle_version
    )
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        bundle.persona_revision
    )
    prompt_input = PromptBuildInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        relationship_state=RelationshipState(),
        recent_history=(),
        current_user_message="오늘 대화가 편해졌어요.",
        turn_no=12,
        objective_offer_directive=ObjectiveOfferDirective.OFFER_ENCOURAGED,
    )
    compiled = OpenAICompatiblePromptCompiler().compile(
        PromptBuilder().build(
            bundle=bundle,
            persona=persona,
            prompt_input=prompt_input,
        ),
        bundle,
    )

    binding.verify(prompt_input=prompt_input, compiled_prompt=compiled)

    assert binding.objective_offer_enabled is True
    assert "OFFER_ENCOURAGED" in compiled.messages[-2].content
