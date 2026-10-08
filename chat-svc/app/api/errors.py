"""Validated, stable, safe Admin API error wire format."""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


@dataclass(frozen=True, slots=True)
class _ErrorContract:
    message: str
    retryable: bool
    status_code: int


KNOWN_ADMIN_ERRORS = MappingProxyType(
    {
        "ADMIN_AUTHENTICATION_FAILED": _ErrorContract("관리자 인증에 실패했습니다.", False, 401),
        "ADMIN_DEPENDENCY_UNAVAILABLE": _ErrorContract(
            "관리자 서비스를 일시적으로 사용할 수 없습니다.", True, 503
        ),
        "ADMIN_FORBIDDEN": _ErrorContract("이 작업을 수행할 권한이 없습니다.", False, 403),
        "ADMIN_INPUT_INVALID": _ErrorContract("입력값이 올바르지 않습니다.", False, 422),
        "APPROVED_FINGERPRINT_CONFLICT": _ErrorContract(
            "승인 지문이 일치하지 않습니다.", False, 409
        ),
        "ARTIFACT_DIGEST_CONFLICT": _ErrorContract(
            "아티팩트 해시가 일치하지 않습니다.", False, 409
        ),
        "AUTHORING_DOCUMENT_INVALID": _ErrorContract("작성 문서가 올바르지 않습니다.", False, 422),
        "AUTHORING_NO_CHANGES": _ErrorContract("변경된 작성 내용이 없습니다.", False, 409),
        "AUTHORING_PROJECT_NOT_FOUND": _ErrorContract("프로젝트 없음", False, 404),
        "AUTHORING_REVISION_NOT_FOUND": _ErrorContract(
            "작성 리비전을 찾을 수 없습니다.", False, 404
        ),
        "AUTHORING_REVISION_IMMUTABLE": _ErrorContract(
            "작성 리비전은 변경할 수 없습니다.", False, 409
        ),
        "AUTHORING_VERSION_CONFLICT": _ErrorContract("작성 버전이 일치하지 않습니다.", False, 409),
        "CHARACTER_PACK_INVALID": _ErrorContract("캐릭터 팩이 올바르지 않습니다.", False, 422),
        "CONTENT_CONTRACT_VERSION_MISMATCH": _ErrorContract(
            "콘텐츠 계약 버전이 일치하지 않습니다.", False, 503
        ),
        "CONTENT_IMMUTABLE_VERSION_CONFLICT": _ErrorContract(
            "불변 콘텐츠 버전이 충돌합니다.", False, 409
        ),
        "CONTENT_LOCALE_UNSUPPORTED": _ErrorContract(
            "지원하지 않는 콘텐츠 언어입니다.", False, 422
        ),
        "CONTENT_RELEASE_HEAD_CONFLICT": _ErrorContract(
            "콘텐츠 릴리스가 변경되었습니다.", False, 409
        ),
        "CONTENT_VERIFY_FAILED": _ErrorContract("콘텐츠 검증에 실패했습니다.", False, 422),
        "DRAFT_NOT_FOUND": _ErrorContract("초안을 찾을 수 없습니다.", False, 404),
        "DRAFT_REVIEW_CONFLICT": _ErrorContract("초안 검토 상태가 충돌합니다.", False, 409),
        "DRAFT_STATE_CONFLICT": _ErrorContract("초안 상태가 충돌합니다.", False, 409),
        "DRAFT_VERSION_CONFLICT": _ErrorContract("초안 버전이 일치하지 않습니다.", False, 409),
        "DRAFT_VERSION_EXHAUSTED": _ErrorContract("초안 버전을 더 만들 수 없습니다.", False, 409),
        "EVIDENCE_INCOMPLETE": _ErrorContract("검증 근거가 충분하지 않습니다.", False, 422),
        "IDEMPOTENCY_IN_PROGRESS": _ErrorContract("동일한 요청이 처리 중입니다.", True, 409),
        "IDEMPOTENCY_KEY_REUSED": _ErrorContract(
            "멱등성 키가 다른 요청에 사용되었습니다.", False, 409
        ),
        "LAST_ACTIVE_OWNER_CONFLICT": _ErrorContract(
            "마지막 활성 소유자는 변경할 수 없습니다.", False, 409
        ),
        "PLATFORM_LEDGER_MISMATCH": _ErrorContract(
            "플랫폼 원장과 작성 프로젝트가 일치하지 않습니다.", False, 409
        ),
        "PLATFORM_SYNC_FAILED": _ErrorContract("플랫폼 동기화에 실패했습니다.", True, 503),
        "PRINCIPAL_NOT_FOUND": _ErrorContract("관리자 계정을 찾을 수 없습니다.", False, 404),
        "PRINCIPAL_STATUS_CONFLICT": _ErrorContract("관리자 계정 상태가 충돌합니다.", False, 409),
        "PROMOTION_INTENT_CONFLICT": _ErrorContract("배포 요청이 충돌합니다.", False, 409),
        "PROMOTION_NOT_FOUND": _ErrorContract("배포 기록을 찾을 수 없습니다.", False, 404),
        "ROLE_BINDING_CONFLICT": _ErrorContract("역할 할당 상태가 충돌합니다.", False, 409),
        "ROLE_BINDING_NOT_FOUND": _ErrorContract("역할 할당을 찾을 수 없습니다.", False, 409),
        "VERIFY_SUPERSEDED_BEFORE_RECOVERY": _ErrorContract(
            "검증 결과가 복구 전에 대체되었습니다.", False, 409
        ),
    }
)

