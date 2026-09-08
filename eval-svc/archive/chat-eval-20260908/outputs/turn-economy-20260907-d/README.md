# RP turn economy comparison — 2026-09-07

Four prompt candidates were compared against the same v26 baseline. A, B and C were rejected after
60 development calls each. D changed only the repeated output-length contracts, retained all v26
priority/persona/speech-act rules, and completed 60 development + 80 confirmation calls. A separate
20-call role/recall supplement followed. Total actual actor calls: 340, no retries or output editing.

## Evidence and decision

| D split | Pairs | v26 sentences | D sentences | v26 characters | D characters |
|---|---:|---:|---:|---:|---:|
| Development | 30 | 2.67 | 2.43 | 70.57 | 59.97 |
| Confirmation | 40 | 2.775 | 2.30 | 66.525 | 55.50 |
| Role/recall supplement | 10 | 2.50 | 2.20 | 56.70 | 50.70 |

The independent masked LLM review preferred D in 23/40 pairs, v26 in 10, tied 5 and withheld a
choice in 2. This is not human validation or a universal naturalness score. Important issues appeared
in seven responses per arm. D is selected for a narrow length-contract change, not a claim that
ownership, factual grounding or affectionate reciprocity are solved. See `decision.json`,
`blind-review.json`, `decoded-review.json` and complete transcripts, including losing examples.

All 340 invocations succeeded with one streaming actor call each; joined raw deltas matched the
completion verbatim. No runtime DB, TTS, rewriting or truncation was involved. Model:
`dialogue-gemini-3-6-flash-native-minimal-v1`, Google native `gemini-3.6-flash`, minimal, max600, retry0.
`provenance.json` records dependencies. Runner hashes exclude imported dependencies; abruptly killed
runs could lose in-flight evidence. Neither limitation caused missing rows in these completed runs.

## Files and replay

- `../turn-economy-20260907{,-b,-c}/` retain failed candidates, results and reasons. Their confirmation
  requests were frozen but never executed or used to choose a prompt.
- `requests.json.xz` contains all frozen messages and hashes. Decompress it with `xz -dk requests.json.xz`
  before using read/replay tools; the uncompressed file is deliberately gitignored.
- `replacements.json` is the selected two-contract delta. `promote.py` uses default immutable bump,
  which assigns fresh prompt versions. `content-plan.json` contains the exact dependent revisions.
- `../turn-economy-20260907-regression/` contains the separately frozen role/recall comparison.
- The original priority-only preparer retains rejected C as evaluation data in
  `data/evaluation/turn-economy-v1/priority.txt`; it is not serving content.

Prepare D offline with `scripts/prepare_turn_length_evaluation.py --output <new-folder>` and run
explicit splits using `scripts/evaluate_turn_economy.py run --output <new-folder> --split development`
(or `confirmation`) with an explicitly selected environment file. Existing output folders refuse
reruns. A fresh experiment requires a new folder and budget; do not overwrite evidence.

## Langfuse

`sync_turn_economy_langfuse.py` imported 80 synthetic draft dataset items and submitted 340 completed
results via the documented CLI OTEL endpoint, including failed prompt candidates. No new provider
calls were made, and no real simulator transcript or user authentication was imported. The draft is
not a human-approved golden set. Receipt: `langfuse-import.json`.

Spans represent import events; original provider duration, TTFT and token usage are metadata, so the
span latency must not be interpreted as original model latency. The final readback found all 340 submitted span IDs across 340 traces. Langfuse additionally exposes
one synthetic root observation per trace, so the list contains 680 observations; this is not 680
model calls. `langfuse-readback.json` records the exact count and structure. The CLI API definitions
used OTEL and experiment attributes from:
https://langfuse.com/integrations/native/opentelemetry/experiments

## Activation and replay provenance

Commit `d7d2a7d` preserves the exact runner used for these live calls. After v27 activation the
runner gained a strictly checked v27-to-v26 reconstruction path for new experiments. Therefore
its current source hash intentionally differs from the historical plans; use the checkpoint source
when reproducing those plans rather than altering stored hashes. A test checks all 70 real served
v27 messages and model digests against the frozen D candidate, and rejects an unmeasured v27
priority change. Runtime source under `src/` remains unchanged.

## Local publication

Content commit `33e6619` was published to the local dokilabs-clean chat database.
`local-publish.json` records zero drift, all 20 current chapter frames at v27, unchanged fingerprints
for 15 existing run snapshots (including their referenced content hashes), and HTTP 200 on
`/live` and `/ready`. No provider calls were added by publication verification. The remote service
used by the iOS simulator and the main branch were not updated.
