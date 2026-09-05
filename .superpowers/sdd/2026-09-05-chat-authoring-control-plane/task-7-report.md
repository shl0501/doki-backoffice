# Task 7 — Immutable overlay content publisher and promotion API

## Status

Complete on `codex/chat-authoring-backoffice`.

Implementation commit: `16677a1 feat: publish immutable overlay content releases`

## Delivered behavior

- Added an async PostgreSQL `OverlayPublisher` that compiles a validated immutable authoring
  revision, acquires a transaction-scoped advisory lock, locks and compares the caller-pinned
  content HEAD, and advances HEAD with a final compare-and-swap.
- Every publication creates a new complete release. It copies all character and chapter
  memberships from the prior HEAD, then applies only the deterministic `ChangeScope`:
  `INITIAL_CHARACTER`, `CHARACTER_REVISION`, `CHAPTER_REVISION`, or `QUEST_REVISION`.
- Character, chapter, and generation-profile versions use immutable canonical keys. A key is
  reused only after both its stored payload hash and a fresh canonical hash of its persisted
  payload match the candidate; any mismatch rolls back the entire content transaction.
- Planning, post-write verification, and post-commit verification use one manifest projection.
  It covers character aggregates/memberships, chapter aggregates/memberships, and deduplicated
  generation-profile aggregates. Projection reads traverse the complete release/FK path and
  recompute immutable payload hashes.
- Publisher input is fenced to validated revisions with consistent lineage, scope, document
  uniqueness, document hashes, snapshot digest, and scope-to-compiled-chapter closure.
- Added a three-boundary promotion orchestration: durable Admin `PENDING` claim, independent
  Content publication, then independent Admin terminal finalization. Unexpected failures after a
  durable boundary deliberately leave `PENDING` for Task 8 reconciliation.
- The Admin claim transaction re-locks authoritative principal/role, draft, authoring revision,
  terminal review, approver authorization, and active evidence rows before creating `PENDING`.
  It requires a previously submitted, currently `APPROVED` draft; a current `APPROVED` review;
  matching artifact/closure/evidence fingerprints; a still-active REVIEWER; canonical evidence
  hashes; and the exact pinned active-evidence digest.
- Production claims require the current `PRODUCTION_PUBLISHER` role, a different active REVIEWER,
  and a matching previously published source-environment lineage. Non-production claims require
  the current `PROMOTER` role.
- Promotion success and safe terminal errors complete the existing Admin idempotency fence.
  Same-request terminal replays do not publish again; in-progress claims and key reuse with a
  different request fingerprint return the stable safe errors.
- Registered:
  - `POST /admin/v1/environments/{environment}/promotions`
  - `GET /admin/v1/promotions/{promotionId}`
  - `POST /admin/v1/promotions/{promotionId}/reconcile`
  - `GET /admin/v1/content/head`
- The reconcile surface is intentionally limited to returning terminal records and preserving
  ambiguous `PENDING` state. Detailed crash recovery and platform sync remain Task 8 work.
- No api-svc sync/activation call, relationship-quest-chat runtime import, or chat runtime change
  was added.

## Files

- Added `chat-svc/app/db/publisher.py`
- Added `chat-svc/app/db/promotion_repository.py`
- Added `chat-svc/app/services/promotions.py`
- Added `chat-svc/app/api/schemas/promotions.py`
- Added `chat-svc/app/api/routes/promotions.py`
- Modified `chat-svc/app/main.py`
- Modified `chat-svc/pyproject.toml` to register the live-PostgreSQL test marker
- Added `chat-svc/tests/test_overlay_publisher_pg.py`
- Added `chat-svc/tests/test_promotion_service.py`
- Added `chat-svc/tests/test_promotion_api.py`

Admin promotion persistence was kept in a focused repository so the Content publisher remains
bound exclusively to the Content pool and neither transaction can accidentally span both pools.

## RED evidence

Work proceeded from the smallest executable RED requested by the coordinator, then expanded
incrementally:

1. `uv run pytest tests/test_overlay_publisher_pg.py -q`

   Collection failed with `ModuleNotFoundError: app.db.publisher`. The initial overlay and stale
   expected-HEAD contracts existed before publisher implementation.

2. `uv run pytest tests/test_promotion_service.py tests/test_promotion_api.py -q`

   Collection failed with missing `app.services.promotions` and
   `app.api.routes.promotions` modules.

3. `uv run pytest tests/test_promotion_service.py -q`

   Collection failed with `ModuleNotFoundError: app.db.promotion_repository` after adding the
   authoritative Admin persistence contract.

The subsequent PostgreSQL matrix exposed and corrected its test harness's async count collection;
all product assertions then passed. Defensive review also found and fixed generation-key
same-revision/different-payload handling, strict verification-result matching, missing-release
completeness, and terminal-error idempotency resource persistence before final verification.

## GREEN evidence

A real disposable PostgreSQL 16 instance was run in Docker on `127.0.0.1:55437`; tests used the
actual asyncpg driver, SQLAlchemy transactions, constraints, row locks, advisory transaction lock,
and concurrent connections.

- Focused promotion/service/API suite with PostgreSQL:

  `RQC_TEST_DATABASE_URL=postgresql+asyncpg://... uv run pytest tests/test_promotion_service.py tests/test_promotion_api.py -q`

  Result: `20 passed in 1.55s`.

- Focused Content PostgreSQL suite:

  `RQC_TEST_DATABASE_URL=postgresql+asyncpg://... uv run pytest -m pg tests/test_overlay_publisher_pg.py -q`

  Result: `9 passed in 1.51s`.

- Full chat-svc suite against the disposable PostgreSQL instance:

  `RQC_TEST_DATABASE_URL=postgresql+asyncpg://... uv run pytest -q`

  Result: `199 passed in 3.35s`.

