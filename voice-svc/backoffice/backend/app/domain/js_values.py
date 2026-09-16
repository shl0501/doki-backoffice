"""JavaScript value semantics the legacy backend relied on, for faithful ports.

Request bodies are plain JSON, so the ported checks keep the JavaScript meaning of "truthy",
``String(x)``, ``trim()``, ``.length`` (UTF-16 code units) and ``isDeepStrictEqual``.
"""

import json
import math
from collections.abc import Mapping
from typing import Any

# ECMAScript WhiteSpace + LineTerminator (String.prototype.trim).
_JS_WHITESPACE = (
    "\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680\u2000\u2001\u2002\u2003"
    "\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)


def js_trim(value: str) -> str:
    return value.strip(_JS_WHITESPACE)


def js_length(value: str) -> int:
    """``String.prototype.length``: UTF-16 code units, so an emoji counts as 2."""

    return len(value.encode("utf-16-le", errors="surrogatepass")) // 2


def js_slice(value: str, end: int) -> str:
    """``value.slice(0, end)`` counted in UTF-16 code units (a split pair becomes U+FFFD)."""

    units = value.encode("utf-16-le", errors="surrogatepass")[: end * 2]
    return units.decode("utf-16-le", errors="replace")


def js_truthy(value: Any) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, int | float):
        return value != 0 and not (isinstance(value, float) and math.isnan(value))
    if isinstance(value, str):
        return value != ""
    # Objects and arrays are truthy even when empty.
    return True


def is_js_object(value: Any) -> bool:
    """``value && typeof value === "object"`` for JSON values (arrays count as objects)."""

    return isinstance(value, Mapping | list)


def obj_get(value: Any, key: str) -> Any:
    """Property read on a JSON value: missing keys and non-objects give ``None``."""

    return value.get(key) if isinstance(value, Mapping) else None


def coalesce(*values: Any) -> Any:
    """``a ?? b ?? c`` — the first value that is not ``None``."""

    for value in values:
        if value is not None:
            return value
    return None


def js_number_string(value: int | float) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    return repr(value)


def js_string(value: Any) -> str:
    """``String(value)`` for JSON values."""

    if value is None:
        return "null"
    if isinstance(value, str):
        return value
    if isinstance(value, bool | int | float):
        return js_number_string(value)
    if isinstance(value, list):
        return ",".join("" if item is None else js_string(item) for item in value)
    return "[object Object]"


def is_js_integer(value: Any) -> bool:
    """``Number.isInteger(value)``."""

    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value) and value.is_integer()


def _finite(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Mapping):
        return {str(key): _finite(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_finite(item) for item in value]
    return value


def json_stringify(value: Any) -> str:
    """``JSON.stringify`` for JSON-like values (compact, non-finite numbers become null)."""

    return json.dumps(_finite(value), ensure_ascii=False, separators=(",", ":"), default=str)


def normalized_json(value: Any) -> Any:
    """``value == null ? null : JSON.parse(JSON.stringify(value))``."""

    return None if value is None else json.loads(json_stringify(value))


def strict_deep_equal(left: Any, right: Any) -> bool:
    """``util.isDeepStrictEqual`` for JSON values: booleans never equal numbers."""

    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if isinstance(left, int | float) and isinstance(right, int | float):
        return left == right
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        if set(left) != set(right):
            return False
        return all(strict_deep_equal(left[key], right[key]) for key in left)
    if isinstance(left, list | tuple) and isinstance(right, list | tuple):
        return len(left) == len(right) and all(
            strict_deep_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    if type(left) is not type(right):
        return False
    return left == right
