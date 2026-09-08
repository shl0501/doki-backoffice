"""Strict, portable manifest for published-content runtime experiments."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

SCHEMA_VERSION = "rqc-runtime-experiment-v1"
MAX_CASES = 100
MAX_TURNS_PER_CASE = 20
MAX_GENERATION_SUBMISSIONS = 500


class ManifestError(ValueError):
    """The experiment manifest is malformed or requests unsupported behavior."""


@dataclass(frozen=True)
class RuntimeCase:
    case_id: str
    character_uid: str
    chapter_uid: str
    user_messages: tuple[str, ...]
    meeting_context: str | None = None
    user_display_name: str | None = None
    background: str | None = None


@dataclass(frozen=True)
class RuntimeManifest:
    experiment_id: str
    dataset_id: str
    dataset_version: str
    generate_opening: bool
    cases: tuple[RuntimeCase, ...]
    canonical_document: dict[str, Any]
    canonical_bytes: bytes
    sha256: str

    @property
    def generation_submissions(self) -> int:
        return sum(len(case.user_messages) for case in self.cases) + (
            len(self.cases) if self.generate_opening else 0
        )


def _mapping(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ManifestError(f"{path} must be an object")
    return value


def _reject_unknown(value: dict[str, Any], allowed: set[str], path: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ManifestError(f"{path} has unknown fields: {', '.join(unknown)}")


def _text(
    value: object,
    path: str,
    *,
    maximum: int | None = None,
    require_trimmed: bool = False,
) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{path} must be a non-whitespace string")
    if maximum is not None and len(value) > maximum:
        raise ManifestError(f"{path} must be at most {maximum} characters")
    if require_trimmed and value != value.strip():
        raise ManifestError(f"{path} must not have leading or trailing whitespace")
    return value


def _optional_text(value: object, path: str, maximum: int) -> str | None:
    if value is None:
        return None
    return _text(value, path, maximum=maximum)


def _canonical_uuid(value: object, path: str) -> str:
    text = _text(value, path)
    try:
        parsed = UUID(text)
    except (ValueError, AttributeError) as error:
        raise ManifestError(f"{path} must be a canonical UUID") from error
    if str(parsed) != text:
        raise ManifestError(f"{path} must be a canonical UUID")
    return text


def _parse_case(value: object, index: int) -> RuntimeCase:
    path = f"cases[{index}]"
    item = _mapping(value, path)
    _reject_unknown(
        item,
        {
            "caseId",
            "characterUid",
            "chapterUid",
            "userMessages",
            "meetingContext",
            "userDisplayName",
            "background",
        },
        path,
    )
    messages = item.get("userMessages")
    if not isinstance(messages, list) or not messages:
        raise ManifestError(f"{path}.userMessages must be a nonempty array")
    if len(messages) > MAX_TURNS_PER_CASE:
        raise ManifestError(
            f"{path}.userMessages exceeds maximum turns per case ({MAX_TURNS_PER_CASE})"
        )
    return RuntimeCase(
        case_id=_text(item.get("caseId"), f"{path}.caseId", maximum=128),
        character_uid=_canonical_uuid(item.get("characterUid"), f"{path}.characterUid"),
        chapter_uid=_canonical_uuid(item.get("chapterUid"), f"{path}.chapterUid"),
        user_messages=tuple(
            _text(message, f"{path}.userMessages[{message_index}]", maximum=4000)
            for message_index, message in enumerate(messages)
        ),
        meeting_context=_optional_text(item.get("meetingContext"), f"{path}.meetingContext", 128),
        user_display_name=_optional_text(
            item.get("userDisplayName"), f"{path}.userDisplayName", 64
        ),
        background=_optional_text(item.get("background"), f"{path}.background", 64),
    )


def load_runtime_manifest(path: Path) -> RuntimeManifest:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ManifestError(f"manifest is not valid JSON: {error.msg}") from error
    document = _mapping(raw, "manifest")
    _reject_unknown(
        document,
        {
            "schemaVersion",
            "experimentId",
            "datasetId",
            "datasetVersion",
            "generateOpening",
            "cases",
        },
        "manifest",
    )
    if document.get("schemaVersion") != SCHEMA_VERSION:
        raise ManifestError(f"schemaVersion must be {SCHEMA_VERSION!r}")
    generate_opening = document.get("generateOpening", False)
    if not isinstance(generate_opening, bool):
        raise ManifestError("generateOpening must be a boolean")
    raw_cases = document.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise ManifestError("cases must be a nonempty array")
    if len(raw_cases) > MAX_CASES:
        raise ManifestError(f"cases exceeds maximum ({MAX_CASES})")
    cases = tuple(_parse_case(item, index) for index, item in enumerate(raw_cases))
    seen: set[str] = set()
    for case in cases:
        if case.case_id in seen:
            raise ManifestError(f"duplicate caseId: {case.case_id}")
        seen.add(case.case_id)

    canonical_bytes = json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    manifest = RuntimeManifest(
        experiment_id=_text(document.get("experimentId"), "experimentId", maximum=128),
        dataset_id=_text(document.get("datasetId"), "datasetId", maximum=256),
        dataset_version=_text(document.get("datasetVersion"), "datasetVersion", maximum=128),
        generate_opening=generate_opening,
        cases=cases,
        canonical_document=document,
        canonical_bytes=canonical_bytes,
        sha256=hashlib.sha256(canonical_bytes).hexdigest(),
    )
    if manifest.generation_submissions > MAX_GENERATION_SUBMISSIONS:
        raise ManifestError(
            "manifest generation submissions exceed maximum "
            f"({manifest.generation_submissions} > {MAX_GENERATION_SUBMISSIONS})"
        )
    return manifest


__all__ = [
    "MAX_CASES",
    "MAX_GENERATION_SUBMISSIONS",
    "MAX_TURNS_PER_CASE",
    "ManifestError",
    "RuntimeCase",
    "RuntimeManifest",
    "SCHEMA_VERSION",
    "load_runtime_manifest",
]