- `uv run ruff check .` → `All checks passed!`
- `uv run ruff format --check .` → `45 files already formatted`
- `uv run python -m compileall -q app tests` → exit 0
- `git diff --check` → exit 0

## Coverage highlights

- All four change types and preservation of untouched character, chapter, and generation
  memberships.
- Required expected HEAD, stale writer rejection, and two simultaneous writers from the same HEAD
  producing exactly one successor and one safe conflict.
- Immutable character/chapter/generation payload verification and full rollback on a conflicting
  generation key.
- Manifest equality after write, post-commit verification, complete FK projection, and detection
  of persisted generation-payload tampering.
- Current promoter and approver RBAC, approval fingerprints, active-evidence digest, production
  source policy, and production-only publisher role.
- Admin `PENDING`/terminal transaction separation, success/error idempotency replay, key-reuse
  conflict, no duplicate publication on replay, safe API errors, and all registered route shapes.

## Concerns

No Task 7 blocker. Task 8 must implement recovery of ambiguous `PENDING` promotions and platform
sync state transitions. Until then, the registered reconcile endpoint intentionally returns the
safe dependency-unavailable response for `PENDING` instead of guessing whether the independent
Content transaction committed.

## Fix Round 1

### Status and commits

Complete.

- backoffice implementation: `d175580 fix: harden immutable content promotion`
- relationship-quest-chat schema source: `8d4e0e5 fix: pin promotion recovery identity`

### Corrections

- Added required trusted `CONTENT_ENVIRONMENT` configuration and injected it into the promotion
  service. The service rejects a path environment that differs from the configured Content pool
  with the stable safe `PROMOTION_INTENT_CONFLICT` response before role selection, Admin access,
  planning, or Content publication. There is no staging/local default, including when production
  safety validation is enabled.
- Corrected QUEST overlays to follow the full immutable revision snapshot whenever the QUEST
  document changed. The publisher now refreshes the quest-dependent character aggregate, deletes
  the character's prior chapter memberships, and installs every compiled chapter membership,
  including unchanged chapter documents and generation profiles. Other characters remain on the
  exact prior immutable membership IDs. Multi-chapter QUEST types whose QUEST document did not
  change retain normal scoped-overlay behavior.
- Added a read-only deterministic planning phase before the Admin `PENDING` claim. The claim still
  re-locks and rechecks every authoritative approval/RBAC/evidence gate and now also compares the
  candidate revision ID with the current draft before persisting it.
- Every new `PENDING` promotion persists `authoring_revision_id` and
  `planned_manifest_hash`. Publication recalculates the same character/chapter/generation
  projection while holding the advisory lock and rejects a mismatch before any version or release
  write. Finalization additionally requires the committed manifest to equal the pinned plan.
- Extended the unreleased relationship-quest-chat `0004_authoring_workspace` migration and both
  SQLAlchemy schema mirrors with the restricted immutable-revision FK, lowercase SHA-256 check,
  and a paired recovery-identity constraint. The columns remain nullable solely so upgrades with
  legacy pre-0004 promotion rows are possible; the new claim path always writes both values.
- Promotion response and idempotency replay serialization now carry the durable recovery identity,
  so Task 8 can recover from the immutable revision rather than a later mutable draft.
- No api-svc synchronization, activation, or relationship-quest-chat runtime behavior was added.

### RED evidence

- Missing trusted environment: the new settings test failed because `Settings` silently
  constructed without `content_environment`.
- Missing recovery schema: backoffice metadata signature and relationship-quest-chat metadata
  tests failed because both correlation columns, their FK, and checks were absent.
- Missing recovery orchestration: promotion tests initially failed to import `PublicationPlan`.
- Canonical QUEST parity: the live two-chapter PostgreSQL regression showed the changed character
  still referenced `existing-character-r1`; both the expected canonical aggregate key and the
  changed membership assertion failed before the dependency overlay was corrected.

### GREEN evidence

All PostgreSQL evidence used gate-owned disposable `rqc_test_*` databases on the local PostgreSQL
container; no shared application database was used.

- Backoffice Content publisher live PostgreSQL suite: `11 passed in 1.12s`.
- Backoffice promotion service/API suite with live PostgreSQL: `23 passed in 1.23s`.
- Backoffice full chat-svc suite with live PostgreSQL and no skips: `205 passed in 2.50s`.
- relationship-quest-chat Admin schema migration plus fresh migration path: `41 passed in 3.31s`.
- relationship-quest-chat affected Admin promotion/API/canary suite: `80 passed in 2.34s` (one
  existing Starlette deprecation warning).
- Backoffice `ruff check .`, `ruff format --check .`, `compileall`, and `git diff --check`: pass.
- relationship-quest-chat changed-file Ruff, format, compile, and `git diff --check`: pass.

The QUEST regression covers a full two-chapter immutable snapshot where the QUEST and one chapter
definition changed. It verifies canonical quest-dependent character and chapter keys, refresh of
both chapter memberships, exact preservation of a second character and its chapter, and manifest
equality across pre-write planning, committed storage, post-write verification, and an independent
projection of chat-svc's canonical `CompiledRelease` manifest material.

The crash-boundary PostgreSQL regression stops after the Admin claim, proves the `PENDING` row alone
pins the immutable revision and planned manifest, commits the direct Content successor, and proves
that successor's `previous_release_id` and manifest match the pinned values while Admin remains
`PENDING` before finalization.

### Deferred concern

The reviewer's role-revocation replay observation remains intentionally deferred to Task 8, as
ledgered. Legacy promotion rows created before the new 0004 extension can have null recovery fields;
all promotions created by this backoffice publisher after the fix are paired and non-null.
