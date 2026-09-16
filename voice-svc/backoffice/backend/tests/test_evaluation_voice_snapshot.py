"""The A/B voice-profile set built from the ledger's published version (plan item (b))."""

import hashlib
import json

import pytest

from app.domain.voice._js import json_stringify
from app.domain.voice.errors import VoiceDomainError
from app.evaluation.voice_snapshot import (
    NO_BASELINE_PROFILE,
    NOT_IN_LEDGER,
    NOT_PUBLISHED,
    build_voice_profiles,
    load_voice_profile_snapshot,
)
from tests.evaluation_fakes import (
    BASELINE_REFERENCE,
    SAD_REFERENCE,
    VOICE_ID,
    FakeLedger,
    published_payload,
)


def test_every_published_field_lands_on_its_profile_key() -> None:
    config = build_voice_profiles(published_payload(), voice_id=VOICE_ID)

    assert config["version"] == 1
    assert config["character_id"] == "1-ai"
    assert config["baseline_profile_id"] == "neutral"
    sad = config["profiles"][1]
    assert sad == {
        "id": "sad",
        "reference_id": SAD_REFERENCE,
        "display_name": "슬픔",
        "voice_description": "낮은 에너지 연기.",
        "labels": ["sad"],
        "best_for": ["슬픔"],
        "avoid_for": ["환호"],
        "default_cues": ["sad"],
        "prosody": {"speed": 0.95},
        # the ledger emotion-model UUID, which is what GET /voices exposes as model.id
        "model_version_id": "40b7d37c-68ed-443e-835c-572b2c1d9a80",
    }


def test_the_baseline_profile_is_the_emotion_sharing_the_baseline_reference() -> None:
    payload = published_payload()
    payload["emotions"][0]["emotion"] = "plain"  # not literally "neutral"

    config = build_voice_profiles(payload)

    assert config["baseline_profile_id"] == "plain"
    assert config["profiles"][0]["reference_id"] == BASELINE_REFERENCE


def test_a_published_set_without_the_baseline_voice_is_refused() -> None:
    payload = published_payload()
    payload["baseline"]["provider_reference_id"] = "ffffffffffffffffffffffffffffffff"
    payload["emotions"] = [payload["emotions"][1]]  # sad only

    with pytest.raises(VoiceDomainError) as error:
        build_voice_profiles(payload)
    assert NO_BASELINE_PROFILE in str(error.value)


def test_a_profile_missing_a_reference_id_fails_the_domain_contract() -> None:
    payload = published_payload()
    payload["emotions"][1]["model"]["provider_reference_id"] = None

    with pytest.raises(VoiceDomainError) as error:
        build_voice_profiles(payload)
    assert "reference_id" in str(error.value)


def test_an_empty_prosody_is_left_out() -> None:
    payload = published_payload()
    payload["emotions"][1]["prosody"] = {}

    config = build_voice_profiles(payload)

    assert "prosody" not in config["profiles"][1]


async def test_the_snapshot_records_the_sha256_of_the_profile_document() -> None:
    ledger = FakeLedger()

    snapshot = await load_voice_profile_snapshot(ledger, VOICE_ID, clock=lambda: "<NOW>")

    canonical = json_stringify(snapshot.config)
    assert snapshot.snapshot["sha256"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert snapshot.snapshot["captured_at"] == "<NOW>"
    assert snapshot.snapshot["set"] == "1-ai"
    assert snapshot.snapshot["payload"] == snapshot.config
    assert snapshot.snapshot["voice_id"] == VOICE_ID
    assert snapshot.snapshot["published_version"] == 1
    # the record must survive the run row's JSON column untouched
    assert json.loads(json.dumps(snapshot.snapshot, ensure_ascii=False)) == snapshot.snapshot


async def test_the_same_published_version_hashes_the_same_twice() -> None:
    first = await load_voice_profile_snapshot(FakeLedger(), VOICE_ID, clock=lambda: "a")
    second = await load_voice_profile_snapshot(FakeLedger(), VOICE_ID, clock=lambda: "b")

    assert first.snapshot["sha256"] == second.snapshot["sha256"]


async def test_the_voice_set_shape_feeds_the_tts_caller() -> None:
    snapshot = await load_voice_profile_snapshot(FakeLedger(), VOICE_ID)

    assert snapshot.as_voice_set() == {
        "set": "1-ai",
        "baseline_profile_id": "neutral",
        "profiles": snapshot.profiles,
    }
    assert snapshot.profile_ids == ["neutral", "sad"]


async def test_an_unknown_voice_and_an_unpublished_voice_are_both_refused() -> None:
    missing = FakeLedger(voice_exists=False)
    with pytest.raises(VoiceDomainError) as unknown:
        await load_voice_profile_snapshot(missing, VOICE_ID)
    assert NOT_IN_LEDGER in str(unknown.value)

    unpublished = FakeLedger(published_version=None)
    with pytest.raises(VoiceDomainError) as never:
        await load_voice_profile_snapshot(unpublished, VOICE_ID)
    assert NOT_PUBLISHED in str(never.value)
