from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
    ChapterTranscriptViolation,
    required_predecessor_chapter_ids,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION,
    R5_FIRST_DATE_FINAL_PROMPT_VERSION,
    R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION,
    R5_FIRST_MEETING_FINAL_PROMPT_VERSION,
    R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
    R5_SOME_DATE_DIALOGUE_PROMPT_VERSION,
    R5_SOME_DATE_FINAL_PROMPT_VERSION,
)
from relationship_quest_chat.domain.relationship.models import Stage

from relationship_quest_eval.chapter_identity import (
    EvaluationChapterDialogueArchive,
    evaluation_chapter_key,
    evaluation_chapter_uid,
)
from relationship_quest_eval.legacy.split_compiler import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
)
from relationship_quest_eval.paths import repo_root

MODULAR_PERSONA_REVISION = "han-seoyun-musical-r5"
MODULAR_GOLDEN_TRANSCRIPT_FIXTURE_SCHEMA_VERSION = (
    "successful-chapter-transcript-fixture-v1"
)

MODULAR_GOLDEN_MANIFEST_FIELDS = frozenset(
    {
        "personaDigest",
        "relationshipProfileRevision",
        "relationshipProfileDigest",
        "transcriptPolicyVersion",
        "priorChapterIds",
        "priorArchiveDigests",
        "priorTranscriptFixture",
        "promptVersions",
        "modelConfigVersions",
    }
)

_PROJECT_ROOT = repo_root()
_PERSONA_DIRECTORY = _PROJECT_ROOT / "data" / "personas"
_RELATIONSHIP_PROFILE_DIRECTORY = _PROJECT_ROOT / "data" / "relationship_profiles"

_ROLE_FIELDS = frozenset({"DIALOGUE", "ASSESSOR", "FINAL_DIALOGUE"})
_FIXTURE_FIELDS = frozenset({"schemaVersion", "archives"})
_ARCHIVE_FIELDS = frozenset(
    {
        "schemaVersion",
        "questSessionId",
        "runId",
        "chapterId",
        "resultingStage",
        "messages",
    }
)
_MESSAGE_FIELDS = frozenset({"role", "content"})

_CANDIDATE_VERSIONS = {
    "FIRST_MEETING_CAFE": frozenset({"5.6.0", "5.7.0"}),
    "FIRST_DATE_MUSICAL": frozenset({"0.5.0"}),
    "SOME_DATE_YAJANG": frozenset({"0.5.0"}),
}
_RELATIONSHIP_PROFILE_REVISIONS = {
    "FIRST_MEETING_CAFE": "han-seoyun-first-meeting-r1",
    "FIRST_DATE_MUSICAL": "han-seoyun-first-date-r1",
    "SOME_DATE_YAJANG": "han-seoyun-some-date-r1",
}
_PROMPT_VERSIONS = {
    "FIRST_MEETING_CAFE": {
        "DIALOGUE": R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION,
        "ASSESSOR": R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
        "FINAL_DIALOGUE": R5_FIRST_MEETING_FINAL_PROMPT_VERSION,
    },
    "FIRST_DATE_MUSICAL": {
        "DIALOGUE": R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION,
        "ASSESSOR": R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        "FINAL_DIALOGUE": R5_FIRST_DATE_FINAL_PROMPT_VERSION,
    },
    "SOME_DATE_YAJANG": {
        "DIALOGUE": R5_SOME_DATE_DIALOGUE_PROMPT_VERSION,
        "ASSESSOR": R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
        "FINAL_DIALOGUE": R5_SOME_DATE_FINAL_PROMPT_VERSION,
    },
}
_MODEL_CONFIG_VERSIONS = {
    "DIALOGUE": DIALOGUE_MODEL_CONFIG_VERSION,
    "ASSESSOR": ASSESSOR_MODEL_CONFIG_VERSION,
    "FINAL_DIALOGUE": FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
}
_RESULTING_STAGES = {
    "FIRST_MEETING_CAFE": Stage.ACQUAINTANCE,
    "FIRST_DATE_MUSICAL": Stage.FLIRTING,
}


