"""Specs: threshold, speaker-calibration, emotion-gate, emotion-map."""

from app.domain.voice import emotion_gate, emotion_map, speaker_calibration, thresholds

from .golden import Spec, named, positional, with_options


def _mulberry(args: dict) -> list[float]:
    random = thresholds.mulberry32(args["seed"])
    return [random() for _ in range(args["count"])]


FILES = {
    "voice-lab-lib/threshold.json": {
        "functions": {
            "operationalThreshold": Spec(with_options(thresholds.operational_threshold, 1)),
            "reanchorThreshold": Spec(named(thresholds.reanchor_threshold)),
            "mulberry32": Spec(_mulberry),
        },
    },
    "voice-lab-lib/speaker-calibration.json": {
        "functions": {
            "buildCalibrationPairs": Spec(named(speaker_calibration.build_calibration_pairs)),
            "validateCalibrationArtifact": Spec(
                positional(speaker_calibration.validate_calibration_artifact)
            ),
            "calibrationStateFromArtifact": Spec(
                with_options(speaker_calibration.calibration_state_from_artifact, 1)
            ),
        },
        "constants": {
            "CALIBRATION_EMBEDDING_MODEL": speaker_calibration.CALIBRATION_EMBEDDING_MODEL,
            "CALIBRATION_ARTIFACT_VERSION": speaker_calibration.CALIBRATION_ARTIFACT_VERSION,
        },
    },
    "voice-lab-lib/emotion-gate.json": {
        "functions": {
            "judgeEmotion": Spec(positional(emotion_gate.judge_emotion)),
            "clipPasses": Spec(named(emotion_gate.clip_passes)),
            "shouldAbandonAxis": Spec(with_options(emotion_gate.should_abandon_axis, 1)),
        },
        "constants": {
            name: getattr(emotion_gate, name)
            for name in (
                "AROUSAL_CUES",
                "THRESHOLDS_ARE_PROVISIONAL",
                "REQUIRED_AGREEMENT",
                "AXIS_GATE_MODE",
                "AXIS_AROUSAL",
            )
        },
    },
    "voice-lab-lib/emotion-map.json": {
        "functions": {
            "cuesForAttempt": Spec(positional(emotion_map.cues_for_attempt)),
            "samplingForAttempt": Spec(positional(emotion_map.sampling_for_attempt)),
            "annotate": Spec(positional(emotion_map.annotate)),
        },
        "constants": {
            name: getattr(emotion_map, name)
            for name in ("EMOTIONS", "EMOTION_IDS", "LAB_CUES", "RETRY_LADDER")
        },
    },
}
