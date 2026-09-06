# Task 2 report: chat runtime reconciliation and authoring-schema append

Date: 2026-09-07 KST

Status: DONE

## Scope and resulting commits

- CHAT worktree: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/chat-authoring-control-plane`
- CHAT merge commit: `9a4c307a71aab18c18ed0479d695e7cbbbd5ceee`
  - first parent: `d0e37412513399272fbc9da54ce9f5cddd857e1c`
  - second parent: pinned upstream `861e4d8a55e2dcc49086effa0952b8220eb02c91`
- BO worktree: `/Users/johnhuh619/projects/backoffice/.worktrees/chat-authoring-backoffice`
- BO paired-fence implementation commit: `127ef3eca5deef8ccecb33dcedee249a828bf0ed`
- This report is committed separately after the implementation commits so it can record their immutable IDs.

No push, main-branch integration, deployment, service activation, seed against a shared database, or live/ambient database operation was performed. No contrary evidence of a non-disposable deployment of the old authoring migration was found, so the approved local-only migration renumbering proceeded.

## Outcome

- Merged the pinned upstream runtime history without a blanket merge strategy.
- Kept the upstream runtime lineage and run-owner model authoritative through `0006_drop_quest_playthroughs`.
- Renamed only the unshipped local migration from `0004_authoring_workspace.py` to `0007_authoring_workspace.py` and changed only its header/revision ancestry to follow `0006_drop_quest_playthroughs`.
- The graph has one head: `0007_authoring_workspace`.
- The authoring DDL body is unchanged and retains the five authoring workspace/evidence tables plus modifier identity, evidence lineage, and promotion recovery pins.
- Runtime does not restore `runtime.quest_playthroughs` or `runtime.chapter_runs.playthrough_id`.
- Retained the deleted chat-local Admin package, Admin HTTP tests, and Admin/content-publish deployment entrypoints as deleted. Current documentation points authoring operations to the backoffice.
- Updated CHAT canary/restore fences and BO startup/schema/Compose/documentation consumers to `0007_authoring_workspace`.
- Deferred variable authoring-layout policy to Task 4 and the final cross-document consistency pass to Task 6, as approved.

## TDD evidence

### RED 1: real migration graph had two heads

After the required merge command and before changing the migration:

```bash
git merge --no-commit --no-ff 861e4d8a55e2dcc49086effa0952b8220eb02c91
uv run alembic heads
```

Result:

```text
0004_authoring_workspace (head)
0006_drop_quest_playthroughs (head)
```

The exact regression supplied by the brief was added first to `tests/test_authoring_schema_migration.py` and run:

```bash
uv run pytest -q tests/test_authoring_schema_migration.py::test_authoring_follows_remote_runtime_head
```

Result: `1 failed`; the assertion showed the actual heads `['0004_authoring_workspace', '0006_drop_quest_playthroughs']` instead of `['0007_authoring_workspace']`.

### GREEN 1: single serial head

Applied the file move and only these migration header changes:

```python
revision = "0007_authoring_workspace"
down_revision = "0006_drop_quest_playthroughs"
branch_labels = None
depends_on = None
```

Then:

```bash
uv run pytest -q tests/test_authoring_schema_migration.py::test_authoring_follows_remote_runtime_head
uv run alembic heads
```

Result: `1 passed`; `0007_authoring_workspace (head)`.

### RED 2: restore smoke still queried the retired playthrough table

The fake PostgreSQL boundary in `test_restore_smoke_rejects_an_open_run_without_a_snapshot` was changed first to exit 82 if the restore script submitted SQL containing `quest_playthroughs`. Running the test against the pre-fix script returned 82 and failed its expected open-run-snapshot diagnostic, proving the obsolete query was reached.

### GREEN 2: restore uses the run-owner model

Removed only the `runtime.quest_playthroughs` counter from the restore snapshot and changed the image-head fence to `0007_authoring_workspace`. The open-run snapshot count, missing-snapshot rejection, release-membership checks, and ordered SHA-256 fingerprint remain.

```bash
uv run pytest -q \
  tests/test_restore_smoke_script.py::test_restore_smoke_rejects_an_open_run_without_a_snapshot \
  tests/test_canary_reset.py::test_expected_migration_revision_tracks_the_current_alembic_head \
  tests/test_authoring_schema_migration.py::test_authoring_follows_remote_runtime_head
