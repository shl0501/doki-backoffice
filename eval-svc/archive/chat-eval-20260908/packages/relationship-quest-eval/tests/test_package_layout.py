"""Positive existence checks for this package's own layout.

`tests/test_hexagonal_boundaries.py` in the deploy gate only asserts the *negative*
half of these facts (nothing eval-shaped leaked back into `src/relationship_quest_chat`)
so that the root hex test never has to look inside `packages/relationship-quest-eval` —
the deploy gate must stay runnable without the evaluation distribution installed. The
positive half — that the evaluation package actually holds what the serving tree gave
up — belongs here instead (2026-08-17 evaluation package split fix wave, F4).
"""

from relationship_quest_eval.paths import eval_package_root

EVAL_SRC = eval_package_root() / "src" / "relationship_quest_eval"


def test_observability_package_lives_in_eval() -> None:
    assert (EVAL_SRC / "observability" / "__init__.py").exists()


def test_legacy_package_lives_in_eval() -> None:
    for name in (
        "author_turn",
        "replay",
        "managed_prompt",
        "repository",
        "in_memory",
        "prompt_models",
        "prompt_builder",
        "prompt_compiler",
        "behavior_policy",
        "local_prompt_registry",
        "split_compiler",
        "frames",
    ):
        assert (EVAL_SRC / "legacy" / f"{name}.py").exists(), name


def test_eval_tests_directory_is_not_a_package() -> None:
    """`packages/relationship-quest-eval/tests` must stay a plain directory (no
    `__init__.py`). Giving it one would make it an importable package named `tests`,
    which would shadow the root `tests` package that eval tests import helpers from
    (`tests.content_contracts`, `tests.support.proposals`, ...) whenever both are on
    `sys.path` — silently resolving to the wrong `tests` module instead of raising."""

    assert not (eval_package_root() / "tests" / "__init__.py").exists()
