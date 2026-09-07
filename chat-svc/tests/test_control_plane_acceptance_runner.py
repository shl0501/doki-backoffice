"""Argument contract for the disposable control-plane acceptance runner."""

import sys
from pathlib import Path

import pytest

from scripts import run_control_plane_acceptance as runner


def test_product_api_source_is_required_before_runner_activity(monkeypatch) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["run_control_plane_acceptance.py", "--runtime-repo", "/runtime"],
    )

    with pytest.raises(SystemExit) as exc_info:
        runner._arguments()

    assert exc_info.value.code == 2


def test_explicit_source_paths_are_parsed(monkeypatch) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_control_plane_acceptance.py",
            "--runtime-repo",
            "/runtime",
            "--product-api-dir",
            "/product-api",
        ],
    )

    arguments = runner._arguments()

    assert arguments.runtime_repo == Path("/runtime")
    assert arguments.product_api_dir == Path("/product-api")
