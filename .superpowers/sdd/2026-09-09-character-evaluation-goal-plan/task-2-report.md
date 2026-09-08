# Task 2 report: TURN Judge and acknowledged Langfuse score adapters

Status: `DONE_WITH_CONCERNS`

## Implemented files

- `eval-svc/src/relationship_quest_eval/judge_adapter.py`
  - Adds a frozen, content-addressed `JudgeSpec` that binds provider, endpoint,
    exact model, prompt text/hash/version, the packaged T1 rubric and hash, input
    serializer version, strict output schema and hash, abstention semantics,
    reasoning effort, token limit, and timeout.
  - Adds credential-free request planning and a blinded semantic serializer.
  - Adds one direct HTTP OpenAI Responses client using injected `httpx.Client`.
  - Adds `evaluate_item`, which returns a validated completed judgment or a
    validated score-null ERROR judgment with sanitized failure metadata.
- `eval-svc/src/relationship_quest_eval/score_sink.py`
  - Adds deterministic Langfuse score/event planning and one-event synchronous
    `api.ingestion.batch` delivery.
  - Requires an explicit trace or observation subject, config ID, environment,
    recorded judgment timestamp, and complete judgment artifact before remote access.
  - Inspects every per-event success/error and never equates API acceptance with
    confirmed persistence.
- `eval-svc/src/relationship_quest_eval/score_catalog.py`
  - Adds two new categorical config definitions under catalog generation v3 while
    preserving all legacy config names, definitions, and catalog descriptions.
- `eval-svc/tests/test_judge_adapter.py`
  - Adds 23 offline tests against the real HTTP adapter using `httpx.MockTransport`.
- `eval-svc/tests/test_score_sink.py`
  - Adds 24 offline tests using the pinned SDK event/response types and fakes that
    exposes the real `client.api.ingestion.batch` call shape.

No model, Langfuse, credential, runtime, product-data, or deployment access occurred.

## Public interfaces

```python
class JudgeAdapterError(ValueError): ...

@dataclass(frozen=True, slots=True)
class JudgeSpec:
    @classmethod
    def create(
        cls,
        *,
        dimension: str,
        model: str,
        provider_base_url: str,
        prompt_version: str,
        instructions: str,
        rubric: Mapping[str, Any],
        serializer_version: str,
        output_schema_version: str,
        abstention_semantics: str,
        max_output_tokens: int,
        timeout_seconds: float,
        reasoning_effort: str | None,
    ) -> JudgeSpec: ...

    @classmethod
    def from_dict(cls, document: object) -> JudgeSpec: ...
    def as_dict(self) -> dict[str, object]: ...

@dataclass(frozen=True, slots=True)
class JudgeRequest:
    def as_dict(self) -> dict[str, object]: ...

@dataclass(frozen=True, slots=True)
class JudgeProviderResponse:
    def as_dict(self) -> dict[str, object]: ...

@dataclass(frozen=True, slots=True)
class EvaluationResult:
    def as_dict(self) -> dict[str, object]: ...

class JudgeClient(Protocol):
    def create_response(self, request: JudgeRequest) -> JudgeProviderResponse: ...

class OpenAIResponsesJudgeClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        http_client: httpx.Client | None = None,
    ) -> None: ...
    def create_response(self, request: JudgeRequest) -> JudgeProviderResponse: ...

def judge_output_schema(dimension: str) -> dict[str, object]: ...
def serialize_judge_input(item: object, judge_spec: JudgeSpec) -> dict[str, object]: ...
def plan_evaluation_request(item: object, judge_spec: JudgeSpec) -> JudgeRequest: ...
def evaluate_item(
    item: object,
    judge_spec: JudgeSpec,
    client: JudgeClient,
    *,
    attempt_id: str | None = None,
    recorded_at: str | datetime | None = None,
) -> EvaluationResult: ...
```

The three required positional arguments remain `item`, `judge_spec`, and `client`.
T4 may supply `attempt_id` and timezone-aware `recorded_at` to persist execution
identity before a remote request. When omitted, each call creates a new UUID attempt
and current UTC timestamp. An explicit retry should use a new attempt ID; replaying a
stored result or score delivery reuses that artifact's existing identity and timestamp.

The provider endpoint root is part of `JudgeSpec` identity and request provenance.
`OpenAIResponsesJudgeClient` rejects a spec/client endpoint mismatch, a post-planning
payload mutation, or a model mismatch before sending. API keys exist only on the
client and never appear in the spec, request digest, result, or failure metadata.