@dataclass(frozen=True, slots=True)
class ModularGoldenContext:
    persona_revision: str
    persona_digest: str
    relationship_profile_revision: str
    relationship_profile_digest: str
    transcript_policy_version: str
    prior_chapter_ids: tuple[str, ...]
    prior_archive_digests: tuple[str, ...]
    prior_transcript_fixture: str | None
    prior_archives: tuple[ChapterDialogueArchive, ...]
    prompt_versions: tuple[tuple[str, str], ...]
    model_config_versions: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class LoadedModularGoldenContext:
    context: ModularGoldenContext
    fixture_hash_input: tuple[str, bytes] | None


def is_modular_golden_manifest(payload: Mapping[str, Any]) -> bool:
    return payload.get("personaRevision") == MODULAR_PERSONA_REVISION


def load_modular_golden_context(
    payload: Mapping[str, Any],
    *,
    directory: Path,
    contract: ChapterContract,
    error_type: type[ValueError],
) -> LoadedModularGoldenContext:
    chapter_id = contract.chapter_key
    try:
        allowed_versions = _CANDIDATE_VERSIONS[chapter_id]
        profile_revision = _RELATIONSHIP_PROFILE_REVISIONS[chapter_id]
        expected_prompts = _PROMPT_VERSIONS[chapter_id]
    except KeyError as error:
        raise error_type(f"unsupported modular Golden chapter: {chapter_id}") from error

    actual_version = _text(payload["version"], "manifest.version", error_type)
    if actual_version not in allowed_versions:
        expected = ", ".join(sorted(allowed_versions))
        raise error_type(
            f"manifest candidate version differs from {chapter_id}: "
            f"expected {expected}"
        )
    persona_revision = _text(
        payload["personaRevision"], "manifest.personaRevision", error_type
    )
    if persona_revision != MODULAR_PERSONA_REVISION:
        raise error_type("manifest personaRevision is not the modular r5 revision")

    try:
        persona = LocalPersonaRegistry(_PERSONA_DIRECTORY).resolve(persona_revision)
    except (OSError, TypeError, ValueError) as error:
        raise error_type(f"failed to resolve manifest personaRevision: {error}") from error
    if not isinstance(persona, PersonaSpecV5):
        raise error_type("manifest personaRevision did not resolve to PersonaSpecV5")
    persona_digest = _text(
        payload["personaDigest"], "manifest.personaDigest", error_type
    )
    if persona_digest != persona.source_digest:
        raise error_type("manifest personaDigest differs from the persona asset")

    actual_profile_revision = _text(
        payload["relationshipProfileRevision"],
        "manifest.relationshipProfileRevision",
        error_type,
    )
    if actual_profile_revision != profile_revision:
        raise error_type(
            "manifest relationshipProfileRevision differs from the chapter r5 profile"
        )
    try:
        profile = LocalRelationshipProfileRegistry(
            _RELATIONSHIP_PROFILE_DIRECTORY
        ).resolve(actual_profile_revision)
        profile.validate_for(persona=persona, contract=contract)
    except (OSError, TypeError, ValueError) as error:
        raise error_type(
            f"failed to resolve manifest relationshipProfileRevision: {error}"
        ) from error
    profile_digest = _text(
        payload["relationshipProfileDigest"],
        "manifest.relationshipProfileDigest",
        error_type,
    )
    if profile_digest != profile.source_digest:
        raise error_type(
            "manifest relationshipProfileDigest differs from the relationship profile asset"
        )

    transcript_policy_version = _text(
        payload["transcriptPolicyVersion"],
        "manifest.transcriptPolicyVersion",
        error_type,
    )
    if transcript_policy_version != SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION:
        raise error_type("manifest transcriptPolicyVersion differs from runtime")

    prompt_versions = _role_map(
        payload["promptVersions"], "manifest.promptVersions", error_type
    )
    model_config_versions = _role_map(
        payload["modelConfigVersions"], "manifest.modelConfigVersions", error_type
    )
    if prompt_versions != expected_prompts:
        raise error_type("manifest promptVersions differ from the chapter r5 compiler")
    if model_config_versions != _MODEL_CONFIG_VERSIONS:
        raise error_type("manifest modelConfigVersions differ from the split compiler")

    required_ids = required_predecessor_chapter_ids(chapter_id)
    prior_chapter_ids = _text_tuple(
        payload["priorChapterIds"], "manifest.priorChapterIds", error_type
    )
    if prior_chapter_ids != required_ids:
        raise error_type(
            "manifest priorChapterIds are missing or reordered; "
            f"expected {list(required_ids)}"
        )
    prior_archive_digests = _text_tuple(
        payload["priorArchiveDigests"], "manifest.priorArchiveDigests", error_type
    )

    fixture_value = payload["priorTranscriptFixture"]
    archives: tuple[ChapterDialogueArchive, ...]
    fixture_hash_input: tuple[str, bytes] | None
    fixture_name: str | None
    if not required_ids:
        if fixture_value is not None:
            raise error_type(
                "manifest priorTranscriptFixture must be null without predecessors"
            )
        if prior_archive_digests:
            raise error_type(
                "manifest priorArchiveDigests must be empty without predecessors"
            )
        fixture_name = None
        fixture_hash_input = None
        archives = ()
    else:
        fixture_name = _safe_relative_fixture_path(
            fixture_value, directory=directory, error_type=error_type
        )
        fixture_path = directory / fixture_name
        try:
            fixture_raw = fixture_path.read_bytes()
            fixture_payload = _object(
                json.loads(fixture_raw), "prior transcript fixture", error_type
            )
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise error_type(f"failed to read priorTranscriptFixture: {error}") from error
        _exact_fields(
            fixture_payload,
            _FIXTURE_FIELDS,
            "prior transcript fixture",
            error_type,
        )
        fixture_schema = _text(
            fixture_payload["schemaVersion"],
            "prior transcript fixture.schemaVersion",
            error_type,
        )
        if fixture_schema != MODULAR_GOLDEN_TRANSCRIPT_FIXTURE_SCHEMA_VERSION:
            raise error_type("unsupported prior transcript fixture schema")
        archives = tuple(
            _archive(value, f"prior transcript fixture.archives[{index}]", error_type)
            for index, value in enumerate(
                _list(
                    fixture_payload["archives"],
                    "prior transcript fixture.archives",
                    error_type,
                )
            )
        )
        fixture_hash_input = (fixture_name, fixture_raw)

    archive_ids = tuple(evaluation_chapter_key(archive.chapter_uid) for archive in archives)
    if archive_ids != required_ids:
        raise error_type(
            "prior transcript fixture archives are missing or reordered; "
            f"expected {list(required_ids)}"
        )
    _validate_archive_progression(archives, error_type=error_type)
    actual_archive_digests = tuple(archive.digest for archive in archives)
    if prior_archive_digests != actual_archive_digests:
        raise error_type(
            "manifest priorArchiveDigests differ from the prior transcript fixture"
        )

    return LoadedModularGoldenContext(
        context=ModularGoldenContext(
            persona_revision=persona_revision,
            persona_digest=persona_digest,
            relationship_profile_revision=actual_profile_revision,
            relationship_profile_digest=profile_digest,
            transcript_policy_version=transcript_policy_version,
            prior_chapter_ids=prior_chapter_ids,
            prior_archive_digests=prior_archive_digests,
            prior_transcript_fixture=fixture_name,
            prior_archives=archives,
            prompt_versions=tuple(sorted(prompt_versions.items())),
            model_config_versions=tuple(sorted(model_config_versions.items())),
        ),
        fixture_hash_input=fixture_hash_input,
    )


