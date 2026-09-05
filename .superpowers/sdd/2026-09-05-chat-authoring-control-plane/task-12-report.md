# Task 12 report — onboarding, operations, restore proof, and revision-to-Draft bridge

Status: **DONE**

Date: 2026-09-06 (Asia/Seoul)

## Repositories and commits

- backoffice worktree: `/Users/johnhuh619/projects/backoffice/.worktrees/chat-authoring-backoffice`
  - implementation/docs commit: `f69c4c0` (`feat: bridge authoring revisions into review`)
  - required base: `849527d`
- relationship-quest-chat worktree:
  `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/chat-authoring-control-plane`
  - implementation/docs commit: `77b44bb` (`docs: point character publishing to backoffice`)
  - required base: `c4ddc61`

Nothing was pushed, merged, deployed, activated, or written to RDS. No frontend/cloud generation job,
real provider credential, stored OAuth credential, original checkout, or existing `dokilabs-*` Docker
project was touched.

## Outcome

The executable authoring lifecycle is now:

1. platform issues inactive character/chapter ledger identity;
2. backoffice stores a versioned workspace and creates a complete immutable revision;
3. `POST /admin/v1/drafts` wraps that stored revision by ID only;
4. validation, transcript-bound evidence, submit and independent review run against the immutable
   revision;
5. promotion publishes a forward immutable release with expected-head concurrency, then platform sync
   runs as a separate retryable state machine;
6. activation remains a separate operator action.

The canonical agent onboarding still carries the content-quality rules: evidence-only chapter null
ownership, settlement thresholds, document ownership, response budgets, two complete journeys, every
FREE_CHAT background, actual dialogue inspection, initiative/safety checks, and evidence limitations.
Storage/review/promotion steps now use the implemented backoffice schemas and routes instead of the
retired chat Admin/publisher surface.

Current runtime documentation now agrees with `deploy/roles.yaml`: one migrate job plus API,
assessment-worker and turn-result-delivery-worker, all on one digest. Backoffice is an independent
deployment and credential boundary. Current docs use Alembic head `0004_authoring_workspace`.
`release-evidence-handoff-20260825.md` was intentionally left byte-unchanged as dated historical
evidence; the current Admin deployment guide explicitly labels dated results as retired history.

## Revision-to-Draft bridge

Added `POST /admin/v1/drafts` with AUTHOR authorization, mutation headers, strict camel-case input and
unknown-field rejection. The request accepts only:

```json
{"authoringRevisionId":"revision_...","releaseNotes":"optional, at most 2000 characters"}
```

The transaction claims idempotency, locks and loads the revision, verifies every canonical document
digest and the complete snapshot digest, derives the `authoring-revision://...` URI, artifact digest and
Quest revision, creates version-1 `DRAFT`, appends `DRAFT_CREATED`, and completes the 201 replay record.
Missing/invalid/unauthorized/duplicate revisions roll the entire transaction back. The new
`AUTHORING_REVISION_NOT_FOUND` error is a safe catalogued 404.

The Draft's `created_by` is the immutable revision's actual author, and only that actor may invoke the
bridge. A different AUTHOR therefore cannot wrap someone else's revision and defeat reviewer
self-approval checks. No validate/evidence/approval shortcut was added.

Importer behavior was not changed. Existing PostgreSQL import coverage still proves apply creates
Admin project/workspace/revision rows while leaving `content_drafts` at zero and Content HEAD unchanged.
The bridge operates only on those persisted revision/document rows, so imported and interactively
created revisions enter review through the same explicit POST.

The generated OpenAPI now contains 33 `/admin/v1/*` operations (34 including `/health`): the bridge is
the addition to the prior 32-operation inventory. The migration map and route regression pin this count.

## Documentation and operations changes

- Replaced backoffice character API/onboarding docs with executable payloads and actual auth/RBAC,
  partial-revision, Draft, evidence, promotion, reconcile and sync contracts.
- Added the ordered backoffice release runbook: migration → schema fence → import dry-run/apply → four
  disposable PG rehearsals → old mutation block → writer-secret cutover → smoke → old surface removal.
