"""Every JS golden case in Task 4a scope, run against the Python domain port."""

from __future__ import annotations

from typing import Any

import pytest

from .golden import _Ctx, compare, decode, load, run_case
from .inventory import EXTERNAL_CONSTANTS, collect, spec_files, spec_for

_REPORT = collect()


@pytest.mark.parametrize(
    ("rel", "function", "index"),
    [pytest.param(ref.rel, ref.function, ref.index, id=ref.id) for ref in _REPORT.runnable],
)
def test_parity_golden_case(rel: str, function: str, index: int) -> None:
    case = load(rel)["functions"][function]["cases"][index]
    problems = run_case(spec_for(rel, function), case)
    assert not problems, f"{case['name']}:\n" + "\n".join(problems)


def test_parity_every_case_is_classified() -> None:
    assert not _REPORT.unclassified, [ref.id for ref in _REPORT.unclassified]
    assert not _REPORT.dangling, _REPORT.dangling


def _constant_params() -> list[Any]:
    params = []
    for rel in spec_files():
        for name in load(rel).get("constants", {}):
            if (rel, name) not in EXTERNAL_CONSTANTS:
                params.append(pytest.param(rel, name, id=f"{rel}::{name}"))
    return params


@pytest.mark.parametrize(("rel", "name"), _constant_params())
def test_parity_golden_constant(rel: str, name: str) -> None:
    constants = spec_files()[rel].get("constants", {})
    assert name in constants, f"constant {name} is not mapped"
    expected = load(rel)["constants"][name]
    if name in ("REFERENCE_ID_PATTERN",):
        assert constants[name].pattern.strip("^$") == decode(expected["$regexp"]).strip("^$")
        return
    problems = compare(expected, constants[name], name, _Ctx(None, lambda s: s))
    assert not problems, "\n".join(problems)