```python
class ScoreSinkError(ValueError): ...

@dataclass(frozen=True, slots=True)
class ScoreDeliveryPlan:
    def as_dict(self) -> dict[str, object]: ...

@dataclass(frozen=True, slots=True)
class ScoreReference:
    def as_dict(self) -> dict[str, object]: ...

def plan_score_delivery(
    item: object,
    judgment: object,
    *,
    config_id: str,
    environment: str,
) -> ScoreDeliveryPlan: ...

def publish_judgment_score(
    item: object,
    judgment: object,
    client: Any,
    *,
    config_id: str,
    environment: str,
) -> ScoreReference: ...
```

All `as_dict` methods are JSON-compatible and detached where caller-owned mutable
data is exposed. `JudgeSpec.from_dict(spec.as_dict())` rechecks the closed schema,
every content hash, content-derived Judge identity, and the packaged immutable rubric.

## Judge request and result behavior

The client performs exactly one `POST {providerBaseUrl}/v1/responses` with:

- explicit bearer authorization, model, instructions, timeout, and output-token limit;
- `store=false`;
- no tools;
- a strict JSON Schema under `text.format`;
- optional explicitly pinned reasoning effort;
- one canonical JSON `input_text` containing only the semantic evidence view.

The blinded input excludes item identity, origin, split/group/sampling metadata,
Langfuse subjects, release/candidate data, generation receipt text, prompt hashes,
generation model references, provider display labels, existing judgments, human
labels, and expected outcomes. It retains only the applicable dimension rubric,
permitted character/relationship contract context, product facts, dialogue/current
input/committed output, corrections, and context-coverage evidence. Dialogue remains
untrusted data under the pinned instructions.

The model authors semantic fields only. The adapter adds schema identity, item and
snapshot binding, attempt, timestamp, output digest, Judge identity, `origin=LLM`,
empty event linkage, and null human/adjudication provenance. Provider evidence
references omit `snapshotId`; the adapter binds the validated snapshot identity after
parsing, so the model cannot invent a machine-owned identifier.

Completed Responses require the pinned returned model, a response ID, completed top
status, null error/incomplete details, exactly one assistant message, exactly one
nonempty `output_text`, no refusal/tool/unsupported output, and object JSON. Reasoning
output items may coexist with the assistant message. Usage, response ID, returned
model, and `x-request-id` are preserved outside the judgment.

Failure mapping is closed and sanitized:

- HTTP timeout -> `TIMEOUT` ERROR judgment.
- other request error or non-2xx -> `PROVIDER_ERROR` ERROR judgment.
- incomplete/refused/unsupported/malformed provider response or model mismatch ->
  `PROVIDER_RESPONSE_INVALID` ERROR judgment.
- syntactically valid JSON that violates semantic fields, enums, status/score rules,
  exact quotes, sources, snapshot binding, or other T1 invariants ->
  `JUDGMENT_INVALID` ERROR judgment.

Remote response bodies and exception messages are not copied into returned artifacts.
The resulting ERROR judgment is identified and revalidated through T1 just like a
completed judgment, retaining failed attempts in the reporting universe.

## Langfuse artifact and idempotency behavior

The score sink maps each validated judgment losslessly:

- `judge_turn_fact_memory_v1`: `PASS`, `FAIL`, `ABSTAIN`, `NOT_APPLICABLE`,
  `ERROR`, `PENDING`.
- `judge_turn_sequential_fit_v1`: `BAD_1`, `ACCEPTABLE_2`, `GOOD_3`,
  `ACCEPTABLE_GRADE_UNRESOLVED`, `ABSTAIN`, `NOT_APPLICABLE`, `ERROR`, `PENDING`.

It derives a UUID5 score ID from item, snapshot, unit, dimension, rubric, evidence
view, content-addressed Judge spec ID, attempt, trace, and observation identity. It
derives a separate UUID5 event ID from the complete canonical score payload and exact
timezone-aware judgment timestamp. Identical resubmission therefore retains score ID,
event ID, timestamp, name, value, subject, config, environment, comment, and metadata.
A new attempt produces distinct score and event IDs.

Metadata contains only stable identifiers/digests, dimension/rubric/evidence-view
provenance, origin, `calibrationStatus=NOT_VALIDATED`, and
`qualityDecision=HOLD`. The comment contains the judgment digest and evidence counts,
not dialogue, quotes, prompts, or remote errors.

`publish_judgment_score` sends one pinned SDK `IngestionEvent_ScoreCreate` through
`client.api.ingestion.batch(batch=[event], request_options={"max_retries": 0})`.
It returns `API_ACCEPTED` only for exactly one matching 2xx success and zero errors.
Missing, duplicate, conflicting, non-2xx, unexpected-ID, malformed, transport, and API
failures return `FAILED_UNCONFIRMED` with the same retry identity. Every reference has
`remotePersistenceConfirmed=false`; no read-after-write check is performed.

