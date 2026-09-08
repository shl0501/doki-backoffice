# TURN evaluation method and operator runbook

This service provides a bounded batch/CLI evaluation core. An operator freezes TURN
inputs, validates a complete Judge specification, optionally runs one explicitly
authorized model attempt, retains every attempt, builds a deterministic report, and can
submit one acknowledged Langfuse score event. It does not provide a scheduler, queue
consumer, online sampling policy, annotation UI, product release gate, or deployment.

## What is evaluated

The unit is one committed `TURN` response viewed as `PRODUCT_RESPONSE`. Existing
`rqc-turn-evaluation-item-v1` artifacts remain valid and retain their original identities;
their factual-response opportunity is unknown. The additive
`rqc-turn-evaluation-item-v2` adds the identity-bound caller observation
`factualResponseRequired`, whose value is `true`, `false`, or `null`. It is never inferred
from claims, NA, HUMAN labels, or semantic text. These two explicit synthetic fragments
show known and unknown v2 observations:

```json
{"schemaVersion":"rqc-turn-evaluation-item-v2","factualResponseRequired":true}
{"schemaVersion":"rqc-turn-evaluation-item-v2","factualResponseRequired":null}
```

A complete synthetic v1 example is packaged as
`resources/examples/synthetic-turn-item-v1.json`. Its content-derived `itemId` binds the
item metadata and its `snapshotId` binds the source records, current input, committed
output, facts, corrections, coverage, and generation-context diagnosis. Source records
must be committed, ordered, timestamped, and content-hashed. A future user response is
not valid evidence. `factualResponseRequired` is reporting metadata and is omitted from
the Judge payload.

The two supported dimensions are:

- `fact_memory_consistency`: checks claims in the committed response against frozen facts,
  shared memory, corrections, and known coverage. PASS, FAIL, ABSTAIN, NOT_APPLICABLE,
  ERROR, and PENDING remain distinct.
- `sequential_fit`: checks whether the response fits the preceding interaction. BAD has
  grade 1. ACCEPTABLE may have a resolved grade 2 or 3, or preserve an unresolved 2↔3
  boundary. ABSTAIN, ERROR, and PENDING remain unresolved.

These dimensions do not measure character appeal, prose naturalness, long-session quality,
or the complete product contract. A valid result therefore keeps `qualityDecision=HOLD`
and `productApproval=NOT_EVALUATED` for this first Goal.

The frozen rubric is `rqc-turn-evaluation-rubric-v1`. Its packaged JSON and canonical hash
are embedded in every `rqc-turn-judge-spec-v1`. A JudgeSpec also binds the provider
endpoint, exact model, prompt text/version/hash, input serializer, strict output schema,
abstention semantics, output-token limit, timeout, and reasoning effort. Credentials are
constructor-only data and never belong in the spec or result.

## Judgment and denominator rules

A `rqc-turn-judgment-v1` is accepted only after matching the item ID, snapshot ID,
dimension, rubric, evidence view, committed-output digest, and exact evidence spans. A
model response that cannot be safely interpreted is retained as an ERROR judgment rather
than dropped.

For sequential fit, let `E` be eligible items, `A` be items whose BAD/ACCEPTABLE decision
is resolved, `B` be BAD items, and `G` be items whose 1/2/3 grade is resolved. The observed
BAD rate is `B/A`. The missing-label sensitivity range is `[B/E, (B + E - A)/E]`. Ordinal
means and GOOD rates use `G`; grade coverage is `G/A`. An ACCEPTABLE 2↔3 disagreement adds
to `A` while remaining outside `G`.

For fact memory, NOT_APPLICABLE is outside the eligible decision denominator. ABSTAIN,
ERROR, PENDING, and a missing result stay in the eligible but unresolved denominator.
`observedNotApplicableRate` is the observed NOT_APPLICABLE count divided by all frozen
fact items, including pending outcomes; it is null only for an empty fact scope. Reports
separately count `factualResponseRequired`, `factualResponseNotRequired`, and
`factualResponseRequirementUnknown`, including by conversation length. A required
opportunity with a NOT_APPLICABLE output remains an observed evasive/NA case; the system
does not infer FAIL or BAD from that pairing. Report and calibration artifacts retain the
complete frozen universe so missing outcomes cannot disappear from rates.