def _archive(
    value: object,
    path: str,
    error_type: type[ValueError],
) -> ChapterDialogueArchive:
    payload = _object(value, path, error_type)
    _exact_fields(payload, _ARCHIVE_FIELDS, path, error_type)
    messages: list[ChatMessage] = []
    for index, raw_message in enumerate(
        _list(payload["messages"], f"{path}.messages", error_type)
    ):
        message_path = f"{path}.messages[{index}]"
        message = _object(raw_message, message_path, error_type)
        _exact_fields(message, _MESSAGE_FIELDS, message_path, error_type)
        try:
            messages.append(
                ChatMessage(
                    role=ChatRole(_text(message["role"], f"{message_path}.role", error_type)),
                    content=_text_preserving_whitespace(
                        message["content"], f"{message_path}.content", error_type
                    ),
                )
            )
        except ValueError as error:
            raise error_type(f"invalid archive message at {message_path}: {error}") from error
    try:
        return EvaluationChapterDialogueArchive(
            schema_version=_text(
                payload["schemaVersion"], f"{path}.schemaVersion", error_type
            ),
            quest_session_id=_text(
                payload["questSessionId"], f"{path}.questSessionId", error_type
            ),
            run_id=_text(payload["runId"], f"{path}.runId", error_type),
            chapter_uid=evaluation_chapter_uid(
                _text(payload["chapterId"], f"{path}.chapterId", error_type)
            ),
            resulting_stage=Stage(
                _text(payload["resultingStage"], f"{path}.resultingStage", error_type)
            ),
            messages=tuple(messages),
        )
    except (ChapterTranscriptViolation, ValueError) as error:
        raise error_type(f"invalid archive at {path}: {error}") from error


