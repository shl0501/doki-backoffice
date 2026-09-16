import datetime as dt
import math

import pytest

from app.db.params import (
    bool_param,
    float_param,
    int_param,
    json_param,
    text_array_param,
    text_param,
    timestamp_param,
)
from app.domain.js_values import (
    coalesce,
    is_js_integer,
    js_length,
    js_slice,
    js_string,
    js_trim,
    js_truthy,
    json_stringify,
    normalized_json,
    strict_deep_equal,
)
from app.storage.keys import (
    audio_extension,
    call_audio_key,
    generation_job_asset_key,
    is_unsafe_object_name,
    run_output_key,
)


def test_js_trim_uses_the_ecmascript_whitespace_set() -> None:
    assert js_trim(" ﻿ name 　\n") == "name"
    # Python's str.strip() would also remove the information separators; JavaScript keeps them.
    assert js_trim("\x1cname\x1c") == "\x1cname\x1c"


def test_js_length_counts_utf16_code_units() -> None:
    assert js_length("abc") == 3
    assert js_length("가나") == 2
    assert js_length("😀") == 2


def test_js_slice_counts_utf16_code_units() -> None:
    assert js_slice("abcdef", 3) == "abc"
    assert js_slice("a😀b", 2) == "a�"
    assert js_slice("a😀b", 3) == "a😀"


@pytest.mark.parametrize(
    ("value", "truthy"),
    [
        (None, False),
        (False, False),
        (0, False),
        (0.0, False),
        (math.nan, False),
        ("", False),
        (True, True),
        (1, True),
        ("0", True),
        ({}, True),
        ([], True),
    ],
)
def test_js_truthy(value: object, truthy: bool) -> None:
    assert js_truthy(value) is truthy


def test_js_string_and_integer() -> None:
    assert js_string(5) == "5"
    assert js_string(5.0) == "5"
    assert js_string(1.5) == "1.5"
    assert js_string(True) == "true"
    assert js_string(None) == "null"
    assert js_string(["a", 1, None]) == "a,1,"
    assert js_string({"a": 1}) == "[object Object]"
    assert is_js_integer(3) and is_js_integer(3.0)
    assert not is_js_integer(True) and not is_js_integer("3") and not is_js_integer(1.5)


def test_strict_deep_equal_matches_is_deep_strict_equal() -> None:
    assert strict_deep_equal({"a": 1, "b": [1, {"c": None}]}, {"b": [1, {"c": None}], "a": 1})
    assert strict_deep_equal(1, 1.0)
    assert not strict_deep_equal(True, 1)
    assert not strict_deep_equal({"a": 1}, {"a": 1, "b": None})
    assert not strict_deep_equal([1, 2], [2, 1])
    assert not strict_deep_equal("1", 1)
    assert strict_deep_equal(None, None)


def test_json_stringify_is_compact_and_drops_non_finite_numbers() -> None:
    assert json_stringify({"a": [1, "한"], "b": math.nan}) == '{"a":[1,"한"],"b":null}'
    assert normalized_json(None) is None
    assert normalized_json({"x": math.inf}) == {"x": None}
    assert coalesce(None, 0, 1) == 0


def test_bind_parameter_coercion() -> None:
    assert json_param(None) is None
    assert json_param(False) == "false"
    assert json_param({"resume": "r1"}) == '{"resume":"r1"}'
    assert text_param(3) == "3"
    assert text_param(2.0) == "2"
    assert text_param(True) == "true"
    assert text_param(None) is None
    assert int_param("7") == 7
    assert int_param(7.0) == 7
    assert int_param("x") == "x"
    assert float_param(3) == 3.0
    assert bool_param("false") is False
    assert text_array_param(["a", 1]) == ["a", "1"]
    moment = dt.datetime(2026, 9, 11, 1, 2, 3, tzinfo=dt.UTC)
    assert timestamp_param(moment) == "2026-09-11T01:02:03+00:00"
    assert timestamp_param("2026-09-11T01:02:03.000Z") == "2026-09-11T01:02:03.000Z"


@pytest.mark.parametrize(
    ("content_type", "extension"),
    [
        ("audio/mpeg", "mp3"),
        ("Audio/MPEG; charset=binary", "mp3"),
        ("audio/x-wav", "wav"),
        ("audio/ogg", "ogg"),
        ("application/octet-stream", None),
        (None, None),
        ("", None),
    ],
)
def test_audio_extension(content_type: str | None, extension: str | None) -> None:
    assert audio_extension(content_type) == extension


def test_object_keys() -> None:
    assert call_audio_key("20260809-211209", 2, "B", 7, "audio/mpeg") == (
        "runs/20260809-211209/calls/2-B-7.mp3"
    )
    assert call_audio_key("r1", 1, "A", 0, None) == "runs/r1/calls/1-A-0"
    assert run_output_key("r1", "A-01.mp3") == "runs/r1/outputs/A-01.mp3"
    assert generation_job_asset_key("job-1", "cand-0.wav") == "generation-jobs/job-1/cand-0.wav"


@pytest.mark.parametrize(
    ("name", "unsafe"),
    [
        ("cand-0.wav", False),
        ("A-01.mp3", False),
        ("design round 1.wav", False),
        ("", True),
        ("a/b.wav", True),
        ("a\\b.wav", True),
        ("..", True),
        ("x..y", True),
        ("a%2Fb.wav", True),
        ("a%5Cb.wav", True),
        ("%2e%2e", True),
    ],
)
def test_unsafe_object_names(name: str, unsafe: bool) -> None:
    assert is_unsafe_object_name(name) is unsafe
