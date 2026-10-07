"""Generation config (``pipeline-config.<set>.json``) validation, base override and TTS body.

Source: voice-lab/lib/pipeline-config.mjs (disk loading stays with the caller).

Intentional change (Task 4a #4): ``base.reference_id: null`` is accepted because it means
"no existing base, design a new one". JS accepted it by accident (``RegExp.test(null)`` tests
the string ``"null"``); here ``None`` is handled explicitly. Other non-string scalars keep the
JS ``String()`` coercion (a numeric id such as ``123`` is still accepted).
"""

import copy
import re
from collections.abc import Mapping
from typing import Any

from ._js import (
    UNDEFINED,
    coalesce,
    is_finite,
    is_integer,
    is_nullish,
    js_str,
    js_trim,
    json_stringify,
    prop,
    truthy,
    u16_slice,
)
from .errors import VoiceDomainError
from .reference_id import REFERENCE_ID_PATTERN, is_reference_id

__all__ = [
    "REFERENCE_ID_PATTERN",
    "apply_base_override",
    "build_tts_request",
    "emotion_gate_settings",
    "validate_pipeline_config",
]

_SET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


# Same grammar as voices.language (app/domain/voice/languages.py, kept out of the domain layer
# because that module raises API errors).
_LANGUAGE_TAG = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")


# emotion_loop.emotion_gate keys beside ``enabled``. ``kind`` picks the rule: ``arousal`` is the
# voice-lab gate (emotion_gate.py, the default when the key is absent), ``literature`` the
# emotion-goldset one (literature_gate.py) with its feature ``extractor`` and blocking ``mode``.
EMOTION_GATE_CHOICES: dict[str, tuple[str, ...]] = {
    "kind": ("arousal", "literature"),
    "extractor": ("praat", "opensmile"),
    "mode": ("enforce", "observe"),
}

# The two quality gates that ride on the literature gate's neutral pool (quality_gate.py):
# ``transcript`` (ASR against the script) and ``mos`` (predicted naturalness).
EMOTION_GATE_SWITCHES = ("transcript", "mos")


def emotion_gate_settings(config: Mapping[str, Any]) -> dict[str, Any]:
    """The emotion gate as the loop reads it, defaults filled in."""

    gate = prop(prop(config, "emotion_loop"), "emotion_gate")
    return {
        "enabled": truthy(prop(gate, "enabled")),
        "kind": coalesce(prop(gate, "kind"), "arousal"),
        "extractor": coalesce(prop(gate, "extractor"), "praat"),
        "mode": coalesce(prop(gate, "mode"), "enforce"),
        "transcript": truthy(prop(prop(gate, "transcript"), "enabled")),
        "mos": truthy(prop(prop(gate, "mos"), "enabled")),
    }


def calibration_language(config: Mapping[str, Any], voice_language: str) -> str:
    """Stage 1's popular-voice search (and calibration script) language for a Voice language.

    Explicit per language (2026-09-26): Korean Voices calibrate on Japanese popular voices
    (the largest catalogue, threshold is speaker-independent), Japanese on Japanese, English
    on English. A Voice language the mapping does not name is an error, not a fallback."""

    mapping = config["calibration"]["language_by_voice_language"]
    resolved = prop(mapping, voice_language)
    if not truthy(resolved):
        raise VoiceDomainError(
            f"보정 언어 매핑에 Voice 언어 {voice_language} 가 없습니다 — "
            "config.calibration.language_by_voice_language 에 추가하세요 "
            f"(있는 것: {', '.join(str(key) for key in mapping)})."
        )
    return str(resolved)


def resolved_calibration(config: Mapping[str, Any], voice_language: str) -> dict[str, Any]:
    """``config.calibration`` with ``language`` filled in for this Voice language — the shape the
    artifact check (``validate_calibration_artifact``) and Stage 1 read."""

    return {**config["calibration"], "language": calibration_language(config, voice_language)}


def _assert_number(
    value: Any,
    name: str,
    *,
    minimum: float = float("-inf"),
    maximum: float = float("inf"),
    integer: bool = False,
) -> Any:
    if (
        not is_finite(value)
        or value < minimum
        or value > maximum
        or (integer and not is_integer(value))
    ):
        raise VoiceDomainError(f"config.{name} 값이 잘못되었습니다: {js_str(value)}")
    return value