def _validate_archive_progression(
    archives: tuple[ChapterDialogueArchive, ...],
    *,
    error_type: type[ValueError],
) -> None:
    if not archives:
        return
    session_id = archives[0].quest_session_id
    if any(archive.quest_session_id != session_id for archive in archives):
        raise error_type("prior transcript fixture archives must share questSessionId")
    for archive in archives:
        chapter_key = evaluation_chapter_key(archive.chapter_uid)
        expected_stage = _RESULTING_STAGES.get(chapter_key)
        if expected_stage is None or archive.resulting_stage is not expected_stage:
            raise error_type(
                f"archive {chapter_key} resultingStage differs from its chapter target"
            )


def _safe_relative_fixture_path(
    value: object,
    *,
    directory: Path,
    error_type: type[ValueError],
) -> str:
    fixture_name = _text(value, "manifest.priorTranscriptFixture", error_type)
    fixture_path = Path(fixture_name)
    if (
        fixture_path.is_absolute()
        or len(fixture_path.parts) != 1
        or fixture_path.name != fixture_name
        or "\\" in fixture_name
    ):
        raise error_type("manifest priorTranscriptFixture must be a simple relative filename")
    base = directory.resolve()
    resolved = (directory / fixture_path).resolve()
    if not resolved.is_relative_to(base):
        raise error_type("manifest priorTranscriptFixture escapes the dataset directory")
    return fixture_name


def _role_map(
    value: object, path: str, error_type: type[ValueError]
) -> dict[str, str]:
    payload = _object(value, path, error_type)
    _exact_fields(payload, _ROLE_FIELDS, path, error_type)
    return {
        key: _text(item, f"{path}.{key}", error_type)
        for key, item in payload.items()
    }


def _object(
    value: object, path: str, error_type: type[ValueError]
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise error_type(f"expected object at {path}")
    return value


def _list(
    value: object, path: str, error_type: type[ValueError]
) -> list[Any]:
    if not isinstance(value, list):
        raise error_type(f"expected array at {path}")
    return value


def _text(value: object, path: str, error_type: type[ValueError]) -> str:
    if not isinstance(value, str) or not value.strip():
        raise error_type(f"expected non-empty text at {path}")
    return value.strip()


def _text_preserving_whitespace(
    value: object, path: str, error_type: type[ValueError]
) -> str:
    if not isinstance(value, str) or not value.strip():
        raise error_type(f"expected non-empty text at {path}")
    return value


def _text_tuple(
    value: object, path: str, error_type: type[ValueError]
) -> tuple[str, ...]:
    values = tuple(
        _text(item, f"{path}[{index}]", error_type)
        for index, item in enumerate(_list(value, path, error_type))
    )
    if len(values) != len(set(values)):
        raise error_type(f"duplicate text at {path}")
    return values


def _exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    path: str,
    error_type: type[ValueError],
) -> None:
    actual = frozenset(value)
    if actual != expected:
        raise error_type(
            f"fixture fields differ at {path}; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


__all__ = [
    "MODULAR_GOLDEN_MANIFEST_FIELDS",
    "MODULAR_GOLDEN_TRANSCRIPT_FIXTURE_SCHEMA_VERSION",
    "MODULAR_PERSONA_REVISION",
    "LoadedModularGoldenContext",
    "ModularGoldenContext",
    "is_modular_golden_manifest",
    "load_modular_golden_context",
]
