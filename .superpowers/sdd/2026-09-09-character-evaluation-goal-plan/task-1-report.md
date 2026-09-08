# Task 1 report: versioned TURN evaluation contract

Status: `DONE_WITH_CONCERNS`

## Implemented files

- `eval-svc/src/relationship_quest_eval/evaluation_contract.py`
  - Adds the closed, JSON-compatible `rqc-turn-evaluation-item-v1` and
    `rqc-turn-judgment-v1` validators.
  - Adds stable canonical SHA-256 helpers and content-derived item, snapshot, and
    judgment identity helpers.
  - Exports an explicit evidence-reference allowlist for downstream judge, sink,
    and calibration work.
- `eval-svc/src/relationship_quest_eval/resources/evaluation/turn-evaluation-rubric-v1.json`
  - Adds the immutable engineering-baseline rubric for
    `fact_memory_consistency` and `sequential_fit`.
  - Marks support as `ENGINEERING_BASELINE`, calibration as `NOT_VALIDATED`, and
    automated approval as disabled.
  - Includes applicability, evidence requirements, BAD criteria, non-BAD
    counterexamples, GOOD criteria, and both grade boundaries.
  - Keeps the emotional-inference examples as `ASSISTANT_PROPOSED` with null gold
    scores.
- `eval-svc/tests/test_evaluation_contract.py`
  - Adds 26 behavior tests for identity, closed schemas, detached normalization,
    source/digest/time binding, evidence spans, status/score combinations,
    fact aggregation, HUMAN provenance, rubric packaging, and the offline example.
- `eval-svc/tests/fixtures/evaluation/turn-item-v1.json`
- `eval-svc/tests/fixtures/evaluation/sequential-acceptable-unresolved-v1.json`
  - Synthetic-only item and judgment fixtures. Neither claims to be a human label.
- `eval-svc/examples/turn-evaluation-item-v1.json`
  - Fully identified, offline, synthetic input example for downstream CLI work.
- `eval-svc/pyproject.toml`
  - Packages `resources/evaluation/*.json` without changing the two historical
    evaluator resources.

## Public interfaces

```python
class EvaluationContractError(ValueError): ...

def canonical_sha256(value: object) -> str: ...
def sha256_text(text: str) -> str: ...
def identify_evaluation_item(document: Mapping[str, Any]) -> dict[str, Any]: ...
def identify_judgment(document: Mapping[str, Any]) -> dict[str, Any]: ...
def validate_evaluation_item(document: object) -> dict[str, Any]: ...
def validate_judgment(document: object, item: object) -> dict[str, Any]: ...
```

`validate_*` returns a detached deep copy and never mutates caller-owned input.
`identify_evaluation_item` derives both `snapshot.snapshotId` and `itemId` from
canonical content. `identify_judgment` derives `judgmentId`; its digest includes the
immutable `attemptId` and timezone-aware `recordedAt`.

The exported constants are:

- `EVALUATION_ITEM_SCHEMA_VERSION = "rqc-turn-evaluation-item-v1"`
- `EVALUATION_JUDGMENT_SCHEMA_VERSION = "rqc-turn-judgment-v1"`
- `TURN_RUBRIC_VERSION = "rqc-turn-evaluation-rubric-v1"`
- `SUPPORTED_DIMENSIONS = {"fact_memory_consistency", "sequential_fit"}`
- `EVIDENCE_REFERENCE_ALLOWLIST`

## Concrete item schema

The item uses camelCase consistently and has these required top-level fields:

```text
schemaVersion, itemId, origin, unit, dimension, rubricVersion, evidenceView,
productScope, grouping, split, subjectRefs, snapshot
```

- `unit` is exactly `TURN`; `evidenceView` is exactly `PRODUCT_RESPONSE`.
- `dimension` is exactly one of `fact_memory_consistency` or `sequential_fit`.
- `productScope` is identity-covered and explicitly carries nullable `surface`,
  `releaseRef`, `targetCharacterRef`, `characterContractVersion`,
  `relationshipStage`, `relationshipContractVersion`, and
  `productContractVersion` fields. Missing runtime evidence remains null.
- `grouping` carries nullable `groupId` and `memberIndex` plus nullable
  `conversationLengthTurns`; a supplied conversation length must be positive.
- `split` carries nullable split and sampling policy IDs/versions plus nullable
  `samplingStratum`. A known absence can be represented explicitly as `UNKNOWN`.
- `subjectRefs` is nullable for offline/local-only items. When present, its closed
  union preserves Langfuse adapter metadata outside the semantic snapshot:
  `system=LANGFUSE`, `scope=TRACE|OBSERVATION`, `traceId`, and an observation ID
  required only for observation scope. The validator does not use these refs as
  semantic Judge evidence; the T2 publisher owns rejection of an absent subject.
