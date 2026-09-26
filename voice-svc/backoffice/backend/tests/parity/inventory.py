"""Classification of every golden case: runnable, superseded, not portable, or deferred.

Run ``uv run python -m tests.parity.inventory`` for the per-file count table.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .golden import FIXTURES, Spec, load

# Spec modules (tests/parity/spec_*.py). Each exports FILES = {rel: {"functions", "constants"}}.
SPEC_MODULES = sorted(path.stem for path in Path(__file__).parent.glob("spec_*.py"))

# Whole fixture files owned by other tasks.
DEFERRED_FILES: dict[str, str] = {}
DEFERRED_DIRS: dict[str, str] = {}

# Whole fixture directories replayed by a test module outside this harness, entry for entry.
COVERED_DIRS: dict[str, str] = {
    "dry-run": (
        "tests/parity/test_parity_dry_run.py parametrizes index.json's 5 runs and compares "
        "app.cli.main([\"pipeline\", ...]) stdout with each golden byte for byte"
    ),
}

# Whole fixture files replayed by a test module outside this harness, case for case.
COVERED_FILES: dict[str, str] = {
    "backoffice-backend/voice-seed.json": (
        "tests/test_voice_seed.py parametrizes both functions over this file's cases "
        "(validateVoiceSeed 39, seedPublishPayload 4) against app/domain/voice/seed.py"
    ),
}

# Golden constants that document an input from outside the ported module.
EXTERNAL_CONSTANTS: dict[tuple[str, str], str] = {
    ("voice-lab-lib/script-lint.json", "EXTERNAL_EMOTION_LEXICON"): (
        "EMOTION_LEXICON of the research module evaluation/analysis/axis-validation.mjs; "
        "only embedded in lintAcceptanceScript inputs"
    ),
    ("voice-lab-lib/emotion-gate.json", "AXIS_GATE_MODE"): (
        "2026-09-26 operator decision: every axis observe while the gate thresholds are re-derived "
        "from listened clips; the golden keeps the 2026-08-12 enforce modes"
    ),
}

# (rel, function) or (rel, function, case name) -> reason.
NOT_PORTABLE: dict[tuple[str, ...], str] = {}

# (rel, function) or (rel, function, case name) -> the test that replays it outside this harness.
# Used for goldens whose *inputs* are narrative ("steps": ["markInactive(sad, ref-1, …)"]), which
# the generic runner cannot drive: the replay performs the steps and compares the emitted calls.
_REGISTRY_STORE = (
    "tests/parity/test_parity_stores.py drives app.generation.registry_store.LedgerRegistryStore "
    "with a recording ledger and compares the emitted repository calls "
    "(listVoices/voice/updateEmotionModel) with this case"
)
_BATCH_STORE = (
    "tests/parity/test_parity_stores.py drives app.services.run_recorder.RunRecorder with a "
    "recording runs repository and compares the emitted calls "
    "(saveRun/saveRunCall/uploadCallAudio/saveBlindMappings) with this case"
)

COVERED_CASES: dict[tuple[str, ...], str] = {
    ("voice-lab-lib/registry.json", "createRunCatalogRegistryStore"): _REGISTRY_STORE,
    ("voice-lab-lib/registry.json", "protectedReferenceIds"): _REGISTRY_STORE,
    ("voice-lab-lib/batch-run-store.json", "saveManifest"): _BATCH_STORE,
    ("voice-lab-lib/batch-run-store.json", "sealBlind"): _BATCH_STORE,
}

# (rel, function, case name) -> (intentional change, test asserting the new behaviour).
SUPERSEDED: dict[tuple[str, str, str], tuple[str, str]] = {
    (
        "voice-lab-generation/clip-review.json",
        "applyClipDecisions",
        "PARTIAL APPLY: valid axis mutated before later unknown axis throws; state.review kept",
    ): (
        "#1 applyClipDecisions validates every axis before applying: no partial writes",
        "tests/test_domain_clip_review.py::test_unknown_later_axis_leaves_state_untouched",
    ),
    ("voice-lab-runner/runner-lib.json", "buildPipelineArgs", "job null -> --run-id=undefined"): (
        "#2 buildPipelineArgs raises when a new run has no run id (was --run-id=undefined)",
        "tests/test_domain_runner_decisions.py::test_new_run_without_run_id_raises",
    ),
    (
        "voice-lab-evaluation/ab-tts.json",
        "createTtsCaller.prepare",
        "recipe and profile without prosody -> prosody {}",
    ): (
        "#3 one recipe merge for A/B and audition; an empty prosody is omitted (A/B sent {})",
        "tests/test_domain_recipe.py::test_ab_prepare_omits_empty_prosody",
    ),
    (
        "backoffice-backend/voice-publisher.json",
        "createVoicePublisher.retry",
        "retry: unknown remote publication_status -> inner 502 swallowed into retryable + 502 "
        "'닿지 못했습니다'",
    ): (
        "#4 an unknown remote publication_status is named in the error and in last_error, "
        "instead of being swallowed into the generic 'could not reach the product API' 502 "
        "(the publication still stays pending)",
        "tests/test_services_voice_publisher.py"
        "::test_an_unknown_remote_status_is_named_not_swallowed",
    ),
    (
        "backoffice-backend/voice-publisher.json",
        "createVoicePublisher",
        "constructor requires ledger and voiceSvc",
    ): (
        "#5 the factory became a class: the guard raises ValueError naming the Python "
        "collaborators ('VoicePublisher requires ledger and voice_svc')",
        "tests/test_services_voice_publisher.py::test_both_collaborators_are_required",
    ),
    (
        "backoffice-backend/voice-audition.json",
        "createVoiceAudition",
        "constructor requires ledger and voiceSvc",
    ): (
        "#5 the factory became a class: the guard raises ValueError naming the Python "
        "collaborators ('VoiceAudition requires ledger and voice_svc')",
        "tests/test_services_voice_audition.py::test_both_collaborators_are_required",
    ),
    (
        "voice-lab-lib/pipeline-config.json",
        "validatePipelineConfig",
        "1ai with calibration.language = deleted",
    ): (
        "#7 calibration.language (one search language) became calibration."
        "language_by_voice_language (Voice language -> popular-voice search language, ko->ja "
        "ja->ja en->en, 2026-09-26); a missing map is named as such",
        "tests/test_domain_pipeline_config.py::test_calibration_language_map_is_required",
    ),
    (
        "voice-lab-lib/pipeline-config.json",
        "validatePipelineConfig",
        '1ai with calibration.language = ""',
    ): (
        "#7 (same change) an empty search language fails the language-tag check of the map",
        "tests/test_domain_pipeline_config.py"
        "::test_calibration_language_map_values_are_language_tags",
    ),
    (
        "voice-lab-lib/batch-run-store.json",
        "createBatchRunStore",
        "static fields and no-op writers",
    ): (
        "#6 the store's engine is the repository, not HTTP: 'http' became 'pg', and the two "
        "no-op writers (writeEvaluationCsv/writeSummary) are not ported at all — the Blind "
        "screen collects scores through POST /runs/:id/evaluation",
        "tests/parity/test_parity_stores.py::test_the_store_engine_is_the_repository_not_http",
    ),
}


@dataclass
class CaseRef:
    rel: str
    function: str
    index: int
    name: str

    @property
    def id(self) -> str:
        return f"{self.rel}::{self.function}::{self.index}"


@dataclass
class Report:
    runnable: list[CaseRef] = field(default_factory=list)
    superseded: list[CaseRef] = field(default_factory=list)
    not_portable: list[tuple[CaseRef, str]] = field(default_factory=list)
    deferred: dict[str, tuple[int, str]] = field(default_factory=dict)
    covered: dict[str, tuple[int, str]] = field(default_factory=dict)
    unclassified: list[CaseRef] = field(default_factory=list)
    dangling: list[tuple[str, ...]] = field(default_factory=list)
    per_file: dict[str, dict[str, int]] = field(default_factory=dict)


def spec_files() -> dict[str, dict[str, Any]]:
    """Every spec module merged. Two modules may cover one fixture file (the pure functions and
    the Task 4b client calls live apart), but never the same function twice."""

    files: dict[str, dict[str, Any]] = {}
    for module_name in SPEC_MODULES:
        module = importlib.import_module(f"{__package__}.{module_name}")
        for rel, sections in module.FILES.items():
            target = files.setdefault(rel, {})
            for section, entries in sections.items():
                merged = target.setdefault(section, {})
                clashes = sorted(set(merged) & set(entries))
                if clashes:
                    raise ValueError(f"{rel}: {section} defined twice in specs: {clashes}")
                merged.update(entries)
    return files


def spec_for(rel: str, function: str) -> Spec:
    return spec_files()[rel]["functions"][function]


def fixture_files() -> list[str]:
    return sorted(
        path.relative_to(FIXTURES).as_posix()
        for path in FIXTURES.rglob("*.json")
        if path.relative_to(FIXTURES).parts[0] not in DEFERRED_DIRS | COVERED_DIRS
    )


def _directory_entries(directory: str) -> int:
    index = load(f"{directory}/index.json")
    entries = index.get("runs", index.get("entries", index))
    return len(entries) if isinstance(entries, list | dict) else 1


def collect() -> Report:
    report = Report()
    specs = spec_files()
    seen: set[tuple[str, ...]] = set()
    for directory, reason in DEFERRED_DIRS.items():
        report.deferred[directory + "/"] = (_directory_entries(directory), reason)
    for directory, reason in COVERED_DIRS.items():
        report.covered[directory + "/"] = (_directory_entries(directory), reason)
    for rel in fixture_files():
        data = load(rel)
        counts = report.per_file.setdefault(
            rel,
            {
                "total": 0,
                "runnable": 0,
                "superseded": 0,
                "not_portable": 0,
                "covered": 0,
                "deferred": 0,
            },
        )
        for function, body in data["functions"].items():
            for index, case in enumerate(body.get("cases", [])):
                ref = CaseRef(rel, function, index, case["name"])
                counts["total"] += 1
                if rel in DEFERRED_FILES:
                    counts["deferred"] += 1
                    continue
                if rel in COVERED_FILES:
                    counts["covered"] += 1
                    continue
                case_key = (rel, function, case["name"])
                if case_key in SUPERSEDED:
                    seen.add(case_key)
                    report.superseded.append(ref)
                    counts["superseded"] += 1
                elif case_key in NOT_PORTABLE or (rel, function) in NOT_PORTABLE:
                    key = case_key if case_key in NOT_PORTABLE else (rel, function)
                    seen.add(key)
                    report.not_portable.append((ref, NOT_PORTABLE[key]))
                    counts["not_portable"] += 1
                elif case_key in COVERED_CASES or (rel, function) in COVERED_CASES:
                    key = case_key if case_key in COVERED_CASES else (rel, function)
                    seen.add(key)
                    name = f"{rel}::{function}"
                    count, _reason = report.covered.get(name, (0, ""))
                    report.covered[name] = (count + 1, COVERED_CASES[key])
                    counts["covered"] += 1
                elif function in specs.get(rel, {}).get("functions", {}):
                    report.runnable.append(ref)
                    counts["runnable"] += 1
                else:
                    report.unclassified.append(ref)
        if rel in DEFERRED_FILES:
            report.deferred[rel] = (counts["deferred"], DEFERRED_FILES[rel])
        if rel in COVERED_FILES:
            report.covered[rel] = (counts["covered"], COVERED_FILES[rel])
    report.dangling = [
        key for key in [*SUPERSEDED, *NOT_PORTABLE, *COVERED_CASES] if key not in seen
    ]
    return report


def main() -> None:
    report = collect()
    columns = ("total", "runnable", "superseded", "not_portable", "covered", "deferred")
    print(
        f"{'fixture':52} {'total':>5} {'pass':>5} {'supd':>5} {'n/p':>5} {'cov':>5} {'defer':>5}"
    )
    totals = dict.fromkeys(columns, 0)
    for rel, counts in report.per_file.items():
        print(f"{rel:52} " + " ".join(f"{counts[key]:5}" for key in columns))
        for key in totals:
            totals[key] += counts[key]
    print(f"{'TOTAL':52} " + " ".join(f"{totals[key]:5}" for key in columns))
    for name, (count, reason) in report.covered.items():
        unit = "entries" if name.endswith("/") else "cases"
        print(f"covered elsewhere {name}: {count} {unit} -> {reason}")
    for name, (count, reason) in report.deferred.items():
        if name.endswith("/"):
            print(f"deferred directory {name}: {count} entries -> {reason}")
    print(f"unclassified: {len(report.unclassified)}  dangling keys: {len(report.dangling)}")


if __name__ == "__main__":
    main()
