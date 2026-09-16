"""API version and the paths the request gate treats specially."""

import re

API_VERSION = "v1"
API_PREFIX = f"/api/{API_VERSION}"
HEALTH_PATH = f"{API_PREFIX}/health"
OBJECTS_PATH = f"{API_PREFIX}/objects"
API_ONLY_HINT = f"이 서버는 API 전용입니다. {API_PREFIX}/… 를 쓰세요."

# Run and generation-job ids: the legacy routes matched `([\w-]+)`, and JS `\w` is ASCII. An id
# outside it never matched the route, so it answered a plain "not found" rather than "run not
# found" — the routes keep that distinction by checking here.
_WORD_ID = re.compile(r"[A-Za-z0-9_-]+")


def is_word_id(value: str) -> bool:
    return _WORD_ID.fullmatch(value) is not None
