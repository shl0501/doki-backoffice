from collections.abc import Callable

from fastapi.testclient import TestClient

from tests.conftest import ALLOWED_ORIGIN, AUTH_HEADER

HEALTH = "/api/v1/health"
EXPECTED_HEADERS = {
    "access-control-allow-origin": ALLOWED_ORIGIN,
    "vary": "origin",
    "access-control-allow-headers": "authorization, content-type, idempotency-key",
    "access-control-allow-methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
    "access-control-max-age": "600",
}


def assert_cors_headers(headers: object, origin: str = ALLOWED_ORIGIN) -> None:
    expected = {**EXPECTED_HEADERS, "access-control-allow-origin": origin}
    for name, value in expected.items():
        assert headers[name] == value, name  # type: ignore[index]


def assert_no_cors_headers(headers: object) -> None:
    for name in EXPECTED_HEADERS:
        assert name not in headers, name  # type: ignore[operator]


def test_allowed_origin_gets_cors_headers(make_client: Callable[..., TestClient]) -> None:
    response = make_client().get(HEALTH, headers={"Origin": ALLOWED_ORIGIN})
    assert response.status_code == 200
    assert_cors_headers(response.headers)


def test_disallowed_origin_gets_no_cors_headers(make_client: Callable[..., TestClient]) -> None:
    response = make_client().get(HEALTH, headers={"Origin": "http://evil.test"})
    assert response.status_code == 200
    assert_no_cors_headers(response.headers)


def test_request_without_origin_gets_no_cors_headers(
    make_client: Callable[..., TestClient],
) -> None:
    assert_no_cors_headers(make_client().get(HEALTH).headers)


def test_wildcard_origin_header_is_never_echoed(make_client: Callable[..., TestClient]) -> None:
    response = make_client().get(HEALTH, headers={"Origin": "*"})
    assert_no_cors_headers(response.headers)


def test_each_allowlisted_origin_is_echoed_back(make_client: Callable[..., TestClient]) -> None:
    client = make_client(allowed_origins=["http://a.test", "http://b.test"])
    for origin in ("http://a.test", "http://b.test"):
        assert_cors_headers(client.get(HEALTH, headers={"Origin": origin}).headers, origin)


def test_preflight_from_allowed_origin_is_204_without_auth(
    make_client: Callable[..., TestClient],
) -> None:
    response = make_client().options(
        "/api/v1/generation-jobs/abc",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "authorization, content-type",
        },
    )
    assert response.status_code == 204
    assert response.content == b""
    assert_cors_headers(response.headers)


def test_preflight_from_disallowed_origin_is_204_without_cors_headers(
    make_client: Callable[..., TestClient],
) -> None:
    response = make_client().options(
        "/api/v1/runs",
        headers={"Origin": "http://evil.test", "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 204
    assert_no_cors_headers(response.headers)


def test_preflight_is_answered_for_any_path(make_client: Callable[..., TestClient]) -> None:
    response = make_client().options("/not-api", headers={"Origin": ALLOWED_ORIGIN})
    assert response.status_code == 204
    assert_cors_headers(response.headers)


def test_error_responses_carry_cors_headers(make_client: Callable[..., TestClient]) -> None:
    client = make_client()
    origin = {"Origin": ALLOWED_ORIGIN}
    unauthorized = client.get("/api/v1/runs", headers=origin)
    outside = client.get("/index.html", headers=origin)
    unknown = client.get("/api/v1/unknown", headers={**origin, **AUTH_HEADER})
    assert [unauthorized.status_code, outside.status_code, unknown.status_code] == [401, 404, 404]
    for response in (unauthorized, outside, unknown):
        assert_cors_headers(response.headers)
