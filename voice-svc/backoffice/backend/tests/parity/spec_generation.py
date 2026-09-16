"""Specs: clip-review, promotion, rebuild, run-state, workspace, stages."""

import ntpath
from functools import partial
from typing import Any

from app.domain.voice import clip_review, promotion, rebuild, run_state, stage_helpers

from .golden import (
    PIPELINE_ROOT,
    JsError,
    Spec,
    _Ctx,
    compare,
    denormalize_path,
    fixed_clock,
    positional,
    with_options,
)

_apply_decisions = with_options(partial(clip_review.apply_clip_decisions, clock=fixed_clock), 2)
# `{sad: undefined}` must still enumerate as an axis (Object.entries keeps undefined members).
_apply_decisions.keep_undefined = True  # type: ignore[attr-defined]


def _remap(args: list[Any]) -> str:
    # Captured on win32 (ntpath). A missing second argument was the JS PIPELINE_ROOT default.
    root = args[1] if len(args) > 1 else str(PIPELINE_ROOT)
    return run_state.remap_legacy_config_path(args[0], root, pathmod=ntpath)


def _resolve_config(args: dict[str, Any]) -> dict[str, Any]:
    calls: list[str] = []
    fake = args.get("load_state")

    def load_state(run_id: str) -> Any:
        calls.append(run_id)
        if fake is None:
            raise AssertionError("the default loadState must not be reached")
        if "throws" in fake:
            raise JsError({"name": "Error", "message": fake["throws"]})
        return fake["returns"]

    options = {
        k: denormalize_path(v) if isinstance(v, str) else v for k, v in args["options"].items()
    }
    default = options.get(
        "defaultPath",
        ntpath.join(str(PIPELINE_ROOT), "generation", "config", "pipeline-config.1ai.json"),
    )
    path = run_state.resolve_config_path(
        args["flags"],
        load_state=load_state,
        default_path=default,
        config_root=options.get("configRoot", str(PIPELINE_ROOT)),
        cwd=options.get("cwd"),
        pathmod=ntpath,
    )
    return {"path": path, "load_state_calls": calls}


def _budget_error_check(case: dict[str, Any], result: Any, exc: BaseException | None) -> list[str]:
    if exc is not None:
        return [f"unexpected {exc!r}"]
    actual = {
        "name": result.name,
        "message": result.message,
        "kind": result.kind,
        "is_error": isinstance(result, Exception),
    }
    return compare(case["output"], actual, "output", _Ctx(None, lambda s: s))


_root = str(PIPELINE_ROOT)

FILES = {
    "voice-lab-generation/clip-review.json": {
        "functions": {
            "undecidedClipIds": Spec(positional(clip_review.undecided_clip_ids)),
            "usableClips": Spec(positional(clip_review.usable_clips)),
            "effectiveTargetClips": Spec(positional(clip_review.effective_target_clips)),
            "needsReview": Spec(positional(clip_review.needs_review)),
            "applyClipDecisions": Spec(_apply_decisions),
        },
    },
    "voice-lab-generation/promotion.json": {
        "functions": {
            "promotionMode": Spec(positional(promotion.promotion_mode)),
            "applyPromotion": Spec(
                with_options(partial(promotion.apply_promotion, clock=fixed_clock), 1)
            ),
            "completePromotion": Spec(positional(promotion.complete_promotion)),
            "promotionBlocksAxis": Spec(positional(promotion.promotion_blocks_axis)),
        },
    },
    "voice-lab-generation/rebuild.json": {
        "functions": {
            "emotionStageDir": Spec(positional(rebuild.emotion_stage_dir), paths=True),
            "emotionClipId": Spec(positional(rebuild.emotion_clip_id)),
            "archiveEmotionRecord": Spec(
                positional(partial(rebuild.archive_emotion_record, clock=fixed_clock))
            ),
            "prepareReclone": Spec(with_options(rebuild.prepare_reclone, 1)),
        },
    },
    "voice-lab-generation/run-state.json": {
        "functions": {
            "createState": Spec(
                positional(partial(run_state.create_state, clock=fixed_clock)), paths=True
            ),
            "statePath": Spec(lambda args: run_state.state_path(args[0], root=_root), paths=True),
            "runDir": Spec(lambda args: run_state.run_dir(args[0], root=_root), paths=True),
            "remapLegacyConfigPath": Spec(_remap, paths=True),
            "resolveConfigPath": Spec(_resolve_config, paths=True),
            "consumeBudget": Spec(positional(run_state.consume_budget)),
            "BudgetExceededError": Spec(
                lambda args: run_state.BudgetExceededError(*args["args"]), check=_budget_error_check
            ),
        },
        "constants": {"STAGES": run_state.STAGES},
    },
    "voice-lab-generation/workspace.json": {
        "functions": {"workDirectory": Spec(positional(stage_helpers.work_directory), paths=True)},
    },
    "voice-lab-generation/stages.json": {
        "functions": {
            "validateEmotionVoices": Spec(positional(stage_helpers.validate_emotion_voices)),
            "cloneTitle": Spec(positional(stage_helpers.clone_title)),
            "totalSeconds": Spec(positional(stage_helpers.total_seconds)),
        },
    },
}
