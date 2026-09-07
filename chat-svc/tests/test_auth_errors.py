from unittest.mock import AsyncMock, Mock

import pytest

from app.api.auth import verify_bearer_token
from app.api.errors import AdminApiError, error_payload

DOCUMENTED_ERROR_CONTRACTS = (
    (
        "AUTHORING_VERSION_CONFLICT",
        "작성 버전이 일치하지 않습니다.",
        False,
        {"expectedVersion": 3, "currentVersion": 4},
        409,
    ),
    (
        "AUTHORING_DOCUMENT_INVALID",
        "작성 문서가 올바르지 않습니다.",
        False,
        {"document": "character", "field": "name"},
        422,
    ),
    ("AUTHORING_NO_CHANGES", "변경된 작성 내용이 없습니다.", False, {"document": "character"}, 409),
    (
        "AUTHORING_REVISION_IMMUTABLE",
        "작성 리비전은 변경할 수 없습니다.",
        False,
        {"revision": "revision_01"},
        409,
    ),
    (
        "PLATFORM_LEDGER_MISMATCH",
        "플랫폼 원장과 작성 프로젝트가 일치하지 않습니다.",
        False,
        {"field": "platformCharacterId"},
        409,
    ),
    (
        "EVIDENCE_INCOMPLETE",
        "검증 근거가 충분하지 않습니다.",
        False,
        {"chapter": "chapter_01"},
        422,
    ),
    (
        "CONTENT_IMMUTABLE_VERSION_CONFLICT",
        "불변 콘텐츠 버전이 충돌합니다.",
        False,
        {"revision": "revision_01"},
        409,
    ),
    (
        "CONTENT_CONTRACT_VERSION_MISMATCH",
        "콘텐츠 계약 버전이 일치하지 않습니다.",
        False,
        {"expectedVersion": "0007_authoring_workspace", "currentVersion": "0003_previous"},
        503,
    ),
    ("PLATFORM_SYNC_FAILED", "플랫폼 동기화에 실패했습니다.", True, {}, 503),
)


@pytest.mark.parametrize(
    ("args", "exception"),
    [
        (("UNKNOWN_ERROR", "알 수 없는 오류", False, {}, 400), ValueError),
        (("ADMIN_FORBIDDEN", "SELECT token FROM secrets", False, {}, 403), ValueError),
        (("ADMIN_FORBIDDEN", "이 작업을 수행할 권한이 없습니다.", 1, {}, 403), TypeError),
        (("ADMIN_FORBIDDEN", "이 작업을 수행할 권한이 없습니다.", False, {}, 500), ValueError),
    ],
)
def test_admin_error_rejects_values_outside_known_catalog(args: tuple, exception: type[Exception]):
    with pytest.raises(exception):
        AdminApiError(*args)


@pytest.mark.parametrize(
    "details",
    [
        {"sql": "SELECT * FROM admin.principals"},
        {"token": "secret"},
        {"stackTrace": "traceback"},
        {"field": {"nested": "value"}},
        {"field": "postgresql://secret@db/internal"},
        {"document": "SELECT token FROM secrets"},
        {"chapter": "x" * 201},
    ],
)
def test_admin_error_rejects_sensitive_or_unbounded_details(details: dict):
    with pytest.raises((TypeError, ValueError)):
        AdminApiError("ADMIN_INPUT_INVALID", "입력값이 올바르지 않습니다.", False, details, 422)


def test_admin_error_allows_bounded_field_document_and_chapter_details():
    error = AdminApiError(
        "ADMIN_INPUT_INVALID",
        "입력값이 올바르지 않습니다.",
        False,
        {"field": "title", "document": "character", "chapter": 3},
        422,
    )

    assert error_payload(error)["error"]["details"] == {
        "field": "title",
        "document": "character",
        "chapter": 3,
    }


@pytest.mark.parametrize("contract", DOCUMENTED_ERROR_CONTRACTS)
def test_every_documented_error_code_has_a_fixed_safe_contract(contract: tuple):
    code, message, retryable, details, status_code = contract

    error = AdminApiError(code, message, retryable, details, status_code)

    assert error_payload(error) == {
        "error": {
            "code": code,
            "message": message,
            "retryable": retryable,
            "details": details,
        }
    }


def test_admin_error_details_cannot_be_mutated_after_construction():
    caller_details = {"field": "title"}
    error = AdminApiError(
        "ADMIN_INPUT_INVALID",
        "입력값이 올바르지 않습니다.",
        False,
        caller_details,
        422,
    )

    caller_details["field"] = "postgresql://secret@db/internal"
    first_payload = error_payload(error)
    first_payload["error"]["details"]["field"] = "SELECT token FROM secrets"

    assert error_payload(error)["error"]["details"] == {"field": "title"}


@pytest.mark.asyncio
async def test_non_ascii_bearer_token_is_a_stable_authentication_failure():
    with pytest.raises(AdminApiError) as exc_info:
        await verify_bearer_token("토큰", "trusted-token", "author-1", Mock())

    assert exc_info.value.code == "ADMIN_AUTHENTICATION_FAILED"


@pytest.mark.asyncio
async def test_principal_lookup_failure_is_a_stable_dependency_error():
    connection = Mock()
    connection.execute = AsyncMock(side_effect=RuntimeError("postgresql://secret@db/internal"))

    with pytest.raises(AdminApiError) as exc_info:
        await verify_bearer_token("trusted-token", "trusted-token", "author-1", connection)

    error = exc_info.value
    assert error.code == "ADMIN_DEPENDENCY_UNAVAILABLE"
    assert error_payload(error) == {
        "error": {
            "code": "ADMIN_DEPENDENCY_UNAVAILABLE",
            "message": "관리자 서비스를 일시적으로 사용할 수 없습니다.",
            "retryable": True,
            "details": {},
        }
    }
    assert error.__cause__ is None
    assert error.__suppress_context__ is True
