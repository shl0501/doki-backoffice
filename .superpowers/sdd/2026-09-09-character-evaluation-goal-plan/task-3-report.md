# Task 3 report: deterministic calibration and evaluation reporting

Status: `DONE`

## Implemented files

- `eval-svc/src/relationship_quest_eval/evaluation_report.py`
  - Adds `build_evaluation_report(records, policy)` over a complete, validated frozen
    item universe.
  - Validates either raw T1 judgments or the `judgment` member of a T2 result envelope.
  - Requires a predeclared expected Judge spec per dimension and either one attempt per
    item or an explicit item-to-attempt selection map.
  - Rejects out-of-universe judgments, conflicting attempt identities, incompatible
    item/judgment identities, and undeclared Judge specs.
  - Counts absent outcomes as pending instead of silently dropping them.
  - Reports sequential acceptability, partial ordinal grades, fact decisions,
    NA/ABSTAIN/ERROR/PENDING, lineage, split knowledge, stimulus and judgment origins,
    descriptive clustered uncertainty, and denominators by conversation length
    separately without splitting the primary cohort.
- `eval-svc/src/relationship_quest_eval/judge_calibration.py`
  - Adds `calibrate(frozen_items, human_records, judge_records, policy)`.
  - Matches HUMAN and Judge records only after T1 validation against the same frozen
    item/snapshot/unit/dimension/rubric/evidence view.
  - Treats a separately supplied trusted HUMAN inventory as the annotation trust
    boundary; `verificationStatus=VERIFIED` inside a judgment has no authority alone.
  - Retains raw trusted label identities, deduplicates votes by reviewer, resolves only
    an explicitly inventoried adjudication or unanimous independent decisions, and
    preserves an ACCEPTABLE 2/3 disagreement as grade-unresolved. Conflicting revision
    histories from one reviewer leave the item unresolved unless an adjudication exists.
  - Computes BAD and fact confusion matrices, precision, recall, false-negative and
    false-positive rates/item references, Judge coverage, ordinal confusion and
    disagreement, and deterministic stratified cluster-bootstrap descriptions.
  - Revalidates every supplied full `JudgeSpec` with `JudgeSpec.from_dict` and binds
    stability diagnostics to the same item context and `(dimension, judgeSpecId)`.
  - Separates different product/split/instrument scopes rather than pooling them while
    allowing exact-matched items with distinct snapshots inside the same scope.
  - Evaluates only caller-predeclared metric limits bound to a separate frozen policy
    approval record and a versioned, content-bound development/holdout family manifest.
    Qualification is computed per product/instrument scope and rolls up conservatively.
    Missing provenance, full JudgeSpec, population/split binding, lineage, stability,
    uncertainty, or applicable metric evidence leaves calibration
    `NOT_VALIDATED`/`INSUFFICIENT`.
- `eval-svc/tests/evaluation_reporting_support.py`
  - Builds T1-valid frozen calculation fixtures without introducing production helpers.
- `eval-svc/tests/test_evaluation_report.py`
  - Adds ten focused aggregation and validation tests.
- `eval-svc/tests/test_judge_calibration.py`
  - Adds twenty focused calibration, provenance, stability, scope, and attempt tests.

No model, credential, annotation service, product data, Langfuse, network, scheduler,
deployment, or publication access occurred.

## Public interfaces and exact T4 input shapes

The reporting records envelope is:

```json
{
  "frozenItems": ["<T1 evaluation item objects>"],
  "judgments": ["<T1 judgment objects or T2 result envelopes containing judgment>"]
}
```

The exact runnable calculation-only report policy for
`synthetic-report-input-draft.json` is:

```json
{
  "schemaVersion": "rqc-evaluation-report-policy-v1",
  "policyId": "synthetic-calculation-policy",
  "policyVersion": "1",
  "attemptSelection": {
    "mode": "REQUIRE_SINGLE",
    "selectedAttemptIds": {}
  },
  "expectedJudgeSpecIds": {
    "sequential_fit": "synthetic-judge-spec-v1"
  },
  "uncertainty": {
    "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
    "samples": 1000,
    "confidence": 0.95,
    "seed": 7
  }
}
```

For retries, replace `attemptSelection` with this exact form and include every item
whose selected attempt is needed:

