"""Small generation-stage helpers: work directories, clone titles, clip seconds, final output check.

Sources: voice-lab/generation/workspace.mjs (workDirectory), stages/30-emotion-loop.mjs
(cloneTitle, totalSeconds — unexported there), stages/40-finalize.mjs (validateEmotionVoices).
"""

from collections.abc import Iterable, Mapping
from typing import Any

from ._js import coalesce, is_nullish, is_number, js_str, node_join, prop, truthy
from .emotion_map import EMOTION_IDS
from .errors import VoiceDomainError
from .reference_id import is_reference_id

DEFAULT_TITLE_TEMPLATE = "1-ai-{title_ko}{version}"


def work_directory(run_directory: str, *segments: str) -> str:
    return node_join(run_directory, ".work", *segments)


def clone_title(config: Mapping[str, Any], emotion: Mapping[str, Any], version: Any) -> str:
    template = coalesce(prop(config["emotion_loop"], "title_template"), DEFAULT_TITLE_TEMPLATE)
    # `{voice}` is the Voice (the worker puts the ledger name in `voice_actor_name`) — the standard
    # profile names models after the Voice instead of a hard-coded actor.
    return (
        template.replace("{voice}", js_str(coalesce(prop(config, "voice_actor_name"), "voice")))
        .replace("{id}", js_str(emotion["id"]))
        .replace("{label_ko}", js_str(emotion["label_ko"]))
        .replace("{title_ko}", js_str(emotion["title_ko"]))
        .replace("{version}", js_str(version))
    )


def total_seconds(clips: Iterable[Mapping[str, Any]]) -> float:
    return sum(coalesce(prop(clip, "duration_s"), 0) for clip in clips)


def validate_emotion_voices(output: Any) -> Any:
    """Final ``emotion-voices.<set>.json``: version 1, a base, exactly the seven emotions."""

    version = prop(output, "version")
    if not (is_number(version) and version == 1):
        raise VoiceDomainError("emotion-voices version이 1이 아닙니다.")
    if not truthy(prop(prop(output, "base"), "reference_id")):
        raise VoiceDomainError("base.reference_id가 없습니다.")
    profiles = coalesce(prop(output, "profiles"), [])
    ids = [prop(profile, "emotion") for profile in profiles]
    if len(ids) != len(EMOTION_IDS) or any(emotion not in ids for emotion in EMOTION_IDS):
        current = ", ".join("" if is_nullish(i) else js_str(i) for i in ids)
        raise VoiceDomainError(
            f"profiles는 정의된 {len(EMOTION_IDS)}감정({', '.join(EMOTION_IDS)}) "
            f"전부여야 합니다. 현재: {current}"
        )
    for profile in profiles:
        if not is_reference_id(js_str(coalesce(prop(profile, "reference_id"), ""))):
            raise VoiceDomainError(
                f"{js_str(prop(profile, 'emotion'))}의 reference_id가 유효하지 않습니다."
            )
    return output
