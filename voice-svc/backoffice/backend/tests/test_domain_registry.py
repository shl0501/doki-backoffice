"""Registry store change detection, replayed from the (not directly portable) store goldens."""

import copy
import json
from typing import Any

from app.domain.voice.registry import add_model, mark_inactive, registry_patches, update_battery
from app.domain.voice.voice_models import to_registry_doc
from tests.parity.golden import load


def _now() -> str:
    return "<NOW>"


def _store_case(index: int) -> dict[str, Any]:
    return load("voice-lab-lib/registry.json")["functions"]["createRunCatalogRegistryStore"][
        "cases"
    ][index]


def _golden_patches(case: dict[str, Any]) -> list[tuple[Any, Any]]:
    return [
        (call["args"][0], call["args"][1])
        for call in case["output"]["calls"]
        if call["method"] == "updateEmotionModel"
    ]


def test_load_mutate_save_patches_only_changed_models_with_ids() -> None:
    case = _store_case(0)
    models = case["input"]["api"]["voice"]["emotion_models"]
    registry = to_registry_doc([{**m, "reference_id": m["provider_reference_id"]} for m in models])
    assert json.loads(json.dumps(registry)) == case["output"]["loaded"]
    snapshot = copy.deepcopy(registry)

    mark_inactive(registry, "sad", "ref-1", "상한 초과", clock=_now)
    update_battery(
        registry,
        "sad",
        "ref-2",
        {"speaker_mean": 0.8, "judged": 10, "prosody_violations": 1},
        clock=_now,
    )
    add_model(
        registry,
        "sad",
        {"version": 3, "reference_id": "ref-new", "title": "t3", "gate": {"mean": 0.99}},
        clock=_now,
    )

    patches = registry_patches(snapshot, registry)
    assert [model_id for model_id, _ in patches] == case["output"]["saved_patched"]
    assert patches == _golden_patches(case)
    assert registry_patches(copy.deepcopy(registry), registry) == case["output"]["again_patched"]


def test_reactivation_patches_active_without_reason() -> None:
    case = _store_case(3)
    snapshot = {
        "version": 1,
        "emotions": {
            "sad": [
                {"id": "m-1", "reference_id": "r1", "active": False, "notes": "old"},
                {"id": "m-2", "reference_id": "r2", "active": True, "notes": None},
            ]
        },
    }
    registry = copy.deepcopy(snapshot)
    registry["emotions"]["sad"][0]["active"] = True
    registry["emotions"]["sad"][1]["notes"] = "new"
    mark_inactive(registry, "sad", "r2", "reason one", clock=_now)
    patches = registry_patches(snapshot, registry)
    assert [model_id for model_id, _ in patches] == case["output"]["patched"]
    assert patches == _golden_patches(case)
