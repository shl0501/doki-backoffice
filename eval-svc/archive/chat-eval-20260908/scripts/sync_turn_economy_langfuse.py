"""Import completed synthetic RP comparisons via Langfuse CLI, with no model calls.

OTEL spans describe the import event, not the original provider execution time.
Original duration, TTFT, token usage and exact output remain in metadata.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "rp-turn-economy-20260907"
PROJECT = "cmsahto6g0060ad0k0et9g9ph"
TRIALS = ("", "-b", "-c", "-d", "-regression")


def stable(text):
    return uuid.uuid5(uuid.NAMESPACE_URL, f"rqc:{PREFIX}:{text}").hex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    items = {}
    records = []
    for suffix in TRIALS:
        folder = ROOT / f"outputs/turn-economy-20260907{suffix}"
        requests = {
            (r["caseId"], r["arm"]): r for r in json.loads((folder / "requests.json").read_text())
        }
        for path in sorted(folder.glob("*-results.jsonl")):
            for line in path.read_text().splitlines():
                result = json.loads(line)
                request = requests[result["caseId"], result["arm"]]
                assert "error" not in result and result["actorCalls"] == 1
                assert result["deltaTextEqualsCompletion"]
                items.setdefault(result["caseId"], request)
                records.append((suffix or "-a", request, result))
    assert len(items) == 80 and len(records) == 340
    print(json.dumps({"datasetItems": len(items), "importSpans": len(records), "modelCalls": 0}))
    if not args.execute:
        return
    receipt = ROOT / "outputs/turn-economy-20260907-d/langfuse-import.json"
    if receipt.exists():
        raise FileExistsError("already imported; inspect receipt instead of repeating writes")
    cfg = dotenv_values(args.env_file)
    env = os.environ.copy()
    for key in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        env[key] = cfg[key]
    env["LANGFUSE_HOST"] = cfg["LANGFUSE_BASE_URL"]

    def cli(resource, action, body=None, flags=()):
        with tempfile.TemporaryDirectory(prefix="rqc-lf-import-") as directory:
            cmd = [args.cli, "api", resource, action, *flags, "--json"]
            if body is not None:
                path = Path(directory) / "body.json"
                path.write_text(json.dumps(body, ensure_ascii=False))
                cmd.extend(("--body-file", str(path)))
            proc = subprocess.run(cmd, env=env, text=True, capture_output=True, timeout=45)
        if proc.returncode:
            raise RuntimeError(f"Langfuse {resource}/{action} exit={proc.returncode}")
        response = json.loads(proc.stdout)
        if not 200 <= response["status"] < 300:
            raise RuntimeError(f"Langfuse {resource}/{action} status={response['status']}")
        return response["body"]

    projects = cli("projects", "list")["data"]
    if [project["id"] for project in projects] != [PROJECT]:
        raise ValueError("evaluation project mismatch")
    dataset = cli(
        "datasets",
        "create",
        {
            "name": PREFIX,
            "description": "Synthetic paired RP comparisons. Human labels pending; not gold.",
            "metadata": {
                "goldStatus": "DRAFT_NOT_HUMAN_VALIDATED",
                "sourceOfTruth": "repository",
                "rejectedTrials": ["a", "b", "c"],
            },
        },
    )

    def upload_item(pair):
        case_id, row = pair
        return cli(
            "dataset-items",
            "create",
            {
                "id": stable(case_id),
                "datasetName": PREFIX,
                "input": {
                    "character": row["character"],
                    "chapter": row["chapter"],
                    "history": row["messages"][1:-1],
                    "user": row["messages"][-1]["content"],
                },
                "expectedOutput": {"behavior": row["expectedBehavior"]},
                "metadata": {"caseId": case_id, "split": row["split"], "humanLabels": 0},
            },
        )["id"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        uploaded = list(pool.map(upload_item, items.items()))
    assert len(uploaded) == 80
    print("Uploaded 80 draft dataset items", flush=True)
    spans = []
    experiments = {}
    for trial, request, result in records:
        key = f"{trial}-{request['split']}-{request['arm']}"
        exp_id = stable(key)
        experiments[key] = exp_id
        trace_id = stable(key + request["caseId"])
        span_id = stable("span:" + trace_id)[:16]
        now = time.time_ns()
        attrs = {
            "langfuse.observation.type": "SPAN",
            "langfuse.observation.input": json.dumps(request["messages"], ensure_ascii=False),
            "langfuse.observation.output": json.dumps(result["text"], ensure_ascii=False),
            "langfuse.environment": "evaluation",
            "langfuse.experiment.id": exp_id,
            "langfuse.experiment.name": PREFIX + key,
            "langfuse.experiment.dataset.id": dataset["id"],
            "langfuse.experiment.item.id": stable(request["caseId"]),
            "langfuse.experiment.item.root_observation_id": span_id,
            "langfuse.experiment.item.expected_output": json.dumps(
                {"behavior": request["expectedBehavior"]}, ensure_ascii=False
            ),
            "langfuse.experiment.metadata.human_labels": "0",
            "langfuse.experiment.metadata.source": "imported completed results; no provider call",
            "langfuse.experiment.item.metadata.request_hash": request["requestHash"],
            "langfuse.experiment.item.metadata.original_completion": json.dumps(
                {k: v for k, v in result["completion"].items() if k != "text"}
            ),
            "langfuse.experiment.item.metadata.sentences": str(result["sentences"]),
            "langfuse.experiment.item.metadata.characters": str(result["characters"]),
        }
        spans.append(
            {
                "traceId": trace_id,
                "spanId": span_id,
                "name": "imported-rp-result",
                "kind": 1,
                "startTimeUnixNano": str(now),
                "endTimeUnixNano": str(now),
                "attributes": [
                    {"key": key, "value": {"stringValue": value}} for key, value in attrs.items()
                ],
                "status": {"code": 1},
            }
        )
    for offset in range(0, len(spans), 10):
        body = {
            "resourceSpans": [
                {
                    "resource": {},
                    "scopeSpans": [
                        {
                            "scope": {"name": "rqc.evaluation.import"},
                            "spans": spans[offset : offset + 10],
                        }
                    ],
                }
            ]
        }
        response = cli("otel", "export-traces", body)
        if response and response.get("partialSuccess", {}).get("rejectedSpans", 0) not in (0, "0"):
            raise ValueError("OTEL import partially rejected; do not claim complete")
        print(f"Accepted {offset + 10}/{len(spans)} import spans", flush=True)
    with receipt.open("x") as stream:
        json.dump(
            {
                "projectId": PROJECT,
                "datasetId": dataset["id"],
                "datasetName": PREFIX,
                "items": len(items),
                "acceptedSpans": len(spans),
                "experiments": experiments,
                "lastTraceId": spans[-1]["traceId"],
                "timingMeaning": "Import event time; original provider timing is item metadata",
                "humanLabels": 0,
                "providerCallsDuringImport": 0,
            },
            stream,
            ensure_ascii=False,
            indent=2,
        )
    print(receipt)


if __name__ == "__main__":
    main()