- Documented exact `ADMIN_DATABASE_URL`/`CONTENT_DATABASE_URL`, `rqc_admin`/`rqc_content`,
  `CONTENT_ENVIRONMENT`, TLS query allowlist, bootstrap OWNER, non-hierarchical roles, shared-bearer /
  asserted-actor limitation, and process-death recovery limitations.
- Documented realizable rollback: restore prior approved content to the current workspace, create a new
  revision, repeat validation/evidence/review, and publish a new forward release. Direct Content HEAD
  UPDATE, old-byte mutation and blind replay are prohibited.
- Updated README/CLAUDE, schema Markdown/HTML, internal API mirror and active deployment/runbooks to the
  current four-role runtime and head while preserving dated historical reports.
- Corrected `chat_restore_smoke.sh` to ignore inherited DB URLs, allocate free localhost ports, use a
  unique Compose project/image, seed and verify repository-only fixtures before readiness, require the
  real `0004_authoring_workspace` head, and clean its own image/project/volumes/temp directory.
- Corrected `scripts/gate_postgres.sh` to execute `scripts.postgres_gate` as a package module; the direct
  script invocation could not import `scripts.db_ops` from a clean shell.

## RED / GREEN evidence

### Documentation and bridge

Initial focused documentation tests failed on the old Quest v3/three-chapter/chat-Admin deployment
story (backoffice: 4 failures; chat focused lane: 11 failures, 68 passes). After the contract rewrite:

```bash
cd backoffice/chat-svc
uv run pytest tests/test_docs_contract.py tests/test_review_api.py -q
```

```text
16 passed in 0.36s
```

The bridge API RED was two expected failures (route missing and HTTP 405) with ten existing review API
tests passing. After implementation:

```text
12 passed
```

Final combined chat script/docs regression:

```bash
cd relationship-quest-chat
uv run pytest tests/test_restore_smoke_script.py tests/test_postgres_gate.py \
  tests/test_chat_svc_contract_docs.py -q
```

```text
104 passed in 2.80s
```

This lane executes the fake restore with current head, rejects the wrong old head, checks seeding before
readiness, and pins inherited-URL/free-port/unique-image safety.

### Actual isolated restore

```bash
cd relationship-quest-chat
./scripts/chat_restore_smoke.sh
```

```text
chat DB restore smoke passed
alembic=0004_authoring_workspace
release=release-0ff55232ad334281a9a284eaa1707031
playthroughs=1
runs=1
open_run_snapshots=1
open_runs_without_snapshot=0
turns=0
jobs=0
settlements=0
source_snapshot_fingerprint=9418315ca235d09800e19077f4495a291c1112a9b97f31ca977843dd0ede16a1
restore_snapshot_fingerprint=9418315ca235d09800e19077f4495a291c1112a9b97f31ca977843dd0ede16a1
```

The repository fixture created five characters and 20 chapters and both verification passes returned
`{"driftCount":0,"drift":[]}`. The script used project `rqc-chat-restore-22232`, a matching unique
image, free ports, local-only DB roles and `GEMINI_API_KEY=local-not-used-by-restore-smoke`. It made no
generation request. Post-run `docker ps -a --filter name=rqc-chat-restore-22232` and the unique-image
lookup returned no rows.

### Disposable PostgreSQL

A unique local PostgreSQL 16 container `rqc-task12-ops-a91d` was bound to localhost port 49253. The
backoffice database was migrated from the chat worktree to exact head and used distinct login roles
`rqc_admin` and `rqc_content`. Every destructive fixture checked the configured and live `rqc_test_*`
identity with explicit opt-in.

Bridge plus platform-sync covering lane:

```bash
RQC_TEST_DATABASE_URL='postgresql+asyncpg://postgres:<local>@127.0.0.1:49253/rqc_test_task12_ops_a91d' \
RQC_ALLOW_DESTRUCTIVE_TEST_DB=1 \
uv run pytest -m pg tests/test_draft_bridge_pg.py tests/test_platform_sync.py -q
```

```text
17 passed, 13 deselected in 2.84s
```