```json
{
  "mode": "EXPLICIT",
  "selectedAttemptIds": {
    "sha256:item-content-identity": "persisted-attempt-id"
  }
}
```

The exact calculation-only calibration policy shape is:

```json
{
  "schemaVersion": "rqc-judge-calibration-policy-v1",
  "policyId": "calculation-only-calibration-policy",
  "policyVersion": "1",
  "attemptSelection": {
    "mode": "REQUIRE_SINGLE",
    "selectedAttemptIds": {}
  },
  "humanResolution": "UNANIMOUS_OR_ADJUDICATED",
  "trustedHumanRecords": [],
  "judgeSpecs": [],
  "stabilityDiagnostics": [],
  "qualification": null,
  "policyApproval": null
}
```

This last policy is intentionally not empirical evidence. It permits honest structural
processing and returns `NOT_VALIDATED`/`HOLD`; synthetic judgments are excluded from
the HUMAN and LLM calibration roles.

Each trusted inventory entry has this exact closed shape:

```json
{
  "judgmentId": "sha256:content-addressed-human-judgment",
  "sourceSystem": "trusted-annotation-system",
  "sourceRecordId": "original-record-id",
  "sourceRevision": "original-record-revision",
  "itemId": "sha256:frozen-item-identity",
  "snapshotId": "sha256:frozen-snapshot-identity",
  "rubricVersion": "rqc-turn-evaluation-rubric-v1",
  "recordRole": "INDEPENDENT"
}
```

`recordRole` is `INDEPENDENT` or `ADJUDICATION`. The inventory is a caller-supplied
trusted boundary. The code content-binds it and checks it structurally; it does not
claim cryptographic signing, remote lookup, or authenticity verification.

An empirical `qualification` object has the following exact closed fields:

```json
{
  "useCase": "REVIEW_TRIAGE",
  "evaluationPopulation": {
    "populationId": "approved-population-id",
    "populationVersion": "approved-population-version",
    "purpose": "EMPIRICAL_CALIBRATION",
    "sourceSystem": "trusted-population-registry",
    "sourceRecordId": "population-record-id",
    "sourceRevision": "population-record-revision",
    "itemIdsSha256": "canonical_sha256(sorted frozen item IDs)"
  },
  "familySplitManifest": {
    "manifestId": "approved-split-manifest-id",
    "manifestVersion": "approved-split-manifest-version",
    "sourceSystem": "trusted-dataset-registry",
    "sourceRecordId": "split-record-id",
    "sourceRevision": "split-record-revision",
    "developmentFamilyIds": ["development-family-id"],
    "holdoutFamilyIds": ["holdout-family-id"],
    "holdoutItemIds": ["sha256:held-out-item-identity"],
    "manifestSha256": "canonical_sha256(all preceding manifest fields)"
  },
  "heldOutSplit": {
    "name": "approved-held-out-name",
    "assignmentVersion": "approved-assignment-version",
    "samplingPolicyId": "approved-sampling-policy-id",
    "samplingPolicyVersion": "approved-sampling-policy-version"
  },
  "minimumIndependentFamilies": 2,
  "metricLimits": {
    "badFalseNegativeRate": {
      "direction": "MAXIMUM",
      "value": 0.1
    }
  },
  "uncertainty": {
    "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
    "samples": 10000,
    "confidence": 0.95,
    "seed": 0
  }
}
```

The numeric values above demonstrate JSON types only and are not shipped product
thresholds. T4 documentation must tell operators to substitute an actually approved,
pre-run policy. The caller supplies the population, split manifest, and approval as
trusted boundaries. The implementation validates their closed schemas and content
bindings but does not contact or authenticate an external registry. Development and
holdout family arrays must be nonempty and disjoint; holdout family/item membership
must exactly match the frozen evaluation universe. Supported use cases are `REVIEW_TRIAGE`,
`OPERATING_QUALITY_ESTIMATION`, and `CANDIDATE_ADOPTION`. Supported metric-limit keys
are `badFalseNegativeRate`, `badFalsePositiveRate`, `badJudgeCoverage`,
`ordinalDisagreementRate`, `ordinalJudgeCoverage`, `factFalseNegativeRate`,
`factFalsePositiveRate`, and `factJudgeCoverage`; directions are `MAXIMUM` or
`MINIMUM`, and values are in `[0,1]`.