The packaged calculation example has 10 eligible items, 8 resolved acceptability labels,
2 BAD labels, 2 unresolved acceptability outcomes, 6 resolved grades, and 2 partial
ACCEPTABLE grades. Its observed BAD rate is 0.25 and sensitivity range is `[0.2, 0.4]`.
The exact full report is `synthetic-report-result-v1.json`; this is synthetic calculation
coverage, not a product-quality measurement.

## Install and locate packaged examples

Python 3.12 is required. From `eval-svc`:

```bash
uv sync --locked
uv run relationship-quest-eval --help
```

After wheel installation, locate the immutable examples without assuming a source checkout:

```bash
EXAMPLE_ROOT="$(python -c 'from importlib.resources import files; print(files("relationship_quest_eval").joinpath("resources/examples"))')"
```

The example JudgeSpec uses the literal model name `fixture-model-never-execute` and a
`.test` endpoint. It exists only to prove offline validation and planning. It is not a live
model default or a qualified Judge.

## Freeze a real JudgeSpec

Do not edit the model, endpoint, prompt, or hashes inside an existing spec. Create a new
content-addressed spec after choosing the real pinned model and explicit endpoint. The
following skeleton prints a new document; replace every `CHOOSE_*` value before use:

```bash
python - <<'PY'
import json
from importlib.resources import files
from relationship_quest_eval.judge_adapter import (
    JUDGE_INPUT_SERIALIZER_VERSION,
    JUDGE_OUTPUT_SCHEMA_VERSION,
    JudgeSpec,
)

rubric = json.loads(
    files("relationship_quest_eval")
    .joinpath("resources/evaluation/turn-evaluation-rubric-v1.json")
    .read_text(encoding="utf-8")
)
spec = JudgeSpec.create(
    dimension="CHOOSE_fact_memory_consistency_OR_sequential_fit",
    model="CHOOSE_EXACT_PINNED_MODEL",
    provider_base_url="https://CHOOSE_EXPLICIT_PROVIDER_ENDPOINT",
    prompt_version="CHOOSE_VERSION",
    instructions="CHOOSE_REVIEWED_INSTRUCTIONS",
    rubric=rubric,
    serializer_version=JUDGE_INPUT_SERIALIZER_VERSION,
    output_schema_version=JUDGE_OUTPUT_SCHEMA_VERSION,
    abstention_semantics="CHOOSE_REVIEWED_ABSTENTION_RULE",
    max_output_tokens=CHOOSE_POSITIVE_INTEGER,
    timeout_seconds=CHOOSE_POSITIVE_NUMBER,
    reasoning_effort="CHOOSE_minimal_low_medium_OR_high",
)
print(json.dumps(spec.as_dict(), ensure_ascii=False, sort_keys=True, indent=2))
PY
```

Review and store that complete output as immutable input. A changed value creates a new
`judgeSpecId`; it is never an in-place revision.

## Offline validation and dry runs

Validate the packaged item and full spec:

```bash
relationship-quest-eval turn-validate \
  --item "$EXAMPLE_ROOT/synthetic-turn-item-v1.json" \
  --judge-spec "$EXAMPLE_ROOT/synthetic-turn-judge-spec-v1.json"
```

Build a deterministic model-request plan. No attempt ID, timestamp, credential file,
client, or network is used in this dry run:

```bash
relationship-quest-eval turn-evaluate \
  --item "$EXAMPLE_ROOT/synthetic-turn-item-v1.json" \
  --judge-spec "$EXAMPLE_ROOT/synthetic-turn-judge-spec-v1.json" \
  --output-dir ./evaluation-attempt
```

Build the complete synthetic report and empty empirical calibration:

```bash
relationship-quest-eval turn-report \
  --records "$EXAMPLE_ROOT/synthetic-report-records-v1.json" \
  --policy "$EXAMPLE_ROOT/synthetic-report-policy-v1.json" \
  --output ./synthetic-report-artifact.json

relationship-quest-eval judge-calibrate \
  --frozen-items "$EXAMPLE_ROOT/synthetic-calibration-items-v1.json" \
  --human-records "$EXAMPLE_ROOT/synthetic-empty-records-v1.json" \
  --judge-records "$EXAMPLE_ROOT/synthetic-empty-records-v1.json" \
  --policy "$EXAMPLE_ROOT/synthetic-calibration-policy-v1.json" \
  --output ./synthetic-calibration-artifact.json
```

