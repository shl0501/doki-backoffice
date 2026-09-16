"""The A/B voice-profile set, built from the backoffice ledger's **published** version.

Replaces ``voice-lab/lib/voice-catalog.mjs``, which read the product API's ``GET /voices``
``sets[]``. The product API moved to UUID voices and dropped ``sets``, so the evaluation
commands now select with ``--voice-id=<uuid>`` (plan item (b)) and assemble the same
``validateVoiceProfiles`` document from :meth:`VoiceLedgerRepository.get_voice`'s ``published``
snapshot — which is the publish body ``build_payload`` produced.

Field mapping (published payload -> voice profile document)::

    version                     1 (the voice-profile contract version, not the publication's)
    character_id                payload.name          (the voice's ledger name, e.g. "1-ai")
    baseline_profile_id         the emotion whose model.provider_reference_id equals
                                payload.baseline.provider_reference_id, else the emotion
                                literally named "neutral"
    profiles[].id               emotions[].emotion
    profiles[].reference_id     emotions[].model.provider_reference_id  (the Fish model)
    profiles[].display_name     emotions[].display_name
    profiles[].voice_description emotions[].voice_description
    profiles[].labels           emotions[].labels          (missing -> [])
    profiles[].best_for         emotions[].best_for        (missing -> [])
    profiles[].avoid_for        emotions[].avoid_for       (missing -> [])
    profiles[].default_cues     emotions[].default_cues    (missing -> [])
    profiles[].prosody          emotions[].prosody         (only when non-empty)
    profiles[].model_version_id emotions[].model.id        (the ledger emotion-model UUID; the
                                product API's per-profile model version id has no ledger twin,
                                and this is the value ``GET /voices`` exposes as model.id)

The sha256 record rule of ``voice-catalog.mjs`` is kept: the hash covers the canonical JSON of
the profile document only, so two runs of the same published version record the same digest.
``voice_id``/``published_version``/``voice_version_id`` ride alongside it for traceability.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domain.voice._js import Clock, js_trim, json_stringify, prop, truthy, utc_now_iso
from app.domain.voice.errors import VoiceDomainError
from app.domain.voice.runtime_utils import sha256
from app.domain.voice.voice_profiles import validate_voice_profiles

PROFILE_VERSION = 1
NEUTRAL = "neutral"

NOT_IN_LEDGER = "원장에 없는 Voice 입니다"
NOT_PUBLISHED = (
    "발행된 버전이 없는 Voice 입니다 — A/B 평가는 발행본의 프로필로만 돕니다 "
    "(백오피스 화면에서 먼저 발행하세요)"
)
NO_BASELINE_PROFILE = (
    "발행본에서 baseline 성우에 해당하는 감정 프로필을 찾지 못했습니다 "
    "(baseline.provider_reference_id 와 같은 감정 모델도, neutral 감정도 없습니다)"
)
_LIST_FIELDS = ("labels", "best_for", "avoid_for", "default_cues")


@dataclass(frozen=True)
class VoiceProfileSnapshot:
    """``config`` is the validated profile document; ``snapshot`` is what the run record keeps."""

    config: dict[str, Any]
    snapshot: dict[str, Any]

    @property
    def character_id(self) -> str:
        return self.config["character_id"]

    @property
    def profiles(self) -> list[dict[str, Any]]:
        return self.config["profiles"]

    @property
    def profile_ids(self) -> list[Any]:
        return [profile["id"] for profile in self.profiles]

    @property
    def baseline_profile_id(self) -> Any:
        return self.config["baseline_profile_id"]

    def as_voice_set(self) -> dict[str, Any]:
        """The shape ``create_ab_tts_caller`` expects (the old ``GET /voices`` set)."""

        return {
            "set": self.character_id,
            "baseline_profile_id": self.baseline_profile_id,
            "profiles": self.profiles,
        }


def _emotion_profile(entry: Mapping[str, Any]) -> dict[str, Any]:
    model = prop(entry, "model") or {}
    profile: dict[str, Any] = {
        "id": prop(entry, "emotion"),
        "reference_id": prop(model, "provider_reference_id"),
        "display_name": prop(entry, "display_name"),
        "voice_description": prop(entry, "voice_description"),
    }
    for field in _LIST_FIELDS:
        value = prop(entry, field)
        profile[field] = list(value) if isinstance(value, list) else []
    prosody = prop(entry, "prosody")
    if isinstance(prosody, Mapping) and len(prosody) > 0:
        profile["prosody"] = dict(prosody)
    profile["model_version_id"] = prop(model, "id")
    return profile


def _baseline_profile_id(payload: Mapping[str, Any], profiles: list[dict[str, Any]]) -> Any:
    baseline_reference = prop(prop(payload, "baseline"), "provider_reference_id")
    if truthy(baseline_reference):
        for profile in profiles:
            if profile["reference_id"] == baseline_reference:
                return profile["id"]
    for profile in profiles:
        if profile["id"] == NEUTRAL:
            return profile["id"]
    raise VoiceDomainError(NO_BASELINE_PROFILE)


def build_voice_profiles(payload: Mapping[str, Any], *, voice_id: Any = None) -> dict[str, Any]:
    """Published publish-payload -> the ``validateVoiceProfiles`` document (validated)."""

    entries = prop(payload, "emotions")
    if not isinstance(entries, list) or not entries:
        raise VoiceDomainError(NOT_PUBLISHED)
    profiles = [_emotion_profile(entry) for entry in entries]
    name = prop(payload, "name")
    character_id = name if isinstance(name, str) and js_trim(name) else str(voice_id or "")
    config = {
        "version": PROFILE_VERSION,
        "character_id": character_id,
        "baseline_profile_id": _baseline_profile_id(payload, profiles),
        "profiles": profiles,
    }
    validate_voice_profiles(config)
    return config


def snapshot_for(
    config: Mapping[str, Any],
    *,
    voice_id: Any = None,
    published: Mapping[str, Any] | None = None,
    clock: Clock = utc_now_iso,
) -> dict[str, Any]:
    """``{captured_at, sha256, set, payload}`` — the voice-catalog record rule, plus provenance."""

    canonical = json_stringify(config)
    snapshot: dict[str, Any] = {
        "captured_at": clock(),
        "sha256": sha256(canonical),
        "set": config["character_id"],
        "payload": config,
        "source": "backoffice-ledger",
    }
    if voice_id is not None:
        snapshot["voice_id"] = str(voice_id)
    if published is not None:
        snapshot["published_version"] = prop(published, "version")
        snapshot["voice_version_id"] = prop(published, "voice_version_id")
    return snapshot


async def load_voice_profile_snapshot(
    ledger: Any, voice_id: Any, *, clock: Clock = utc_now_iso
) -> VoiceProfileSnapshot:
    """Read the voice, take its published snapshot and validate it as a profile document."""

    voice = await ledger.get_voice(voice_id)
    if voice is None:
        raise VoiceDomainError(f"{NOT_IN_LEDGER}: {voice_id}")
    payload = await ledger.published_snapshot(voice_id)
    if not truthy(payload):
        raise VoiceDomainError(f"{NOT_PUBLISHED}: {voice_id}")
    config = build_voice_profiles(payload, voice_id=voice_id)
    return VoiceProfileSnapshot(
        config=config,
        snapshot=snapshot_for(
            config, voice_id=voice_id, published=voice.get("published"), clock=clock
        ),
    )