The separate `policyApproval` must contain source system/id/revision, approver,
timezone-aware approval time, and `qualificationSha256` equal to
`canonical_sha256(qualification)`. It is also a caller-supplied trusted boundary, not
a remote-verification claim. `approvedAt` must be strictly earlier than the earliest
supplied held-out LLM judgment, including retries excluded by attempt selection. HUMAN
annotations may predate approval. `judgeSpecs` contains complete T2
`JudgeSpec.as_dict()` documents. Stability diagnostics use the closed fields
`diagnosticId`, `kind`, `status`, `itemRefs`, `judgeSpecId`, `unit`, `dimension`,
`rubricVersion`, and `evidenceView`.

Each calibration scope now exposes these qualification fields for T4:

```json
{
  "calibrationStatus": "VALIDATED | INSUFFICIENT | NOT_VALIDATED",
  "qualificationReasons": ["stable machine-readable reason"],
  "qualification": {
    "minimumIndependentFamilies": 2,
    "metricEvaluations": [
      {
        "metric": "badFalseNegativeRate",
        "applicability": "APPLICABLE | NOT_APPLICABLE",
        "point": 0.05,
        "comparisonValue": 0.09,
        "direction": "MAXIMUM",
        "limit": 0.1,
        "uncertaintyStatus": "DESCRIPTIVE",
        "passed": true
      }
    ]
  }
}
```

If an applicable metric lacks a denominator or meaningful clustered uncertainty,
`comparisonValue` and `passed` are `null` and the scope is insufficient. Metrics from
the other dimension are reported as `NOT_APPLICABLE`; they do not fail the scope. A
scope with no applicable metric cannot validate. Coverage limits remain descriptive
prerequisites and cannot be the only qualification evidence: every scope also needs at
least one applicable error/ordinal metric with `DESCRIPTIVE` clustered uncertainty.

## Synthetic worked report result

Running the prepared calculation-only fixture with the report policy above produced:

```json
{
  "executionStatus": "COMPLETED",
  "calibrationStatus": "NOT_VALIDATED",
  "qualityDecision": "HOLD",
  "productApproval": "NOT_EVALUATED",
  "counts": {
    "frozenItems": 10,
    "eligible": 10,
    "acceptabilityResolved": 8,
    "bad": 2,
    "acceptable": 6,
    "acceptabilityUnresolved": 2,
    "gradeResolved": 6,
    "gradeUnresolvedAcceptable": 2,
    "pending": 2,
    "error": 0,
    "abstain": 0,
    "notApplicable": 0
  },
  "metrics": {
    "observedBadRate": 0.25,
    "missingLabelSensitivity": [0.2, 0.4],
    "meanGrade": 2.0,
    "goodRate": 0.3333333333333333,
    "gradeCoverage": 0.75
  },
  "lineage": {
    "knownIndependentFamilies": 1,
    "unknownLineageItems": 0,
    "knownSamplingStrata": [],
    "unknownSplitItems": 10
  },
  "denominatorsByConversationLength": [
    {
      "conversationLengthTurns": 1,
      "frozenItems": 1,
      "eligible": 1,
      "acceptabilityResolved": 1,
      "acceptabilityUnresolved": 0,
      "gradeResolved": 1,
      "gradeUnresolvedAcceptable": 0,
      "notApplicable": 0
    }
  ],
  "uncertainty": {
    "status": "INSUFFICIENT",
    "method": "STRATIFIED_CLUSTER_BOOTSTRAP",
    "reasons": ["UNKNOWN_SAMPLING_STRATUM"],
    "interval": null
  }
}
```

The fixture's one repeated scenario family and `UNKNOWN` stratum cannot establish an
independent-sample interval. The helper's estimand is the TURN-weighted resolved-row
mean after resampling whole scenario clusters within each declared stratum. Every
interval reports this assumption and that it is descriptive, not a bound on unseen
rare errors. One-family strata and zero-width intervals are `INSUFFICIENT` for
qualification even when a numeric interval can be calculated.

## Qualification behavior and limits

- `executionStatus`, `calibrationStatus`, `qualityDecision`, and `productApproval` are
  separate fields.
- `build_evaluation_report` has no authority to infer calibration, so its status is
  `NOT_VALIDATED` and its quality decision is `HOLD`.
