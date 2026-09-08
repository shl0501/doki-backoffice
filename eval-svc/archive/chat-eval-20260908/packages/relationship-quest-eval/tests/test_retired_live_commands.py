"""`run-live` retirement guard.

This is the one test that used to share `test_legacy_path_retired.py` with eight pure
serving regression tests (quest-v1 rejection, pin-only rehydration, worker pin
enforcement, catalog filtering, cross-chapter progression, the split prompt compiler's
bundle guard, and the product-module import fence). Those eight moved to
`tests/test_legacy_path_retired.py` in the deploy gate — they never needed the
evaluation package, only `data/` and `relationship_quest_chat`. This one stays here
because it drives `relationship_quest_eval.cli.main`, which only exists in this
distribution.
"""

from relationship_quest_eval import cli as evaluation_cli


def test_run_live_command_is_retired(capsys):
    rc = evaluation_cli.main(["run-live", "--dataset", "unused", "--execute"])
    assert rc == 2
    assert "retired" in capsys.readouterr().err.lower()
