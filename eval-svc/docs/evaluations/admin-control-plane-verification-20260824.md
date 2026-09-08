# Admin control plane final whole-branch verification — 2026-08-25

## Verified revision and scope

- Character Pack P0 baseline: `8a5f71f1892ec1ffa6b8ac1f949067966b80703d`
- Shared expected-head publication seam: `c072c57aa2ef5eb3b8c160b96c6bb518c025d619`
- Pre-wave Track B HEAD: `731e6d2` (`docs(admin): record control plane verification`)
- Final re-review baseline: `ce9bbe581f5e25b8d86bd1ce14c4d0a21fade101`
- Deployment/replay closure baseline: `8df996cca9b46fe9cfc27ea51a32fccc3ba6db91`
- Verified branch-specific fix HEAD: the commit containing this report,
  `fix(admin): bound artifact staging and grant roles` (the final task report records its object ID)
- PostgreSQL server: `17.6`
- Worktree state during verification: detached HEAD in the supplied linked worktree.

This final wave changes only Track B Admin/control-plane code, tests, gate wiring, and operator
documentation. It performs no Track A runtime, frontend, LLM/provider, migration, or content-data
change. The earlier Task 10 proof is `tests/test_admin_character_pack_promotion.py`. It uses the
private Admin HTTP application over the real PostgreSQL Admin repository, immutable artifact
adapter, shared P0 validator, expected-head publisher/verifier, PostgreSQL content source, and
runtime repository.

## Final review closure

The whole-branch wave closes all eight findings:

1. A publication session is acquired before materialization. Its first short transaction reloads
   authorization, idempotency, promotion, and durable `PROMOTION_PUBLICATION_STARTED` state, and
   replays a terminal result immediately. Bare crash-seeded `PENDING` validation failures now
   terminalize; failures after durable STARTED remain recoverable `PENDING`. A fenced waiter does
   zero materialization and zero gateway work.
2. Promotion transactions follow the documented global row-lock order: authorization
   (principal/role then Draft/review), idempotency, promotion. A deterministic real-PostgreSQL
   same-key retry during the publication fence converges without deadlock. Temporarily restoring
   the inverted fence lock made that regression fail with PostgreSQL `DeadlockDetected`, proving
   the test exercises the hazard. No transaction spans artifact or publication calls.
3. Secure artifact open/fstat rejects a source archive whose `st_nlink != 1` before hashing or
   copying. An outside-root hard-link regression proves bounded error and descriptor cleanup.
4. Guarded canary reset accepts and validates a dedicated `RQC_ADMIN_DATABASE_URL` on the same
   decoded TCP endpoint/database, requires a distinct Admin role, propagates it to children, and
   grants `admin` schema/table/sequence plus default privileges in the existing owner-run grant
   transaction. Real PostgreSQL proof bootstraps mutable Admin metadata through that role.
5. The destructive PostgreSQL gate strips an ambient Admin DSN, defaults it to the exact disposable
   gate URL, and includes it in decoded host/port/database fixture identity checks.
6. Admin startup requires an absolute, existing directory with read and search access before any
   engine or bootstrap side effect; per-artifact descriptor checks remain authoritative at runtime.
7. Successful promotion idempotency persists the route's actual HTTP `200` status, and replay
   returns that persisted result without external work.
8. Bootstrap audit targets use `PRINCIPAL`; an exact target-type/target-id filter regression covers
   discovery. This branch has not been deployed, so no lowercase historical rows exist and no
   backfill migration is needed.

## Final re-review closure wave

The last deployment/replay review closes seven additional findings:

1. An ACTIVE principal receives an exact completed promotion replay before mutable publisher,
   reviewer, Draft, or review authorization. Persisted success and terminal error both replay after
   publisher or reviewer role revocation with no artifact or gateway work. Missing/INACTIVE
   principals cannot probe a key, and rollback-only preflight claims cannot poison a new key.
2. Compose requires `RQC_CONTENT_ARTIFACT_HOST_PATH` with `:?` interpolation. The long read-only
   bind sets `create_host_path: false`, so an unset path fails render and a nonexistent path cannot
   be silently created.
3. `validate_admin()` requires a nonblank `RQC_INTERNAL_AUTH_TOKEN` distinct from the Admin token
   before engine/bootstrap/server side effects. Non-Admin development validation is unchanged.
4. Admin staging uses `/tmp:size=768m` and a 1 GiB container: 256 MiB raw/pinned + 192 MiB bounded
   decompressed span + 128 MiB extracted + 192 MiB overhead. One process-wide validator gate shared
   by Draft validation and Promotion makes every accepted artifact fit that bounded budget.