## TDD evidence

Initial RED command:

```text
.venv/bin/pytest -q tests/test_judge_adapter.py tests/test_score_sink.py
```

Initial expected result:

```text
ERROR tests/test_judge_adapter.py
ModuleNotFoundError: No module named 'relationship_quest_eval.judge_adapter'
ERROR tests/test_score_sink.py
ImportError: cannot import name 'TURN_JUDGE_CATEGORICAL_CONFIGS'
2 errors in 0.27s
```

Initial focused GREEN after the two adapters and score configs:

```text
38 passed in 0.27s
```

Self-review corrections were also test-first. The new tests produced three expected
failures: same-version rubric mutation was accepted, provider evidence lacked
machine-side snapshot binding, and a malformed SDK acknowledgement raised instead of
remaining retryable. After the corrections, the final focused result was:

```text
.venv/bin/pytest -q tests/test_judge_adapter.py tests/test_score_sink.py
41 passed in 0.23s
```

Focused Ruff result:

```text
.venv/bin/ruff check src/relationship_quest_eval/judge_adapter.py \
  src/relationship_quest_eval/score_sink.py \
  src/relationship_quest_eval/score_catalog.py \
  tests/test_judge_adapter.py tests/test_score_sink.py
All checks passed!
```

## Full verification

```text
.venv/bin/pytest -q
232 passed, 3 skipped in 0.83s

.venv/bin/ruff check .
All checks passed!

./scripts/gate_evaluation.sh
All checks passed!
232 passed, 3 skipped in 4.77s
Successfully built relationship_quest_eval-0.1.0-py3-none-any.whl
Successfully installed ... relationship-quest-eval-0.1.0
```

The gate's wheel listing explicitly includes `judge_adapter.py`, `score_sink.py`,
the unchanged packaged T1 rubric, and the two historical evaluator resources.

## API sources used

Implementation follows the official and pinned-SDK research recorded in
`adapter-research.md`:

- OpenAI, Create a model response:
  <https://developers.openai.com/api/reference/cli/resources/responses/methods/create>
- Langfuse, Scores via API/SDK:
  <https://langfuse.com/docs/evaluation/evaluation-methods/scores-via-sdk>
- Langfuse, update/idempotency semantics:
  <https://langfuse.com/faq/all/tracing-data-updates>
- Langfuse, deprecated API migration (`score-create` remains supported):
  <https://langfuse.com/faq/all/deprecated-api-migration>
- Langfuse compatibility matrix: <https://langfuse.com/docs/compatibility>
- Pinned `langfuse==4.14.2` generated `api/ingestion/client.py`,
  `api/ingestion/raw_client.py`, `api/ingestion/types/ingestion_event.py`,
  `score_body.py`, `ingestion_success.py`, `ingestion_error.py`, and
  `ingestion_response.py`.

## Self-review and concerns

- Tests establish serialization, transport, parsing, validation, categorical
  preservation, and retry contracts against synthetic fixtures and exact boundary
  fakes. They do not establish Judge accuracy, human agreement, calibration, product
  quality, API credentials, endpoint reachability, or Langfuse persistence.
- The engineering state remains `NOT_VALIDATED / HOLD`; no automatic quality approval
  or content publication is enabled.
- `API_ACCEPTED` proves only a successful per-event ingestion acknowledgement. The
  score reference deliberately reports `remotePersistenceConfirmed=false` until a
  separately authorized read check exists.
- A provider request retry is intentionally not automatic. Operations must persist
  the returned ERROR attempt and create a new explicit attempt for another model call.
- The Judge adapter is deliberately one module rather than a provider framework. Its
  schema construction, immutable spec, blinded serialization/planning, concrete HTTP
  parsing, and result assembly are separate functions/types, but the file is sizable
  because the strict nested output schema and every failure state are explicit.

## Review round 1 fixes

Review disposition: all three Important findings in `task-2-review.md` were verified
and resolved without changing T1, reporting, CLI, runtime, or deployment behavior.

### Closed pre-response semantic source graph

- The serializer now bounds every source at the committed output sequence.
- Dialogue comes only from frozen response-context references plus the current input
  and committed output. It no longer admits unrelated or later transcript records.
- Product-response evaluation still includes pre-response authoritative fact,
  open-world, correction, and coverage evidence even when it was not part of the
  generation-context reference list. This keeps quality assessment distinct from
  input-delivery diagnosis.
- Protected facts, open-world records, corrections, coverage source references, and
  response-context references are filtered as one graph. A retained structured record
  cannot point at an omitted source or target, and a source used only by a rejected
  future structured record is not serialized.
- The regression fixture includes a later CHARACTER turn, a later protected-fact
  source/record, and a pre-response transcript used only by a post-response correction.
  All three sentinels are absent while the pre-response authoritative fact remains.

