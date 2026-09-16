"""Sentence-final intonation expectations and contour judgement (pure part of the prosody gate).

Source: voice-lab/lib/prosody-client.mjs (measurement moves to app.ml). Rules: audio-probe.md A.
"""

import re
from typing import Any

from ._js import coalesce, js_str, js_trim, loose_ge

WH_WORDS = ["뭐", "뭘", "무엇", "어디", "누구", "누가", "왜", "언제", "어떻게", "몇", "어느"]

HARD_RISE_ST = 4.0

JUDGED_EXPECTATIONS = ["q-yn", "statement", "statement-lenient", "exclamation"]

_ELLIPSIS = re.compile(r"[.…]{3}\Z|…\Z")
_QUESTION_ENDING_EXCLAMATION = re.compile(r"(냐|니|까|냐고|라고|나)!\Z")
_AMBIGUOUS_STATEMENT = re.compile(r"(게|거든|[는은인]데)\.\Z")
_LENIENT_STATEMENT = re.compile(r"(네|지|잖아|[나가] ?봐|자)\.\Z")


def expectation_for_text(text: Any) -> str:
    """Source sentence -> q-yn | q-wh | statement | statement-lenient | exclamation |
    ambiguous | other."""

    trimmed = js_trim(js_str(coalesce(text, "")))
    if _ELLIPSIS.search(trimmed):
        return "ambiguous"
    if trimmed.endswith("?"):
        return "q-wh" if any(word in trimmed for word in WH_WORDS) else "q-yn"
    if trimmed.endswith("!"):
        if any(word in trimmed for word in WH_WORDS):
            return "ambiguous"
        if _QUESTION_ENDING_EXCLAMATION.search(trimmed):
            return "ambiguous"
        return "exclamation"
    if trimmed.endswith("."):
        if _AMBIGUOUS_STATEMENT.search(trimmed):
            return "ambiguous"
        if _LENIENT_STATEMENT.search(trimmed):
            return "statement-lenient"
        return "statement"
    return "other"


def judge_contour(expect: str, contour: Any, delta_st: Any = None) -> str:
    """Expectation + measured contour -> ok | soft | violation."""

    hard_rise = delta_st is not None and loose_ge(delta_st, HARD_RISE_ST)
    if expect == "q-yn" and contour in ("fall", "flat"):
        return "soft"
    if expect == "statement" and contour == "rise":
        return "violation" if hard_rise else "soft"
    if expect in ("statement-lenient", "exclamation") and contour == "rise":
        return "violation" if hard_rise else "ok"
    return "ok"
