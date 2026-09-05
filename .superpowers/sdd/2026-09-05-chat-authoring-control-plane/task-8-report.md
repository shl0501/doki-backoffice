# Task 8 — Crash reconciliation and independent platform sync

## Status

Complete on `codex/chat-authoring-backoffice`.

Implementation commit:

- `63996eb70b249c7f01a1ca9a6254db20972f0cda` —
  `feat: reconcile releases and retry platform sync`

No schema expansion, chat runtime change, activation call, or source-repository edit was made.

## Delivered behavior

### Promotion reconciliation

- A `PENDING` promotion is reconstructed exclusively from its persisted
  `authoring_revision_id`, `planned_manifest_hash`, `expected_release_id`, closure digest, and
  original promotion idempotency correlation. Reconciliation never uses the mutable draft to
  rediscover the approved revision.
- One consistent Content-database statement reads the current HEAD and at most two direct
  successors of the persisted expected HEAD.
- No successor while HEAD still equals the expected release retries the same immutable revision
  with the persisted manifest pin. The resulting release is read-only verified and atomically
  finalized in Admin.
- Exactly one successor is accepted only when its stored manifest equals the pinned planned
  manifest and a fresh, complete read-only projection verification succeeds.
- A mismatched successor terminalizes as `CONFLICT` with
  `CONTENT_IMMUTABLE_VERSION_CONFLICT`. Multiple direct successors or an advanced HEAD with no
  reconcilable direct successor terminalize as `CONFLICT` with
  `CONTENT_RELEASE_HEAD_CONFLICT`. No branch is guessed.
- Repeated reconciliation returns the stored terminal record without touching Content. Racing
  reconcilers converge on one direct successor and one terminal Admin result.
- Admin and Content operations remain separate transactions and use their separately injected
  engines.

### Platform sync

- Added `PlatformSyncState` with `NOT_REQUESTED`, `PENDING`, `SYNCED`, and `FAILED`, plus an
  independent `PlatformSyncService` and PostgreSQL repository state machine.
- `POST /admin/v1/promotions/{promotionId}/platform-sync` accepts only a `PUBLISHED` promotion,
  requires an authenticated current publisher role, and carries `Idempotency-Key` and optional
  `X-Request-Id` into the durable claim and audit records.
- The claim transaction locks the promotion, validates authoritative environment-specific RBAC,
  claims the idempotency record, moves sync state to `PENDING`, and writes its correlated audit
  event atomically.
- The target platform character ID and expected UID/count are derived from the pinned immutable
  authoring revision, validation report, project identity, and the reserved immutable
  `PLATFORM_LEDGER/authoritative` document. Revision/document/ledger digests, report closure,
  character identity, and chapter UID closure are rechecked before any external call.
- The only external mutation is authenticated
  `POST /api/v1/admin/characters/{id}/chapters/sync` with a three-second timeout. No activation
  endpoint exists in this flow.
- A response is accepted only when it is HTTP 200 with a canonical `characterUid` matching the
  pinned ledger and a strict positive integer `synced` exactly matching the pinned revision's
  chapter count.
- Success atomically persists `SYNCED`, the timestamp, terminal idempotency response, and audit
  event. Any upstream 4xx/5xx, timeout, malformed body, false/non-integer count, UID mismatch, or
  count mismatch atomically persists retryable `FAILED` and the safe `PLATFORM_SYNC_FAILED`
  envelope. A new idempotency key can retry a failed sync; the original key replays its stored
  result.
- Sync failure never changes the promotion publication state or Content HEAD.

### Task 7 carryovers closed

- Promotion POST now authenticates at the route and lets the service/repository perform replay
  ordering. An identical terminal idempotency replay first confirms that the principal is still
  active in Admin, then returns the stored terminal response before current
  `PROMOTER`/`PRODUCTION_PUBLISHER`, draft, review, evidence, planning, or Content gates. A changed
  request fingerprint with the same key remains `409 IDEMPOTENCY_KEY_REUSED`.