_ALLOWED_DETAIL_KEYS = frozenset(
    {
        "chapter",
        "contract",
        "currentArtifactSha256",
        "currentDraftVersion",
        "currentReleaseId",
        "currentVersion",
        "document",
        "expectedArtifactSha256",
        "expectedDraftVersion",
        "expectedReleaseId",
        "expectedVersion",
        "field",
        "revision",
    }
)
_SHA256 = re.compile(r"[0-9a-f]{64}")
_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")
_DETAIL_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}")
_MAX_DETAIL_STRING_LENGTH = 200


def _validated_details(details: dict[str, Any]) -> Mapping[str, str | int | bool | None]:
    if type(details) is not dict:
        raise TypeError("admin error details must be a dict")
    unknown_keys = details.keys() - _ALLOWED_DETAIL_KEYS
    if unknown_keys:
        raise ValueError("admin error detail keys are not allowed")

    validated: dict[str, str | int | bool | None] = {}
    for key, value in details.items():
        if value is not None and type(value) not in (str, int, bool):
            raise TypeError("admin error detail values must be scalar")
        if isinstance(value, str):
            if not 1 <= len(value) <= _MAX_DETAIL_STRING_LENGTH:
                raise ValueError("admin error detail strings must be bounded")
            if any(unicodedata.category(character).startswith("C") for character in value):
                raise ValueError("admin error detail strings contain unsafe characters")
        if key in {"field", "document", "contract", "revision"} and (
            not isinstance(value, str) or _DETAIL_IDENTIFIER.fullmatch(value) is None
        ):
            raise ValueError("invalid detail identifier")
        if key == "chapter" and (
            (type(value) is not int or value < 0)
            if not isinstance(value, str)
            else _DETAIL_IDENTIFIER.fullmatch(value) is None
        ):
            raise ValueError("invalid chapter detail")
        if key in {"expectedArtifactSha256", "currentArtifactSha256"} and (
            not isinstance(value, str) or _SHA256.fullmatch(value) is None
        ):
            raise ValueError("invalid artifact digest detail")
        if (
            key in {"expectedReleaseId", "currentReleaseId"}
            and value is not None
            and (not isinstance(value, str) or _RELEASE_ID.fullmatch(value) is None)
        ):
            raise ValueError("invalid release id detail")
        if key in {"expectedDraftVersion", "currentDraftVersion"} and (
            type(value) is not int or not 1 <= value <= 2_147_483_647
        ):
            raise ValueError("invalid draft version detail")
        if key in {"expectedVersion", "currentVersion"}:
            valid_number = type(value) is int and 1 <= value <= 2_147_483_647
            valid_identifier = (
                isinstance(value, str) and _DETAIL_IDENTIFIER.fullmatch(value) is not None
            )
            if not valid_number and not valid_identifier:
                raise ValueError("invalid version detail")
        validated[key] = value
    return MappingProxyType(validated)


class AdminApiError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        retryable: bool,
        details: dict[str, Any],
        status_code: int,
    ) -> None:
        contract = KNOWN_ADMIN_ERRORS.get(code)
        if contract is None:
            raise ValueError("unknown admin error code")
        if message != contract.message:
            raise ValueError("admin error message does not match the safe catalog")
        if type(retryable) is not bool:
            raise TypeError("admin error retryable must be a bool")
        if retryable is not contract.retryable:
            raise ValueError("admin error retryable does not match the catalog")
        if type(status_code) is not int:
            raise TypeError("admin error status code must be an int")
        if status_code != contract.status_code:
            raise ValueError("admin error status code does not match the catalog")
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = _validated_details(details)
        self.status_code = status_code


def error_payload(error: AdminApiError) -> dict[str, dict[str, Any]]:
    return {
        "error": {
            "code": error.code,
            "message": error.message,
            "retryable": error.retryable,
            "details": dict(error.details),
        }
    }


async def admin_api_error_handler(_request: Request, error: AdminApiError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code, content=error_payload(error))


__all__ = ["AdminApiError", "KNOWN_ADMIN_ERRORS", "admin_api_error_handler", "error_payload"]
