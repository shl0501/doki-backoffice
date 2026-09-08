"""Task W2/W3 — `--writer-register` CLI knob on the three run-*-live commands.

Mirrors `tests/test_assessor_vocabulary_cli.py`'s shape (same repo precedent for a
`SplitPromptCompiler` ctor knob exposed through a CLI flag). Writer register's axis
is *asymmetric*, not symmetric like assessor vocabulary: only the r5/modular compile
path ever reads `SplitPromptCompiler`'s `writer_register` kwarg (see
`domain/prompting/split.py::_compile_modular_dialogue`/`_compile_modular_final_dialogue`)
because Task W1 deliberately left the legacy (non-r5) dialogue/final compile
branches and `render_author_frame` untouched — there is no v2 writer body for the
baseline arm to compile at all. So unlike `--assessor-vocabulary` (which has a
genuine baseline+v3 legacy body, Tasks 3-4), `--writer-register v2` is valid on the
candidate arm only; `--arm baseline` (or the flag's own default) + `--writer-register
v2` is rejected outright (Task W3 requirement 4) rather than silently compiling a v1
body while claiming v2.

What these tests protect: the "Task 7 lesson" this task was briefed to avoid
repeating — dry-run display and `--execute` construction reading the flag through
two different, potentially-diverging code paths. `_resolve_writer_register` is the
single function both `_chapter_arm_summary` (display) and every `_run_*_live`
(execution) call — including the reject decision, so a mismatched arm/register pair
fails identically (and just as loudly) from dry-run alone, before `--execute` and
before any credential is touched.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from relationship_quest_eval import cli
from relationship_quest_eval.cli import (
    _chapter_arm_summary,
    _resolve_writer_register,
    main,
)
from relationship_quest_eval.observability.langfuse_modular_prompt import (
    LangfuseModularPromptGateway,
)
from relationship_quest_eval.observability.langfuse_split_prompt import (
    SplitPromptKind,
)
from relationship_quest_eval.paths import repo_root

# chapter_id -> current repository DIALOGUE/FINAL_DIALOGUE versions for writer
# register v1 and v2. The pointer-current bundles own these version names.
_CHAPTER_WRITER_VERSIONS: dict[str, tuple[str, str, str, str]] = {
    "FIRST_MEETING_CAFE": (
        "first-meeting-dialogue-writer-r5-v5",
        "first-meeting-final-dialogue-writer-r5-v4",
        "first-meeting-dialogue-writer-r5-v5",
        "first-meeting-final-dialogue-writer-r5-v4",
    ),
    "FIRST_DATE_MUSICAL": (
        "first-date-dialogue-writer-r5-v4",
        "first-date-final-dialogue-writer-r5-v3",
        "first-date-dialogue-writer-r5-v4",
        "first-date-final-dialogue-writer-r5-v3",
    ),
    "SOME_DATE_YAJANG": (
        "some-date-dialogue-writer-r5-v4",
        "some-date-final-dialogue-writer-r5-v3",
        "some-date-dialogue-writer-r5-v4",
        "some-date-final-dialogue-writer-r5-v3",
    ),
}

PROJECT_ROOT = repo_root()
CH1_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
CH2_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"
CH3_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"

# chapter_id -> (live command, dataset dir, a valid scenario id). Each chapter's own
# dataset/scenario, mirroring test_assessor_vocabulary_cli.py's _CHAPTER_FIXTURES, so
# a chapter-specific wiring mistake (e.g. only ch1 gets the flag) cannot hide.
_CHAPTER_FIXTURES: dict[str, tuple[str, Path, str]] = {
    "FIRST_MEETING_CAFE": (
        "run-split-chapter-live",
        CH1_DATASET_DIR,
        "split_arranged_early_proposal_fail_07",
    ),
    "FIRST_DATE_MUSICAL": (
        "run-first-date-live",
        CH2_DATASET_DIR,
        "first_date_select_and_confirm_pass_01",
    ),
    "SOME_DATE_YAJANG": (
        "run-some-date-live",
        CH3_DATASET_DIR,
        "yajang_mutual_vulnerability_pass_01",
    ),
}


def _args(arm: str = "baseline", writer_register: str = "v1") -> argparse.Namespace:
    return argparse.Namespace(
        arm=arm,
        prompt_label="persona-r5-evaluation-candidate",
        writer_register=writer_register,
    )


# ---------------------------------------------------------------------------------
# `_resolve_writer_register` — the single resolution point.
# ---------------------------------------------------------------------------------


def test_resolve_writer_register_defaults_to_v1_when_absent_from_args() -> None:
    """A hand-built Namespace that never sets the attribute (e.g. a test fixture
    written before this flag existed) resolves to the byte-invariant default."""
    assert _resolve_writer_register(argparse.Namespace()) == "v1"


def test_resolve_writer_register_reads_the_explicit_flag() -> None:
    assert _resolve_writer_register(_args("candidate", "v2")) == "v2"


# ---------------------------------------------------------------------------------
# Req 4 (Task W3): baseline (non-r5) arm + --writer-register v2 has no legacy body to
# compile — reject the combination outright instead of silently compiling v1 while
# claiming v2. Mirrors `_resolve_assessor_vocabulary`'s own reverse-direction guard
# (Finding A, 2026-08-11 review) for the same class of bug.
# ---------------------------------------------------------------------------------


def test_resolve_writer_register_rejects_v2_on_the_baseline_arm() -> None:
    with pytest.raises(ValueError) as error:
        _resolve_writer_register(_args("baseline", "v2"))

    message = str(error.value)
    assert "--writer-register" in message
    assert "--arm" in message


def test_resolve_writer_register_rejects_v2_when_arm_is_absent_from_args() -> None:
    """The flag's own default arm (`--arm`'s argparse default is "baseline") must
    reject v2 exactly like an explicit --arm baseline — a bare Namespace missing the
    `arm` attribute entirely (e.g. a hand-built test fixture) exercises the same
    `getattr(..., "baseline")` fallback `_chapter_arm_summary` relies on."""

    with pytest.raises(ValueError):
        _resolve_writer_register(argparse.Namespace(writer_register="v2"))


def test_resolve_writer_register_v1_is_accepted_on_either_arm() -> None:
    """Invariance companion: the reject guard is specific to v2, not writer_register
    generally — v1 (the default) is fine on both arms since it is a no-op either
    way."""

    assert _resolve_writer_register(_args("baseline", "v1")) == "v1"
    assert _resolve_writer_register(_args("candidate", "v1")) == "v1"


# ---------------------------------------------------------------------------------
# `_chapter_arm_summary` — dry-run/report dict exposes `writerRegister`, for both
# arms and all three chapters at v1 (the byte-invariant default); v2 is candidate-only
# (req 4) and raises on the baseline arm instead of returning a summary.
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
@pytest.mark.parametrize("arm", ["baseline", "candidate"])
def test_chapter_arm_summary_default_writer_register_is_v1(arm: str, chapter_id: str) -> None:
    summary, _ = _chapter_arm_summary(
        _args(arm),
        chapter_id=chapter_id,
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )
    assert summary["writerRegister"] == "v1"


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_chapter_arm_summary_exposes_explicit_writer_register_v2_on_candidate(
    chapter_id: str,
) -> None:
    summary, _ = _chapter_arm_summary(
        _args("candidate", "v2"),
        chapter_id=chapter_id,
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )
    assert summary["writerRegister"] == "v2"


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_chapter_arm_summary_rejects_writer_register_v2_on_baseline(chapter_id: str) -> None:
    """Req 4: mirrors `test_candidate_arm_rejects_an_explicit_assessor_prompt_version`
    in test_assessor_vocabulary_cli.py — the guard fires inside `_chapter_arm_summary`
    itself (not only deep inside `--execute`), so dry-run alone reports the mistake."""

    with pytest.raises(ValueError) as error:
        _chapter_arm_summary(
            _args("baseline", "v2"),
            chapter_id=chapter_id,
            baseline_persona_revision="han-seoyun-musical-r4",
            baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
            baseline_label="split-runtime-v2",
        )

    message = str(error.value)
    assert "--writer-register" in message
    assert "--arm" in message


# ---------------------------------------------------------------------------------
# Provenance (req 3): the candidate arm's `promptVersions` (fed straight into
# run-config.json's `prompts.versions` via each runner's `_prompt_versions()`) must
# record the r5-v2 DIALOGUE/FINAL_DIALOGUE names when writer_register is v2, not the
# static r5-v1 map — mirrors the assessor provenance fix
# (`_R5_CHAPTER_ASSESSOR_PROMPT_VERSIONS_V2` swapped in by `_r5_chapter_arm_context`).
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_chapter_arm_summary_candidate_default_reports_current_prompt_versions(
    chapter_id: str,
) -> None:
    dialogue_v1, final_v1, _, _ = _CHAPTER_WRITER_VERSIONS[chapter_id]

    summary, _ = _chapter_arm_summary(
        _args("candidate"),
        chapter_id=chapter_id,
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )

    assert summary["promptVersions"]["DIALOGUE"] == dialogue_v1
    assert summary["promptVersions"]["FINAL_DIALOGUE"] == final_v1


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_chapter_arm_summary_candidate_writer_register_v2_reports_current_names(
    chapter_id: str,
) -> None:
    _, _, dialogue_v2, final_v2 = _CHAPTER_WRITER_VERSIONS[chapter_id]

    summary, context = _chapter_arm_summary(
        _args("candidate", "v2"),
        chapter_id=chapter_id,
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )

    assert summary["promptVersions"]["DIALOGUE"] == dialogue_v2
    assert summary["promptVersions"]["FINAL_DIALOGUE"] == final_v2
    # ASSESSOR is untouched by writer_register — the two knobs are independent axes.
    assert summary["promptVersions"]["ASSESSOR"].endswith("-r5-v4")
    assert context is not None
    assert context.writer_register == "v2"
    assert dict(context.prompt_versions)["DIALOGUE"] == dialogue_v2
    assert dict(context.prompt_versions)["FINAL_DIALOGUE"] == final_v2


# ---------------------------------------------------------------------------------
# Full argparse path: proves the three live subparsers actually declare
# --writer-register, not just that the internal helper accepts it.
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_live_command_dry_run_exposes_explicit_writer_register_v2(
    chapter_id: str, capsys
) -> None:
    command, dataset, scenario_id = _CHAPTER_FIXTURES[chapter_id]

    exit_code = main(
        [
            command,
            "--dataset",
            str(dataset),
            "--scenario-id",
            scenario_id,
            "--arm",
            "candidate",
            "--writer-register",
            "v2",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["writerRegister"] == "v2"


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_live_command_dry_run_rejects_baseline_arm_with_writer_register_v2(
    chapter_id: str, capsys
) -> None:
    """Req 4, full CLI level: mirrors
    `test_cli_rejects_a_conflicting_assessor_prompt_version_with_vocabulary_v3` — the
    guard must surface as a clean INVALID/exit-2 response, not a traceback, and fire
    before --execute (no --execute flag here at all)."""

    command, dataset, scenario_id = _CHAPTER_FIXTURES[chapter_id]

    exit_code = main(
        [
            command,
            "--dataset",
            str(dataset),
            "--scenario-id",
            scenario_id,
            "--arm",
            "baseline",
            "--writer-register",
            "v2",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert output["runStatus"] == "INVALID"
    assert "--writer-register" in output["error"]
    assert "--arm" in output["error"]


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_live_command_dry_run_default_writer_register_is_v1(chapter_id: str, capsys) -> None:
    """Invariance companion: omitting the flag must still show "v1" explicitly in
    the dry-run JSON, not omit the key."""
    command, dataset, scenario_id = _CHAPTER_FIXTURES[chapter_id]

    exit_code = main(
        [command, "--dataset", str(dataset), "--scenario-id", scenario_id]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["writerRegister"] == "v1"


def test_writer_register_flag_rejects_an_unknown_choice(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main(
            [
                "run-split-chapter-live",
                "--dataset",
                str(CH1_DATASET_DIR),
                "--scenario-id",
                "split_arranged_early_proposal_fail_07",
                "--writer-register",
                "v9",
            ]
        )

    assert error.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


# ---------------------------------------------------------------------------------
# --execute wiring: the actual `_run_*_live` body must construct the compiler (via
# `_split_compiler_for` -> `compiler_for_bundle_legacy`, Task 6 of the
# legacy-prompting-extraction plan) with the SAME resolved value the dry-run summary
# displayed. Spies on
# `_chapter_prompt_bindings`/`build_author_client`/`compiler_for_bundle_legacy`
# directly (mirroring test_assessor_vocabulary_cli.py's `_StopAfterBindings`
# pattern) so this is fully offline — no real Langfuse or provider credentials.
# ---------------------------------------------------------------------------------


class _StopAfterCompilerConstruction(Exception):
    """Raised by the `compiler_for_bundle_legacy` spy right after capturing its
    kwargs. `main()`'s except clause only names domain error types, so this
    propagates straight to `pytest.raises` (same reasoning as `_StopAfterBindings` in
    test_assessor_vocabulary_cli.py)."""


def _fake_chapter_prompt_bindings(**_kwargs: object) -> tuple[object, dict[object, object]]:
    """A `_chapter_prompt_bindings`-shaped fake returning harmless stand-ins for
    every `SplitPromptKind`, so execution reaches the `compiler_for_bundle_legacy(...)`
    call without any real Langfuse network access."""
    return object(), {kind: SimpleNamespace(prompt_client=None) for kind in SplitPromptKind}


def _patch_offline_execute_path(monkeypatch: pytest.MonkeyPatch, captured: dict[str, object]):
    def _fake_compiler_for_bundle_legacy(*_args: object, **kwargs: object) -> None:
        captured.update(kwargs)
        raise _StopAfterCompilerConstruction

    monkeypatch.setattr(cli, "load_evaluation_env", lambda *_a, **_k: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(cli, "_chapter_prompt_bindings", _fake_chapter_prompt_bindings)
    monkeypatch.setattr(cli, "build_author_client", lambda **_kwargs: object())
    monkeypatch.setattr(cli, "compiler_for_bundle_legacy", _fake_compiler_for_bundle_legacy)


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_live_command_execute_wires_explicit_writer_register_v2_into_the_compiler(
    chapter_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    command, dataset, scenario_id = _CHAPTER_FIXTURES[chapter_id]
    captured: dict[str, object] = {}
    _patch_offline_execute_path(monkeypatch, captured)

    with pytest.raises(_StopAfterCompilerConstruction):
        main(
            [
                command,
                "--dataset",
                str(dataset),
                "--scenario-id",
                scenario_id,
                "--arm",
                "candidate",
                "--writer-register",
                "v2",
                "--execute",
            ]
        )

    assert captured["writer_register"] == "v2"


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_live_command_execute_default_writer_register_reaches_the_compiler_too(
    chapter_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invariance companion: no --writer-register flag must still thread "v1"
    explicitly into the compiler construction, not omit the kwarg."""
    command, dataset, scenario_id = _CHAPTER_FIXTURES[chapter_id]
    captured: dict[str, object] = {}
    _patch_offline_execute_path(monkeypatch, captured)

    with pytest.raises(_StopAfterCompilerConstruction):
        main(
            [
                command,
                "--dataset",
                str(dataset),
                "--scenario-id",
                scenario_id,
                "--execute",
            ]
        )

    assert captured["writer_register"] == "v1"


