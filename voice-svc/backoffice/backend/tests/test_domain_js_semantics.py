"""JS semantics reproduced by app.domain.voice._js."""

import math

import pytest

from app.domain.voice._js import (
    UNDEFINED,
    json_stringify,
    locale_sort_key,
    number_to_string,
    to_fixed,
    to_number,
    u16_len,
    u16_slice,
)


@pytest.mark.parametrize(
    ("value", "digits", "expected"),
    [
        (0.03125, 4, "0.0313"),  # exact binary tie rounds up (Python format gives 0.0312)
        (-0.03125, 4, "-0.0313"),
        (1.005, 2, "1.00"),  # 1.005 is below the tie in binary
        (1.125, 2, "1.13"),
        (2.675, 2, "2.67"),
        (-0.0001, 2, "-0.00"),
        (-0.0, 4, "0.0000"),
        (5.04, 1, "5.0"),
    ],
)
def test_to_fixed(value: float, digits: int, expected: str) -> None:
    assert to_fixed(value, digits) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1.0, "1"),
        (0.1 + 0.2, "0.30000000000000004"),
        (1e21, "1e+21"),
        (1e-7, "1e-7"),
        (1.5e-7, "1.5e-7"),
        (0.000001, "0.000001"),
        (123456.789, "123456.789"),
        (-0.0, "0"),
        (math.nan, "NaN"),
        (-math.inf, "-Infinity"),
    ],
)
def test_number_to_string(value: float, expected: str) -> None:
    assert number_to_string(value) == expected


def test_utf16_units() -> None:
    assert u16_len("😀a") == 3
    assert u16_len("한") == 1
    assert u16_slice("abcdefghij", 0, 8) == "abcdefgh"


def test_number_coercion() -> None:
    assert to_number(" 2 ") == 2
    assert to_number("0x1") == 1
    assert to_number("") == 0
    assert math.isnan(to_number("abc"))
    assert math.isnan(to_number(UNDEFINED))
    assert to_number(None) == 0


def test_json_stringify_drops_undefined_members() -> None:
    assert (
        json_stringify({"a": UNDEFINED, "b": [UNDEFINED, 1.0], "c": "한"})
        == '{"b":[null,1],"c":"한"}'
    )


def test_locale_compare_approximation() -> None:
    assert sorted(["9", "10"], key=locale_sort_key) == ["10", "9"]
    assert sorted(["c", "b", "A"], key=locale_sort_key) == ["A", "b", "c"]
    assert sorted(["B", "a", "b"], key=locale_sort_key) == ["a", "b", "B"]
