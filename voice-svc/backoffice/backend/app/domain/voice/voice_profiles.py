"""Voice profile contract shared by seed files and API snapshots.

Source: voice-lab/lib/internal/voice-profiles.mjs.
"""

import re
from collections.abc import Mapping
from typing import Any

from ._js import UNDEFINED, is_finite, is_number, js_str, js_trim, prop, truthy
from .errors import VoiceDomainError
from .reference_id import is_reference_id

PROFILE_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]*", re.IGNORECASE | re.ASCII)


def _or_empty(value: Any) -> str:
    return js_str(value) if truthy(value) else ""


def validate_voice_profiles(config: Any) -> Any:
    """Raises on the first broken profile; returns the same object when valid."""

    if not isinstance(config, Mapping | list):
        raise VoiceDomainError("프로필 설정은 JSON 객체여야 합니다.")
    version = prop(config, "version")
    if not (is_number(version) and version == 1):
        raise VoiceDomainError("voice profile version은 1이어야 합니다.")
    character_id = prop(config, "character_id")
    if not isinstance(character_id, str) or not js_trim(character_id):
        raise VoiceDomainError(
            "character_id가 필요합니다. 화면이 이 값으로 세트를 식별하고 표기합니다."
        )
    profiles = prop(config, "profiles")
    if not isinstance(profiles, list):
        raise VoiceDomainError("voice profile은 배열이어야 합니다.")

    ids: set[Any] = set()
    for profile in profiles:
        if not isinstance(profile, Mapping):
            raise TypeError("profile must be an object")
        profile_id = prop(profile, "id")
        label = js_str(profile_id)
        if not PROFILE_ID_PATTERN.fullmatch(_or_empty(profile_id)):
            raise VoiceDomainError(f"잘못된 profile id입니다: {label}")
        if profile_id in ids:
            raise VoiceDomainError(f"중복 profile id입니다: {label}")
        ids.add(profile_id)
        if not is_reference_id(_or_empty(prop(profile, "reference_id"))):
            raise VoiceDomainError(f"{label}.reference_id는 Fish Audio 모델 ID 형식이어야 합니다.")
        for key in ("display_name", "voice_description"):
            value = prop(profile, key)
            if not isinstance(value, str) or not js_trim(value):
                raise VoiceDomainError(f"{label}.{key}가 필요합니다.")
        for key in ("labels", "best_for", "avoid_for", "default_cues"):
            value = prop(profile, key)
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise VoiceDomainError(f"{label}.{key}는 문자열 배열이어야 합니다.")
        prosody = prop(profile, "prosody")
        if prosody is UNDEFINED:
            continue
        if not isinstance(prosody, Mapping):
            raise VoiceDomainError(f"{label}.prosody는 객체여야 합니다.")
        speed = prop(prosody, "speed")
        if speed is not UNDEFINED and (not is_finite(speed) or speed < 0.5 or speed > 2):
            raise VoiceDomainError(f"{label}.prosody.speed는 0.5~2 범위여야 합니다.")
        volume = prop(prosody, "volume")
        if volume is not UNDEFINED and (not is_finite(volume) or volume < -20 or volume > 20):
            raise VoiceDomainError(f"{label}.prosody.volume은 -20~20 범위여야 합니다.")
        loudness = prop(prosody, "normalize_loudness")
        if loudness is not UNDEFINED and not isinstance(loudness, bool):
            raise VoiceDomainError(f"{label}.prosody.normalize_loudness는 boolean이어야 합니다.")
        if len(prosody) == 0:
            raise VoiceDomainError(f"{label}.prosody에 하나 이상의 설정이 필요합니다.")
    if prop(config, "baseline_profile_id") not in ids:
        raise VoiceDomainError("baseline_profile_id가 profiles에 존재하지 않습니다.")
    return config