5. Publication ownership uses an isolated `QueuePool(pool_size=1, max_overflow=0, timeout=30s)`
   built from the exact source creator/dialect policy. An eight-worker burst proves one creator and
   one active checkout, complete convergence, cleanup, source-engine independence, and no general
   pool deadlock.
6. The non-destructive `relationship-quest-admin-grant` command validates four decoded endpoints,
   database equality, pairwise-distinct runtime/migration/content/Admin roles, and migration-user
   database ownership. It applies the five
   safely quoted Admin current/default grants atomically and idempotently, emits bounded JSON audit,
   and leaks no credential. Compose runs `chat-admin-grant` after migration and starts Admin only
   after its success. Disposable PostgreSQL proves existing and future table/sequence access.
7. Ruff formatting was applied to all 61 Python files changed from baseline, including the six
   whole-branch drift files identified by review; the final format check reports all 61 formatted,
   and an AST comparison against `ce9bbe5` proves those six formatting-only diffs have no semantic
   drift.

## Branch-specific Important closure

The final two Important findings and README minor are closed without changing the existing
publication pool or canary-reset policy:

1. `CharacterPackArtifactValidator` owns an injectable `BoundedSemaphore(1)` and holds it across
   the complete validation context. Admin assembly shares that validator between `DraftService`
   and `PromotionService`; direct validators default to a bounded slot. Deterministic
   validate/validate and real Draft-validate/Promotion concurrency tests observe maximum active
   materializations of one, caller exceptions release the slot, and completed replay acquires no
   slot. Promotion retains the single publication-session → materialization-slot order. The gate
   and 768 MiB tmpfs are process/container local, so replica capacity remains linear.
2. Production Admin grant now requires runtime, migration, content, and Admin DSNs, validates their
   decoded endpoint/database equality and all six role-pair distinctions before connection/SQL,
   and still executes grants only through the migration owner. `validate_admin()` independently
   rejects decoded Admin/content aliasing and Admin/runtime aliasing when a runtime DSN is present,
   with bounded errors before engine creation. Disposable PostgreSQL proves alias refusal leaves
   Admin privileges absent and the valid four-role grant remains repeatable.
3. The README local PostgreSQL command supplies synthetic local-only Compose substitutions. Its
   executable test clears ambient `RQC_*`, renders the documented command as a `postgres`-selected
   config, and observes exactly the `postgres` service.

## Strict TDD evidence

| Finding | RED | GREEN |
|---|---|---|
| Pre-STARTED recovery | 2 focused failures: bare PENDING stayed pending; waiter materialized | 2 focused passed; promotion suite 49 passed / 4 skipped |
| PostgreSQL lock order | Unit order assertion failed; inverted-fence mutation produced real `DeadlockDetected` | deterministic disposable-PG retry test passed and converged |
| Hard links | outside-root `os.link` reached the hash bomb | focused regression passed; artifact/validation suite 63 passed |
| Dedicated Admin reset role | 35 failed / 48 passed before endpoint/grant support | 83 unit passed; 2 real reset integration tests passed |
| Destructive gate Admin binding | 6 failed / 42 passed | 48 passed |
| Artifact-root startup preflight | 3 failed / 2 passed because engine construction was reached | focused 5 passed; config/startup 56 passed / 1 skipped |
| Promotion HTTP status | persisted replay status was 201 | focused replay/status test passed with 200 |
| Bootstrap target taxonomy | 2 focused failures for lowercase target/filter miss | full Admin startup module 21 passed / 1 skipped |
| Completed replay before mutable authorization | 4 focused failures at publisher/reviewer role checks | promotion suite 47 passed; success/error replay performs zero external work |
| Required token and artifact mount | 6 focused failures; startup reached engine and Compose rendered fail-open | config/startup/deployment 67 passed / 1 unrelated skip; unset render rejected |
| Bounded publication pool | NullPool contract and eight-worker burst both failed | QueuePool contract and burst 3 passed; creator/max checkout stayed 1 |
| Production Admin grant | module-import RED, then 3 missing Compose-service failures | 100 grant/canary unit tests and 8 Compose tests passed; exact PostgreSQL proof passed |
| Documentation closure | Admin grant/mount/capacity contract failed, then stale `0014` and README `0001`…`0013` assertions failed | 18 operational contract tests passed with head/range through `0015_admin_control_plane` |
| Process-wide materialization gate | second validator context entered while the first caller still held its context | validate/validate and Draft-validate/Promotion serialized at max active 1; exception/replay regressions passed |
| Four-role production grant | 14 focused failures exposed missing runtime/content inputs and alias checks; three role-less Admin validation cases also passed incorrectly | focused grant/config/startup/Compose tests passed; disposable PostgreSQL alias had zero privilege side effect |
| README postgres-only command | executable render failed on missing required `RQC_DATABASE_URL` interpolation | ambient-secret-free render selected exactly `postgres` |