Full backoffice PG lane, with exact migrated database and both role URLs configured:

```bash
RQC_TEST_DATABASE_URL='postgresql+asyncpg://postgres:<local>@127.0.0.1:49253/rqc_test_task12a91d' \
RQC_ADMIN_DATABASE_URL='postgresql+asyncpg://rqc_admin:<local>@127.0.0.1:49253/rqc_test_task12a91d' \
RQC_CONTENT_DATABASE_URL='postgresql+asyncpg://rqc_content:<local>@127.0.0.1:49253/rqc_test_task12a91d' \
RQC_ALLOW_DESTRUCTIVE_TEST_DB=1 uv run pytest -m pg -q
```

```text
77 passed, 294 deselected in 9.14s
```

The first ungated attempt had 68 passes, one skip and eight failures. The in-scope missing-revision
failure exposed the uncatalogued error code and was fixed. Seven failures showed a pre-existing test
ordering assumption: PENDING and terminal sync audits deliberately used the same fixed clock time and
terminal UUID IDs could sort first. Production was not changed; assertions now require exactly two
correlated audit rows and the exact PENDING+terminal action set, preserving presence, correlation,
atomic state and replay invariants without inventing an ordering absent from the schema. A later
one-skip run identified `RQC_ADMIN_DATABASE_URL is not configured`; the final exact-role run above has
zero skips.

The chat gate first reproduced an executable launcher failure:

```text
ModuleNotFoundError: No module named 'scripts'
```

After switching the shell entrypoint to module execution:

```bash
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://postgres:<local>@127.0.0.1:49253/postgres' \
  ./scripts/gate_postgres.sh
```

```text
252 passed, 2449 deselected, 1 warning in 82.99s
postgres gate: OK (rqc_test_9805a59a530c removed)
```

An earlier direct command using only `RQC_TEST_DATABASE_URL` produced 251 skips because this repository's
PG fixture intentionally consumes `RQC_DATABASE_URL` plus the gate-owned identity/role variables. It is
not counted as verification. The supported gate above supplied all child variables and its JUnit guard
proved zero skips. Finally, `docker rm -f rqc-task12-ops-a91d` removed the only Task 12 container; a
filtered container lookup returned no rows.

## Full verification

```bash
cd backoffice/api-svc
uv run pytest -q
```

```text
121 passed, 38 warnings in 3.51s
```

```bash
cd backoffice/chat-svc
env -u RQC_TEST_DATABASE_URL -u RQC_ADMIN_DATABASE_URL -u RQC_CONTENT_DATABASE_URL \
  -u RQC_ALLOW_DESTRUCTIVE_TEST_DB uv run pytest -q
uv run ruff check .
```

```text
294 passed, 77 skipped in 1.17s
All checks passed!
```

The 77 skipped tests are exactly the separately executed zero-skip PG lane above.

```bash
cd relationship-quest-chat
env -u RQC_DATABASE_URL -u RQC_MIGRATION_DATABASE_URL -u RQC_CONTENT_DATABASE_URL \
  -u RQC_ADMIN_DATABASE_URL -u RQC_TEST_DATABASE_URL -u RQC_ALLOW_DESTRUCTIVE_TEST_DB \
  uv run pytest -q
uv run ruff check .
```

```text
2450 passed, 251 skipped, 1 warning in 56.68s
All checks passed!
```

The 251 skipped tests are exactly the separately executed zero-skip chat PG gate above. Final focused
reruns and `git diff --check` passed in both repositories.

## Warnings and test gaps

- api-svc emitted 38 existing warnings: Starlette HTTP-422 deprecations and SQLAlchemy teardown sorting
  warnings for the known `chatting_history`/`chatting_room` foreign-key cycle.
- chat emitted one existing Starlette/httpx TestClient deprecation warning in both full and PG lanes.
- No real RDS, managed PITR, deployed private-network/auth gateway, external provider, platform
  activation, or live credential rotation was exercised. Those require separate operator authority and
  evidence; repository tests and the local restore smoke do not claim them.