```

Result: `3 passed`.

### RED/GREEN 3: paired BO schema fence

Changed assigned BO tests to expect `0007` before changing production values:

```bash
uv run pytest -q tests/test_health.py tests/test_deployment_contract.py tests/test_schema_contract.py
```

RED result: `4 failed, 40 passed`; failures identified the stale settings default, Compose environment, rendered Compose environment, and `.env.example` override.

After updating `app/config.py`, `app/db/schema.py`, `docker-compose.yml`, and the controller-authorized active `.env.example`/README/release-runbook consumers:

```bash
uv run pytest -q tests/test_health.py tests/test_deployment_contract.py \
  tests/test_schema_contract.py tests/test_auth_errors.py tests/test_docs_contract.py
```

GREEN result: `76 passed`.

## Migration and PostgreSQL coverage

Added or retained these real-database paths:

- Empty database → `head`, with exact `alembic_version=0007_authoring_workspace`.
- Empty database → `0006_drop_quest_playthroughs` → `0007_authoring_workspace`, asserting authoring tables appear and neither retired runtime table/column reappears.
- `0007_authoring_workspace` → `0006_drop_quest_playthroughs` → `0007_authoring_workspace`, asserting the five authoring workspace/evidence tables are removed and restored while base Admin tables remain.
- Full fresh-head migration-vs-merged-SQLAlchemy-metadata comparison.
- Actual violating-row rejection for mixed release/version snapshot foreign keys.
- Actual violating-row coverage for runtime checks and the partial-index/ordered-terminal-delivery migration behavior.
- Role separation/default-grant checks and open-run snapshot preservation.

The required supported gate was run against a newly created, task-owned PostgreSQL 17.6 container named `rqc-task2-chat-authoring-pg-20260907`, published only on an automatically allocated `127.0.0.1` port (`59290`). No ambient DB URL was inherited.

```bash
RQC_PG_TEST_ADMIN_URL='postgresql://postgres:<task-local-password>@127.0.0.1:59290/postgres' \
  ./scripts/gate_postgres.sh
