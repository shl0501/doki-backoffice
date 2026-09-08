# Runtime evaluation-input jobs

`run-runtime` collects committed character text from an explicitly isolated Relationship
Quest runtime. It does not score response quality, promote content, finalize a journey, or
make an artifact release-eligible. Use `judge-report` separately after observations have
been evaluated.

The versioned manifest supports current published character and chapter content only. It
requires opaque `datasetId` and `datasetVersion` metadata; those labels do not prove that a
dataset is valid or golden. Arbitrary prior history, candidate prompts, unpublished content,
model selection, and content revision overrides are rejected rather than ignored. See
`examples/runtime-experiment-v1.json` for the complete shape. `generateOpening: true` asks
the collector to retain the authored turn-zero opening returned by session creation, or to
launch `/opening:stream` when no authored opening exists.

First create a frozen offline plan:

```console
relationship-quest-eval run-runtime \
  --manifest examples/runtime-experiment-v1.json \
  --output-dir outputs/runtime/published-chapter-smoke
```

This step validates all fields and generation-submission limits, then creates
`frozen-manifest.json` and `plan.json` using exclusive or content-identical writes. It reads
no credentials and performs no network requests. Review both files before execution. Any
manifest or plan drift is rejected.

Execution reads only explicit evaluation runtime configuration:

```console
export RQC_EVAL_RUNTIME_BASE_URL=https://isolated-runtime.example.internal
export RQC_EVAL_RUNTIME_INTERNAL_TOKEN=replace-with-isolated-target-token
export RQC_EVAL_RUNTIME_ISOLATED=true
export RQC_EVAL_RUNTIME_IMAGE_DIGEST=sha256:operator-declared-image-digest
export RQC_EVAL_RUNTIME_TIMEOUT_SECONDS=30
export RQC_EVAL_RUNTIME_DEADLINE_SECONDS=900

relationship-quest-eval run-runtime \
  --manifest examples/runtime-experiment-v1.json \
  --output-dir outputs/runtime/published-chapter-smoke \
  --execute
```

The base URL must be an absolute HTTP(S) URL without embedded credentials, a query, or a
fragment. There is no default runtime target and the isolation assertion must be exactly
`true`. The optional image digest is an operator declaration, not runtime attestation.
Exact runtime release, prompt hash, content revision, provider, and model pins are absent
from the current public API, so the report records them as null and `verified: false`.

Execution creates `start.json` before the first request, appends session and turn evidence
to `evidence.jsonl`, then creates `final.json`. A timeout or malformed/failed terminal keeps
the known request, run, job, message, and turn identifiers in partial evidence and cannot
produce `COMPLETE`. Execution cannot resume or overwrite a started directory; choose a new
output directory for another attempt. Generated openings and user messages count toward the
adapter submission cap. That cap does not describe provider-internal retry behavior or
guarantee a spend ceiling.

The collector launches ordinary generation through `POST /messages:stream`, ignores draft
deltas and sentence segments as evaluation evidence, validates the finite generation result,
and reads `GET /v1/runs/{runId}` for exactly one matching committed character message. Its
stored text, including meaningful whitespace, is the canonical evaluation input.
