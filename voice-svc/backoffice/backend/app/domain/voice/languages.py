"""Voice 의 언어 태그 — 한 Voice 는 언어 하나다(docs/VOICE-LANGUAGES.md).

문법은 제품 voice-svc `voices.language` CHECK·chat-svc 콘텐츠 locale·api-svc
`character_voice_language` 와 같다. 화면의 셀렉트는 ``ko``·``en``·``ja``·``hi``를 제공하고
원장은 문법만 검사한다. 새 언어는 코드 변경 없이 발행이 정한다.
``voice_design.py`` 의 디자인 프롬프트 언어(``LANGUAGES``)와는 별개 개념이다.
"""

import re
from typing import Any

from app.api.errors import ApiError

LANGUAGE_TAG = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
DEFAULT_VOICE_LANGUAGE = "ko"


def voice_language(value: Any, field: str = "language") -> str:
    """``language`` 값 검사 — 없으면 기본 ``ko``(생성 폼 호환), 있으면 문법만 본다. 위반은 400."""

    if value is None:
        return DEFAULT_VOICE_LANGUAGE
    if not isinstance(value, str) or LANGUAGE_TAG.fullmatch(value) is None:
        raise ApiError(400, f"{field} must be a language tag like ko, en, ja")
    return value
