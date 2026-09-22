"""Candidate audition — one of the two paid faces of this backend (the other is voice design,
``app.services.voice_design``) (port of ``voice-audition.mjs``).

The ledger finds the target (a baseline or one candidate) and its Fish reference, the product
API's ``GET /tts/recipe`` supplies the request body, and Fish is called directly. Nothing is
stored. The key is ``FISH_AUDIO_API_KEY`` alone: without it the answer is 503 **before** any
lookup, so the screen says exactly that.
"""

from dataclasses import dataclass
from typing import Any

from app.api.errors import ApiError
from app.clients.fish import MISSING_KEY_AUDITION, request_speech
from app.domain.js_values import coalesce, js_string, js_trim, js_truthy, obj_get
from app.domain.voice.errors import VoiceDomainError
from app.domain.voice.recipe import build_audition_request

TEXT_REQUIRED = "text is required"
TARGET_NOT_FOUND = "audition target not found in this voice"
RECIPE_FAILED = "TTS 레시피를 받지 못했습니다"


@dataclass(frozen=True)
class Audition:
    """One synthesized take: the stream Fish is still writing, plus the attribution headers."""

    content_type: str
    headers: dict[str, str]
    stream: Any

    async def aclose(self) -> None:
        await self.stream.aclose()


class VoiceAudition:
    def __init__(
        self,
        ledger: Any,
        voice_svc: Any,
        api_key: str | None = None,
        synthesize: Any = request_speech,
    ) -> None:
        if ledger is None or voice_svc is None:
            raise ValueError("VoiceAudition requires ledger and voice_svc")
        self._ledger = ledger
        self._voice_svc = voice_svc
        self._api_key = api_key
        self._synthesize = synthesize

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def speak(self, voice_id: Any, body: Any = None) -> Audition:
        body = body if body is not None else {}
        if not js_truthy(self._api_key):
            raise ApiError(503, MISSING_KEY_AUDITION)
        text = obj_get(body, "text")
        if not isinstance(text, str) or not js_trim(text):
            raise ApiError(400, TEXT_REQUIRED)
        target = await self._ledger.audition_target(
            voice_id,
            {
                "baseline_id": obj_get(body, "baseline_id"),
                "emotion_model_id": obj_get(body, "emotion_model_id"),
            },
        )
        if not target:
            raise ApiError(404, TARGET_NOT_FOUND)
        try:
            recipe = await self._voice_svc.recipe()
        except Exception as error:
            message = getattr(error, "message", None)
            raise ApiError(502, f"{RECIPE_FAILED}: {message or error}") from error
        try:
            request = build_audition_request(
                recipe=recipe,
                text=text,
                reference_id=obj_get(target, "provider_reference_id"),
                temperature=obj_get(body, "temperature"),
                top_p=obj_get(body, "top_p"),
                prosody=obj_get(target, "prosody"),
            )
        except VoiceDomainError as error:
            raise ApiError(400, error.message) from error
        speech = await self._synthesize(
            api_key=self._api_key,
            endpoint=obj_get(recipe, "endpoint"),
            model=obj_get(recipe, "model"),
            request=request,
        )
        return Audition(
            content_type=speech.content_type,
            headers=self._headers(target, recipe),
            stream=speech,
        )

    @staticmethod
    def _headers(target: Any, recipe: Any) -> dict[str, str]:
        headers = {
            "x-voice-id": js_string(obj_get(target, "voice_id")),
            "x-tts-reference-id": js_string(obj_get(target, "provider_reference_id")),
            # `String(recipe.recipe_version ?? "")`: a recipe without a version sends an empty one.
            "x-recipe-version": js_string(coalesce(obj_get(recipe, "recipe_version"), "")),
        }
        if obj_get(target, "kind") == "baseline":
            headers["x-baseline-id"] = js_string(obj_get(target, "baseline_id"))
        else:
            headers["x-emotion-model-id"] = js_string(obj_get(target, "emotion_model_id"))
        return headers