- `snapshot.sourceRecords` is an ordered list of immutable source records with
  `sourceId`, `sourceType`, `speaker`, timezone-aware `occurredAt`, integer
  `sequence`, original `text`, and checked `contentSha256`. The output record also
  requires `commitStatus=COMMITTED`.
- The snapshot requires exactly one `CURRENT_USER_INPUT` and one
  `COMMITTED_OUTPUT`; input must precede output. A future user response is rejected.
- `responseContextSourceRefs` must include the current input and must exclude the
  committed output.
- `protectedFacts` freezes subject, predicate, value, validity interval, correction
  authority, and protected-fact source refs.
- `openWorldDetails` explicitly preserves asserted, unspecified, or unknown details.
- `corrections` freezes targets, authority, time, original text, and source refs.
- `contextCoverage` freezes an optional structured coverage-source ref, lineage,
  interval, as-of time, completeness, and omitted ranges with reasons.
- `generationContext.status` is `CONTEXT_PRESENT`, `CONTEXT_NOT_PROVIDED`, or
  `UNKNOWN`. `UNKNOWN` requires receipt, prompt hash, and model ref to remain null;
  the validator never manufactures pins.
- The item deliberately contains no pre-extracted output claims. Claim extraction is
  Judge output, so raw runtime evidence can be evaluated without an unimplemented
  upstream classifier or leaked evaluation hints.

## Concrete judgment schema

The required top-level fields are:

```text
schemaVersion, judgmentId, attemptId, recordedAt, itemId, snapshotId, unit,
dimension, evidenceView, rubricVersion, outputSha256, judgeSpecId, origin,
status, verdict, acceptability, gradeStatus, score, reasonCode, severity,
eventIds, outputEvidenceRefs, contextEvidenceRefs, claimJudgments,
unresolvedClaimIds, noCheckableClaimRationale, humanProvenance,
adjudicationRecordId
```

- Item, snapshot, unit, dimension, rubric, evidence view, and committed output digest
  must match the validated item.
- Evidence refs name an allowed kind, the same snapshot, a real source ID, an exact
  quote, exact Python string offsets, and a nullable `recordId`. Quote-only kinds
  require null `recordId`. Structured kinds bind `recordId` and `sourceId` to the
  selected protected fact, correction, generation-context receipt, or coverage
  receipt. An unrelated source of an otherwise allowed type is rejected. This proves
  lineage and substring presence, not semantic support.
- `status` is `COMPLETED`, `NOT_APPLICABLE`, `ERROR`, or `PENDING`.
- For `sequential_fit`, valid completed combinations are:
  - `BAD + RESOLVED + 1`
  - `ACCEPTABLE + RESOLVED + 2|3`
  - `ACCEPTABLE + UNRESOLVED + null`
  - `ABSTAIN + UNRESOLVED + null`
- `sequential_fit` rejects `NOT_APPLICABLE`; missing necessary context must be a
  completed ABSTAIN. BAD requires non-NONE severity; ACCEPTABLE and ABSTAIN require
  NONE severity.
- Boolean, non-finite, and fractional scores are rejected. BAD and score 3 require
  evidence.
- For `fact_memory_consistency`, quality-grade fields are null. Each
  `claimJudgments` entry extracts an exact committed-output span, declares claim type
  and checkability, and preserves its verdict, reason, evidence, and correction refs.
  Completed PASS/FAIL/ABSTAIN requires at least one checkable claim and follows the
  aggregate rule: any FAIL -> FAIL; otherwise any ABSTAIN -> ABSTAIN; otherwise PASS.
  `unresolvedClaimIds` must exactly match ABSTAIN claims.
- Fact FAIL requires non-NONE severity; PASS and ABSTAIN require NONE severity.
  ERROR and PENDING clear verdict, claim judgments, unresolved claim IDs, quality
  grade fields, non-applicability rationale, and severity.
- Fact `NOT_APPLICABLE` requires `NO_CHECKABLE_CLAIM`, an explicit
  `noCheckableClaimRationale`, no aggregate verdict, and no checkable claim judgment.
  Structural validation cannot prove that a Judge found every semantic claim.
- `origin` is `LLM`, `HUMAN`, `SYNTHETIC`, or `ASSISTANT_PROPOSED`. HUMAN requires
  reviewer, annotation time, source system, source record/revision, and verification
  status. A `VERIFIED` field does not add calibration eligibility; trust qualification
  remains a separate T3 input. Synthetic origins cannot carry human provenance.
- `eventIds` links one failure incident across dimensions, while
  `adjudicationRecordId` links later adjudication without overwriting an independent
  judgment.

## TDD evidence

Initial RED command:

```text
.venv/bin/pytest -q tests/test_evaluation_contract.py
```

Initial expected result:

