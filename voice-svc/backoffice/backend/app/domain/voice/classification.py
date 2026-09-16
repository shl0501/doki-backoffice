"""Line classification: prompt/request builders and validation of classifier output.

Source: voice-lab/lib/internal/classification.mjs.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from ._js import UNDEFINED, is_integer, js_str, js_trim, json_stringify, prop, truthy
from .errors import VoiceDomainError

EMOTION_ALLOWLIST = [
    "neutral", "calm", "curious", "happy", "excited", "playful", "delighted",
    "grateful", "affectionate", "sad", "lonely", "disappointed", "regretful",
    "angry", "frustrated", "nervous", "scared", "surprised", "embarrassed",
    "confused", "relieved", "sarcastic", "determined",
]  # fmt: skip

_INTENSITIES = ["low", "medium", "high"]
_PROFILE_FIELDS = (
    "id",
    "display_name",
    "labels",
    "voice_description",
    "best_for",
    "avoid_for",
    "default_cues",
)


def split_script_into_lines(text: Any) -> list[dict[str, Any]]:
    if not isinstance(text, str) or not js_trim(text):
        raise VoiceDomainError("분류할 대본이 비어 있습니다.")
    lines = [line for line in re.split(r"\r?\n", text) if len(js_trim(line)) > 0]
    if not lines:
        raise VoiceDomainError("분류할 대본 줄을 찾지 못했습니다.")
    return [{"index": index, "text": line} for index, line in enumerate(lines)]


def _assert_allowed_cues(allowed_cues: Any) -> None:
    if not isinstance(allowed_cues, list | tuple) or not allowed_cues:
        raise VoiceDomainError(
            "허용 cue 어휘가 필요합니다 — 엔트리가 cue_vocabulary에서 읽어 넘깁니다."
        )


def build_classifier_prompt(
    lines: Sequence[Any], profiles: Sequence[Mapping[str, Any]], allowed_cues: Any = None
) -> dict[str, str]:
    _assert_allowed_cues(allowed_cues)
    candidates = [{name: prop(profile, name) for name in _PROFILE_FIELDS} for profile in profiles]
    return {
        "instructions": "\n".join(
            [
                "You classify each Korean TTS line and choose one human-curated voice profile.",
                "Analyze the complete script for context, "
                "but return exactly one result per input index.",
                "Never rewrite, quote, merge, split, translate, or normalize the original text.",
                "Choose one primary emotion, one intensity, "
                "and one or two compatible S2 bracket cues.",
                "Cues are delivery directions only. Do not put dialogue text inside cues.",
                "Prefer one clear emotion per line "
                "and avoid conflicting or excessive acting directions.",
            ]
        ),
        "input": json_stringify(
            {"candidates": candidates, "allowed_cues": allowed_cues, "lines": lines}
        ),
    }


def _classification_schema(
    profiles: Sequence[Mapping[str, Any]], allowed_cues: Any
) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["lines"],
        "properties": {
            "lines": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "index",
                        "profile_id",
                        "primary_emotion",
                        "intensity",
                        "cues",
                        "reason",
                    ],
                    "properties": {
                        "index": {"type": "integer", "minimum": 0},
                        "profile_id": {"type": "string", "enum": [prop(p, "id") for p in profiles]},
                        "primary_emotion": {"type": "string", "enum": EMOTION_ALLOWLIST},
                        "intensity": {"type": "string", "enum": _INTENSITIES},
                        "cues": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 2,
                            "items": {"type": "string", "enum": allowed_cues},
                        },
                        "reason": {"type": "string", "minLength": 1},
                    },
                },
            },
        },
    }


def _request(
    model: Any, service_tier: Any, instructions: str, prompt_input: str, fmt: dict[str, Any]
) -> dict[str, Any]:
    request: dict[str, Any] = {"model": model}
    if truthy(service_tier):
        request["service_tier"] = service_tier
    request.update(
        {
            "reasoning": {"effort": "low"},
            "store": False,
            "instructions": instructions,
            "input": prompt_input,
            "text": {"format": fmt},
        }
    )
    return request


def build_classification_request(
    lines: Sequence[Any],
    profiles: Sequence[Mapping[str, Any]],
    model: Any,
    service_tier: Any = None,
    allowed_cues: Any = None,
) -> dict[str, Any]:
    prompt = build_classifier_prompt(lines, profiles, allowed_cues)
    fmt = {
        "type": "json_schema",
        "name": "fish_tts_emotion_routing",
        "description": (
            "Line-by-line emotion cues and Fish voice profile routing without rewriting dialogue."
        ),
        "strict": True,
        "schema": _classification_schema(profiles, allowed_cues),
    }
    return _request(model, service_tier, prompt["instructions"], prompt["input"], fmt)


def format_annotated_line(text: Any, cues: Any, allowed_cues: Any = None) -> str:
    _assert_allowed_cues(allowed_cues)
    if not isinstance(text, str) or not text:
        raise VoiceDomainError("감정 cue를 적용할 원문이 비어 있습니다.")
    if not isinstance(cues, list | tuple) or not 1 <= len(cues) <= 2:
        raise VoiceDomainError("감정 cue는 1~2개여야 합니다.")
    if len(set(cues)) != len(cues) or any(cue not in allowed_cues for cue in cues):
        raise VoiceDomainError("허용되지 않았거나 중복된 감정 cue가 있습니다.")
    return "".join(f"[{cue}]" for cue in cues) + f" {text}"


def _reason(item: Mapping[str, Any]) -> str:
    reason = prop(item, "reason")
    if reason is None or reason is UNDEFINED:
        return ""
    if not isinstance(reason, str):
        raise TypeError("reason.trim is not a function")
    return js_trim(reason)


def validate_classification(
    payload: Any,
    lines: Sequence[Mapping[str, Any]],
    profiles: Sequence[Mapping[str, Any]],
    allowed_cues: Any = None,
) -> list[dict[str, Any]]:
    items = prop(payload, "lines")
    if not isinstance(items, list) or len(items) != len(lines):
        raise VoiceDomainError("분류 결과의 줄 수가 입력과 일치하지 않습니다.")
    profile_ids = [prop(p, "id") for p in profiles]
    by_index: dict[Any, Mapping[str, Any]] = {}
    for item in items:
        index = prop(item, "index")
        if not is_integer(index) or index in by_index:
            raise VoiceDomainError("분류 결과 index가 잘못되었습니다.")
        by_index[index] = item
    result = []
    for line in lines:
        index = line["index"]
        item = by_index.get(index)
        label = js_str(index)
        if item is None:
            raise VoiceDomainError(f"줄 {label}의 분류 결과가 없습니다.")
        if prop(item, "profile_id") not in profile_ids:
            raise VoiceDomainError(f"줄 {label}의 profile_id가 잘못되었습니다.")
        if prop(item, "primary_emotion") not in EMOTION_ALLOWLIST:
            raise VoiceDomainError(f"줄 {label}의 primary_emotion이 잘못되었습니다.")
        if prop(item, "intensity") not in _INTENSITIES:
            raise VoiceDomainError(f"줄 {label}의 intensity가 잘못되었습니다.")
        if not _reason(item):
            raise VoiceDomainError(f"줄 {label}의 분류 설명이 누락되었습니다.")
        annotated = format_annotated_line(line["text"], prop(item, "cues"), allowed_cues)
        result.append(
            {
                "index": index,
                "text": line["text"],
                "annotated_text": annotated,
                "selected_profile_id": item["profile_id"],
                "primary_emotion": item["primary_emotion"],
                "intensity": item["intensity"],
                "cues": list(item["cues"]),
                "reason": _reason(item),
            }
        )
    return result


def validate_provided_classification(
    payload: Any,
    lines: Sequence[Mapping[str, Any]],
    profiles: Sequence[Mapping[str, Any]],
    allowed_cues: Any = None,
) -> list[dict[str, Any]]:
    """A reviewed classification file (``--classification-file``) checked against the script."""

    items = prop(payload, "lines")
    if not isinstance(items, list):
        raise VoiceDomainError("제공된 분류 파일에는 lines 배열이 필요합니다.")
    source_by_index = {line["index"]: line for line in lines}
    provided_by_index: dict[Any, Mapping[str, Any]] = {}
    normalized = []
    for item in items:
        index = prop(item, "index")
        if not is_integer(index) or index in provided_by_index:
            raise VoiceDomainError("제공된 분류의 index가 잘못되었거나 중복되었습니다.")
        provided_by_index[index] = item
        source = source_by_index.get(index)
        text = prop(item, "text")
        if source is not None and text is not UNDEFINED and text != source["text"]:
            raise VoiceDomainError(f"줄 {js_str(index)}의 제공된 text가 입력 대본과 다릅니다.")
        profile_id, selected = prop(item, "profile_id"), prop(item, "selected_profile_id")
        if truthy(profile_id) and truthy(selected) and profile_id != selected:
            raise VoiceDomainError(
                f"줄 {js_str(index)}의 profile_id와 selected_profile_id가 서로 다릅니다."
            )
        entry = {
            "index": index,
            "profile_id": selected if truthy(selected) else profile_id,
            "primary_emotion": prop(item, "primary_emotion"),
            "intensity": prop(item, "intensity"),
            "cues": prop(item, "cues"),
            "reason": prop(item, "reason"),
        }
        normalized.append({key: value for key, value in entry.items() if value is not UNDEFINED})
    validated = validate_classification({"lines": normalized}, lines, profiles, allowed_cues)
    for line in validated:
        annotated = prop(provided_by_index[line["index"]], "annotated_text")
        if annotated is not UNDEFINED and annotated != line["annotated_text"]:
            raise VoiceDomainError(
                f"줄 {js_str(line['index'])}의 annotated_text가 text와 cues로 계산한 값과 다릅니다."
            )
    return validated


def build_last_line_request(
    context: Sequence[Any],
    target: Mapping[str, Any],
    profiles: Sequence[Mapping[str, Any]],
    model: Any,
    service_tier: Any = None,
    allowed_cues: Any = None,
) -> dict[str, Any]:
    prompt = build_classifier_prompt([*context, target], profiles, allowed_cues)
    schema = _classification_schema(profiles, allowed_cues)
    schema["properties"]["lines"]["minItems"] = 1
    schema["properties"]["lines"]["maxItems"] = 1
    instructions = "\n".join(
        [
            prompt["instructions"],
            "Return exactly ONE result: the classification of the LAST line "
            f"(index {js_str(target['index'])}).",
            "The earlier lines are context only. Do not classify them.",
        ]
    )
    fmt = {
        "type": "json_schema",
        "name": "fish_tts_emotion_routing_last",
        "description": (
            "Emotion cues and Fish voice profile for the last line only, "
            "with earlier lines as context."
        ),
        "strict": True,
        "schema": schema,
    }
    return _request(model, service_tier, instructions, prompt["input"], fmt)