def _https(value: Any, message: str) -> None:
    if is_nullish(value):
        raise VoiceDomainError(message)
    if not isinstance(value, str):
        raise TypeError("startsWith is not a function")
    if not value.startswith("https://"):
        raise VoiceDomainError(message)


def _base_reference_id_ok(value: Any) -> bool:
    if value is UNDEFINED or value is None:
        return True  # absent, or explicitly "no existing base"
    return is_reference_id(js_str(value))


def validate_pipeline_config(config: Any) -> Any:
    """Raises on the first broken field; returns the same object when valid."""

    if not isinstance(config, Mapping | list):
        raise VoiceDomainError("config가 객체가 아닙니다.")

    set_name = prop(config, "set_name")
    if not isinstance(set_name, str) or not _SET_NAME.fullmatch(set_name):
        raise VoiceDomainError(
            "config.set_name이 필요합니다 — 검증 캐시 폴더 이름이 이 값으로 갈립니다 "
            "(영숫자로 시작, 하이픈·밑줄 허용)."
        )
    actor = prop(config, "voice_actor_name")
    if not isinstance(actor, str) or not js_trim(actor):
        raise VoiceDomainError(
            "config.voice_actor_name이 필요합니다 — 제작 이력이 달릴 원장의 성우 이름입니다."
        )

    fish = prop(config, "fish")
    _https(prop(fish, "tts_endpoint"), "config.fish.tts_endpoint가 필요합니다.")
    _https(prop(fish, "voice_design_endpoint"), "config.fish.voice_design_endpoint가 필요합니다.")
    if not truthy(prop(fish, "model")):
        raise VoiceDomainError("config.fish.model이 필요합니다.")
    defaults = prop(fish, "tts_defaults")
    if not truthy(defaults) or not isinstance(defaults, Mapping | list):
        raise VoiceDomainError("config.fish.tts_defaults가 필요합니다.")

    cal = prop(config, "calibration")
    _assert_number(
        prop(cal, "voice_count"), "calibration.voice_count", minimum=2, maximum=20, integer=True
    )
    _assert_number(
        prop(cal, "lines_per_emotion"),
        "calibration.lines_per_emotion",
        minimum=1,
        maximum=4,
        integer=True,
    )
    _assert_number(
        prop(cal, "diff_pair_count"),
        "calibration.diff_pair_count",
        minimum=20,
        maximum=5000,
        integer=True,
    )
    _assert_number(prop(cal, "seed"), "calibration.seed", minimum=0, integer=True)
    _assert_number(prop(cal, "margin"), "calibration.margin", minimum=0, maximum=0.3)
    _assert_number(prop(cal, "sigma_mult"), "calibration.sigma_mult", minimum=0, maximum=6)
    if prop(cal, "language") is not UNDEFINED:
        raise VoiceDomainError(
            "config.calibration.language 는 없어졌습니다(2026-09-26) — "
            "calibration.language_by_voice_language 에 Voice 언어별 인기 성우 검색 언어를 적으세요."
        )
    mapping = prop(cal, "language_by_voice_language")
    if not isinstance(mapping, Mapping) or not mapping:
        raise VoiceDomainError(
            "config.calibration.language_by_voice_language 가 필요합니다 — Voice 언어 → 인기 성우 "
            '검색 언어(예: {"ko": "ja", "ja": "ja", "en": "en"}).'
        )
    for voice_language, cal_language in mapping.items():
        if (
            not isinstance(voice_language, str)
            or _LANGUAGE_TAG.fullmatch(voice_language) is None
            or not isinstance(cal_language, str)
            or _LANGUAGE_TAG.fullmatch(cal_language) is None
        ):
            raise VoiceDomainError(
                "config.calibration.language_by_voice_language 의 "
                f"{voice_language!r}: {cal_language!r} — "
                "양쪽 다 ko·en·ja 같은 언어 태그여야 합니다."
            )
    sort_by = prop(cal, "sort_by")
    if not isinstance(sort_by, str) or not js_trim(sort_by):
        raise VoiceDomainError(
            "config.calibration.sort_by가 필요합니다 — 보정 보이스 검색 정렬 기준입니다."
        )
    artifact = prop(cal, "artifact")
    if artifact is not UNDEFINED and (not isinstance(artifact, str) or not js_trim(artifact)):
        raise VoiceDomainError(
            "config.calibration.artifact는 비어 있지 않은 경로 문자열이어야 합니다."
        )

    design = prop(config, "voice_design")
    if not isinstance(prop(design, "instruction"), str):
        raise VoiceDomainError(
            "config.voice_design.instruction이 필요합니다 (빈 문자열이면 실행 시 에러)."
        )
    language = prop(design, "language")
    if not isinstance(language, str) or not js_trim(language):
        raise VoiceDomainError(
            "config.voice_design.language가 필요합니다 — "
            "Voice Design 요청에 그대로 전달되는 언어 코드입니다."
        )
    _assert_number(prop(design, "n"), "voice_design.n", minimum=1, maximum=4, integer=True)
    _assert_number(
        prop(design, "rounds_cap"), "voice_design.rounds_cap", minimum=1, maximum=5, integer=True
    )

    base = prop(config, "base")
    if not _base_reference_id_ok(prop(base, "reference_id")):
        raise VoiceDomainError("config.base.reference_id 형식이 잘못되었습니다.")
    promotion = prop(base, "promotion")
    if promotion is not UNDEFINED and promotion not in ("neutral_clone", "direct"):
        raise VoiceDomainError("config.base.promotion은 neutral_clone|direct 중 하나여야 합니다.")
    _assert_number(prop(base, "clip_count"), "base.clip_count", minimum=3, maximum=20, integer=True)
    _assert_number(
        prop(base, "centroid_line_count"),
        "base.centroid_line_count",
        minimum=3,
        maximum=12,
        integer=True,
    )
    _assert_number(prop(base, "reanchor_margin"), "base.reanchor_margin", minimum=0, maximum=0.2)

    for section, field, language_values in (
        ("voice_design", "language_by_voice_language", True),
        ("base", "script_file_by_voice_language", False),
        ("emotion_loop", "evidence_language_by_voice_language", True),
    ):
        language_mapping = prop(config[section], field)
        if language_mapping is UNDEFINED:
            continue
        if not isinstance(language_mapping, Mapping):
            raise VoiceDomainError(f"config.{section}.{field}는 언어별 매핑이어야 합니다.")
        for tag, value in language_mapping.items():
            if (
                not isinstance(tag, str)
                or _LANGUAGE_TAG.fullmatch(tag) is None
                or not isinstance(value, str)
                or not js_trim(value)
                or (language_values and _LANGUAGE_TAG.fullmatch(value) is None)
            ):
                raise VoiceDomainError(
                    f"config.{section}.{field}의 {tag!r}: {value!r}가 잘못되었습니다."
                )

    loop = prop(config, "emotion_loop")
    _assert_number(
        prop(loop, "target_clips"), "emotion_loop.target_clips", minimum=2, maximum=20, integer=True
    )
    _assert_number(
        prop(loop, "target_seconds"), "emotion_loop.target_seconds", minimum=20, maximum=600
    )
    _assert_number(
        prop(loop, "min_clip_seconds"), "emotion_loop.min_clip_seconds", minimum=2, maximum=30
    )
    _assert_number(
        prop(loop, "per_emotion_tts_cap"),
        "emotion_loop.per_emotion_tts_cap",
        minimum=4,
        maximum=200,
        integer=True,
    )
    _assert_number(
        prop(loop, "final_gate_min_delta"),
        "emotion_loop.final_gate_min_delta",
        minimum=0,
        maximum=0.2,
    )
    visibility = prop(loop, "visibility")
    if visibility is not UNDEFINED and visibility not in ("public", "unlist", "private"):
        raise VoiceDomainError(
            "config.emotion_loop.visibility는 public|unlist|private 중 하나여야 합니다."
        )
    evidence = prop(loop, "acceptance_evidence")
    if evidence is not UNDEFINED and not isinstance(evidence, bool):
        raise VoiceDomainError("config.emotion_loop.acceptance_evidence는 boolean이어야 합니다.")
    stress = prop(loop, "auto_stress_reps")
    if stress is not UNDEFINED:
        _assert_number(stress, "emotion_loop.auto_stress_reps", minimum=0, maximum=50, integer=True)
    review = prop(loop, "human_review")
    if review is not UNDEFINED and not isinstance(review, bool):
        raise VoiceDomainError("config.emotion_loop.human_review는 boolean이어야 합니다.")
    gate = prop(loop, "emotion_gate")
    if gate is not UNDEFINED:
        if not isinstance(gate, Mapping | list) or not isinstance(prop(gate, "enabled"), bool):
            raise VoiceDomainError(
                "config.emotion_loop.emotion_gate는 { enabled: boolean } 객체여야 합니다."
            )
        known = ("enabled", *EMOTION_GATE_CHOICES, *EMOTION_GATE_SWITCHES)
        unknown = [key for key in gate if key not in known]
        if unknown:
            raise VoiceDomainError(
                f"config.emotion_loop.emotion_gate에 모르는 키가 있습니다: {', '.join(unknown)}"
            )
        for key, choices in EMOTION_GATE_CHOICES.items():
            value = prop(gate, key)
            if value is not UNDEFINED and value not in choices:
                raise VoiceDomainError(
                    f"config.emotion_loop.emotion_gate.{key}는 "
                    f"{'|'.join(choices)} 중 하나여야 합니다."
                )
        for key in EMOTION_GATE_SWITCHES:
            switch = prop(gate, key)
            if switch is UNDEFINED:
                continue
            if (
                not isinstance(switch, Mapping)
                or not isinstance(prop(switch, "enabled"), bool)
                or [name for name in switch if name != "enabled"]
            ):
                raise VoiceDomainError(
                    f"config.emotion_loop.emotion_gate.{key}는 "
                    "{ enabled: boolean } 객체여야 합니다."
                )

    budget = prop(config, "budget")
    _assert_number(prop(budget, "tts_calls"), "budget.tts_calls", minimum=1, integer=True)
    _assert_number(
        prop(budget, "voice_design_requests"),
        "budget.voice_design_requests",
        minimum=1,
        integer=True,
    )
    _assert_number(prop(budget, "model_creates"), "budget.model_creates", minimum=1, integer=True)
    return config