# ---------------------------------------------------------------------------------
# Req 1 (Task W3): the candidate branch of `_chapter_prompt_bindings` must thread
# `arm_context.writer_register` into `LangfuseModularPromptGateway.resolve_all` — the
# gateway already accepts the kwarg (Task W1's mirror commit), but nothing passed it,
# so candidate+v2 would silently resolve the r5-v1 (writer_register="v1" default)
# mirror bindings and `verify_dialogue`/`verify_final_dialogue` would reject the
# mismatch against a real managed prompt. Mirrors
# `test_candidate_execute_threads_assessor_vocabulary_into_modular_resolve_all` in
# test_assessor_vocabulary_cli.py exactly, substituting the writer axis.
# ---------------------------------------------------------------------------------


class _StopAfterBindings(Exception):
    """Test-only sentinel a gateway spy raises right after capturing its kwargs, so
    this needs no fake Langfuse client or provider client to reach the assertion.
    `main()`'s except clause only names domain error types, so this propagates
    straight to `pytest.raises` (same reasoning as `_StopAfterCompilerConstruction`
    above and test_assessor_vocabulary_cli.py's own `_StopAfterBindings`)."""


def test_candidate_execute_threads_writer_register_into_modular_resolve_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class _FakeModularGateway:
        def __init__(self, client: object) -> None:
            captured["client"] = client

        def resolve_all(self, **kwargs: object) -> None:
            captured.update(kwargs)
            raise _StopAfterBindings

    monkeypatch.setattr(cli, "load_evaluation_env", lambda *_a, **_k: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        cli, "_r5_langfuse_gateway", lambda project_root: SimpleNamespace(client=object())
    )
    monkeypatch.setattr(cli, "LangfuseModularPromptGateway", _FakeModularGateway)

    with pytest.raises(_StopAfterBindings):
        main(
            [
                "run-split-chapter-live",
                "--dataset",
                str(CH1_DATASET_DIR),
                "--scenario-id",
                "split_arranged_early_proposal_fail_07",
                "--arm",
                "candidate",
                "--writer-register",
                "v2",
                "--execute",
            ]
        )

    assert captured["writer_register"] == "v2"
    # Independent axis: vocabulary must still resolve to its own default alongside.
    assert captured["vocabulary"] == "v2"


