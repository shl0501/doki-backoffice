import logging
from collections.abc import Callable

import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.api.errors import (
    INTERNAL_ERROR,
    INVALID_REQUEST,
    ApiError,
    describe_validation_errors,
    redact_secrets,
)
from tests.conftest import ALLOWED_ORIGIN, AUTH_HEADER, TOKEN

API_ONLY_BODY = {"error": "not found", "hint": "이 서버는 API 전용입니다. /api/v1/… 를 쓰세요."}


class ProbeBody(BaseModel):
    name: str
    count: int


def add_probe_routes(app: FastAPI) -> None:
    router = APIRouter(prefix="/api/v1/_probe")

    @router.get("/api-error")
    async def raise_api_error() -> None:
        raise ApiError(409, "이미 있는 이름입니다.")

    @router.get("/unexpected")
    async def raise_unexpected() -> None:
        raise RuntimeError(f"upstream rejected credentials {TOKEN}")

    @router.get("/http-exception")
    async def raise_http_exception() -> None:
        raise HTTPException(status_code=403, detail="forbidden here")

    @router.get("/query")
    async def read_query(limit: int) -> dict[str, int]:
        return {"limit": limit}

    @router.post("/body")
    async def read_body(payload: ProbeBody) -> dict[str, str]:
        return {"name": payload.name}

    app.include_router(router)


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client(configure=add_probe_routes)


def assert_error_shape(response: object, status: int) -> dict[str, object]:
    assert response.status_code == status  # type: ignore[attr-defined]
    assert response.headers["content-type"].startswith("application/json")  # type: ignore[attr-defined]
    body = response.json()  # type: ignore[attr-defined]
    assert isinstance(body["error"], str) and body["error"]
    return body


def test_api_error_uses_its_status_and_message(client: TestClient) -> None:
    body = assert_error_shape(client.get("/api/v1/_probe/api-error", headers=AUTH_HEADER), 409)
    assert body == {"error": "이미 있는 이름입니다."}


@pytest.mark.parametrize("status", [200, 399, 600])
def test_api_error_rejects_non_error_statuses(status: int) -> None:
    with pytest.raises(ValueError):
        ApiError(status, "nope")


def test_unexpected_exception_is_a_generic_500_logged_without_secrets(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="app.api.errors"):
        response = client.get(
            "/api/v1/_probe/unexpected", headers={**AUTH_HEADER, "Origin": ALLOWED_ORIGIN}
        )

    assert assert_error_shape(response, 500) == {"error": INTERNAL_ERROR}
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert "RuntimeError" in caplog.text
    assert "[REDACTED]" in caplog.text
    assert TOKEN not in caplog.text


def test_http_exception_detail_becomes_the_error_message(client: TestClient) -> None:
    response = client.get("/api/v1/_probe/http-exception", headers=AUTH_HEADER)
    assert assert_error_shape(response, 403) == {"error": "forbidden here"}


@pytest.mark.parametrize(
    "path",
    ["/api/v1/_probe/query?limit=abc", "/api/v1/_probe/query"],
)
def test_query_validation_error_is_400(client: TestClient, path: str) -> None:
    body = assert_error_shape(client.get(path, headers=AUTH_HEADER), 400)
    assert set(body) == {"error"}
    assert "limit" in str(body["error"])


def test_malformed_json_body_is_400(client: TestClient) -> None:
    response = client.post(
        "/api/v1/_probe/body",
        content=b"{not json",
        headers={**AUTH_HEADER, "content-type": "application/json"},
    )
    assert set(assert_error_shape(response, 400)) == {"error"}


def test_body_validation_error_is_400_without_echoing_input(client: TestClient) -> None:
    response = client.post(
        "/api/v1/_probe/body",
        json={"name": "voice", "count": "input-value-that-must-not-echo"},
        headers=AUTH_HEADER,
    )
    body = assert_error_shape(response, 400)
    assert set(body) == {"error"}
    assert "count" in str(body["error"])
    assert "input-value-that-must-not-echo" not in response.text


def test_unknown_route_under_api_v1_is_404(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist", headers=AUTH_HEADER)
    assert assert_error_shape(response, 404) == {"error": "not found"}


def test_wrong_method_on_a_known_path_is_404(client: TestClient) -> None:
    response = client.delete("/api/v1/health", headers=AUTH_HEADER)
    assert assert_error_shape(response, 404) == {"error": "not found"}


def test_trailing_slash_is_not_redirected(client: TestClient) -> None:
    response = client.get("/api/v1/health/", headers=AUTH_HEADER, follow_redirects=False)
    assert assert_error_shape(response, 404) == {"error": "not found"}


@pytest.mark.parametrize("path", ["/", "/api/v1", "/index.html", "/api/v2/health", "/docs"])
def test_paths_outside_api_v1_are_404_with_hint(client: TestClient, path: str) -> None:
    # Outside /api/v1/ is answered before the auth gate, token or not.
    response = client.get(path)
    assert assert_error_shape(response, 404) == API_ONLY_BODY


def test_auth_failure_body(client: TestClient) -> None:
    response = client.get("/api/v1/_probe/api-error")
    assert assert_error_shape(response, 401) == {"error": "invalid or missing token"}


def test_describe_validation_errors_falls_back_to_a_generic_message() -> None:
    assert describe_validation_errors([]) == INVALID_REQUEST
    message = describe_validation_errors(
        [{"loc": ("body", "count"), "msg": "Input should be a valid integer", "input": "x"}]
    )
    assert message == "요청 값이 올바르지 않습니다: body.count — Input should be a valid integer"


def test_redact_secrets_replaces_every_occurrence() -> None:
    assert redact_secrets("a SECRET b SECRET", ["SECRET", ""]) == "a [REDACTED] b [REDACTED]"
