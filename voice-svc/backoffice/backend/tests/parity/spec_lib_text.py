"""Specs: script-lint, prosody-client, script-generation, classification."""

from typing import Any

from app.domain.voice import classification, prosody_rules, script_generation, script_lint

from .golden import Spec, kwargs_of, positional, with_options


def _lint_assets(args: list[Any]) -> Any:
    options = args[1] if len(args) > 1 else None
    return script_lint.lint_emotion_loop_assets(**kwargs_of(args[0]), **kwargs_of(options))


FILES = {
    "voice-lab-lib/script-lint.json": {
        "functions": {
            "plainText": Spec(positional(script_lint.plain_text)),
            "speechCharCount": Spec(positional(script_lint.speech_char_count)),
            "estimateSeconds": Spec(positional(script_lint.estimate_seconds)),
            "extractCueTags": Spec(positional(script_lint.extract_cue_tags)),
            "normalizeForCompare": Spec(positional(script_lint.normalize_for_compare)),
            "commonPrefixChars": Spec(positional(script_lint.common_prefix_chars)),
            "bigramDice": Spec(positional(script_lint.bigram_dice)),
            "lintEmotionLoopAssets": Spec(_lint_assets),
            "lintAcceptanceScript": Spec(with_options(script_lint.lint_acceptance_script, 1)),
        },
        "constants": {
            name: getattr(script_lint, name)
            for name in ("SEC_PER_CHAR", "MARGINAL_CHARS", "LINT_RULES")
        },
    },
    "voice-lab-lib/prosody-client.json": {
        "functions": {
            "expectationForText": Spec(positional(prosody_rules.expectation_for_text)),
            "judgeContour": Spec(positional(prosody_rules.judge_contour)),
        },
        "constants": {
            "HARD_RISE_ST": prosody_rules.HARD_RISE_ST,
            "JUDGED_EXPECTATIONS": prosody_rules.JUDGED_EXPECTATIONS,
        },
    },
    "voice-lab-lib/script-generation.json": {
        "functions": {
            "buildScriptGenerationRequest": Spec(
                positional(script_generation.build_script_generation_request)
            ),
            "validateGeneratedScript": Spec(
                positional(script_generation.validate_generated_script)
            ),
        },
        "constants": {
            "SCRIPT_EMOTION_TARGETS": script_generation.SCRIPT_EMOTION_TARGETS,
            "DEFAULT_SCRIPT_BRIEF": script_generation.DEFAULT_SCRIPT_BRIEF,
        },
    },
    "voice-lab-lib-internal/classification.json": {
        "functions": {
            name: Spec(positional(getattr(classification, attr)))
            for name, attr in (
                ("splitScriptIntoLines", "split_script_into_lines"),
                ("buildClassifierPrompt", "build_classifier_prompt"),
                ("buildClassificationRequest", "build_classification_request"),
                ("formatAnnotatedLine", "format_annotated_line"),
                ("validateClassification", "validate_classification"),
                ("validateProvidedClassification", "validate_provided_classification"),
                ("buildLastLineRequest", "build_last_line_request"),
            )
        },
        "constants": {"EMOTION_ALLOWLIST": classification.EMOTION_ALLOWLIST},
    },
}