- `calibrate` can return `VALIDATED` only when the caller supplies separately bound
  pre-run policy approval, exact evaluation population and held-out split manifest,
  trusted HUMAN inventory, full content-validated Judge specs, sufficient known
  independent families/strata, scope-matched stability evidence, meaningful clustered
  uncertainty, and all applicable predeclared limits pass in every product/instrument
  scope.
- Every scope reports its own status, reasons, metric applicability, uncertainty
  status, and verdict. Top-level `VALIDATED` requires every scope to be `VALIDATED`.
- Conversation-length rows preserve frozen, human-resolved, Judge-comparable, and
  unresolved denominators without turning lengths into separate qualification scopes.
- The first Goal always returns `qualityDecision=HOLD` and
  `productApproval=NOT_EVALUATED`, including when a calibration scope reaches
  `VALIDATED`. Calibration of both implemented dimensions does not approve character
  appeal, naturalness, session quality, product publication, or a product contract.
- Stimulus/item origins and HUMAN annotation origins are reported separately. An
  authored or model-generated frozen response can receive real HUMAN review later;
  item origin alone is not used as a proxy for annotation authenticity.
- Missing HUMAN or Judge decisions reduce the applicable coverage denominator. A
  HUMAN 2/3 disagreement retains ACCEPTABLE for BAD detection and remains unresolved
  for ordinal statistics.

## TDD evidence

Initial RED, before either production module existed:

```text
.venv/bin/pytest -q tests/test_evaluation_report.py tests/test_judge_calibration.py

ERROR tests/test_evaluation_report.py
ModuleNotFoundError: No module named 'relationship_quest_eval.evaluation_report'
ERROR tests/test_judge_calibration.py
ModuleNotFoundError: No module named 'relationship_quest_eval.judge_calibration'
2 errors in 0.06s
```

Focused RED/GREEN corrections during implementation included:

```text
# Product scopes were incorrectly pooled before the scope key correction.
1 failed, 9 deselected in 0.04s

# Fact provenance counts included another dimension before scope filtering.
1 failed, 10 deselected in 0.05s

# Stability accepted a different Judge spec before exact scope binding.
1 failed, 14 passed in 0.10s

# Review round 1 began with approval timing, split manifest, per-scope evidence,
# coverage-only, HUMAN revision, conversation-length, null verdict, and raw-row probes.
8 failed, 19 passed in 0.14s

# A final scope-local stability probe caught global cross-scope reason leakage.
1 failed in 0.05s

# A distinct-snapshot cohort probe caught snapshot identity in the report scope key.
1 failed in 0.03s
```

Final focused result before the single full check:

```text
.venv/bin/pytest -q tests/test_evaluation_report.py tests/test_judge_calibration.py
..............................
30 passed in 0.09s

.venv/bin/ruff check src/relationship_quest_eval/evaluation_report.py \
  src/relationship_quest_eval/judge_calibration.py \
  tests/evaluation_reporting_support.py tests/test_evaluation_report.py \
  tests/test_judge_calibration.py
All checks passed!
```

## Full verification

The initial implementation full-suite and Ruff run was:

```text
.venv/bin/pytest -q && .venv/bin/ruff check .
263 passed, 3 skipped in 0.73s
All checks passed!
```

The three skips are the existing optional cross-repository runtime probes. Packaging
did not change, so the wheel gate was not rerun.

The requested single full-suite and Ruff run after review-fix focused iteration was:

```text
.venv/bin/pytest -q && .venv/bin/ruff check .
272 passed, 3 skipped in 0.83s
All checks passed!
```

## Self-review

- The two production files are intentionally self-contained because the task names
  these two modules and requires explicit closed policy validation, provenance
  resolution, dimension statistics, uncertainty, and qualification gates. No third
  production framework was introduced.
- Tests use real T1 validators, real T2 `JudgeSpec` validation, and the existing cluster
  bootstrap. They do not mock calculated answers.
- Tests and the prepared fixture demonstrate engineering behavior only. They do not
  establish HUMAN authenticity, approval authenticity, Judge accuracy, model quality,
  policy suitability, deployment readiness, or product qualification.
- No concrete self-review defect remains after the review-round focused checks. The
  first Goal still publishes no result and always returns `qualityDecision=HOLD`.
