"""Specs: emotion-reference, acceptance."""

from app.domain.voice import acceptance, emotion_reference

from .golden import Spec, named, positional, with_options

_ref = emotion_reference

FILES = {
    "voice-lab-lib/emotion-reference.json": {
        "functions": {
            "parseRavdessFilename": Spec(positional(_ref.parse_ravdess_filename)),
            "buildNeutralPairs": Spec(with_options(_ref.build_neutral_pairs, 1)),
            "buildRepetitionPairs": Spec(with_options(_ref.build_repetition_pairs, 1)),
            "repetitionNoiseFloor": Spec(positional(_ref.repetition_noise_floor)),
            "median": Spec(positional(_ref.median)),
            "quantile": Spec(positional(_ref.quantile)),
            "mad": Spec(positional(_ref.mad)),
            "signTestP": Spec(positional(_ref.sign_test_p)),
            "pairedDifferences": Spec(positional(_ref.paired_differences)),
            "summarizeBucket": Spec(positional(_ref.summarize_bucket)),
            "axesWithoutReference": Spec(positional(_ref.axes_without_reference)),
        },
        "constants": {
            name: getattr(_ref, name)
            for name in (
                "CORPUS_ADAPTERS",
                "REFERENCE_FEATURES",
                "AROUSAL_FEATURES",
                "AXIS_TO_CORPUS_EMOTION",
            )
        },
    },
    "voice-lab-lib/acceptance.json": {
        "functions": {
            "buildAcceptanceEvidence": Spec(named(acceptance.build_acceptance_evidence)),
            "envelopeBand": Spec(positional(acceptance.envelope_band)),
            "classifyAgainstBand": Spec(positional(acceptance.classify_against_band)),
            "matchingIntensityBands": Spec(positional(acceptance.matching_intensity_bands)),
        },
        "constants": {"EVIDENCE_SIGN_RATE_MARK": acceptance.EVIDENCE_SIGN_RATE_MARK},
    },
}
