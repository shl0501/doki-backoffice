"""``prune-registry``: the listing, and that ``--apply`` reaches the ledger."""

import io
from typing import Any

from app.domain.voice.registry import MAX_ACTIVE_PER_EMOTION
from app.evaluation.prune import PRUNE_REASON, PruneDeps, prune_registry
from app.generation.registry_store import LedgerRegistryStore
from tests.evaluation_fakes import FakeLedger, FakeRegistryStore


def _model(index: int, *, score: float, active: bool = True, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"model-{index}",
        "reference_id": f"reference-{index}",
        "version": index,
        "active": active,
        "gate": {"mean": score},
        **extra,
    }


def _registry(count: int) -> dict[str, Any]:
    return {"emotions": {"sad": [_model(i, score=0.9 - i / 100) for i in range(1, count + 1)]}}


def _deps(registry: Any, protected: Any = ()) -> tuple[PruneDeps, FakeRegistryStore, io.StringIO]:
    store = FakeRegistryStore(registry, protected)
    out = io.StringIO()
    return PruneDeps(registry=store, config={}, label="1-ai", out=out), store, out


async def test_within_the_cap_nothing_is_a_candidate() -> None:
    deps, store, out = _deps(_registry(MAX_ACTIVE_PER_EMOTION))

    result = await prune_registry(deps=deps)

    assert result["candidates"] == []
    assert result["applied"] is False
    assert "정리할 초과분 없음" in out.getvalue()
    assert store.saved == []


async def test_over_the_cap_the_lowest_scores_are_listed_but_not_written() -> None:
    deps, store, out = _deps(_registry(MAX_ACTIVE_PER_EMOTION + 2))

    result = await prune_registry(deps=deps)

    assert len(result["candidates"]) == 2
    assert result["applied"] is False
    assert store.saved == []
    assert "읽기 전용" in out.getvalue()


async def test_a_published_reference_is_protected_from_pruning() -> None:
    registry = _registry(MAX_ACTIVE_PER_EMOTION + 1)
    lowest = registry["emotions"]["sad"][-1]
    deps, _store, out = _deps(registry, protected=[lowest["reference_id"]])

    result = await prune_registry(deps=deps)

    assert result["candidates"] == []
    assert "보호" in out.getvalue()


async def test_apply_marks_the_candidates_inactive_with_a_reason() -> None:
    registry = _registry(MAX_ACTIVE_PER_EMOTION + 1)
    deps, store, _out = _deps(registry)

    result = await prune_registry(deps=deps, apply=True)

    assert result["applied"] is True
    inactive = [model for model in registry["emotions"]["sad"] if not model["active"]]
    assert len(inactive) == 1
    assert inactive[0]["notes"].endswith(PRUNE_REASON)
    assert inactive[0]["deleted_at"]
    assert store.saved == [registry]


async def test_apply_reaches_the_ledger_through_the_registry_store() -> None:
    # The JS help said "로컬만" (local only); saveRegistry always PATCHed the ledger.
    ledger = FakeLedger()
    ledger.emotion_models = [
        {
            "id": f"model-{index}",
            "provider_reference_id": f"reference-{index}",
            "emotion": "sad",
            "version": index,
            "active": True,
            "review_status": "approved",
        }
        for index in range(1, MAX_ACTIVE_PER_EMOTION + 2)
    ]
    store = LedgerRegistryStore(ledger, voice_id="61a12029-bc92-4753-97b5-1eb3c71b962c")

    await prune_registry(
        deps=PruneDeps(registry=store, config={}, label="1-ai", out=io.StringIO()), apply=True
    )

    assert len(ledger.patches) == 1
    _model_id, patch = ledger.patches[0]
    assert patch["active"] is False
    assert patch["reason"] == PRUNE_REASON
