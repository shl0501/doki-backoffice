"""Immutable domain values for mutable authoring workspaces."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from app.api.errors import AdminApiError

_DOCUMENT_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}")


class AuthoringProjectNotFound(AdminApiError):
    def __init__(self) -> None:
        super().__init__("AUTHORING_PROJECT_NOT_FOUND", "프로젝트 없음", False, {}, 404)


class AuthoringRevisionNotFound(AdminApiError):
    def __init__(self) -> None:
        super().__init__(
            "AUTHORING_REVISION_NOT_FOUND",
            "작성 리비전을 찾을 수 없습니다.",
            False,
            {},
            404,
        )


class AuthoringVersionConflict(AdminApiError):
    def __init__(self, expected_version: int, current_version: int) -> None:
        super().__init__(
            "AUTHORING_VERSION_CONFLICT",
            "작성 버전이 일치하지 않습니다.",
            False,
            {"expectedVersion": expected_version, "currentVersion": current_version},
            409,
        )


class ContentLocaleUnsupported(AdminApiError):
    def __init__(self) -> None:
        super().__init__(
            "CONTENT_LOCALE_UNSUPPORTED",
            "지원하지 않는 콘텐츠 언어입니다.",
            False,
            {},
            422,
        )


class AuthoringDocumentInvalid(AdminApiError):
    def __init__(self, document: str, field: str | None = None) -> None:
        details: dict[str, str] = {"document": document}
        if field is not None:
            details["field"] = field
        super().__init__(
            "AUTHORING_DOCUMENT_INVALID",
            "작성 문서가 올바르지 않습니다.",
            False,
            details,
            422,
        )


class PlatformLedgerMismatch(AdminApiError):
    def __init__(self) -> None:
        super().__init__(
            "PLATFORM_LEDGER_MISMATCH",
            "플랫폼 원장과 작성 프로젝트가 일치하지 않습니다.",
            False,
            {"field": "platformCharacterId"},
            409,
        )


class AdminDependencyUnavailable(AdminApiError):
    def __init__(self) -> None:
        super().__init__(
            "ADMIN_DEPENDENCY_UNAVAILABLE",
            "관리자 서비스를 일시적으로 사용할 수 없습니다.",
            True,
            {},
            503,
        )


@dataclass(frozen=True, slots=True)
class DocumentKey:
    document_type: str
    document_key: str

    def __post_init__(self) -> None:
        if _DOCUMENT_PART.fullmatch(self.document_type) is None:
            raise AuthoringDocumentInvalid("document", "documentType")
        if _DOCUMENT_PART.fullmatch(self.document_key) is None:
            raise AuthoringDocumentInvalid(self.document_type, "documentKey")


@dataclass(frozen=True, slots=True)
class ChapterSlot:
    number: int
    chapter_uid: uuid.UUID
    mode: str
    entry_stage: str
    turn_limit: int | None
    chapter_slug: str | None


@dataclass(frozen=True, slots=True)
class AuthoringLedger:
    platform_character_id: int
    character_uid: uuid.UUID
    is_active: bool
    chat_ready: bool
    chapter_slots: tuple[ChapterSlot, ...]

    @classmethod
    def from_json(cls, value: dict[str, Any]) -> AuthoringLedger:
        try:
            slots_value = value["chapterSlots"]
            if not isinstance(slots_value, list):
                raise TypeError
            slots = tuple(
                ChapterSlot(
                    number=_strict_positive_int(item["number"]),
                    chapter_uid=uuid.UUID(item["chapterUid"]),
                    mode=_strict_string(item["mode"]),
                    entry_stage=_strict_string(item["entryStage"]),
                    turn_limit=_optional_positive_int(item["turnLimit"]),
                    chapter_slug=_optional_string(item["chapterSlug"]),
                )
                for item in slots_value
                if isinstance(item, dict)
            )
            ledger = cls(
                platform_character_id=_strict_positive_int(value["platformCharacterId"]),
                character_uid=uuid.UUID(value["characterUid"]),
                is_active=_strict_bool(value["isActive"]),
                chat_ready=_strict_bool(value["chatReady"]),
                chapter_slots=slots,
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ValueError("invalid authoring ledger") from None
        if len(slots) != len(slots_value):
            raise ValueError("invalid authoring ledger")
        numbers = [slot.number for slot in slots]
        if numbers != sorted(numbers) or len(numbers) != len(set(numbers)):
            raise ValueError("invalid authoring ledger ordering")
        return ledger

    def to_json(self) -> dict[str, Any]:
        return {
            "platformCharacterId": self.platform_character_id,
            "characterUid": str(self.character_uid),
            "isActive": self.is_active,
            "chatReady": self.chat_ready,
            "chapterSlots": [
                {
                    "number": slot.number,
                    "chapterUid": str(slot.chapter_uid),
                    "mode": slot.mode,
                    "entryStage": slot.entry_stage,
                    "turnLimit": slot.turn_limit,
                    "chapterSlug": slot.chapter_slug,
                }
                for slot in self.chapter_slots
            ],
        }


def _strict_positive_int(value: Any) -> int:
    if type(value) is not int or value < 1:
        raise ValueError
    return value


def _strict_string(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError
    return value


def _optional_positive_int(value: Any) -> int | None:
    return None if value is None else _strict_positive_int(value)


def _optional_string(value: Any) -> str | None:
    return None if value is None else _strict_string(value)


def _strict_bool(value: Any) -> bool:
    if type(value) is not bool:
        raise ValueError
    return value


@dataclass(frozen=True, slots=True)
class AuthoringProject:
    id: str
    platform_character_id: int
    character_uid: uuid.UUID
    state: str
    workspace_version: int
    latest_revision_id: str | None
    created_by: str
    updated_by: str
    ledger_snapshot: AuthoringLedger
    #: 이 프로젝트가 저작하는 콘텐츠 언어. 한 캐릭터는 언어마다 프로젝트를 하나씩 가진다 —
    #: chat-svc 언어 팩이 페르소나부터 챕터까지 통째로 따로 있는 것과 같은 단위다.
    locale: str = "ko"


@dataclass(frozen=True, slots=True)
class AuthoringDocument:
    project_id: str
    key: DocumentKey
    body: dict[str, Any]
    body_sha256: str


@dataclass(frozen=True, slots=True)
class AuthoringBundle:
    project_id: str
    workspace_version: int
    documents: tuple[AuthoringDocument, ...]


@dataclass(frozen=True, slots=True)
class WorkspaceMutation:
    project_id: str
    workspace_version: int
    body_sha256: str | None


__all__ = [
    "AdminDependencyUnavailable",
    "AuthoringBundle",
    "AuthoringDocument",
    "AuthoringDocumentInvalid",
    "AuthoringLedger",
    "AuthoringProject",
    "AuthoringProjectNotFound",
    "AuthoringRevisionNotFound",
    "AuthoringVersionConflict",
    "ChapterSlot",
    "ContentLocaleUnsupported",
    "DocumentKey",
    "PlatformLedgerMismatch",
    "WorkspaceMutation",
]