The report/calibration envelope embeds the full canonical input, policy, and result beside
their SHA-256 identities. Re-running identical content is idempotent. A different document
at the same output path is rejected; choose a new path instead of overwriting evidence.

Plan a Langfuse score event without credentials or SDK initialization:

```bash
relationship-quest-eval turn-publish-score \
  --item "$EXAMPLE_ROOT/synthetic-score-item-v1.json" \
  --judgment "$EXAMPLE_ROOT/synthetic-score-judgment-v1.json" \
  --judge-spec "$EXAMPLE_ROOT/synthetic-turn-judge-spec-v1.json" \
  --delivery-config "$EXAMPLE_ROOT/synthetic-score-delivery-config-v1.json" \
  --output-dir ./score-submission
```

The synthetic delivery config identifies an offline event only. It is not evidence that a
matching remote score configuration exists.

## Explicit model execution

Model execution requires `--execute`, a new explicit attempt ID, a timezone-aware recorded
time, and a selected JSON config. Ambient `OPENAI_API_KEY`, generic `.env`, service-local
secrets, and Langfuse configuration are ignored.

```json
{
  "schemaVersion": "rqc-turn-model-execution-config-v1",
  "apiKey": "REDACTED",
  "providerBaseUrl": "https://the-exact-endpoint-frozen-in-the-spec"
}
```

```bash
relationship-quest-eval turn-evaluate \
  --item ./frozen-item.json \
  --judge-spec ./frozen-judge-spec.json \
  --output-dir ./evaluation-attempt \
  --execute \
  --execution-config /secure/path/model-execution.json \
  --attempt-id attempt-20260909-001 \
  --recorded-at 2026-09-09T12:00:00Z
```

The CLI validates the item, full spec, destination, attempt identity, timestamp, and entire
selected config before constructing a client. It writes an immutable reservation before
the request and a separate result afterward. Provider failures become sanitized ERROR
judgments when the T2 adapter can retain them. A process interruption after reservation
has uncertain remote state: stop, inspect the directory and provider records, and never
reuse that attempt ID. Use a new explicit attempt ID and keep both histories if policy
allows a retry. Report policy must then select attempts explicitly when more than one
exists.

## Explicit Langfuse score submission

Score execution also requires `--execute`, a new submission ID, and a selected config:

```json
{
  "schemaVersion": "rqc-turn-langfuse-execution-config-v1",
  "publicKey": "REDACTED",
  "secretKey": "REDACTED",
  "baseUrl": "https://the-explicit-langfuse-endpoint"
}
```

```bash
relationship-quest-eval turn-publish-score \
  --item ./frozen-item-with-langfuse-subject.json \
  --judgment ./validated-judgment-or-result-artifact.json \
  --judge-spec ./frozen-judge-spec.json \
  --delivery-config ./frozen-score-delivery-config.json \
  --output-dir ./score-submission \
  --execute \
  --langfuse-config /secure/path/langfuse-execution.json \
  --submission-id submission-20260909-001
```

Only committed-response evidence with a valid trace or observation subject can be planned.
The T2 sink preserves the score ID and event ID across retries. Each CLI submission has its
own immutable reservation and result. `API_ACCEPTED` means the ingestion response
acknowledged exactly one matching event; `remotePersistenceConfirmed` remains false because
there is no read-after-write confirmation. On timeout, interruption, or
`FAILED_UNCONFIRMED`, stop and inspect remote state. If an operator explicitly retries,
use a new submission ID so both references remain; do not reuse or overwrite the uncertain
submission.

Neither config format is dotenv. Missing, incomplete, unknown-field, or mismatched config
fails before client creation. API keys and raw provider bodies are not written to artifacts
or errors.

## HUMAN boundary and calibration

`origin=HUMAN` alone does not make a judgment trusted. Calibration accepts a label only
when its HUMAN provenance says `verificationStatus=VERIFIED` and the caller separately
supplies the exact judgment and source revision in `trustedHumanRecords`. `UNVERIFIED` and
`REJECTED` rows remain visible in `humanRecordDiagnostics` and `evidenceExclusions` but
cannot satisfy trusted-label or qualification counts. The caller owns the inventory trust
decision; the CLI does not authenticate an annotation system or turn synthetic/model
labels into HUMAN labels.