```

Result:

- fixture publication: 5 characters, 20 chapters, 45 versions
- content verification: `{"driftCount": 0, "drift": []}`
- PostgreSQL lane: `240 passed, 2445 deselected, 2 warnings in 72.59s`
- no skips in the PostgreSQL lane
- guarded child: `rqc_test_69b3d9ebf78e`
- gate cleanup: `postgres gate: OK (rqc_test_69b3d9ebf78e removed)`

Before removing the server container, a read-only database-list query showed no remaining `rqc_test_*` database. Then only the task-owned container was removed:

```bash
docker rm -f rqc-task2-chat-authoring-pg-20260907
docker ps -a --filter name='^rqc-task2-chat-authoring-pg-20260907$' --format '{{.Names}}'
```

The final filter was empty. Existing `dokilabs-*`, `relationship-quest-chat-postgres-1`, and all other pre-existing containers were not changed or removed.

## Source-authority verification

Every source migration from the pinned upstream commit was compared by Git blob hash against the working tree after resolution:

| file | blob | result |
| --- | --- | --- |
| `migrations/versions/0001_initial_schema.py` | `5488d3732b55edfb92a7d69caa675459ccc779e0` | MATCH |
| `migrations/versions/0002_free_chat.py` | `f9a0ecb43bedbb0ffeacf4e486341693fa29aac6` | MATCH |
| `migrations/versions/0003_ordered_terminal_delivery.py` | `74276af2fa5a949c6ff16652165e169a07062ff5` | MATCH |
| `migrations/versions/0004_run_owner_columns.py` | `72267ade47919f3e7f730eb66419306c5f3c46f4` | MATCH |
| `migrations/versions/0005_release_playthrough_writes.py` | `2e38f8e4833a3cea2a8196014042201d12c8973d` | MATCH |
| `migrations/versions/0006_drop_quest_playthroughs.py` | `db301cf7361d901288cfb9b4e544f1f6a4e09eda` | MATCH |
| `src/relationship_quest_chat/adapters/storage/postgres/schema.py` | `d5ab9bc7f081423a0ba1be142a1f6f72ae557494` | MATCH |
| `src/relationship_quest_chat/adapters/storage/postgres/repository.py` | `671ce7fc82ac5b6b181b5e641c8997b7ff1cd597` | MATCH |
| `src/relationship_quest_chat/application/journey.py` | `89e03ce558a2024d510d200605ee877976c26ddb` | MATCH |
| `src/relationship_quest_chat/application/chapter_close.py` | `989e461a2ae859972d8a0a9ff2e1d7fb1a9ff663` | MATCH |

The old and renamed authoring migration bodies were separately hashed after line 16 (the header/revision block). Both were:

```text
9e9dac1a3ba0a773d2511ee26156a4ad5c157b1f66eddc88de7508fc5ffc8a33
```

This proves the authoring upgrade/downgrade body was preserved byte-for-byte; only the filename and required header ancestry changed.

## Conflict-by-conflict resolution

No `-X ours`, `-X theirs`, checkout-wide selection, or union merge was used.

| conflict | semantic resolution |
| --- | --- |
| `CLAUDE.md` | Kept upstream run-owner/playthrough-retirement migration narrative; retained migrate→serve and backoffice review→promotion boundary; current head is 0007. |
| `README.md` | Kept upstream runtime/opening/content updates and current fixture versions; retained four runtime roles, removed chat-local Admin/publisher roles, and set current head to 0007. |
| `docs/deployment/chat-svc-admin-content-api.md` | Preserved the reviewed backoffice-only authoring API boundary in full; rejected the incoming chat-local Admin API instructions; advanced only the fence to 0007. |
| `docs/deployment/chat-svc-docker.md` | Preserved upstream runtime deployment/reset semantics and backoffice boundary; all active head checks now use 0007. |
| `docs/deployment/chat-svc-internal-api.md`, `.html` | Preserved upstream API/run contracts and retired Admin routes; readiness names 0007. |
| `docs/deployment/chat-svc-schema.md`, `.html` | Preserved upstream run-owner lineage and explicit 0006 table/column retirement as history; retained independent backoffice promotion flow; current/restore head is 0007. |
| `docs/runbooks/agent-character-onboarding.md` | Kept the backoffice workspace/revision/evidence/review/promotion checklist; retained upstream runtime facts; did not revive direct production CLI publication; current head is 0007. |
| `docs/runbooks/character-chapter-uid-cutover.md` | Preserved upstream UID/run schema cutover content and backoffice publication/activation separation; all active fences use 0007. |
| `docs/runbooks/chat-db-backup-restore.md` | Preserved upstream run snapshot/release integrity checks, removed the obsolete playthrough counter, and changed current/restore head to 0007. |
| `docs/runbooks/chat-svc-alerts.md` | Preserved upstream alert matrix; readiness containment checks 0007. |
| `docs/runbooks/chat-svc-deploy-rollback.md` | Preserved upstream ordered delivery/run-lineage rollout; retained four-role runtime and backoffice promotion/repository-only canary semantics; all current/canary/recovery fences use 0007. |
| `docs/runbooks/local-admin-api.md` | Preserved the reviewed local backoffice control-plane guide in full and rejected incoming instructions to recreate chat-local Admin Compose services; fence is 0007. |
| `scripts/chat_restore_smoke.sh` | Kept upstream run-snapshot/fingerprint behavior, local isolation, and repository-owned tool path; removed the dropped table query and set head fence to 0007. |
| `scripts/db_ops/canary_reset.py` | Kept the repository-owned extracted tool and existing admin/content/runtime role separation; set expected head to 0007 while retaining upstream run-owner invariant queries. |
| `tests/test_admin_deployment_contract.py`, `tests/test_admin_postgres_repository.py` | Kept deleted; did not revive tests for the removed chat-local Admin surface. |
| `tests/test_authoring_schema_migration.py` | Retained authoring/RBAC/audit/evidence/promotion checks; added the exact serial-graph regression and 0007→0006→0007 real-PG coverage. |
| `tests/test_canary_reset.py` | Preserved all destructive safety/role/invariant coverage; current head assertion is 0007. |
| `tests/test_chat_svc_contract_docs.py` | Preserved Admin-retirement/backoffice-boundary assertions and upstream current-doc checks; added narrow historical allowance for the factual 0006 playthrough-drop description while keeping stale-head detection. |
| `tests/test_fresh_migration_path.py` | Preserved upstream metadata-drift and actual violating-row tests plus local ordered-delivery coverage; current head is 0007 and a distinct 0006→0007 path was added. |
| `tests/test_restore_smoke_script.py` | Preserved local-resource isolation, missing-snapshot, membership, and fingerprint checks; fake PostgreSQL now rejects any playthrough query and uses 0007. |

All conflict markers were removed and the merge commit has the required two parents.

## BO paired consumers

Task-listed changes:

- `chat-svc/app/config.py`
- `chat-svc/app/db/schema.py`
- `chat-svc/docker-compose.yml`
- `chat-svc/tests/test_health.py`
- `chat-svc/tests/test_deployment_contract.py`
- `chat-svc/tests/test_schema_contract.py`

The controller clarified that the abbreviated file list omitted active paired consumers required by the same checklist. The following were therefore also updated, with no API or authoring-policy changes:

- `chat-svc/.env.example`
- `chat-svc/README.md`
- `chat-svc/docs/release-runbook.md`
- `chat-svc/tests/test_auth_errors.py`
- `chat-svc/tests/test_docs_contract.py`

Historical `chat-svc/docs/acceptance-report.md` references to the old unshipped `0004_authoring_workspace` remain untouched, as required. Approved plan/brief history was also not rewritten.

## Final verification

CHAT:

```bash
uv run pytest -q
```

Result: `2448 passed, 237 skipped, 2 warnings in 60.01s`.

```bash
uv run alembic heads
uv run pytest -q tests/test_admin_surface_retired.py tests/test_canary_reset.py tests/test_restore_smoke_script.py
```

Result: one head (`0007_authoring_workspace`) and `85 passed in 2.90s`.

```bash
uv run ruff check migrations/versions/0007_authoring_workspace.py \
  scripts/db_ops/canary_reset.py tests/test_authoring_schema_migration.py \
  tests/test_canary_reset.py tests/test_fresh_migration_path.py \
  tests/test_restore_smoke_script.py tests/test_chat_svc_contract_docs.py
