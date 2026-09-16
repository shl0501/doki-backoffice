"""The registry document read and written through the voice ledger, in process.

Replaces the JS ``createRunCatalogRegistryStore``, which spoke HTTP to the backoffice API.
"""

from dataclasses import dataclass, field
from typing import Any

import pytest

from app.domain.voice.registry import add_model, mark_inactive
from app.generation.registry_store import (
    LedgerRegistryStore,
    MissingRegistry,
    RegistryUnavailable,
)

VOICE_ID = "aaaaaaaa-1111-4111-8111-111111111111"
CONFIG = {"voice_actor_name": "테스트 성우", "set_name": "test"}


@dataclass
class FakeLedger:
    voices: list[dict[str, Any]] = field(default_factory=list)
    detail: dict[str, dict[str, Any]] = field(default_factory=dict)
    patches: list[tuple[Any, dict[str, Any]]] = field(default_factory=list)
    lookups: list[Any] = field(default_factory=list)

    async def list_voices(self) -> list[dict[str, Any]]:
        return self.voices

    async def get_voice(self, voice_id: Any) -> dict[str, Any] | None:
        self.lookups.append(voice_id)
        return self.detail.get(str(voice_id))

    async def update_model(self, model_id: Any, body: dict[str, Any]) -> dict[str, Any]:
        self.patches.append((model_id, body))
        return {"id": model_id}


def a_model(**overrides: Any) -> dict[str, Any]:
    model = {
        "id": "model-1",
        "emotion": "sad",
        "version": 1,
        "provider_reference_id": "fish-ref-1",
        "title": "1-ai-슬픔1",
        "created_at": "2026-01-01T00:00:00.000Z",
        "gate": {"mean": 0.9},
        "battery": None,
        "active": True,
        "notes": None,
    }
    model.update(overrides)
    return model


def a_ledger(**overrides: Any) -> FakeLedger:
    voice = {
        "id": VOICE_ID,
        "name": "테스트 성우",
        "emotion_models": [a_model()],
        "published": None,
        **overrides,
    }
    return FakeLedger(
        voices=[{"id": VOICE_ID, "name": "테스트 성우", "published_version": None}],
        detail={VOICE_ID: voice},
    )


async def test_the_key_is_the_voice_id_when_the_worker_passed_one() -> None:
    ledger = a_ledger()
    store = LedgerRegistryStore(ledger, voice_id=VOICE_ID)

    document = await store.load(CONFIG)

    assert ledger.lookups == [VOICE_ID]
    assert document["version"] == 1
    assert [model["reference_id"] for model in document["emotions"]["sad"]] == ["fish-ref-1"]
    assert document["emotions"]["sad"][0]["id"] == "model-1"


async def test_without_a_voice_id_the_actor_name_finds_the_voice() -> None:
    ledger = a_ledger()
    store = LedgerRegistryStore(ledger)

    await store.load(CONFIG)

    assert ledger.lookups == [VOICE_ID]


async def test_an_unknown_voice_is_refused_by_name_and_by_id() -> None:
    ledger = a_ledger()
    with pytest.raises(RegistryUnavailable, match="원장에 없는 Voice입니다: 없는 성우"):
        await LedgerRegistryStore(ledger).load({"voice_actor_name": "없는 성우"})
    with pytest.raises(RegistryUnavailable, match="원장에 없는 Voice입니다"):
        await LedgerRegistryStore(
            ledger, voice_id="bbbbbbbb-2222-4222-8222-222222222222"
        ).load(CONFIG)


async def test_the_document_is_cached_so_one_run_reads_the_ledger_once() -> None:
    ledger = a_ledger()
    store = LedgerRegistryStore(ledger, voice_id=VOICE_ID)

    first = await store.load(CONFIG)
    second = await store.load(CONFIG)

    assert first is second
    assert ledger.lookups == [VOICE_ID]


async def test_only_changed_patchable_fields_of_existing_rows_are_written() -> None:
    ledger = a_ledger()
    store = LedgerRegistryStore(ledger, voice_id=VOICE_ID)
    document = await store.load(CONFIG)

    # A brand new model has no ledger id: the worker's candidate registration creates that row.
    add_model(document, "sad", {"version": 2, "reference_id": "fish-ref-2", "title": "새 모델"})
    mark_inactive(document, "sad", "fish-ref-1", "활성 상한 초과")

    result = await store.save(document, CONFIG)

    assert result["patched"] == ["model-1"]
    model_id, patch = ledger.patches[0]
    assert model_id == "model-1"
    assert patch == {"active": False, "notes": "활성 상한 초과", "reason": "활성 상한 초과"}


async def test_saving_twice_without_a_change_writes_nothing_the_second_time() -> None:
    ledger = a_ledger()
    store = LedgerRegistryStore(ledger, voice_id=VOICE_ID)
    document = await store.load(CONFIG)
    mark_inactive(document, "sad", "fish-ref-1", "활성 상한 초과")

    await store.save(document, CONFIG)
    await store.save(document, CONFIG)

    assert [model_id for model_id, _ in ledger.patches] == ["model-1"]


async def test_published_reference_ids_are_protected_from_pruning() -> None:
    ledger = a_ledger()
    ledger.voices = [
        {"id": VOICE_ID, "name": "테스트 성우", "published_version": 3},
        {"id": "unpublished", "name": "다른 성우", "published_version": None},
    ]
    ledger.detail[VOICE_ID]["published"] = {
        "emotions": [
            {"emotion": "sad", "provider_reference_id": "fish-ref-1"},
            {"emotion": "happy", "provider_reference_id": None},
        ]
    }
    store = LedgerRegistryStore(ledger, voice_id=VOICE_ID)

    assert await store.protected_reference_ids() == {"fish-ref-1"}
    assert "unpublished" not in ledger.lookups


async def test_without_a_ledger_every_call_says_so() -> None:
    store = MissingRegistry()

    for call in (store.load(CONFIG), store.save({}, CONFIG), store.protected_reference_ids()):
        with pytest.raises(RegistryUnavailable, match="DATABASE_URL"):
            await call
