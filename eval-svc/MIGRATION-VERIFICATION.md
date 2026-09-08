# Migration verification — 2026-09-08

This records local validation of the ownership migration described in [MIGRATION.md](MIGRATION.md).
At the initial handoff, the implementation was uncommitted in two isolated worktrees.
The user subsequently authorized committing the migration and merging it into each
repository's local `main`. No push, deployment, production database access, paid model
call, or Langfuse write was performed.

## Checkouts

| Repository | Worktree branch | Base commit |
| --- | --- | --- |
| Backoffice | `codex/evaluation-control-plane-20260908` | `e6a65ed3e9f201538883ed1f233409503de49c32` |
| Chat | `codex/evaluation-to-backoffice-20260908` | `2022dbcebf6061b102a608196f6c105a31da0731` |

Existing user changes in the original checkouts were left in place. Production chat
`src/` is unchanged by this migration. Its relationship assessment and finalization remain
runtime product behavior.

## Executed checks

| Check | Result |
| --- | --- |
| Chat `scripts/gate_serving.sh` | Ruff passed; 43 canaries and 2,551 other tests passed; 279 skipped |
| Backoffice `eval-svc/scripts/gate_evaluation.sh` with the chat contract probe enabled | Ruff passed; 145 tests passed; wheel build and clean installation passed |
| Clean installation from a foreign working directory | CLI help and two packaged evaluator definitions worked; chat was not importable |
| Provider-free subprocess contract | Real chat FastAPI request validation, inline generation, persistence, SSE and response serialization passed |
| Published-content example | Checked-in session body accepted by the real FastAPI route |
| Reviewed-plan drift | Changing a non-digest plan field was rejected before credentials or client construction |
| Chat Docker build and network-disabled image probe | Passed; no eval distribution, import, or evaluation data in runtime image |
| Eval Docker build and network-disabled image probe | Passed; no chat import or historical archive/data; CLI and offline plan worked without credentials |
| Historical preservation | All 356 archive manifest entries matched source Git blobs and copied file hashes |
| Active asset preservation | 96 dataset files, 72 evidence/runbook documents, and two judge definitions matched source bytes |
| Chat removals | All 344 deleted tracked files had an archived or relocated copy |
| Final independent whole-change review | No Critical or Important findings; 41 focused checks passed and preservation mappings were independently verified |

The chat gate emitted one existing third-party Starlette TestClient deprecation warning.
The subprocess contract uses TestClient; it does not validate deployment TCP, TLS, proxies,
or routing. The opt-in contract tests require `RQC_EVAL_CONTRACT_CHAT_ROOT`; Backoffice CI
does not fetch another private repository and therefore skips them unless configured.

Local image tags are `rqc-chat-runtime-migration:20260908` and
`rqc-eval-migration:20260908`. Neither image was pushed.

To repeat the independent evaluation gate from `eval-svc`:

```bash
uv sync --locked
RQC_EVAL_CONTRACT_CHAT_ROOT=/absolute/path/to/chat-checkout ./scripts/gate_evaluation.sh
```

The referenced chat checkout needs its Python environment installed. Without the optional
environment variable, the package's independent tests and installation checks still run.

## Delivered boundary and remaining scope

Backoffice owns the independent evaluation CLI, Langfuse score/annotation integrations,
judge reporting, datasets, and historical experiment records. Current runtime observation
uses an external HTTP job; active evaluation code does not import chat code.

The initial adapter is a CLI and one-shot job. An HTTP service, scheduler, and Backoffice
operator UI have not been added. The historical coupled generation and synchronization
commands are archived; their original behavior requires the pinned old chat checkout.

The runtime collector supports published content. It does not support arbitrary history,
unpublished candidate prompts/content, or model overrides. Current public runtime responses
do not expose exact run-pinned prompt, model, or content provenance, so collection artifacts
remain `releaseEligible: false`. This migration does not implement an automatic quality
approval or content-promotion system. See [RUNTIME-JOBS.md](RUNTIME-JOBS.md) for execution
and artifact details.