Judge and HUMAN comparisons use the same frozen PRODUCT_RESPONSE evidence graph. It
contains only sources and structured records available by the committed output time.
Trusted HUMAN citations to hidden/post-output sources, structured record IDs, or
correction IDs are excluded from comparable truth and remain visible in raw HUMAN
diagnostics. `build_product_response_snapshot` provides this exact view to an external
human-review workflow without adding an annotation UI or claiming what a reviewer saw.
Graph membership proves compatibility with the frozen comparison context, not source or
annotation authenticity.

The packaged calibration policy deliberately has empty `trustedHumanRecords`, empty
`judgeSpecs`, no stability diagnostics, `qualification=null`, and `policyApproval=null`.
Its successful calculation remains `calibrationStatus=NOT_VALIDATED` and
`qualityDecision=HOLD`.

Real qualification requires an approved policy frozen before held-out Judge execution. It
must bind the evaluation population, a content-hashed development/holdout family manifest,
exact holdout items, disjoint family inventories, a use case, applicable metric limits,
clustered uncertainty settings, full JudgeSpecs, trusted HUMAN revisions, and scope-matched
stability diagnostics. The separate approval must hash the exact qualification policy and
predate every supplied held-out LLM attempt. Thresholds must come from that approved policy;
this repository provides no product defaults.

Calibration derives expected product/dimension scopes from the complete frozen population.
If a dimension has no frozen JudgeSpec or observed Judge instrument, it still appears with
`judgeSpecId=null`, `JUDGE_INSTRUMENT_NOT_PROVIDED`, and an insufficient scope. Top-level
`VALIDATED` requires every frozen population scope to validate; an absent dimension can
never disappear from the rollup.

The supported uncertainty method is deterministic stratified cluster bootstrap. It samples
whole scenario families within declared strata and describes the TURN-weighted resolved-row
estimand. Unknown strata, too few independent families, zero-width intervals, missing
denominators, and structurally inapplicable dimensions cannot qualify evidence. The interval
is descriptive and is not a guarantee against unseen rare errors.

## Readiness meanings

- `ENGINEERING_READY`: schemas, deterministic calculations, artifact persistence, installed
  wheel replay, and isolated container execution have passed their technical checks.
- Judge qualification: a particular complete JudgeSpec has sufficient trusted held-out
  calibration for one declared use case and scope under a pre-approved policy.
- Deployment/product approval: an independent operational and product decision. It is not
  emitted by these commands.

Exit code `0` means the requested dry run or local calculation completed, or an executed
model attempt completed without an `ERROR` judgment, or an executed score submission
returned `API_ACCEPTED`. Valid `ABSTAIN` and `NOT_APPLICABLE` judgments still return `0`,
including while quality remains `HOLD`. Exit code `1` means an executed model attempt
persisted an `ERROR` judgment/provider failure, or an executed score submission persisted a
status other than `API_ACCEPTED`, such as `FAILED_UNCONFIRMED`. Exit code `2` means command
input or preflight validation failed. These codes do not imply Judge accuracy, `QUALITY_OK`,
remote persistence beyond the recorded acknowledgement, content publication, production
deployment, or product approval.

## Verification

Run the installed-wheel gate:

```bash
./scripts/gate_evaluation.sh
```

It lints and tests, builds and inspects the wheel, installs it into a clean environment, and
replays validation, model dry-run, full report, empty calibration, and score dry-run from a
foreign working directory with a minimal environment. It compares complete generated core
results with the packaged expected results and proves missing selected model config fails.

Build and run the container proof with Docker available:

```bash
docker build --tag relationship-quest-eval:local .
./scripts/gate_evaluation_container.sh relationship-quest-eval:local
```

The container check runs as the image's non-root user with `--network none`, a read-only root
filesystem, read-only mounted inputs, and temporary writable output. These checks establish
engineering behavior only. Before a real calibration, obtain separately trusted HUMAN
annotations, approve and freeze a population/split/metric policy, run the held-out Judge only
after approval, retain all attempts, and review every scope and exclusion.
