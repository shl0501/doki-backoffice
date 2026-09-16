"""The single TTS recipe merge used by A/B evaluation and candidate audition.

Sources: voice-lab/evaluation/ab/tts.mjs (createTtsCaller: validation + prepare) and
backoffice/backend/adapters/fish-tts.mjs (buildAuditionRequest). The HTTP send is Task 4b.
The product API's ``GET /tts/recipe`` is the source of truth: no Fish defaults are invented.

Intentional change (Task 4a #3): both paths call :func:`merge_tts_request`, which omits an
empty merged ``prosody`` (A/B used to send ``"prosody": {}``).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ._js import UNDEFINED, coalesce, is_nullish, js_str, js_trim, prop, truthy
from .errors import VoiceDomainError

RECIPE_MISSING = (
    "제품 API가 TTS 레시피를 주지 않습니다(GET /api/v1/tts/recipe). "
    "Voice Lab은 레시피 없이 Fish 요청 기본값을 지어내지 않습니다."
)
KEY_MISSING = "이 저장소 .env에 FISH_AUDIO_API_KEY가 필요합니다."


def merge_tts_request(
    base_request: Mapping[str, Any],
    *,
    text: Any = UNDEFINED,
    reference_id: Any = UNDEFINED,
    temperature: Any = UNDEFINED,
    top_p: Any = UNDEFINED,
    prosody: Any = None,
) -> dict[str, Any]:
    """``recipe.request`` + per-call fields; ``prosody`` merged key-wise (call over recipe).

    Per-call fields that are ``None``/absent are removed even when the recipe body had them.
    An empty merged ``prosody`` is omitted.
    """

    request = dict(base_request)
    for key, value in (
        ("text", text),
        ("reference_id", reference_id),
        ("temperature", temperature),
        ("top_p", top_p),
    ):
        if is_nullish(value):
            request.pop(key, None)
        else:
            request[key] = value
    merged = {**coalesce(prop(base_request, "prosody"), {}), **coalesce(prosody, {})}
    if merged:
        request["prosody"] = merged
    else:
        request.pop("prosody", None)
    return request


def build_audition_request(
    *,
    recipe: Any = None,
    text: Any = None,
    reference_id: Any = None,
    temperature: Any = None,
    top_p: Any = None,
    prosody: Any = None,
) -> dict[str, Any]:
    """Candidate audition body; temperature/top_p fall back to ``recipe.evaluation_defaults``."""

    if (
        not truthy(prop(recipe, "request"))
        or not truthy(prop(recipe, "model"))
        or not truthy(prop(recipe, "endpoint"))
    ):
        raise VoiceDomainError(
            "TTS 레시피가 불완전합니다 — 제품 API 의 GET /tts/recipe 를 확인하세요."
        )
    if not isinstance(text, str) or not js_trim(text):
        raise VoiceDomainError("text is required")
    defaults = coalesce(prop(recipe, "evaluation_defaults"), {})
    return merge_tts_request(
        recipe["request"],
        text=text,
        reference_id=reference_id,
        temperature=coalesce(temperature, prop(defaults, "temperature")),
        top_p=coalesce(top_p, prop(defaults, "top_p")),
        prosody=prosody,
    )


@dataclass(frozen=True)
class AbTtsPreparer:
    """Splits one A/B line into the wire ``payload`` and the run-record ``record``."""

    recipe: Mapping[str, Any]
    voice_set: Mapping[str, Any]
    model: Any

    @property
    def recipe_version(self) -> Any:
        return coalesce(prop(self.recipe, "recipe_version"), None)

    @property
    def effective_model(self) -> Any:
        return self.model if not is_nullish(self.model) else self.recipe.get("model")

    def _profile(self, profile_id: Any) -> Mapping[str, Any]:
        for profile in coalesce(prop(self.voice_set, "profiles"), []):
            if prop(profile, "id") == profile_id:
                return profile
        raise VoiceDomainError(
            f"세트 {js_str(prop(self.voice_set, 'set'))}에 없는 성우입니다: {js_str(profile_id)}"
        )

    def prepare(
        self,
        *,
        profile_id: Any,
        text: Any = UNDEFINED,
        temperature: Any = UNDEFINED,
        top_p: Any = UNDEFINED,
    ) -> dict[str, dict[str, Any]]:
        profile = self._profile(profile_id)
        reference_id = prop(profile, "reference_id")
        if not truthy(reference_id):
            raise VoiceDomainError(
                f"성우 {js_str(profile_id)}에 reference_id가 없습니다(GET /voices)."
            )
        payload = merge_tts_request(
            self.recipe["request"],
            text=text,
            reference_id=reference_id,
            temperature=temperature,
            top_p=top_p,
            prosody=prop(profile, "prosody"),
        )
        record = {
            **payload,
            "tts_via": "direct",
            "recipe_version": self.recipe_version,
            "reference_id": reference_id,
            "model_version_id": coalesce(prop(profile, "model_version_id"), None),
        }
        return {"payload": payload, "record": record}


def create_ab_tts_preparer(
    *, recipe: Any = None, voice_set: Any = None, model: Any = None, api_key: Any = None
) -> AbTtsPreparer:
    """Validates the recipe and voice set (and that a Fish key is configured) up front."""

    if not truthy(voice_set):
        raise VoiceDomainError("TTS 호출에는 GET /voices의 보이스 세트가 필요합니다.")
    if not truthy(recipe):
        raise VoiceDomainError(RECIPE_MISSING)
    if not truthy(prop(recipe, "endpoint")):
        raise VoiceDomainError("레시피에 endpoint가 없습니다.")
    request = prop(recipe, "request")
    if not truthy(request) or not isinstance(request, Mapping | list):
        raise VoiceDomainError("레시피에 request가 없습니다.")
    if not truthy(model) and not truthy(prop(recipe, "model")):
        raise VoiceDomainError("레시피에 model이 없습니다.")
    if not truthy(api_key):
        raise VoiceDomainError(KEY_MISSING)
    return AbTtsPreparer(recipe=recipe, voice_set=voice_set, model=coalesce(model, None))
