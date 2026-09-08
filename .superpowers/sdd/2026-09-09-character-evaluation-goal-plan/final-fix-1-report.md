# Final integration fix round 1 report

Status: `DONE`

Base: `808f2c1`

## Corrected contracts and behavior

- T1 now accepts the existing `rqc-turn-evaluation-item-v1` unchanged and the
  separately versioned `rqc-turn-evaluation-item-v2`. V2 adds exactly one required
  top-level field, `factualResponseRequired`, whose value must be `true`, `false`, or
  `null`. It participates in the existing canonical `itemId`; it does not change the
  snapshot identity. V1 rejects the new field and retains its existing item/snapshot
  hashes, so old records remain unknown rather than being rewritten as observations.
- Judge serialization validates either item version but omits
  `factualResponseRequired` from its explicit semantic payload. This caller-declared
  reporting observation is never supplied as an expected label.
- Fact reports count `factualResponseRequired`, `factualResponseNotRequired`, and
  `factualResponseRequirementUnknown` for the full scope and by conversation length.
  `metrics.observedNotApplicableRate` is Judge NA divided by all frozen fact items;
  pending outcomes remain in that denominator and a zero denominator produces `null`.
  Required-plus-NA remains descriptive and is not converted to FAIL/BAD.
- Fact calibration scopes expose the same opportunity counts, `judgeNotApplicable`,
  and `observedNotApplicableRate` under `factualResponseOpportunity` and per-length
  denominators.
- HUMAN rows are eligible only when `origin=HUMAN`, their own provenance is `VERIFIED`,
  the separately caller-trusted inventory matches the exact judgment/source revision,
  and their evidence belongs to the frozen PRODUCT_RESPONSE graph. `UNVERIFIED`,
  `REJECTED`, and view-incompatible rows remain in `humanRecordDiagnostics` and
  `evidenceExclusions` but do not count as trusted labels.
- `product_response_view.py` owns the one shared semantic graph projection and citation
  membership check. Judge serialization/output validation and HUMAN calibration use
  it. The graph keeps only source and structured-record evidence available by committed
  output time. It does not authenticate sources or claim what a human reviewer saw.
- Calibration derives scopes from the complete frozen dimension/product population.
  A dimension without a known frozen/observed instrument is represented with
  `judgeSpecId=null`, reason `JUDGE_INSTRUMENT_NOT_PROVIDED`, and an insufficient or
  not-validated scope. Top-level `VALIDATED` therefore cannot omit a frozen dimension.
- First-Goal publication guards remain unchanged: every output keeps
  `qualityDecision=HOLD` and `productApproval=NOT_EVALUATED`.

## Exact additive interfaces for callers

V2 item addition:

```json
{
  "schemaVersion": "rqc-turn-evaluation-item-v2",
  "factualResponseRequired": true
}
```

The field may instead be `false` or `null`. These are caller observations, and the
examples are synthetic. V1 has no such field and reports it as unknown.

New fact report fields:

```json
{
  "counts": {
    "factualResponseRequired": 1,
    "factualResponseNotRequired": 1,
    "factualResponseRequirementUnknown": 1
  },
  "metrics": {
    "observedNotApplicableRate": 0.3333333333333333
  }
}
```

New raw HUMAN diagnostic shape:

```json
{
  "judgmentId": "sha256:...",
  "itemId": "sha256:...",
  "reviewerRef": "reviewer-ref-or-null",
  "verificationStatus": "VERIFIED | UNVERIFIED | REJECTED | null",
  "sourceSystem": "source-system-or-null",
  "sourceRecordId": "source-record-or-null",
  "sourceRevision": "source-revision-or-null",
  "eligibility": "TRUSTED | EXCLUDED",
  "reason": "machine-readable-exclusion-or-null"
}
```

The shared, validated human-review view is available through
`build_product_response_snapshot(item)`. Its output is the exact snapshot sent within
the Judge semantic payload; `validate_product_response_evidence(judgment, snapshot)`
checks source IDs, structured-record IDs, and claim correction IDs against that view.

## TDD evidence

Initial collection RED before the v2 symbol existed:

```text
ImportError: cannot import name 'EVALUATION_ITEM_SCHEMA_VERSION_V2'
1 error during collection
```

After the additive contract unblocked collection, the four reviewed behaviors failed
on their intended paths:

```text
7 failed, 83 passed in 0.45s
```

The seven failures were the missing opportunity/NA fields, both non-VERIFIED statuses
still reaching `VALIDATED`, one absent fact dimension producing no scope, and all three
hidden HUMAN citation variants remaining trusted.

Final focused contract/report/adapter/calibration/CLI-resource result:

```text
132 passed in 0.65s
All checks passed!
```

## Packaged and operating evidence

- `synthetic-calibration-result-v1.json` was regenerated through the real `calibrate`
  API. Its v1 input items remain unchanged/unknown, and its expected result now includes
  the missing-instrument scope and empty raw HUMAN diagnostics.
- `EVALUATION-METHOD.md` documents v1 preservation, synthetic v2 known/unknown examples,
  the NA denominator, HUMAN dual trust/view requirements, the shared human review view,
  and conservative missing-scope rollup.
- No live model, Langfuse, annotation system, credential, product data, deployment,
  push, or merge was used.

## Final gate evidence

The required single installed-wheel gate ran after focused iteration:

```text
./scripts/gate_evaluation.sh
All checks passed!
298 passed, 3 skipped in 1.65s
Successfully built relationship_quest_eval-0.1.0-py3-none-any.whl
```

The same gate inspected packaged resources, installed the wheel in a clean virtual
environment, and replayed validation, model dry-run, deterministic report, empty
calibration, score dry-run, and missing-config exit code 2 from a foreign working
directory with a minimal environment. The three skips are the existing optional
cross-repository runtime probes.

A fresh image was built with no layer-cache reuse:

```text
docker build --no-cache --tag relationship-quest-eval:final-fix-1-20260909 .
image ID sha256:efed6136a34dfa3e9c9decc8958e698498983323318c686fc70b011ef6b33bce
```

The required container replay completed with exit code 0:

```text
./scripts/gate_evaluation_container.sh relationship-quest-eval:final-fix-1-20260909
```

The gate ran as UID/GID `65532`, with `--network none`, a read-only root filesystem,
read-only mounted inputs, and temporary writable outputs. It replayed the same commands
and full expected report/calibration comparisons, including the permanent HOLD guards.
