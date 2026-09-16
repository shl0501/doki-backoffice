"""Small shared helpers: run ids, secret redaction, error serialization, ms rounding, hashing,
and the loose ``--flag=value`` parser used by the operational commands.

Source: voice-lab/lib/internal/fish-tts-lib.mjs (pure parts only).
"""

import hashlib
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from typing import Any

from ._js import UNDEFINED, js_str, prop, to_fixed_number, truthy


def parse_flags(argv: Iterable[str]) -> dict[str, Any]:
    """``--dry-run --set=3ai`` -> ``{"dry_run": True, "set": "3ai"}`` (unknown flags kept)."""

    flags: dict[str, Any] = {}
    for arg in argv:
        body = arg[2:] if arg.startswith("--") else arg
        parts = body.split("=")
        key = parts[0].replace("-", "_")
        flags[key] = parts[1] if len(parts) > 1 else True
    return flags


def format_run_id(
    moment: datetime | None = None, *, now: Callable[[], datetime] = datetime.now
) -> str:
    """``YYYYMMDD-HHMMSS`` from the datetime's own wall-clock fields (local time by default)."""

    value = moment if moment is not None else now()
    day = f"{value.year}{value.month:02d}{value.day:02d}"
    return f"{day}-{value.hour:02d}{value.minute:02d}{value.second:02d}"


def sha256(data: str | bytes) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def redact_secrets(value: Any, secrets: Iterable[Any] = ()) -> str:
    text = "" if value is None or value is UNDEFINED else js_str(value)
    for secret in secrets:
        if truthy(secret):
            text = text.replace(js_str(secret), "[REDACTED]")
    return text


def _field(error: Any, name: str) -> Any:
    if isinstance(error, Mapping):
        return prop(error, name)
    if isinstance(error, BaseException):
        return getattr(error, name, UNDEFINED)
    return UNDEFINED


def serialize_error(error: Any, secrets: Iterable[Any] = ()) -> dict[str, Any]:
    """``{name, message, status?}`` with secrets redacted from the message."""

    name = _field(error, "name")
    if not truthy(name):
        name = type(error).__name__ if isinstance(error, BaseException) else "Error"
    message = _field(error, "message")
    if message is UNDEFINED and isinstance(error, BaseException):
        message = str(error)
    result: dict[str, Any] = {
        "name": name,
        "message": redact_secrets(message if truthy(message) else error, secrets),
    }
    status = _field(error, "status")
    if status is not UNDEFINED:
        result["status"] = status
    return result


def round_ms(value: float) -> float:
    """Milliseconds to two decimals with JS ``toFixed`` rounding."""

    return to_fixed_number(value, 2)