git diff --cached --check
```

Result: `All checks passed!`; diff check clean before the CHAT commit.

BO:

```bash
uv run pytest -q
```

Result: `307 passed, 85 skipped in 1.32s`.

```bash
uv run pytest -q tests/test_health.py tests/test_deployment_contract.py \
  tests/test_schema_contract.py tests/test_auth_errors.py tests/test_docs_contract.py
```

Result: `76 passed in 0.44s`.

`git diff --check`/`git diff --cached --check` were clean before the BO implementation commit. The BO virtual environment does not install a `ruff` executable (`uv run ruff check ...` reported `Failed to spawn: ruff`); this is recorded rather than changing dependencies. The full BO test suite passed.

Revision scans:

- CHAT active-tree `rg -n '0004_authoring_workspace'`: no matches.
- BO active config/tests/runbook scan: no matches.
- BO remaining matches occur only in the immutable historical acceptance report and the approved reconciliation history.

## Self-review and concerns

- Verified the merge commit is a real two-parent merge and contains the fresh 0006→0007 regression.
- Verified upstream migrations 0001–0006 and the four named runtime source files byte-for-byte by blob hash.
- Verified authoring DDL body identity independently by SHA-256.
- Verified chat-local Admin package and entrypoints remain absent.
- Verified restore tooling cannot query the dropped playthrough table in its exercised SQL boundary.
- Verified no active old-authoring revision references remain.
- Verified all task-owned PostgreSQL resources were removed.

No blocking concern remains. Two pre-existing/non-blocking CHAT warnings were reported: Starlette's `httpx` TestClient deprecation and an invalid-escape `SyntaxWarning` in the incoming authored-opening test fixture. BO lacks a local Ruff executable, but its full suite is green. Task 4 still owns variable authoring layout policy, and Task 6 still owns the planned final documentation consistency review.
