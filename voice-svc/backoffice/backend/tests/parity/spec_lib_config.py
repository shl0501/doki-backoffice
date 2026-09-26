"""Specs: pipeline-config, ffmpeg-client, audio, run-record, registry, acceptance-collect,
fish-tts-lib, voice-models, voice-profiles."""

from datetime import datetime
from functools import partial
from typing import Any

from app.domain.voice import (
    acceptance_collect,
    audio,
    ffmpeg_args,
    pipeline_config,
    registry,
    run_record,
    runtime_utils,
    voice_models,
    voice_profiles,
)
from app.domain.voice._js import UNDEFINED

from .golden import PIPELINE_ROOT, Spec, fixed_clock, kwargs_of, positional, with_options

_clocked = {"clock": fixed_clock}

# 2026-09-26: ``calibration.language`` (one popular-voice search language) became
# ``calibration.language_by_voice_language`` (Voice language -> search language). The JS goldens
# carry the old key; translate it on the way in and back on the way out so every other check in
# these cases still runs. The two cases asserting the old "language is required" message are
# SUPERSEDED #7 (tests/parity/inventory.py).
_LEGACY_MAP_LANGUAGES = ("ko", "ja", "en")


def _legacy_calibration(call):
    """Rewrite in place (the goldens check that pass-through returns the very same object)."""

    def restore(config: Any, legacy: Any) -> None:
        cal = config.get("calibration") if isinstance(config, dict) else None
        if isinstance(cal, dict) and "language_by_voice_language" in cal:
            cal.pop("language_by_voice_language")
            cal["language"] = legacy

    def translated(args: list[Any]) -> Any:
        legacy: Any = UNDEFINED
        config = args[0] if args else UNDEFINED
        if isinstance(config, dict) and isinstance(config.get("calibration"), dict):
            cal = config["calibration"]
            if "language" in cal:
                legacy = cal.pop("language")
                cal["language_by_voice_language"] = dict.fromkeys(_LEGACY_MAP_LANGUAGES, legacy)
        try:
            result = call(args)
        finally:
            if legacy is not UNDEFINED:
                restore(config, legacy)
        if legacy is not UNDEFINED and result is not config:
            restore(result, legacy)
        return result

    return translated


def _plan(args: list[Any]) -> Any:
    return acceptance_collect.acceptance_plan(
        args[0], **kwargs_of(args[1]), root=str(PIPELINE_ROOT)
    )


def _run_id(args: list[Any]) -> str:
    return runtime_utils.format_run_id(*args, now=lambda: datetime(2001, 2, 3, 4, 5, 6, 789000))


FILES = {
    "voice-lab-lib/pipeline-config.json": {
        "functions": {
            "validatePipelineConfig": Spec(
                _legacy_calibration(positional(pipeline_config.validate_pipeline_config))
            ),
            "applyBaseOverride": Spec(
                _legacy_calibration(positional(pipeline_config.apply_base_override))
            ),
            "buildTtsRequest": Spec(with_options(pipeline_config.build_tts_request, 1)),
        },
        "constants": {"REFERENCE_ID_PATTERN": pipeline_config.REFERENCE_ID_PATTERN},
    },
    "voice-lab-lib/ffmpeg-client.json": {
        "functions": {
            "buildConcatArgs": Spec(positional(ffmpeg_args.build_concat_args)),
            "safeFileId": Spec(positional(ffmpeg_args.safe_file_id)),
        },
    },
    "voice-lab-lib-internal/audio.json": {
        "functions": {},
        "constants": {"LINE_GAP_SECONDS": audio.LINE_GAP_SECONDS},
    },
    "voice-lab-lib/run-record.json": {
        "functions": {
            "splitCallRecord": Spec(positional(run_record.split_call_record)),
            "markdownSummary": Spec(positional(run_record.markdown_summary)),
        },
        "constants": {"MANIFEST_CALL_FIELDS": run_record.MANIFEST_CALL_FIELDS},
    },
    "voice-lab-lib/registry.json": {
        "functions": {
            "voiceActorNameFor": Spec(positional(registry.voice_actor_name_for)),
            "setNameFor": Spec(positional(registry.set_name_for)),
            "nextVersion": Spec(positional(registry.next_version)),
            "activeModels": Spec(positional(registry.active_models)),
            "compositeScore": Spec(positional(registry.composite_score)),
            "pruneCandidates": Spec(with_options(registry.prune_candidates, 2)),
            "bestActive": Spec(positional(registry.best_active)),
            "addModel": Spec(positional(partial(registry.add_model, **_clocked))),
            "updateBattery": Spec(positional(partial(registry.update_battery, **_clocked))),
            "markInactive": Spec(positional(partial(registry.mark_inactive, **_clocked))),
        },
        "constants": {"MAX_ACTIVE_PER_EMOTION": registry.MAX_ACTIVE_PER_EMOTION},
    },
    "voice-lab-lib/acceptance-collect.json": {
        "functions": {
            "acceptancePlan": Spec(_plan, paths=True),
            "recordAcceptanceOnRegistry": Spec(
                positional(partial(acceptance_collect.record_acceptance_on_registry, **_clocked))
            ),
        },
    },
    "voice-lab-lib-internal/fish-tts-lib.json": {
        "functions": {
            "parseFlags": Spec(positional(runtime_utils.parse_flags)),
            "formatRunId": Spec(_run_id),
            "redactSecrets": Spec(positional(runtime_utils.redact_secrets)),
            "serializeError": Spec(positional(runtime_utils.serialize_error)),
            "roundMs": Spec(positional(runtime_utils.round_ms)),
            "sha256": Spec(positional(runtime_utils.sha256)),
        },
    },
    "voice-lab-lib-internal/voice-models.json": {
        "functions": {
            "toRegistryModel": Spec(positional(voice_models.to_registry_model)),
            "toRegistryDoc": Spec(positional(voice_models.to_registry_doc)),
            "toModelRows": Spec(positional(voice_models.to_model_rows)),
        },
    },
    "voice-lab-lib-internal/voice-profiles.json": {
        "functions": {
            "validateVoiceProfiles": Spec(positional(voice_profiles.validate_voice_profiles)),
        },
    },
}
