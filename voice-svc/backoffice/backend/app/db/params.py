"""Bind-parameter coercion.

node-postgres sent every parameter as text and let PostgreSQL parse it into the column type.
asyncpg encodes parameters in binary per the server-inferred type, so values coming from JSON
bodies are coerced here to the Python type asyncpg expects for that column. Timestamps are
bound as text and cast in SQL (``CAST(CAST(:x AS text) AS timestamptz)``) so PostgreSQL parses
ISO strings exactly as before.
"""

import datetime as dt
from typing import Any

from app.domain.js_values import js_number_string, json_stringify

_BOOL_WORDS = {
    "t": True,
    "true": True,
    "y": True,
    "yes": True,
    "on": True,
    "1": True,
    "f": False,
    "false": False,
    "n": False,
    "no": False,
    "off": False,
    "0": False,
}


def json_param(value: Any) -> str | None:
    """``value == null ? null : JSON.stringify(value)`` for json/jsonb columns."""

    return None if value is None else json_stringify(value)


def text_param(value: Any) -> str | None:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool | int | float):
        return js_number_string(value)
    if isinstance(value, dt.datetime | dt.date):
        return value.isoformat()
    return json_stringify(value)


def timestamp_param(value: Any) -> str | None:
    """Text for a ``CAST(CAST(:x AS text) AS timestamptz)`` bind."""

    return text_param(value)


def int_param(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return value  # let the driver reject it, as PostgreSQL did
    return value


def float_param(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return value
    return value


def bool_param(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _BOOL_WORDS.get(value.strip().lower(), value)
    return value


def text_array_param(value: Any) -> Any:
    if isinstance(value, list | tuple):
        return [text_param(item) for item in value]
    return value