- Task 13 owns the complete nine-stage acceptance and real individual/multi-chapter revision rehearsal.
  Task 12 documents the approved realizable contract and did not duplicate that acceptance.

## Self-review

- The bridge accepts no caller artifact identity and recomputes document and snapshot hashes before
  every creation.
- Revision lock + one-Draft check serializes different idempotency keys for the same revision; same-key
  replay returns the stored 201 response.
- Every failure before commit rolls back the idempotency claim, Draft and success audit together.
- Revision author ownership is checked before wrapper creation and the persisted author is taken from
  the revision row, preserving reviewer separation.
- Import still creates no Draft and writes no Content; review entry is explicit and never approves.
- Current-vs-history wording was checked without rewriting dated evidence.
- Runtime and backoffice deployment credentials/jobs are not conflated; repository-only fixture seed
  commands are labelled as non-production.
- Restore safety overwrites ambient database/provider-sensitive values, uses only unique local objects,
  and cleanup was observed after success.

## Concerns

None within Task 12 scope. The external/operator evidence listed above remains intentionally unproven,
not silently treated as PASS.

## Review fix round 1 (2026-09-06)

Independent review found three documentation/test gaps. This round corrected the executable
backoffice wiring, the import-actor role handoff, and the per-operation idempotency contract without
changing the production API or importer behavior.

### Changes

- Current chat deployment/runbook pages now use the six required backoffice settings:
  `ADMIN_DATABASE_URL`, `CONTENT_DATABASE_URL`, `CONTENT_ENVIRONMENT`, `API_SVC_BASE_URL`,
  `API_SVC_ADMIN_TOKEN`, and `JWT_SECRET`. Both database URLs use `postgresql+asyncpg`; the executable
  Uvicorn target is `app.main:create_app --factory`. The separate `RQC_*` canary-reset interface remains
  explicitly scoped to the repository script and was not conflated with backoffice Settings.
- The release runbook grants `AUTHOR` to the chosen ACTIVE import actor before apply and uses that exact
  actor for `POST /admin/v1/drafts`. It states that import remains Admin-only and creates neither Draft
  nor approval.
- The API contract now records the exact OpenAPI boundary: authoring project creation and revision have
  neither idempotency nor CAS; document/bundle mutations use `expectedWorkspaceVersion` CAS; revision
  retry is not idempotent; Draft/review, promotion/platform-sync, and RBAC/status mutations require the
  header; promotion reconcile does not. The error envelope is the actual nested
  `{error:{code,message,retryable,details}}` shape.
- The onboarding bundle curl now contains parseable JSON and labels the minimal wire example before
  requiring the complete approved document set for revision creation.
- Tests now inspect `Settings.model_fields`, installed `pyproject.toml` dependencies, the importable
  Uvicorn factory, generated OpenAPI headers/body requirements, and JSON parsing rather than only
  searching phrases.
- A disposable-PostgreSQL test imports a real immutable revision, proves authenticated HTTP Draft
  creation is rejected while the DB-loaded principal lacks `AUTHOR`, grants the role durably, then
  proves 201 creation by the same revision author. It verifies revision/Draft attribution equality and
  an unchanged Content head.

### RED evidence

```bash
cd backoffice/chat-svc
uv run pytest tests/test_docs_contract.py -q
```

```text
2 failed, 4 passed in 0.32s
```

Failures identified the absent six-setting asyncpg/factory recipe and the stale blanket mutation
idempotency/error-envelope description.

```bash
cd relationship-quest-chat
uv run pytest tests/test_chat_svc_contract_docs.py -q
```

```text
2 failed, 70 passed in 2.54s
```

Failures identified missing canonical backoffice settings and the invalid `documents:[...]` JSON.

### GREEN evidence

```bash
cd backoffice/chat-svc
uv run pytest tests/test_docs_contract.py -q
```

```text
6 passed in 0.29s
```

```bash
cd relationship-quest-chat
uv run pytest tests/test_chat_svc_contract_docs.py -q
```

```text
72 passed in 2.40s
```

The isolated PG target was created and removed with only this round's unique name:

```bash
docker run --name rqc-task12-r1-b72c \
  -e POSTGRES_PASSWORD=task12-local-only \
  -e POSTGRES_DB=rqc_test_task12r1b72c \
  -p 127.0.0.1:55479:5432 -d postgres:16
RQC_TEST_DATABASE_URL='postgresql+asyncpg://postgres:task12-local-only@127.0.0.1:55479/rqc_test_task12r1b72c' \
RQC_ALLOW_DESTRUCTIVE_TEST_DB=1 \
uv run pytest -q -m pg tests/test_draft_bridge_pg.py tests/test_import_git_authoring.py \
  -k 'draft_bridge or imported_revision_requires_db_author_role_before_authenticated_draft_bridge'
docker rm -f rqc-task12-r1-b72c
docker ps -a --filter name=rqc-task12-r1-b72c --format '{{.Names}}'
```

```text
3 passed, 31 deselected in 0.64s
rqc-task12-r1-b72c
<no filtered containers remain>
```

Focused non-PG auth/import/API/docs coverage and lint:

```bash
cd backoffice/chat-svc
uv run pytest -q -m 'not pg' tests/test_docs_contract.py tests/test_import_git_authoring.py \
  tests/test_health.py tests/test_review_api.py
uv run ruff check tests/test_docs_contract.py tests/test_import_git_authoring.py
```

```text
76 passed, 8 deselected in 0.54s
All checks passed!
```

```bash
cd relationship-quest-chat
uv run pytest tests/test_chat_svc_contract_docs.py -q
uv run ruff check tests/test_chat_svc_contract_docs.py
```

```text
72 passed in 1.77s
All checks passed!
```

The eight non-PG deselections are the explicitly excluded PG cases in the selected files; the changed
PG path ran separately above with zero skips. Per the review-fix instruction, the already-green full
suites were not rerun unnecessarily. No live service, provider credential, RDS, existing `dokilabs-*`
project, activation, push, or merge was used.

### Self-review, gaps, and concerns

- The new integration test goes through FastAPI authentication and queries the durable principal/role
  tables; it does not inject `AdminPrincipal` into the route.
- The failed authorization occurs before an idempotency claim; using the same key after the role grant
  confirms the rejected call left no success claim or Draft debris.
- Importer semantics remain unchanged: immutable revision author is persisted, Content is read-only,
  and Draft entry is explicit with no automatic approval.
- Generated OpenAPI is the source of truth for the complete idempotency-header set and each authoring
  CAS body assertion, reducing the chance that prose silently drifts again.
- Managed deployment/auth-gateway and live credential behavior remain intentionally outside this
  repository-only fix. No new concern was found within the review scope.

## Review fix round 2 (2026-09-06)

This round addressed the remaining startup and chat-mirror findings without changing production
behavior.

### Changes

- The backoffice release runbook and chat local-admin guide now give the executable first-launch order:
  migrate and grant as the separate owner, verify the `0004_authoring_workspace` fence, verify an empty
  `admin.principals`, conditionally set `RQC_ADMIN_BOOTSTRAP_OWNER_ID`, start the ASGI factory, verify the
  single ACTIVE OWNER/binding/audit, then remove the bootstrap setting and restart. They explicitly say
  OWNER does not inherit AUTHOR or any other role.
- Both guides preserve fail-closed history behavior: an existing principal row prevents bootstrap from
  creating/replacing an OWNER, even if the historical principal is inactive or has lost OWNER. That
  state requires approved database/PITR or governance recovery, not a different bootstrap ID.
- A gated test now enters the real application lifespan against a migrated disposable database through
  the documented environment-backed `Settings`. It proves the empty/no-bootstrap failure leaves zero
  principals, then proves configured first startup creates one ACTIVE OWNER, OWNER binding, and
  `ROLE_GRANTED` audit, serves health, and restarts after the bootstrap setting is removed.
- The current chat deployment mirror now lists the OpenAPI boundary exactly: project/revision creation
  have neither idempotency nor CAS; document PUT/DELETE and bundle PUT have workspace CAS but no
  idempotency header; Draft create/validate/evidence create-delete/submit/approve/reject,
  promotion/platform-sync, and principal role/status mutations require the header; reconcile does not.
