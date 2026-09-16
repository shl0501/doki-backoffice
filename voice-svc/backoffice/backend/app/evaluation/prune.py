"""``prune-registry`` — the per-emotion active-model cap, read-only unless ``--apply``.

Port of ``voice-lab/tools/prune-registry.mjs``. The pruning arithmetic is already in
:mod:`app.domain.voice.registry`; this is the listing and the apply step.

One correction to the JS: its help text said ``--apply`` marked candidates inactive "로컬만"
(locally only). That comment was stale — ``saveRegistry`` PATCHed the backoffice ledger over
HTTP, and this port does the same through
:class:`~app.generation.registry_store.LedgerRegistryStore`, so ``active: false`` (with the
reason) lands on ``voice_emotion_models``. Fish still holds the remote model; deleting it stays
a human decision, which is what the second list is for.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, TextIO

from app.domain.voice._js import to_fixed
from app.domain.voice.emotion_map import EMOTION_IDS
from app.domain.voice.registry import (
    MAX_ACTIVE_PER_EMOTION,
    active_models,
    composite_score,
    mark_inactive,
    prune_candidates,
)

PRUNE_REASON = f"활성 상한 {MAX_ACTIVE_PER_EMOTION} 초과 — prune-registry로 비활성"
READ_ONLY_NOTE = "\n(읽기 전용 — 비활성 표시하려면 --apply. 되돌릴 수 있다.)"
REMOTE_NOTE = "원격(Fish 계정) 모델은 그대로다 — 지울지는 위 목록을 보고 사람이 정한다."
NOTHING_TO_PRUNE = "\n정리할 초과분 없음."


@dataclass
class PruneDeps:
    registry: Any = None
    config: Mapping[str, Any] = field(default_factory=dict)
    label: str = ""
    out: TextIO | None = None

    def say(self, message: Any) -> None:
        if self.out is not None:
            print(message, file=self.out, flush=True)


async def prune_registry(*, deps: PruneDeps, apply: bool = False) -> dict[str, Any]:
    registry = await deps.registry.load(deps.config)
    protected = await deps.registry.protected_reference_ids()

    deps.say(f"레지스트리: {deps.label} (원장)")
    deps.say(
        f"활성 상한: 감정당 {MAX_ACTIVE_PER_EMOTION} · "
        f"보호(발행본이 쓰는 중): {len(protected)}개\n"
    )

    to_deactivate: list[dict[str, Any]] = []
    remote_cleanup: list[dict[str, Any]] = []
    for emotion_id in EMOTION_IDS:
        entries = registry["emotions"].get(emotion_id) or []
        if not entries:
            continue
        active = sorted(active_models(registry, emotion_id), key=composite_score, reverse=True)
        candidates = [
            model
            for model in prune_candidates(registry, emotion_id)
            if model.get("reference_id") not in protected
        ]
        to_deactivate += [{"emotion_id": emotion_id, "model": model} for model in candidates]

        deps.say(f"── {emotion_id} · 활성 {len(active)}/{MAX_ACTIVE_PER_EMOTION}")
        for model in active:
            tags = " · ".join(
                tag
                for tag in (
                    "보호" if model.get("reference_id") in protected else None,
                    "정리 후보" if any(model is entry for entry in candidates) else None,
                    "battery" if model.get("battery") else None,
                    ("stress✓" if (model.get("stress") or {}).get("passed") else "stress✗")
                    if model.get("stress")
                    else None,
                )
                if tag
            )
            version = str(model.get("version"))
            deps.say(
                f"   v{version:<2} {model.get('reference_id')}  "
                f"점수 {to_fixed(composite_score(model), 4)}" + (f"  [{tags}]" if tags else "")
            )
        remote_cleanup += [
            {"emotion_id": emotion_id, "model": model}
            for model in entries
            if not model.get("active")
        ]

    if remote_cleanup:
        deps.say(
            f"\n── 비활성 모델 {len(remote_cleanup)}개 — Fish 계정에 남아 있을 수 있다 "
            "(원격 삭제는 사람이)"
        )
        for item in remote_cleanup:
            model = item["model"]
            deps.say(
                f"   {item['emotion_id']} v{model.get('version')} {model.get('reference_id')}  "
                f"({model.get('deleted_at') or '?'})"
            )

    if not to_deactivate:
        deps.say(NOTHING_TO_PRUNE)
        return {"candidates": [], "applied": False, "protected": len(protected)}

    deps.say(f"\n정리 후보 {len(to_deactivate)}개 (상한 초과 · compositeScore 최저 순):")
    for item in to_deactivate:
        model = item["model"]
        deps.say(
            f"   {item['emotion_id']} v{model.get('version')} {model.get('reference_id')}  "
            f"점수 {to_fixed(composite_score(model), 4)}"
        )

    if not apply:
        deps.say(READ_ONLY_NOTE)
        return {"candidates": to_deactivate, "applied": False, "protected": len(protected)}

    for item in to_deactivate:
        mark_inactive(registry, item["emotion_id"], item["model"]["reference_id"], PRUNE_REASON)
    saved = await deps.registry.save(registry, deps.config)
    deps.say(f"\n{len(to_deactivate)}개 비활성 표시 완료 → {deps.label} (원장)")
    deps.say(REMOTE_NOTE)
    return {
        "candidates": to_deactivate,
        "applied": True,
        "protected": len(protected),
        "patched": (saved or {}).get("patched", []),
    }
