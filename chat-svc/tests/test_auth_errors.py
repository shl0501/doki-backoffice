from unittest.mock import AsyncMock, Mock

import pytest

from app.api.auth import verify_bearer_token
from app.api.errors import AdminApiError, error_payload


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