- `OverlayPublisher.publish` now requires `planned_manifest_hash` as a mandatory keyword-only
  argument and unconditionally compares the planned projection with it. Every production and
  reconciliation call supplies the persisted promotion pin; direct publisher tests were updated
  to plan and pass the pin explicitly.

## Files

- Added `chat-svc/app/services/platform_sync.py`.
- Added `chat-svc/tests/test_promotion_reconcile.py`.
- Added `chat-svc/tests/test_platform_sync.py`.
- Added `chat-svc/tests/promotion_pg_support.py` for isolated real-PostgreSQL fixtures.
- Modified promotion routes/schemas, api-svc client, promotion service/repository, authoring
  repository, and Content publisher.
- Updated existing promotion API/service and publisher PostgreSQL tests for replay ordering and
  the mandatory manifest pin.

## TDD evidence

Work began with executable failing tests before implementation:

1. The first `PENDING`-after-Content-commit reconciliation test failed because the existing
   reconcile surface only called `get()` and returned dependency unavailable for `PENDING`.
2. The first platform-sync test failed collection because `app.services.platform_sync` did not
   exist.
3. The expanded successor matrix failed for zero, mismatched-one, two, and irreconcilably advanced
   successors before recovery inspection and terminalization were implemented.
4. Service and route replay tests returned `403` after role revocation before replay was moved
   ahead of mutable authorization.
5. Real PostgreSQL repository tests failed while `prepare_reconciliation` and
   `SqlPlatformSyncRepository` were absent.
6. The immutable-ledger identity test remained RED after the first sync implementation: changing
   the mutable project platform ID was incorrectly accepted until the reserved ledger body and
   digest became authoritative inputs.

The old Task 7 regression run initially reported `11 failed, 24 passed`: one old repository fake
lacked the new reconciliation interface, one route test assumed route-level authorization, and
nine direct Content publisher calls omitted the now-mandatory manifest pin. Those tests were
updated without weakening replay or publisher invariants; the same regression group then passed
`35/35`.

## PostgreSQL and coverage evidence

A disposable PostgreSQL 16 Docker instance on `127.0.0.1:55438` was used through asyncpg with
freshly dropped/recreated `admin` and `content` schemas. This exercised real constraints,
transactions, row locks, concurrent connections, Content advisory locking, and idempotency unique
constraints.

The Task 8 suite covers:

- crash points `AFTER_PENDING`, `AFTER_CONTENT_COMMIT`, and `BEFORE_TERMINALIZE`;
- zero, one, and two direct successors; matching and mismatching manifests; advanced HEAD;
- matching manifest with failed read-only verification;
- repeated and concurrent reconciliation;
- mutable draft changes after the immutable revision was pinned;
- terminal promotion replay after role and draft revocation, active-principal authentication, and
  changed-payload key reuse;
- sync claim/complete/fail/retry/replay transactions and two concurrent claims;
- PUBLISHED-only gating, environment-specific RBAC, immutable revision/report/ledger validation,
  different-promotion idempotency-key reuse, and correlated audit fields;
- api-svc 4xx, 5xx, timeout, malformed body, missing fields, boolean `synced`, mismatched UID,
  mismatched count, and the exact sole POST path;
- preservation of both promotion `PUBLISHED` state and Content HEAD after sync failure.

## Final verification

- Focused Task 8 with real PostgreSQL:

  `RQC_TEST_DATABASE_URL=postgresql+asyncpg://... uv run pytest tests/test_promotion_reconcile.py tests/test_platform_sync.py -q`

  Result: `39 passed in 3.81s`.

- Combined reconciliation, sync, promotion API/service, and publisher regression suite before the
  final edge additions: `70 passed in 5.27s`.
- Full chat-svc suite with real PostgreSQL:

  `RQC_TEST_DATABASE_URL=postgresql+asyncpg://... uv run pytest -q`

  Result: `245 passed in 5.98s`.

- `uv run ruff check .` — `All checks passed!`
- `uv run ruff format --check .` — `49 files already formatted`
- `uv run python -m compileall -q app tests` — exit 0
- `git diff --check` — exit 0