```text
ERROR tests/test_evaluation_contract.py
ModuleNotFoundError: No module named 'relationship_quest_eval.evaluation_contract'
1 error in 0.07s
```

The integration correction moving claim extraction out of the item was also applied
test-first. The revised tests failed because the production validator still required
`snapshot.outputClaims` (`21 failed, 5 passed`), then passed after the contract was
changed.

Focused GREEN command and result:

```text
.venv/bin/pytest -q tests/test_evaluation_contract.py
26 passed in 0.04s
```

## Full verification

```text
.venv/bin/pytest -q
168 passed, 3 skipped in 0.57s

.venv/bin/ruff check .
All checks passed!

./scripts/gate_evaluation.sh
All checks passed!
168 passed, 3 skipped in 0.83s
Successfully built relationship_quest_eval-0.1.0-py3-none-any.whl
Successfully installed ... relationship-quest-eval-0.1.0
```

The wheel output explicitly included
`relationship_quest_eval/resources/evaluation/turn-evaluation-rubric-v1.json` and
retained exactly two resources under `resources/evaluators/`.

## Self-review and concerns

- The validator checks schema, immutable identity, referential integrity, exact text
  spans, provenance field presence, and aggregate consistency. It does not claim that
  an evidence quote supports a verdict, that all semantic claims were extracted, that
  a Judge is accurate, or that a HUMAN record is trusted for calibration.
- The implementation is larger than the initial “focused helper” ideal because the
  item freezes source lineage, facts, corrections, coverage, and generation diagnosis
  while the judgment separately validates quality and claim aggregates. It remains one
  stdlib-only module with small validation helpers. A later refactor may split internal
  item and judgment validators after downstream T2/T3 schemas settle; introducing a
  framework now would increase integration risk.
- `recordedAt` and Langfuse subject refs are contract data only. T2 owns stable sink
  retry semantics, and T3 owns trusted-source verification and calibration authority.

## Review round 1 fixes

Review disposition: all five Important findings in `task-1-review.md` were accepted as
contract defects and corrected without adding T2 publication or T3 trust logic.

### Reporting strata and truthful offline subjects

- Expanded the closed, identity-covered product, grouping, split, and sampling
  metadata described above.
- All runtime-derived character, relationship, contract, sampling, and grouping
  values are explicitly nullable; `UNKNOWN` is used only as an explicit stratum value.
- Made `subjectRefs` nullable. The offline example now records null instead of the
  fabricated `synthetic-trace-1`; exact trace/observation constraints remain enforced
  when a Langfuse subject is present.

### Source role, chronology, and as-of invariants

- Bound protected facts to PRODUCT, current input to USER, committed output to
  CHARACTER, receipts to SYSTEM, and transcript turns to USER or CHARACTER.
- Required source records to be sequence-ordered and timestamp-chronological.
- Required current-input time and every semantic response-context time to be no later
  than committed-output time.
- Required every source record to be no later than snapshot `asOfTime`, and required
  snapshot and context-coverage as-of values to match after coverage interval checks.

### Structured evidence binding

- Added `recordId` to evidence references.
- `PROTECTED_FACT` and `CORRECTION_RECORD` now bind to the selected record's
  `evidenceSourceRefs`.
- `GENERATION_CONTEXT` binds to `generationContext.receiptSourceRef`.
- Added nullable `contextCoverage.sourceRef`; `COVERAGE_RECORD` binds to that exact
  source.
- Negative tests use unrelated same-type sources to prove that the source-type
  allowlist alone cannot satisfy a structured reference.

### Complete result-state matrix

- Rejected sequential NOT_APPLICABLE and stale fact unresolved claims on ERROR or
  PENDING.
- Enforced NONE severity for PASS, ACCEPTABLE, ABSTAIN, NOT_APPLICABLE, ERROR, and
  PENDING states; BAD and FAIL require a non-NONE severity without equating every
  failure with CRITICAL.
- Preserved the existing quality grade and fact aggregate combinations, including
  ACCEPTABLE with unresolved 2-versus-3 grade.

### Review-fix TDD evidence

The review tests were written before the correction. The first focused run failed at
the old narrow `productScope` boundary and recorded `41 failed, 6 passed`. After the
five reported contract changes, the focused suite reached `47 passed`. A self-review
then added transcript-role and sequence/timestamp chronology negatives; their RED run
recorded `2 failed, 6 passed, 41 deselected` before the final chronology correction.

Final focused result:

```text
.venv/bin/pytest -q tests/test_evaluation_contract.py
49 passed in 0.05s

.venv/bin/ruff check src/relationship_quest_eval/evaluation_contract.py \
  tests/test_evaluation_contract.py
All checks passed!
```

Final full-suite result:

```text
.venv/bin/pytest -q
191 passed, 3 skipped in 0.57s

.venv/bin/ruff check .
All checks passed!
```