- The onboarding minimum bundle JSON now uses the canonical `PERSONA` document key `character`.

### RED evidence

```bash
cd backoffice/chat-svc
uv run pytest tests/test_docs_contract.py -q
```

```text
1 failed, 5 passed in 0.35s
```

The failure identified the missing conditional bootstrap launch/fail-closed lifecycle.

```bash
cd relationship-quest-chat
uv run pytest tests/test_chat_svc_contract_docs.py -q
```

```text
3 failed, 71 passed in 2.58s
```

The failures identified the noncanonical Persona key, blanket mutation-header/CAS mirror, and missing
first-owner launch order.

### Real lifespan PostgreSQL proof

```bash
docker run --name rqc-task12-r2-c84e \
  -e POSTGRES_PASSWORD=task12-local-only \
  -e POSTGRES_DB=rqc_test_task12r2c84e \
  -p 127.0.0.1:55481:5432 -d postgres:16
docker exec rqc-task12-r2-c84e psql -U postgres -d rqc_test_task12r2c84e \
  -v ON_ERROR_STOP=1 \
  -c "CREATE ROLE rqc_admin LOGIN PASSWORD 'admin-local-only'; CREATE ROLE rqc_content LOGIN PASSWORD 'content-local-only';"
cd relationship-quest-chat
RQC_MIGRATION_DATABASE_URL='postgresql+psycopg://postgres:task12-local-only@127.0.0.1:55481/rqc_test_task12r2c84e' \
  uv run alembic upgrade head
cd backoffice/chat-svc
RQC_TEST_DATABASE_URL='postgresql+asyncpg://postgres:task12-local-only@127.0.0.1:55481/rqc_test_task12r2c84e' \
RQC_ADMIN_DATABASE_URL='postgresql+asyncpg://rqc_admin:admin-local-only@127.0.0.1:55481/rqc_test_task12r2c84e' \
RQC_CONTENT_DATABASE_URL='postgresql+asyncpg://rqc_content:content-local-only@127.0.0.1:55481/rqc_test_task12r2c84e' \
RQC_ALLOW_DESTRUCTIVE_TEST_DB=1 \
  uv run pytest -q -m pg tests/test_startup_fence_pg.py
docker rm -f rqc-task12-r2-c84e
docker ps -a --filter name=rqc-task12-r2-c84e --format '{{.Names}}'
```

```text
alembic upgrade head: exit 0
2 passed in 0.45s
rqc-task12-r2-c84e
<no filtered containers remain>
```

This lane had zero skips and used only the uniquely named local container/database. Existing
`dokilabs-*` projects were not changed.

### Focused GREEN verification

```bash
cd backoffice/chat-svc
uv run pytest -q -m 'not pg' tests/test_docs_contract.py tests/test_health.py
uv run ruff check tests/test_docs_contract.py tests/test_startup_fence_pg.py
```

```text
40 passed in 0.32s
All checks passed!
```

```bash
cd relationship-quest-chat
uv run pytest tests/test_chat_svc_contract_docs.py -q
uv run ruff check tests/test_chat_svc_contract_docs.py
```

```text
74 passed in 1.91s
All checks passed!
```

The full suites were not rerun per the focused docs-review instruction. No live service, managed
database, external credential, provider generation, activation, push, or merge was used.

### Self-review, gaps, and concerns

- The startup proof uses the real `create_app` lifespan, schema fence, bootstrap transaction, asyncpg
  engines, least-privilege application roles, and durable tables; it does not stub bootstrap or merely
  import the factory.
- Each startup fixture truncates the Admin principal graph on the disposable database before testing,
  so the missing/configured cases independently begin empty.
- The restart assertion confirms the documented bootstrap setting can be removed after first OWNER
  creation. Existing governance PG coverage continues to prove historical/inactive principals are not
  reinitialized.
- No production behavior changed. Managed recovery remains an operator procedure outside this local
  proof, and no new concern was found in the review scope.