## Self-review and concerns

- The system deliberately fails closed for legacy `PENDING` rows without Task 7 recovery pins or
  without their sole original `PROMOTION_PENDING` audit/idempotency correlation. All new claims
  persist the required identity.
- A process death after api-svc has committed but before Admin records `SYNCED` leaves the sync
  claim `PENDING`. The current schema has no lease/attempt timestamp with which to prove a safe
  automatic takeover, so this task does not guess or issue an unbounded duplicate external call.
  Upstream chapter sync itself is idempotent, but stale-claim recovery should be explicitly
  defined in the operations runbook or a future leased-claim design.
- No remaining Task 8 implementation or verification blocker was found.

## Fix Round 1 — Environment fencing and durable target-validation failure

### Status and implementation commit

Complete.

- `487940d4e47cd4274efd6b764bd123eb7e11de78` —
  `fix: harden reconcile and platform sync recovery`

### Corrections

- Reconciliation now compares the persisted promotion environment with the service's trusted
  `CONTENT_ENVIRONMENT` immediately after the Admin repository prepares the record and before a
  terminal record can replay, a Content recovery snapshot/head can be read, a publication can be
  retried, or Admin can fail/finalize the promotion. A wrong-pool request returns the stable
  `409 PROMOTION_INTENT_CONFLICT` after authoritative RBAC; an actor without the persisted
  environment's role still receives the existing safe `403 ADMIN_FORBIDDEN` from Admin preflight.
- Matching-environment terminal reconciliation remains an idempotent stored-record return without
  Content access.
- Platform sync now commits the winning idempotency row, `PENDING` state, and correlated
  `PLATFORM_SYNC_PENDING` audit before it derives the fallible immutable target. The claim audit
  uses already-persisted revision/release pins and does not depend on target validation.
- Target preparation runs after that durable claim. A malformed revision, validation report,
  closure, project identity, or immutable platform ledger raises the same safe
  `PLATFORM_SYNC_FAILED` and is finalized through one Admin transaction that persists `FAILED`,
  completes the idempotency response, and writes the correlated failure audit. The service never
  reaches api-svc for this branch.
- The same idempotency key replays the completed failure before target validation; after the
  immutable target is repaired, a new key can claim and retry normally. Existing row locking still
  permits exactly one concurrent claim winner.
- No schema, api-svc activation, or chat runtime change was introduced.

### RED evidence

The focused reviewer probes ran before production changes and failed four assertions:

- a production `PENDING` promotion on a staging service reached the Content publisher and became
  `ADMIN_DEPENDENCY_UNAVAILABLE`;
- a production terminal promotion on a staging service returned the stored record;
- the route plus real repository returned 503 after touching the Content sentinel instead of the
  stable 409 environment conflict; and
- malformed pinned ledger validation rolled back the transaction, leaving no sync idempotency row,
  `FAILED` state, or claim/failure audits.

After the environment guard alone was added, all three cross-environment service/route cases
passed. After the durable claim/prepare/fail split, the malformed-target lifecycle test passed,
including same-key replay with no revalidation/external call and successful new-key retry.

### Final verification

A fresh disposable PostgreSQL 16 container on `127.0.0.1:55438` exercised the real Admin and
Content schemas, transactions, locks, and concurrency.

- Focused Task 8 PostgreSQL suite:

  `RQC_TEST_DATABASE_URL=postgresql+asyncpg://... uv run pytest tests/test_promotion_reconcile.py tests/test_platform_sync.py -q`

  Result: `43 passed in 4.31s`.

- Combined promotion service/API, Content publisher, reconciliation, and platform-sync regression
  suite: `78 passed in 6.23s`.
- Full chat-svc suite with real PostgreSQL: `249 passed in 6.57s`.
- `uv run ruff check .` — `All checks passed!`
- `uv run ruff format --check .` — `49 files already formatted`
- `uv run python -m compileall -q app tests` — exit 0
- `git diff --check` — exit 0

### Concern

