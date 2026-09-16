"""A/B batch recording rules, replayed from the batch-run-store goldens' recorded calls."""

from typing import Any

import pytest

from app.domain.voice.batch_run import (
    batch_run_payload,
    call_key,
    plan_manifest_save,
    seal_blind_step,
    upload_failure_message,
)
from tests.parity.golden import load

RUN_ID = "20260101-000000"
METHODS = {
    "save_run": "saveRun",
    "save_run_call": "saveRunCall",
    "upload_call_audio": "uploadCallAudio",
    "save_blind_mappings": "saveBlindMappings",
}


def _case(function: str, index: int) -> dict[str, Any]:
    return load("voice-lab-lib/batch-run-store.json")["functions"][function]["cases"][index]


def _now() -> str:
    return "<NOW>"


def _as_calls(steps: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
    calls = []
    for method, *args in steps:
        if method == "upload_call_audio":
            run_id, slot, _path, content_type = args
            args = [run_id, slot, "<bytes read from output>", content_type]
        calls.append({"method": METHODS[method], "args": list(args)})
    return calls


def _strip_bytes(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    stripped = []
    for call in calls:
        args = list(call["args"])
        if call["method"] == "uploadCallAudio":
            args[2] = "<bytes read from output>"
        stripped.append({"method": call["method"], "args": args})
    return stripped


def _report(save_run_call: dict[str, Any]) -> dict[str, Any]:
    run = dict(save_run_call["args"][1]["run"])
    for key in ("kind", "character_id", "finished_at"):
        run.pop(key)
    return run


def _save(
    report: dict[str, Any], lines: list[Any], evidence: dict[str, Any], uploaded: list[str]
) -> list:
    snapshot = _case("saveManifest", 0)["input"]["voiceSnapshot"]
    return plan_manifest_save(
        report,
        run_id=RUN_ID,
        character_id="1-ai",
        lines=lines,
        voice_snapshot=snapshot,
        evidence=evidence,
        uploaded=uploaded,
        clock=_now,
    )


def test_running_manifest_orders_run_calls_and_skips_uploads() -> None:
    golden = _case("saveManifest", 0)["output"]["calls"]
    report = _report(golden[0])
    evidence = {call_key(golden[1]["args"][1]): golden[1]["args"][2]}
    steps = _save(report, golden[0]["args"][1]["lines"], evidence, [])
    assert _as_calls(steps) == _strip_bytes(golden)


def test_passed_local_audio_is_uploaded_once_across_saves() -> None:
    golden = _case("saveManifest", 5)["output"]["calls"]
    evidence = {call_key(golden[1]["args"][1]): golden[1]["args"][2]}
    first = _save(_report(golden[0]), [], evidence, [])
    uploaded = [
        call_key(step[2] | {"line_index": step[2]["lineIndex"]})
        for step in first
        if step[0] == "upload_call_audio"
    ]
    second = _save(_report(golden[3]), [], evidence, uploaded)
    assert _as_calls(first + second) == _strip_bytes(golden)
    assert first[-1][3] == golden[0]["args"][1]["run"]["results"][0]["output"]


def test_upload_failure_message_names_run_and_call() -> None:
    golden = _case("saveManifest", 6)["output"]
    assert _as_calls(_save(_report(golden["calls"][0]), [], {}, [])) == _strip_bytes(
        golden["calls"]
    )
    assert (
        upload_failure_message(RUN_ID, "1/A/0", "404 row missing")
        == golden["outcome"]["error"]["message"]
    )


@pytest.mark.parametrize("index", [1, 2, 3, 4])
def test_finished_at_only_for_terminal_statuses(index: int) -> None:
    golden = _case("saveManifest", index)
    expected = golden["output"]["run_payload"]
    report = {
        k: v for k, v in expected["run"].items() if k not in ("kind", "character_id", "finished_at")
    }
    payload = batch_run_payload(
        report,
        character_id="1-ai",
        lines=[],
        voice_snapshot=golden["input"]["voiceSnapshot"],
        clock=_now,
    )
    assert payload == expected


def test_blind_mappings_are_sealed_verbatim() -> None:
    golden = _case("sealBlind", 0)
    step = seal_blind_step(RUN_ID, golden["input"]["mappings"])
    assert _as_calls([step]) == golden["output"]["calls"]