### Model identity at the public evaluation seam

- `evaluate_item` now compares every `JudgeProviderResponse.model` with the exact
  content-addressed `JudgeSpec.model`, regardless of which `JudgeClient` implements
  the public protocol.
- A mismatch returns a T1-valid score-null `PROVIDER_RESPONSE_INVALID` judgment with
  sanitized `MODEL_MISMATCH` metadata.
- The result retains the safe provider response ID, actual model, request ID, and
  token usage. Raw output text remains excluded from result serialization.
- The concrete Responses client now parses and returns a nonempty actual model; the
  public evaluation boundary owns the identity decision, so concrete drift also
  preserves provider evidence.

### Pinned Langfuse HTTP boundary proof

- Tests now instantiate the pinned generated `langfuse.api.client.LangfuseAPI` with an
  `httpx.MockTransport` client, while the production sink still calls
  `client.api.ingestion.batch`.
- The success test observes one `POST https://langfuse.test/api/public/ingestion` and
  verifies Fern's serialized score-create envelope, camelCase body aliases, stable
  event/score IDs, exact timestamp, subject, category, and data type.
- The 207 test proves the generated client parses a per-event error and the sink
  reports `INGESTION_EVENT_ERROR`.
- The retryable 503 test observes exactly one HTTP request, proving
  `request_options={"max_retries": 0}` reaches the pinned generated HTTP layer; the
  sink reports `INGESTION_REQUEST_FAILED` with stable retry identity.

### Review-fix TDD evidence

The new behavioral tests were written before the correction. The first focused run
reproduced all behavior defects:

```text
.venv/bin/pytest -q tests/test_judge_adapter.py tests/test_score_sink.py
3 failed, 44 passed in 0.33s
```

The failures showed the future CHARACTER/fact sentinels in semantic input, concrete
model drift with `provider=None`, and a protocol-client model mismatch producing a
COMPLETED judgment. The pinned-SDK HTTP characterization tests passed immediately,
confirming the implementation already used the correct generated call but lacked the
required executable boundary evidence. A stricter source-graph regression then failed
because a pre-response source used only by a rejected future correction was still
serialized; the graph was reordered around retained records before its source set was
finalized.

Final focused result:

```text
.venv/bin/pytest -q tests/test_judge_adapter.py tests/test_score_sink.py
47 passed in 0.22s
```

The requested single final full verification after all code fixes:

```text
.venv/bin/pytest -q && .venv/bin/ruff check .
238 passed, 3 skipped in 0.56s
All checks passed!
```

## Review round 2 fix

Review disposition: the remaining Important finding in `task-2-rereview-1.md` is
resolved at the public Judge boundary without changing the T1 contract or widening
the provider framework.

- `evaluate_item` recovers the exact canonical semantic view embedded in the planned
  provider request and verifies it against `semanticInputSha256`.
- A single index derived from that view constrains every model-authored top-level and
  claim evidence `sourceId`, each structured evidence `recordId`, and every claim
  `correctionRef`.
- References absent from the provider-visible graph produce a score-null,
  T1-valid `JUDGMENT_INVALID` ERROR artifact while preserving the safe provider
  response evidence.
- The membership check runs before machine-owned `snapshotId` values are attached.
  The authoritative T1 validator then continues to enforce quote spans, source types,
  structured-record bindings, judgment semantics, and all server-owned identities.

### Review-fix TDD evidence

The four regression cases were added before the implementation. Each reference was
valid against the original full T1 snapshot but absent from the serialized Judge
view, reproducing the boundary error:

```text
.venv/bin/pytest -q tests/test_judge_adapter.py -k 'absent_from_exact_blinded_view'
4 failed, 23 deselected in 0.08s
```

The cases cover the hidden future CHARACTER source in both top-level and claim
evidence, a post-output correction used as a structured `CORRECTION_RECORD` while its
source remains visible, and that excluded correction used as a claim correction
reference.

Focused GREEN evidence:

```text
.venv/bin/pytest -q tests/test_judge_adapter.py -k 'absent_from_exact_blinded_view'
4 passed, 23 deselected in 0.04s

.venv/bin/pytest -q tests/test_judge_adapter.py
27 passed in 0.07s
```

The requested single final full verification after the round 2 fix:

```text
.venv/bin/pytest -q && .venv/bin/ruff check .
242 passed, 3 skipped in 0.56s
All checks passed!
```

No wheel/gate rerun was performed because packaging did not change. Remaining limits
are unchanged: tests use exact HTTP/SDK boundary fakes and make no real provider or
Langfuse calls, so credentials, reachability, persistence, model quality, and human
agreement remain unvalidated.
