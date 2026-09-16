"""Evaluation script generation: the OpenAI Responses request body and output validation.

Source: voice-lab/lib/script-generation.mjs (the retrying client call is Task 4b).
"""

import re
from collections.abc import Mapping
from typing import Any

from ._js import is_integer, is_nullish, js_trim, json_stringify, prop
from .errors import VoiceDomainError

OPENAI_RESPONSES_ENDPOINT = "https://api.openai.com/v1/responses"

SCRIPT_EMOTION_TARGETS = [
    "neutral", "excited", "playful", "grateful", "lonely", "regretful",
    "frustrated", "scared", "surprised", "embarrassed", "relieved", "secretive",
    "sarcastic", "determined", "conciliatory", "bittersweet",
]  # fmt: skip

DEFAULT_SCRIPT_BRIEF = (
    "한 명의 젊은 한국인 여성 화자가 친밀한 상대와 대화한다. 평온한 시작에서 장난과 기쁨, "
    "불안과 서운함, 분노와 후회, 솔직한 고백과 안도, 따뜻하지만 아쉬운 마무리로 이어지는 "
    "하나의 자연스러운 장면을 작성한다."
)


def build_script_generation_request(model: Any, brief: Any) -> dict[str, Any]:
    count = len(SCRIPT_EMOTION_TARGETS)
    targets = [
        {"index": index, "emotion": emotion} for index, emotion in enumerate(SCRIPT_EMOTION_TARGETS)
    ]
    return {
        "model": model,
        "reasoning": {"effort": "low"},
        "store": False,
        "instructions": "\n".join(
            [
                "Write one coherent Korean single-speaker dialogue script for TTS evaluation.",
                "Return exactly one natural spoken line for each supplied emotion target and "
                "preserve target order.",
                "The lines must form a continuous emotional scene "
                "instead of unrelated sample sentences.",
                "Do not include emotion tags, square brackets, labels, speaker names, numbering, "
                "or stage directions in dialogue text.",
                "Keep each line concise enough for one TTS request and let wording and punctuation "
                "express the intended emotion.",
            ]
        ),
        "input": json_stringify({"brief": brief, "targets": targets}),
        "text": {
            "format": {
                "type": "json_schema",
                "name": "fish_tts_generated_script",
                "description": (
                    "A coherent Korean dialogue covering the requested emotion targets "
                    "without TTS cue tags."
                ),
                "strict": True,
                "schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["title", "summary", "lines"],
                    "properties": {
                        "title": {"type": "string", "minLength": 1},
                        "summary": {"type": "string", "minLength": 1},
                        "lines": {
                            "type": "array",
                            "minItems": count,
                            "maxItems": count,
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["index", "intended_emotion", "text"],
                                "properties": {
                                    "index": {"type": "integer", "minimum": 0},
                                    "intended_emotion": {
                                        "type": "string",
                                        "enum": SCRIPT_EMOTION_TARGETS,
                                    },
                                    "text": {"type": "string", "minLength": 1},
                                },
                            },
                        },
                    },
                },
            }
        },
    }


def _trimmed(value: Any) -> str:
    if is_nullish(value):
        return ""
    if not isinstance(value, str):
        raise TypeError("trim is not a function")
    return js_trim(value)


def validate_generated_script(payload: Any) -> dict[str, Any]:
    """Model output -> ordered, trimmed lines. Raises on any contract breach."""

    title, summary = prop(payload, "title"), prop(payload, "summary")
    if not _trimmed(title) or not _trimmed(summary):
        raise VoiceDomainError("생성 대본의 제목 또는 요약이 누락되었습니다.")
    lines = payload.get("lines")
    if not isinstance(lines, list) or len(lines) != len(SCRIPT_EMOTION_TARGETS):
        raise VoiceDomainError(f"생성 대본은 정확히 {len(SCRIPT_EMOTION_TARGETS)}줄이어야 합니다.")
    by_index: dict[Any, Mapping[str, Any]] = {}
    for item in lines:
        index = item["index"] if "index" in item else None
        if not is_integer(index) or index in by_index:
            raise VoiceDomainError("생성 대본 index가 잘못되었습니다.")
        by_index[index] = item
    result = []
    for index, target in enumerate(SCRIPT_EMOTION_TARGETS):
        item = by_index.get(index)
        if item is None or item.get("intended_emotion") != target:
            raise VoiceDomainError(f"생성 대본 {index}번 줄의 감정 목표가 일치하지 않습니다.")
        text = item.get("text")
        if not isinstance(text, str) or not js_trim(text):
            raise VoiceDomainError(f"생성 대본 {index}번 줄이 비어 있습니다.")
        if re.search(r"[\[\]]", text):
            raise VoiceDomainError(f"생성 대본 {index}번 줄에 감정 태그가 포함되었습니다.")
        result.append({"index": index, "intended_emotion": target, "text": js_trim(text)})
    return {"title": js_trim(title), "summary": js_trim(summary), "lines": result}