def test_candidate_execute_default_writer_register_reaches_modular_resolve_all_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invariance companion: the default candidate arm (no --writer-register) must
    still thread writer_register="v1" explicitly, not omit the kwarg."""

    captured: dict[str, object] = {}

    class _FakeModularGateway:
        def __init__(self, client: object) -> None:
            captured["client"] = client

        def resolve_all(self, **kwargs: object) -> None:
            captured.update(kwargs)
            raise _StopAfterBindings

    monkeypatch.setattr(cli, "load_evaluation_env", lambda *_a, **_k: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        cli, "_r5_langfuse_gateway", lambda project_root: SimpleNamespace(client=object())
    )
    monkeypatch.setattr(cli, "LangfuseModularPromptGateway", _FakeModularGateway)

    with pytest.raises(_StopAfterBindings):
        main(
            [
                "run-split-chapter-live",
                "--dataset",
                str(CH1_DATASET_DIR),
                "--scenario-id",
                "split_arranged_early_proposal_fail_07",
                "--arm",
                "candidate",
                "--execute",
            ]
        )

    assert captured["writer_register"] == "v1"


def test_langfuse_modular_prompt_gateway_resolve_all_accepts_writer_register_kwarg() -> None:
    """Cheap signature-drift guard: `resolve_all` must keep accepting the keyword
    `_chapter_prompt_bindings` passes by name (not by matching a positional slot),
    independent of the CLI-level spy tests above."""
    import inspect

    parameters = inspect.signature(LangfuseModularPromptGateway.resolve_all).parameters
    assert "writer_register" in parameters
    assert parameters["writer_register"].default == "v2"
