"""JavaScript semantics the voice-lab modules relied on, reproduced where they shape outputs.

Extends :mod:`app.domain.js_values` (which models ``undefined`` as ``None``) with an explicit
``UNDEFINED`` sentinel for the places where ``undefined`` and ``null`` print or behave differently,
plus ``Number.prototype.toFixed``, ``Number::toString``, UTF-16 slicing and a stdlib-only
approximation of ICU ``localeCompare``.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any

from app.domain.js_values import is_js_integer, js_trim

__all__ = [
    "UNDEFINED",
    "coalesce",
    "is_finite",
    "is_integer",
    "is_nullish",
    "is_number",
    "js_str",
    "js_trim",
    "json_stringify",
    "loose_ge",
    "number_to_string",
    "prop",
    "to_fixed",
    "to_fixed_number",
    "to_number",
    "truthy",
    "u16_len",
    "u16_slice",
    "u16_units",
    "utc_now_iso",
    "locale_sort_key",
]


class _Undefined:
    _instance: _Undefined | None = None

    def __new__(cls) -> _Undefined:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "undefined"


UNDEFINED: Any = _Undefined()

Clock = Callable[[], str]


def utc_now_iso() -> str:
    """``new Date().toISOString()``."""

    now = datetime.now(UTC)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def is_nullish(value: Any) -> bool:
    return value is None or value is UNDEFINED


def coalesce(value: Any, fallback: Any) -> Any:
    """``value ?? fallback``."""

    return fallback if is_nullish(value) else value


def prop(obj: Any, key: str) -> Any:
    """``obj?.[key]`` — ``UNDEFINED`` for missing keys and non-objects."""

    if isinstance(obj, Mapping):
        return obj.get(key, UNDEFINED)
    return UNDEFINED


def truthy(value: Any) -> bool:
    if value is None or value is UNDEFINED or value is False:
        return False
    if value is True:
        return True
    if isinstance(value, int | float):
        return value != 0 and not (isinstance(value, float) and math.isnan(value))
    if isinstance(value, str):
        return value != ""
    return True


def is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def is_finite(value: Any) -> bool:
    """``Number.isFinite`` (no coercion)."""

    return is_number(value) and math.isfinite(value)


def is_integer(value: Any) -> bool:
    """``Number.isInteger``."""

    return is_js_integer(value)


def number_to_string(value: int | float) -> str:
    """ECMAScript ``Number::toString`` (shortest round-trip digits, JS exponent rules)."""

    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    _, digit_tuple, exponent = Decimal(repr(abs(value))).normalize().as_tuple()
    digits = "".join(str(d) for d in digit_tuple)
    k = len(digits)
    n = int(exponent) + k
    if k <= n <= 21:
        body = digits + "0" * (n - k)
    elif 0 < n <= 21:
        body = f"{digits[:n]}.{digits[n:]}"
    elif -6 < n <= 0:
        body = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        mantissa = digits if k == 1 else f"{digits[0]}.{digits[1:]}"
        body = f"{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"
    return sign + body


def js_str(value: Any) -> str:
    """``String(value)`` / template-literal interpolation."""

    if value is UNDEFINED:
        return "undefined"
    if value is None:
        return "null"
    if isinstance(value, str):
        return value
    if isinstance(value, bool | int | float):
        return number_to_string(value)
    if isinstance(value, list | tuple):
        return ",".join("" if is_nullish(item) else js_str(item) for item in value)
    if isinstance(value, BaseException):
        name = getattr(value, "name", None) or type(value).__name__
        message = getattr(value, "message", None)
        if message is None:
            message = str(value)
        return f"{name}: {message}" if message else str(name)
    return "[object Object]"


def to_fixed(value: float, digits: int) -> str:
    """``Number.prototype.toFixed``: exact binary value, ties rounded away from zero."""

    if math.isnan(value):
        return "NaN"
    if abs(value) >= 1e21 or math.isinf(value):
        return js_str(value)
    sign = "-" if value < 0 else ""
    with localcontext() as context:
        context.prec = 200
        quantum = Decimal(1).scaleb(-digits)
        rounded = abs(Decimal(value)).quantize(quantum, rounding=ROUND_HALF_UP)
    return sign + format(rounded, "f")


def to_fixed_number(value: float, digits: int) -> float:
    """``Number(value.toFixed(digits))``."""

    return float(to_fixed(value, digits))


_NUMBER_LITERAL = re.compile(r"[+-]?(?:\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)")


def to_number(value: Any) -> float:
    """``Number(value)`` for JSON-ish values."""

    if value is UNDEFINED:
        return math.nan
    if value is None or value is False:
        return 0
    if value is True:
        return 1
    if is_number(value):
        return value
    if isinstance(value, str):
        text = js_trim(value)
        if text == "":
            return 0
        lowered = text.lower()
        for prefix, base in (("0x", 16), ("0o", 8), ("0b", 2)):
            if lowered.startswith(prefix):
                try:
                    return int(text[2:], base)
                except ValueError:
                    return math.nan
        if text in ("Infinity", "+Infinity"):
            return math.inf
        if text == "-Infinity":
            return -math.inf
        if _NUMBER_LITERAL.fullmatch(text):
            number = float(text)
            return int(number) if number.is_integer() and abs(number) < 2**53 else number
        return math.nan
    if isinstance(value, list):
        return to_number(js_str(value)) if len(value) <= 1 else math.nan
    return math.nan


def loose_ge(left: Any, right: Any) -> bool:
    """``left >= right`` with JS relational coercion."""

    if isinstance(left, str) and isinstance(right, str):
        return left >= right
    a, b = to_number(left), to_number(right)
    if math.isnan(a) or math.isnan(b):
        return False
    return a >= b


def _json_value(value: Any) -> str | None:
    if value is UNDEFINED or callable(value):
        return None
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if is_number(value):
        return number_to_string(value) if math.isfinite(value) else "null"
    if isinstance(value, str):
        import json

        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, Mapping):
        parts = []
        for key, item in value.items():
            encoded = _json_value(item)
            if encoded is not None:
                parts.append(f"{_json_value(str(key))}:{encoded}")
        return "{" + ",".join(parts) + "}"
    if isinstance(value, list | tuple):
        return "[" + ",".join(_json_value(item) or "null" for item in value) + "]"
    return _json_value(js_str(value))


def json_stringify(value: Any) -> Any:
    """``JSON.stringify(value)`` (compact); returns ``UNDEFINED`` for a bare undefined."""

    encoded = _json_value(value)
    return UNDEFINED if encoded is None else encoded


def u16_units(text: str) -> bytes:
    return text.encode("utf-16-le", errors="surrogatepass")


def u16_len(text: str) -> int:
    """``String.prototype.length`` in UTF-16 code units."""

    return len(u16_units(text)) // 2


def u16_slice(text: str, start: int, end: int | None = None) -> str:
    """``text.slice(start, end)`` in UTF-16 code units (split pairs stay lone surrogates)."""

    units = u16_units(text)
    length = len(units) // 2
    stop = length if end is None else max(0, min(end, length))
    begin = max(0, min(start, length))
    return units[begin * 2 : stop * 2].decode("utf-16-le", errors="surrogatepass")


def _char_weights(char: str) -> tuple[tuple[int, Any], int, int]:
    decomposed = unicodedata.normalize("NFD", char)
    base = "".join(c for c in decomposed if not unicodedata.combining(c)) or char
    accents = len(decomposed) - len(base)
    category = unicodedata.category(base[0])
    if category.startswith("Z") or category == "Cc":
        primary: tuple[int, Any] = (0, ord(base[0]))
    elif category.startswith("P"):
        primary = (1, ord(base[0]))
    elif category.startswith("S"):
        primary = (2, ord(base[0]))
    elif category.startswith("N"):
        primary = (3, unicodedata.numeric(base[0], ord(base[0])))
    elif category.startswith("L"):
        primary = (4, base.casefold())
    else:
        primary = (5, ord(base[0]))
    tertiary = 1 if base != base.lower() else 0
    return primary, accents, tertiary


def locale_sort_key(text: str) -> tuple[list[Any], list[int], list[int]]:
    """Approximates ICU root ``localeCompare``: whitespace < punctuation < symbols < digits <
    letters, case-insensitive first, then accents, then lower case before upper case.
    Character-by-character (no numeric collation), so ``"10" < "9"``."""

    weights = [_char_weights(char) for char in text]
    return (
        [w[0] for w in weights],
        [w[1] for w in weights],
        [w[2] for w in weights],
    )


def node_join(*parts: str) -> str:
    """``path.join``: join then normalize (``.``/``..``/duplicate separators) for this OS."""

    import os

    joined = os.path.join(*[str(part) for part in parts]) if parts else ""
    return os.path.normpath(joined) if joined else "."


def strict_equal(left: Any, right: Any) -> bool:
    """``left === right`` for JSON values (booleans never equal numbers, NaN never equal)."""

    if left is UNDEFINED or right is UNDEFINED:
        return left is right
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if is_number(left) and is_number(right):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, str) or left is None:
        return left == right
    return left is right


def js_max(values: Iterable[Any]) -> float:
    """``Math.max(...values)``."""

    result: float = -math.inf
    for value in values:
        number = to_number(value)
        if math.isnan(number):
            return math.nan
        result = max(result, number)
    return result
