"""The single Fish ``reference_id`` format check (job flags, CLI flags, configs, profiles)."""

import re

REFERENCE_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")


def is_reference_id(value: object) -> bool:
    """True for a string of 1-128 ASCII letters, digits, ``-`` or ``_``."""

    return isinstance(value, str) and REFERENCE_ID_PATTERN.fullmatch(value) is not None
