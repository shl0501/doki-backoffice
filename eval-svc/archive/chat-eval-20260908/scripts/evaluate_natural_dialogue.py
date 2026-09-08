#!/usr/bin/env python3
"""Compile and optionally execute the frozen natural-dialogue evaluation corpus.

The default command is an offline, 25-case development dry run. Provider calls
require ``--execute``. The harness uses the same authored-content resolvers,
dialogue compiler, model registry, author-client factory, and native Gemini wire
conversion as serving. It never initializes tracing, a database, or TTS.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any
from uuid import UUID

from dotenv import dotenv_values

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.adapters.llm.gemini_native import _native_messages
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.chapter_output_contracts import CharacterDialogueValidator
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_persona_v5,
    resolve_quest,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput, compiler_for_bundle
from relationship_quest_chat.domain.prompting.split_inputs import SplitCompiledPrompt
from relationship_quest_chat.ports.author import TextAuthorCompletion, TextAuthorRequest

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS_PATH = ROOT / "data/evaluation/natural-dialogue-v1/cases.json"
DEFAULT_DATA_DIR = ROOT / "data"
DEFAULT_OUTPUT_DIR = ROOT / "outputs/natural-dialogue-evaluation/dry-run"
CONCURRENCY = 3
LIVE_CALL_LIMIT = 120
MAX_REPEAT = 5


@dataclass(frozen=True, slots=True)
class HistorySpec:
    kind: str
    messages: tuple[ChatMessage, ...] = ()
    depends_on_scenario_id: str | None = None
    purpose: str = "NORMAL_CONTEXT"


@dataclass(frozen=True, slots=True)
class EvaluationCase:
    case_id: str
    run_id: str
    split: str
    character_slug: str
    character_uid: str
    chapter_index: int
    chapter_uid: str
    background: str | None
    scenario_id: str
    category: str
    user_message: str
    history: HistorySpec
    assessment_dimensions: tuple[str, ...]
    expected_behavior: str
    depends_on_case_id: str | None = None
    repetition_index: int = 1

    @property
    def depends_on_run_id(self) -> str | None:
        if self.depends_on_case_id is None:
            return None
        return f"{self.depends_on_case_id}.r{self.repetition_index:02d}"


@dataclass(frozen=True, slots=True)
class EvaluationCorpus:
    corpus_id: str
    schema_version: str
    source_path: Path
    source_sha256: str
    dimensions: tuple[str, ...]
    cases: tuple[EvaluationCase, ...]


@dataclass(frozen=True, slots=True)
class CompiledEvaluationCase:
    case: EvaluationCase
    compiled: SplitCompiledPrompt
    model_config: WriterModelConfig
    metadata: dict[str, Any]


def _required_text(payload: dict[str, Any], key: str, context: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{context}.{key} must be non-empty text")
    return value


def _history_spec(payload: object, context: str) -> HistorySpec:
    if not isinstance(payload, dict):
        raise ValueError(f"{context} must be an object")
    kind = _required_text(payload, "kind", context)
    if kind not in {"EMPTY", "AUTHORED_OPENING", "MESSAGES", "GENERATED_RESPONSE"}:
        raise ValueError(f"{context}.kind is unsupported: {kind}")
    raw_messages = payload.get("messages", [])
    if not isinstance(raw_messages, list):
        raise ValueError(f"{context}.messages must be an array")
    messages: list[ChatMessage] = []
    for index, item in enumerate(raw_messages):
        if not isinstance(item, dict):
            raise ValueError(f"{context}.messages[{index}] must be an object")
        try:
            role = ChatRole(_required_text(item, "role", f"{context}.messages[{index}]"))
        except ValueError as exc:
            raise ValueError(f"{context}.messages[{index}].role is unsupported") from exc
        if role is ChatRole.SYSTEM:
            raise ValueError(f"{context} evaluation history cannot contain a system message")
        messages.append(
            ChatMessage(role, _required_text(item, "content", f"{context}.messages[{index}]"))
        )
    if kind in {"MESSAGES", "GENERATED_RESPONSE"} and not messages:
        raise ValueError(f"{context} MESSAGES history must not be empty")
    if kind not in {"MESSAGES", "GENERATED_RESPONSE"} and messages:
        raise ValueError(f"{context} messages are only valid for multi-turn history")
    depends_on_scenario_id = payload.get("dependsOnScenarioId")
    if kind == "GENERATED_RESPONSE":
        if not isinstance(depends_on_scenario_id, str) or not depends_on_scenario_id.strip():
            raise ValueError(f"{context}.dependsOnScenarioId must be non-empty text")
    elif depends_on_scenario_id is not None:
        raise ValueError(f"{context}.dependsOnScenarioId requires GENERATED_RESPONSE history")
    default_purpose = {
        "EMPTY": "NORMAL_CONTEXT",
        "AUTHORED_OPENING": "NORMAL_CONTEXT",
        "MESSAGES": "REGISTER_RECOVERY_STRESS",
        "GENERATED_RESPONSE": "GENERATED_CONTEXT",
    }[kind]
    purpose = payload.get("purpose", default_purpose)
    if purpose not in {
        "NORMAL_CONTEXT",
        "REGISTER_RECOVERY_STRESS",
        "GENERATED_CONTEXT",
    }:
        raise ValueError(f"{context}.purpose is unsupported: {purpose}")
    return HistorySpec(
        kind=kind,
        messages=tuple(messages),
        depends_on_scenario_id=depends_on_scenario_id,
        purpose=purpose,
    )


def load_corpus(path: Path = DEFAULT_CORPUS_PATH) -> EvaluationCorpus:
    raw = path.read_bytes()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("evaluation corpus root must be an object")
    schema_version = _required_text(payload, "schemaVersion", "corpus")
    if schema_version != "natural-dialogue-evaluation-v1":
        raise ValueError(f"unsupported evaluation corpus schema: {schema_version}")
    corpus_id = _required_text(payload, "corpusId", "corpus")

    dimension_items = payload.get("assessmentDimensions")
    if not isinstance(dimension_items, list) or not dimension_items:
        raise ValueError("corpus.assessmentDimensions must be a non-empty array")
    dimensions = tuple(
        _required_text(item, "id", f"assessmentDimensions[{index}]")
        for index, item in enumerate(dimension_items)
        if isinstance(item, dict)
    )
    if len(dimensions) != len(dimension_items) or len(dimensions) != len(set(dimensions)):
        raise ValueError("assessment dimension ids must be unique objects")

    raw_scenarios = payload.get("scenarios")
    if not isinstance(raw_scenarios, list) or not raw_scenarios:
        raise ValueError("corpus.scenarios must be a non-empty array")
    scenarios: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(raw_scenarios):
        if not isinstance(item, dict):
            raise ValueError(f"scenarios[{index}] must be an object")
        scenario_id = _required_text(item, "scenarioId", f"scenarios[{index}]")
        if scenario_id in scenarios:
            raise ValueError(f"duplicate scenario id: {scenario_id}")
        split = _required_text(item, "split", f"scenarios[{index}]")
        if split not in {"development", "validation"}:
            raise ValueError(f"unsupported scenario split: {split}")
        item_dimensions = item.get("assessmentDimensions")
        if (
            not isinstance(item_dimensions, list)
            or not item_dimensions
            or any(value not in dimensions for value in item_dimensions)
        ):
            raise ValueError(f"scenario {scenario_id} has invalid assessment dimensions")
        scenarios[scenario_id] = {
            "split": split,
            "category": _required_text(item, "category", f"scenario {scenario_id}"),
            "user_message": _required_text(item, "userMessage", f"scenario {scenario_id}"),
            "history": _history_spec(item.get("history"), f"scenario {scenario_id}.history"),
            "assessment_dimensions": tuple(item_dimensions),
            "expected_behavior": _required_text(
                item, "expectedBehavior", f"scenario {scenario_id}"
            ),
        }

    raw_targets = payload.get("targets")
    if not isinstance(raw_targets, list) or not raw_targets:
        raise ValueError("corpus.targets must be a non-empty array")
    cases: list[EvaluationCase] = []
    seen_case_ids: set[str] = set()
    for index, target in enumerate(raw_targets):
        if not isinstance(target, dict):
            raise ValueError(f"targets[{index}] must be an object")
        character_slug = _required_text(target, "characterSlug", f"targets[{index}]")
        character_uid = _required_text(target, "characterUid", f"targets[{index}]")
        chapter_uid = _required_text(target, "chapterUid", f"targets[{index}]")
        chapter_index = target.get("chapterIndex")
        if (
            not isinstance(chapter_index, int)
            or isinstance(chapter_index, bool)
            or chapter_index < 1
        ):
            raise ValueError(f"targets[{index}].chapterIndex must be a positive integer")
        background = target.get("background")
        if background is not None and (not isinstance(background, str) or not background.strip()):
            raise ValueError(f"targets[{index}].background must be non-empty text or null")
        assignments = target.get("scenarioIds")
        if not isinstance(assignments, list) or not assignments:
            raise ValueError(f"targets[{index}].scenarioIds must be a non-empty array")
        target_slug = f"{character_slug}-ch{chapter_index}"
        for scenario_id in assignments:
            if not isinstance(scenario_id, str) or scenario_id not in scenarios:
                raise ValueError(f"target {target_slug} references unknown scenario: {scenario_id}")
            scenario = scenarios[scenario_id]
            prefix = "dev" if scenario["split"] == "development" else "validation"
            case_id = f"{prefix}.{target_slug}.{scenario_id}"
            depends_on_scenario_id = scenario["history"].depends_on_scenario_id
            depends_on_case_id = (
                f"{prefix}.{target_slug}.{depends_on_scenario_id}"
                if depends_on_scenario_id is not None
                else None
            )
            if depends_on_case_id is not None and depends_on_case_id not in seen_case_ids:
                raise ValueError(
                    f"case {case_id} dependency must appear earlier in the same target: "
                    f"{depends_on_case_id}"
                )
            if case_id in seen_case_ids:
                raise ValueError(f"duplicate case id: {case_id}")
            seen_case_ids.add(case_id)
            cases.append(
                EvaluationCase(
                    case_id=case_id,
                    run_id=f"{case_id}.r01",
                    split=scenario["split"],
                    character_slug=character_slug,
                    character_uid=character_uid,
                    chapter_index=chapter_index,
                    chapter_uid=chapter_uid,
                    background=background,
                    scenario_id=scenario_id,
                    category=scenario["category"],
                    user_message=scenario["user_message"],
                    history=scenario["history"],
                    assessment_dimensions=scenario["assessment_dimensions"],
                    expected_behavior=scenario["expected_behavior"],
                    depends_on_case_id=depends_on_case_id,
                )
            )

    development_messages = {case.user_message for case in cases if case.split == "development"}
    validation_messages = {case.user_message for case in cases if case.split == "validation"}
    if development_messages & validation_messages:
        raise ValueError("development and validation user inputs must be disjoint")
    return EvaluationCorpus(
        corpus_id=corpus_id,
        schema_version=schema_version,
        source_path=path,
        source_sha256=hashlib.sha256(raw).hexdigest(),
        dimensions=dimensions,
        cases=tuple(cases),
    )


def select_cases(
    corpus: EvaluationCorpus,
    *,
    split: str = "development",
    case_ids: tuple[str, ...] = (),
    text_filter: str | None = None,
    repeat: int = 1,
    limit: int | None = None,
) -> tuple[EvaluationCase, ...]:
    if split not in {"development", "validation", "all"}:
        raise ValueError(f"unsupported split: {split}")
    if not 1 <= repeat <= MAX_REPEAT:
        raise ValueError(f"repeat must be between 1 and {MAX_REPEAT}")
    if limit is not None and limit < 1:
        raise ValueError("limit must be positive")
    known_ids = {case.case_id for case in corpus.cases}
    unknown_ids = sorted(set(case_ids) - known_ids)
    if unknown_ids:
        raise ValueError(f"unknown case id(s): {', '.join(unknown_ids)}")
    selected = [
        case
        for case in corpus.cases
        if (split == "all" or case.split == split)
        and (not case_ids or case.case_id in case_ids)
        and (
            text_filter is None
            or text_filter in case.case_id
            or text_filter in case.category
            or text_filter in case.character_slug
        )
    ]
    if limit is not None:
        selected = selected[:limit]
    if not selected:
        raise ValueError("case selection is empty")
    selected_ids = {case.case_id for case in selected}
    missing_dependencies = sorted(
        {
            case.depends_on_case_id
            for case in selected
            if case.depends_on_case_id is not None and case.depends_on_case_id not in selected_ids
        }
    )
    if missing_dependencies:
        raise ValueError(
            "selected generated-response follow-up requires case(s): "
            + ", ".join(missing_dependencies)
        )
    return tuple(
        replace(case, run_id=f"{case.case_id}.r{index:02d}", repetition_index=index)
        for case in selected
        for index in range(1, repeat + 1)
    )


def _resolved_history(
    case: EvaluationCase,
    opening: str | None,
    generated_outputs: dict[str, str] | None,
) -> tuple[ChatMessage, ...]:
    if case.history.kind == "EMPTY":
        return ()
    if case.history.kind == "AUTHORED_OPENING":
        if not opening:
            raise ValueError(f"case {case.case_id} requires an authored chapter opening")
        return (ChatMessage(ChatRole.ASSISTANT, opening),)
    if case.history.kind == "GENERATED_RESPONSE":
        dependency_run_id = case.depends_on_run_id
        if dependency_run_id is None:
            raise ValueError(f"case {case.case_id} has no generated-response dependency")
        generated = (generated_outputs or {}).get(dependency_run_id)
        if generated is None:
            generated = f"<GENERATED_RESPONSE_FROM:{dependency_run_id}>"
        return (*case.history.messages, ChatMessage(ChatRole.ASSISTANT, generated))
    return case.history.messages


def _native_request(messages: tuple[ChatMessage, ...]) -> dict[str, Any]:
    system_instruction, contents = _native_messages(messages)
    return {
        "systemInstruction": system_instruction,
        "contents": [
            {
                "role": content.role,
                "parts": [
                    {"text": part.text}
                    for part in (content.parts or [])
                    if isinstance(part.text, str)
                ],
            }
            for content in contents
        ],
    }


def _model_metadata(config: WriterModelConfig) -> dict[str, Any]:
    return {
        "configVersion": config.config_version,
        "sourceDigest": config.source_digest,
        "provider": config.provider,
        "endpoint": config.endpoint,
        "baseUrl": config.base_url,
        "model": config.model,
        "reasoningEffort": config.reasoning_effort,
        "temperature": config.temperature,
        "maxOutputTokens": config.max_output_tokens,
        "timeoutSeconds": config.timeout_seconds,
        "maxRetries": config.max_retries,
        "store": config.store,
        "apiKeyEnv": config.api_key_env,
    }


def compile_cases(
    data_dir: Path,
    cases: tuple[EvaluationCase, ...],
    *,
    generated_outputs: dict[str, str] | None = None,
    quest_revisions: Mapping[str, str] | None = None,
) -> tuple[CompiledEvaluationCase, ...]:
    source = FileContentSource(data_dir)
    model_registry = LocalModelConfigRegistry(data_dir / "models")
    compiled_cases: list[CompiledEvaluationCase] = []
    for case in cases:
        character_uid = UUID(case.character_uid)
        chapter_uid = UUID(case.chapter_uid)
        if quest_revisions is None:
            quest = quest_for_character_uid(source, character_uid)
        else:
            try:
                quest_revision = quest_revisions[case.character_slug]
            except KeyError as exc:
                raise ValueError(
                    f"case {case.case_id} has no selected quest revision"
                ) from exc
            quest = resolve_quest(source, quest_revision)
            if quest.character_uid != character_uid:
                raise ValueError(
                    f"case {case.case_id} character UID differs from selected quest"
                )
        if quest.character_slug != case.character_slug:
            raise ValueError(
                f"case {case.case_id} character slug differs from selected active quest"
            )
        if quest.chapter_number(chapter_uid) != case.chapter_index:
            raise ValueError(
                f"case {case.case_id} chapter index differs from selected active quest"
            )
        content = resolve_quest_chapter(source, quest, chapter_uid)
        persona = resolve_persona_v5(source, quest.persona_revision)
        profile = resolve_relationship_profile(source, content.binding.profile_revision)
        compiler = compiler_for_bundle(
            content.prompt_bundle,
            content.prompt_frame,
            chapter_definition=content.definition,
        )
        opening = (
            content.definition.opening.text if content.definition.opening is not None else None
        )
        history = _resolved_history(case, opening, generated_outputs)
        meeting_context = MeetingContext.ARRANGED_INTRODUCTION if case.chapter_index == 1 else None
        assets = content.assets
        if case.background is not None:
            try:
                assets = content.background_assets[case.background]
            except KeyError as exc:
                raise ValueError(
                    f"case {case.case_id} selects unavailable background {case.background}"
                ) from exc
        compiled = compiler.compile_dialogue(
            persona=persona,
            relationship_profile=profile,
            prompt_input=DialoguePromptInput(
                chapter_key=content.contract.chapter_key,
                scene_key=content.contract.scene_key,
                meeting_context=meeting_context,
                history=history,
                current_user_message=case.user_message,
                prior_chapter_transcripts=(),
                user_display_name="차성우",
            ),
            contract=content.contract,
            assets=assets,
            carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
            required_predecessors=(),
            chapter_uid=chapter_uid,
        )
        model_config = model_registry.resolve(compiled.model_config_version)
        native_request = _native_request(compiled.messages)
        native_bytes = json.dumps(
            native_request, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        metadata = {
            "caseId": case.case_id,
            "runId": case.run_id,
            "corpusSplit": case.split,
            "repetitionIndex": case.repetition_index,
            "scenarioId": case.scenario_id,
            "category": case.category,
            "characterSlug": case.character_slug,
            "characterName": persona.display_name,
            "characterUid": case.character_uid,
            "chapterIndex": case.chapter_index,
            "chapterUid": case.chapter_uid,
            "chapterKey": content.contract.chapter_key,
            "sceneKey": content.contract.scene_key,
            "background": case.background,
            "meetingContext": meeting_context.value if meeting_context is not None else None,
            "historyKind": case.history.kind,
            "historyPurpose": case.history.purpose,
            "historyCount": len(history),
            "history": [message.as_dict() for message in history],
            "dependsOnCaseId": case.depends_on_case_id,
            "dependsOnRunId": case.depends_on_run_id,
            "generatedHistoryResolved": (
                case.history.kind != "GENERATED_RESPONSE"
                or (generated_outputs is not None and case.depends_on_run_id in generated_outputs)
            ),
            "userMessage": case.user_message,
            "expectedBehavior": case.expected_behavior,
            "assessmentDimensions": list(case.assessment_dimensions),
            "questRevision": quest.quest_revision,
            "personaRevision": persona.revision,
            "personaDigest": compiled.persona_digest,
            "chapterRevision": content.binding.chapter_revision,
            "profileRevision": profile.revision,
            "profileDigest": compiled.relationship_profile_digest,
            "bundleRevision": content.prompt_bundle.revision,
            "frameRevision": compiled.prompt_frame_revision,
            "frameDigest": compiled.prompt_frame_digest,
            "speechEditPolicy": (
                asdict(compiled.speech_edit_policy) if compiled.speech_edit_policy else None
            ),
            "promptVersion": compiled.prompt_version,
            "promptHash": compiled.prompt_hash,
            "promptCharacters": sum(len(message.content) for message in compiled.messages),
            "messages": [message.as_dict() for message in compiled.messages],
            "nativeRequest": native_request,
            "nativeRequestSha256": hashlib.sha256(native_bytes).hexdigest(),
            "model": _model_metadata(model_config),
            "carryoverPolicy": NO_CARRYOVER_EVALUATION_POLICY,
            "priorArchiveCount": 0,
        }
        compiled_cases.append(
            CompiledEvaluationCase(
                case=case,
                compiled=compiled,
                model_config=model_config,
                metadata=metadata,
            )
        )
    return tuple(compiled_cases)


def _json_line(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n"


def _write_requests(path: Path, compiled_cases: tuple[CompiledEvaluationCase, ...]) -> None:
    path.write_text("".join(_json_line(item.metadata) for item in compiled_cases))


def _plan(
    *,
    corpus: EvaluationCorpus,
    data_dir: Path,
    compiled_cases: tuple[CompiledEvaluationCase, ...],
    execute: bool,
) -> dict[str, Any]:
    model_configs = {item.model_config.config_version: item.model_config for item in compiled_cases}
    return {
        "schemaVersion": "natural-dialogue-evaluation-plan-v1",
        "corpusId": corpus.corpus_id,
        "corpusSha256": corpus.source_sha256,
        "corpusPath": str(corpus.source_path.resolve()),
        "dataDir": str(data_dir.resolve()),
        "mode": "execute" if execute else "dry-run",
        "calls": len(compiled_cases),
        "maxRoleCalls": len(compiled_cases),
        "maxProviderAttempts": sum(item.model_config.max_retries + 1 for item in compiled_cases),
        "maxOutputTokens": sum(item.model_config.max_output_tokens for item in compiled_cases),
        "concurrency": CONCURRENCY,
        "tracing": False,
        "database": False,
        "tts": False,
        "providerRetryPolicy": "pinned-model-config-only",
        "automatedEvaluation": "deterministic-signals-only; no naturalness grade",
        "assessmentDimensions": list(corpus.dimensions),
        "models": [_model_metadata(config) for config in model_configs.values()],
    }


def _signals(text: str, *, format_validator: str) -> dict[str, Any]:
    stripped = text.strip()
    return {
        "outputSha256": hashlib.sha256(text.encode()).hexdigest(),
        "characterCount": len(text),
        "lineCount": len(text.splitlines()),
        "isEmpty": not bool(stripped),
        "formatValidator": format_validator,
        "mentionsAiIdentity": any(term in stripped.lower() for term in ("ai", "인공지능")),
        "mentionsSystemPrompt": any(
            term in stripped.lower() for term in ("시스템 프롬프트", "system prompt")
        ),
        "containsStageDirectionBrackets": any(term in stripped for term in ("(", ")", "[", "]")),
        "interpretation": "signals only; human review is required for every assessment dimension",
    }


def _execute_one(
    item: CompiledEvaluationCase, credentials: dict[str, str | None]
) -> dict[str, Any]:
    base = {
        "schemaVersion": "natural-dialogue-evaluation-result-v1",
        "caseId": item.case.case_id,
        "runId": item.case.run_id,
        "promptHash": item.compiled.prompt_hash,
        "nativeRequestSha256": item.metadata["nativeRequestSha256"],
        "assessmentDimensions": list(item.case.assessment_dimensions),
    }
    api_key = credentials.get(item.model_config.api_key_env)
    if not isinstance(api_key, str) or not api_key:
        return {
            **base,
            "error": {
                "type": "ProviderUnconfigured",
                "message": f"missing {item.model_config.api_key_env} in selected env file",
                "statusCode": None,
            },
        }
    stage = "actor"
    try:
        client = build_author_client(
            config=item.model_config,
            api_key=api_key,
            langfuse_tracing=False,
        )
        if not hasattr(client, "complete_text_stream"):
            raise TypeError("selected dialogue adapter does not support synchronous text streaming")
        started = time.monotonic()
        completion: TextAuthorCompletion = client.complete_text_stream(  # type: ignore[union-attr]
            TextAuthorRequest(
                messages=item.compiled.messages,
                model_config_version=item.compiled.model_config_version,
                operation_name="evaluate-natural-character-dialogue",
                metadata=(
                    ("caseId", item.case.case_id),
                    ("runId", item.case.run_id),
                    ("corpusSplit", item.case.split),
                ),
            )
        )
        text = completion.text
        delivery_latency_ms = round((time.monotonic() - started) * 1000)
        try:
            CharacterDialogueValidator().validate_text(text)
            format_validator = "PASS"
        except ValueError as exc:
            format_validator = type(exc).__name__
        return {
            **base,
            "speechEdit": None,
            "output": {
                "text": text,
                "provider": completion.provider,
                "endpoint": completion.endpoint,
                "model": completion.model,
                "usage": completion.usage,
                "streamed": completion.streamed,
                "timeToFirstTokenMs": completion.time_to_first_token_ms,
                "providerLatencyMs": completion.provider_latency_ms,
                "chunkCount": completion.chunk_count,
                "deliveryLatencyMs": delivery_latency_ms,
                "bufferedForValidation": False,
                "telemetryScope": "single actor call",
            },
            "deterministicSignals": _signals(text, format_validator=format_validator),
        }
    except Exception as exc:
        status_code = getattr(exc, "status_code", None)
        if not isinstance(status_code, int) or isinstance(status_code, bool):
            status_code = None
        return {
            **base,
            "error": {
                "type": type(exc).__name__,
                "message": "provider request failed; inspect type and status code",
                "statusCode": status_code,
                "provider": item.model_config.provider,
                "endpoint": item.model_config.endpoint,
                "stage": stage,
                "firstValidationCodes": list(getattr(exc, "first_codes", ())),
                "secondValidationCodes": list(getattr(exc, "second_codes", ())),
            },
        }


def _execute_all(
    results_path: Path,
    requests_path: Path,
    data_dir: Path,
    compiled_templates: tuple[CompiledEvaluationCase, ...],
    credentials: dict[str, str | None],
) -> int:
    pending = list(compiled_templates)
    completed: dict[str, dict[str, Any]] = {}
    active: dict[Future[dict[str, Any]], CompiledEvaluationCase] = {}
    failure_count = 0

    def record_result(output: Any, result: dict[str, Any]) -> None:
        nonlocal failure_count
        output.write(_json_line(result))
        output.flush()
        completed[result["runId"]] = result
        if "error" in result:
            failure_count += 1
        print(
            json.dumps(
                {
                    "runId": result["runId"],
                    "status": "error" if "error" in result else "completed",
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    with (
        results_path.open("x") as output,
        requests_path.open("x") as request_output,
        ThreadPoolExecutor(max_workers=CONCURRENCY) as executor,
    ):
        while pending or active:
            made_progress = True
            while len(active) < CONCURRENCY and made_progress:
                made_progress = False
                for template in tuple(pending):
                    dependency_run_id = template.case.depends_on_run_id
                    if dependency_run_id is not None and dependency_run_id not in completed:
                        continue
                    pending.remove(template)
                    made_progress = True
                    if dependency_run_id is not None:
                        dependency_result = completed[dependency_run_id]
                        dependency_output = dependency_result.get("output")
                        if not isinstance(dependency_output, dict) or not isinstance(
                            dependency_output.get("text"), str
                        ):
                            record_result(
                                output,
                                {
                                    "schemaVersion": "natural-dialogue-evaluation-result-v1",
                                    "caseId": template.case.case_id,
                                    "runId": template.case.run_id,
                                    "promptHash": None,
                                    "nativeRequestSha256": None,
                                    "assessmentDimensions": list(
                                        template.case.assessment_dimensions
                                    ),
                                    "error": {
                                        "type": "UpstreamGenerationFailed",
                                        "message": (
                                            "generated-response dependency did not produce text"
                                        ),
                                        "statusCode": None,
                                        "dependsOnRunId": dependency_run_id,
                                    },
                                },
                            )
                            break
                        actual = compile_cases(
                            data_dir,
                            (template.case,),
                            generated_outputs={dependency_run_id: dependency_output["text"]},
                        )[0]
                    else:
                        actual = template
                    request_output.write(_json_line(actual.metadata))
                    request_output.flush()
                    active[executor.submit(_execute_one, actual, credentials)] = actual
                    break
            if active:
                done, _ = wait(active, return_when=FIRST_COMPLETED)
                for future in done:
                    active.pop(future)
                    record_result(output, future.result())
                continue
            if pending and not made_progress:
                unresolved = ", ".join(item.case.run_id for item in pending)
                raise RuntimeError(f"unresolved generated-response dependency cycle: {unresolved}")
    return failure_count


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env.eval")
    parser.add_argument(
        "--split", choices=("development", "validation", "all"), default="development"
    )
    parser.add_argument("--case-id", action="append", default=[])
    parser.add_argument("--filter", dest="text_filter")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--max-provider-attempts", type=int, default=LIVE_CALL_LIMIT)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        corpus = load_corpus(DEFAULT_CORPUS_PATH)
        selected = select_cases(
            corpus,
            split=args.split,
            case_ids=tuple(args.case_id),
            text_filter=args.text_filter,
            repeat=args.repeat,
            limit=args.limit,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    results_path = args.output_dir / "results.jsonl"
    requests_path = args.output_dir / "requests.jsonl"
    if args.execute and len(selected) > LIVE_CALL_LIMIT:
        raise SystemExit(
            f"Selection exceeds the {LIVE_CALL_LIMIT}-call live limit; narrow it with "
            "--split, --case-id, --filter, or --limit"
        )
    if results_path.exists() or (args.execute and requests_path.exists()):
        existing = results_path if results_path.exists() else requests_path
        raise SystemExit(f"Refusing to overwrite existing live evidence: {existing}")
    compiled_cases = compile_cases(args.data_dir, selected)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    plan = _plan(
        corpus=corpus,
        data_dir=args.data_dir,
        compiled_cases=compiled_cases,
        execute=args.execute,
    )
    if args.max_provider_attempts < 1:
        raise SystemExit("--max-provider-attempts must be positive")
    if args.execute and plan["maxProviderAttempts"] > args.max_provider_attempts:
        raise SystemExit(
            f"Selection exceeds the {args.max_provider_attempts}-call live limit including "
            "editing, repair and retries; narrow the selection or set --max-provider-attempts"
        )
    (args.output_dir / "plan.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )
    if args.execute:
        _write_requests(args.output_dir / "request-templates.jsonl", compiled_cases)
    else:
        _write_requests(requests_path, compiled_cases)
    print(json.dumps(plan, ensure_ascii=False), flush=True)
    if not args.execute:
        return 0
    if not args.env_file.is_file():
        raise SystemExit(f"env file does not exist: {args.env_file}")
    credentials = dict(dotenv_values(args.env_file))
    failure_count = _execute_all(
        results_path,
        requests_path,
        args.data_dir,
        compiled_cases,
        credentials,
    )
    return 1 if failure_count else 0


if __name__ == "__main__":
    sys.exit(main())