The serving gate additionally caught one stale six-input documentation contract; after updating it
to require the seventh dedicated Admin DSN and role separation, the focused contract and full
serving lane passed.

## Executable promotion proof

The disposable-PostgreSQL E2E proves all ten required outcomes in one workflow:

1. current `data/` is published and an existing run is pinned to that release and its exact
   revision set;
2. a read-only synthetic complete Character Pack archive contains a full pointer manifest;
3. one owner bootstraps distinct author, reviewer, and production-publisher principals and roles;
4. the Draft is created, deterministically validated through P0, submitted, and approved;
5. production promotion carries the exact current expected head and non-production source lineage;
6. the promotion is `PUBLISHED`, verification is `PASSED`, actor/request/idempotency audit identity
   is preserved, and exactly one content release is added;
7. the new character and its three chapters resolve from the new head through the PostgreSQL
   catalog path;
8. the pre-promotion run retains its old release and every exact revision pin;
9. same-key replay returns the same result with no second release or promotion intent; and
10. a new stale key returns `CONTENT_RELEASE_HEAD_CONFLICT` while head, definition count, release
    count, ordered pointers, and ordered release-pointer snapshots remain unchanged.

The first real-gate run passed because Tasks 1–9 already implemented the behavior, so no production
gap or fix commit was needed. Test efficacy was checked by temporarily omitting expected-head
forwarding in the publication adapter: the E2E failed at outcome 10 because stale promotion returned
`200` instead of `409`. The adapter was restored byte-for-byte and the gate returned green. The
temporary mutation was not committed.

## Final command evidence

Secret-bearing values are deliberately redacted. The final PostgreSQL command used the approved
local Admin identity, created a unique `rqc_test_*` database, rebound runtime/migration/content/Admin
children to that exact target, stripped ambient `PG*` and Admin values, and removed the database.
The four-role-reset focused integration also created and removed its own nested database and four
generated LOGIN roles; no application database was used.

| Gate | Exact command shape | Exit | Result |
|---|---|---:|---|
| Focused changed suites | `uv run pytest -q <ten changed test modules>` | 0 | 278 passed, 2 skipped |
| PostgreSQL | `RQC_PG_TEST_ADMIN_URL=<approved-local-admin-url> scripts/gate_postgres.sh` | 0 | 261 passed, 1721 deselected, 0 skipped, 1 approved warning; database removed |
| Serving | `scripts/gate_serving.sh` | 0 | Ruff passed; 1727 passed, 255 skipped, 1 approved warning; passed first run |
| Evaluation | `scripts/gate_evaluation.sh` | 0 | 904 passed; both network-free dataset validations passed |
| All | `scripts/gate_all.sh` | 0 | serving 1727 passed / 255 skipped; evaluation 904 passed |
| Static | `uv run ruff check .` | 0 | all checks passed |
| Format | `uv run ruff format --check <61 branch-changed Python files>` | 0 | all 61 files formatted |
| Diff | `git diff --check` | 0 | no output |
| Compose | required vars plus base `config --quiet` and local override equivalent | 0 | both rendered with no output |
| Branch/status | `git log -1 --oneline --decorate`; `git status --short --branch` | 0 | containing consolidated commit; detached linked worktree, clean after commit |

The sole warning in serving and PostgreSQL lanes is the pre-existing FastAPI TestClient
`StarletteDeprecationWarning` recorded by Ruling 1. No warning category or count was added.

The pre-existing timing-sensitive 1 ms generation-lease expiry test in
`tests/test_chat_generation_worker.py` is baseline-known and outside this Admin branch scope. It was
not edited. The final serving gate passed on its first run, so no retry was used. If it is the sole
serving failure in a later rerun, the permitted response is one recorded retry; no product or test
mutation is authorized.

## Boundedness and external-call statement

- No LLM, model provider, author, TTS, VOD, assessment, safety-policy, or external network client was
  constructed or called. The established scripted runtime pipeline is used only to create the old
  run whose release and revision pins are inspected; it performs no provider call.
- Admin validation and promotion reuse `CharacterPackArtifactValidator`, P0 `load_data_tree`,
  `validate_tree`, `resolve_character_pack`, `publish`, and `verify`. There is no duplicate manifest,
  validator, or content projection path.
- No published definition, release, pointer snapshot, or existing run pin is updated in place.
- This record contains no token, credential, DSN, archive body, definition body, prompt, scenario,
  transcript, or raw request body.