def apply_base_override(config: Mapping[str, Any], override: Any) -> Any:
    """Validated **copy** with the base override applied; the input object is left untouched.

    Overriding ``reference_id`` suffixes ``-b<first 8 chars>`` onto ``set_name`` and onto an
    ``output_file`` ending in ``.json``. ``voice_actor_name`` is only taken when given.
    """

    reference_id = prop(override, "reference_id")
    actor = prop(override, "voice_actor_name")
    if not truthy(override) or (not truthy(reference_id) and not truthy(actor)):
        return config
    result = copy.deepcopy(config)
    if reference_id is not UNDEFINED:
        text = js_str(reference_id)
        if not is_reference_id(text):
            raise VoiceDomainError(
                "base 오버라이드 reference_id 형식이 잘못되었습니다: "
                f"{json_stringify(reference_id)}"
            )
        result["base"]["reference_id"] = text
        suffix = f"b{u16_slice(text, 0, 8)}"
        result["set_name"] = f"{js_str(prop(config, 'set_name'))}-{suffix}"
        output_file = result.get("output_file")
        if isinstance(output_file, str) and output_file.endswith(".json"):
            result["output_file"] = re.sub(
                r"\.json\Z", lambda _m: f"-{suffix}.json", output_file, count=1
            )
    if actor is not UNDEFINED:
        if not isinstance(actor, str) or not js_trim(actor):
            raise VoiceDomainError("base 오버라이드 voice_actor_name이 비어 있습니다.")
        result["voice_actor_name"] = js_trim(actor)
    return validate_pipeline_config(result)


def build_tts_request(
    config: Mapping[str, Any],
    *,
    text: Any = UNDEFINED,
    temperature: Any = UNDEFINED,
    top_p: Any = UNDEFINED,
    reference_id: Any = None,
) -> dict[str, Any]:
    """Pipeline TTS body: ``fish.tts_defaults`` plus per-call text/sampling/reference id."""

    request = dict(config["fish"]["tts_defaults"])
    if text is UNDEFINED:
        request.pop("text", None)
    else:
        request["text"] = text
    if temperature is not UNDEFINED:
        request["temperature"] = temperature
    if top_p is not UNDEFINED:
        request["top_p"] = top_p
    if truthy(reference_id):
        request["reference_id"] = reference_id
    return request