The original bounded stale-claim concern remains: an actual process death after an external
api-svc commit but before Admin success finalization leaves `PENDING` because the current schema
has no lease proof for takeover. This fix specifically makes deterministic pre-call target
validation failures durable and replayable; it does not broaden duplicate-call authority.

## Fix Round 2 — Strict post-claim preparation boundary

### Status and implementation commit

Complete.

- `801d165574bc45794db2ed406f174f4efcf29be0` —
  `fix: finalize platform sync preparation failures`

### Correction

- The already-durable platform-sync claim now has one strict exception boundary around all target
  preparation that occurs before api-svc is called. Every ordinary `Exception` is replaced with a
  new detail-free, retryable `PLATFORM_SYNC_FAILED`; the original validation, dependency, driver,
  or programming-error type/message is not exposed.
- The normalized failure is passed through the existing real PostgreSQL failure finalizer, which
  atomically moves the promotion's independent sync state from `PENDING` to `FAILED`, completes the
  winning idempotency record with the safe 503 response, and writes the correlated
  `PLATFORM_SYNC_FAILED` audit. Publication state and Content remain untouched.
- Validation-domain `AdminApiError` subclasses are normalized as well as translated/raw dependency
  errors. This closes the prior hole where `CharacterPackInvalid`, `AuthoringDocumentInvalid`,
  `AdminDependencyUnavailable`, SQLAlchemy errors, or unexpected programming exceptions could
  leave a permanent pre-external `PENDING`/`IN_PROGRESS` claim.
- The boundary deliberately catches `Exception`, not `BaseException`. `asyncio.CancelledError`
  therefore keeps its cancellation semantics and is not misreported or terminalized.
- If the failure-finalization Admin transaction itself is unavailable, its safe
  `ADMIN_DEPENDENCY_UNAVAILABLE` propagates. Persistence is not claimed in that case. A one-shot
  preparation failure followed by a healthy finalizer does converge to durable `FAILED`.
- Same-key replay reads the completed failure before preparation and api-svc; a new key can retry
  and succeed once preparation is healthy. No schema or activation change was needed.

### RED and regression evidence

Before the boundary change, the new post-claim matrix produced `5 failed, 1 passed`:

- pinned revision reconstruction leaked `CHARACTER_PACK_INVALID`;
- representative validation leaked `AUTHORING_DOCUMENT_INVALID`;
- dependency, SQLAlchemy, and unexpected programming failures surfaced
  `ADMIN_DEPENDENCY_UNAVAILABLE`; and
- each ordinary failure left the durable sync claim unfinished rather than producing the required
  terminal failure lifecycle.

The cancellation case was the sole initial pass, proving the old code already allowed
`CancelledError` to escape. It remains a pass after the fix and asserts that no false failure audit
or api-svc call occurs.

Real-PostgreSQL regressions now cover pinned-revision `CharacterPackInvalid`, representative
`AuthoringDocumentInvalid`, explicit dependency failure, a one-shot SQLAlchemy operational error,
an unexpected runtime error, finalizer unavailability, cancellation, detail redaction, exact
claim/failure audit correlation, same-key replay without re-preparation/external mutation, and
successful new-key retry.

### Final verification

A fresh disposable PostgreSQL 16 container on `127.0.0.1:55438` was used.

- Focused Task 8 PostgreSQL suite: `50 passed in 6.95s`.
- Combined promotion service/API, Content publisher, reconciliation, and platform-sync regression
  suite: `85 passed in 8.76s`.
- Full chat-svc suite with real PostgreSQL: `256 passed in 8.93s`.
- `uv run ruff check .` — `All checks passed!`
- `uv run ruff format --check .` — `49 files already formatted`
- `uv run python -m compileall -q app tests` — exit 0
- `git diff --check` — exit 0

### Concern

The bounded crash concern is unchanged: cancellation or process death after the durable claim can
leave `PENDING`, and the current schema has no lease proof for safe automatic takeover. Ordinary
pre-call preparation failures are now fully normalized, terminalized, replayable, and retryable.
