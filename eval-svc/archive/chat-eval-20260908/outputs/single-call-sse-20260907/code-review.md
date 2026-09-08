# Single-call SSE restoration review

**Assessment: Approved. No Critical or Important findings in the reviewed change.**

Reviewed the uncommitted runtime, evaluator, active content, relevant tests, README references, and new evaluation evidence against HEAD `2d09e9a` and the pre-selector pipeline at `d339364^`. Unrelated authoring-document edits were excluded. No code/content changes, provider calls, or full-suite reruns were performed by this reviewer.

## Strengths

- `application/chapter_generation.py` restores the pre-selector normal-dialogue path: sync callbacks and async `DialogueDraft` events forward original provider deltas before completion, regardless of legacy `speechEdit` metadata. The actor completion is the sole normal-generation completion; there is no selector, repair, or truncation stage. Worker provider telemetry again comes from that completion.
- Tests cover long and short output, legacy policy present/absent, sync and async first-delta timing, cancellation during generation, and unchanged emitted text after final-validation failure. Final validation still precedes sentence/TTS callbacks. Existing opening, structured-output, transport-retry, and error contracts remain outside this restoration's claim.
- Independently compared all 45 dependent revisions: changes are confined to revision references, 20 dialogue-length clauses, and five free-chat turn blocks. The frame changes only the intended three writer fields and removes `speechEdit`. Model, persona, profile, and history configuration do not change.
- Independently recompiled the 65 validation cases offline: all policies are absent, and the 15 paired benchmark SYSTEM messages exactly match the active compiler. Checked all 70 unique request/result pairs, the saved request digest, raw completion identity, and paired non-system-message equality. Recomputed means and over-four counts match `summary.json`.
- Inspected existing logs: focused tests 26 passed; worker/canary regression 131 passed; final content checks 143 passed / 4 skipped; full serving gate 2,898 passed / 254 skipped / 2 warnings. `git diff --check` passed.

## Minor

1. **State the character concentration of the frozen-history sample.** `docs/evaluations/2026-09-07-single-call-speech-acts.md:27` describes two journeys and the five-character probes but does not say that all 20 journey turns are Seoyeon's. Adding that detail would prevent the aggregate 35-case result from being read as balanced coverage of all five characters. This is a reporting clarification, not a blocker.

## Evidence limits

The observed result is shorter responses on this paired sample: mean sentences 3.743 → 3.143, mean characters 106.26 → 88.74, and over-four responses 9 → 3. It does not establish universal spoken naturalness or a strict length cap. Manual transcript review confirms residual extra questions/proposals, some abstract or formal phrasing, three 5–6 sentence candidate turns, and Somin's malformed `얄망적인데`; the baseline also contains malformed Korean. The evaluation document correctly discloses these limitations and the joint change to speech-act, turn-ending, and length instructions.
