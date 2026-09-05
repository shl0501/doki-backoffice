# Task 10 — Database roles and deployment contract

## Status

Complete across the two isolated worktrees.

- `relationship-quest-chat`: `58ef8e28b28c9a63340ac93b87a4626253dd7cbb` —
  `chore: restrict chat runtime database privileges`
- `backoffice`: this report is included in the implementation commit
  `chore: deploy chat authoring writer roles`.

No separate backoffice database was introduced. The backoffice authoring service connects to the
same chat-service PostgreSQL database through distinct `rqc_admin` and `rqc_content` credentials.

## Delivered behavior

### PostgreSQL role policy

- The migration/database-owner role retains schema migration and object ownership authority.
- `rqc_admin` receives `CONNECT`, Admin-schema `USAGE`, table DML, and required sequence access.
- `rqc_content` receives `CONNECT`, Content-schema `USAGE`, table DML, and required sequence
  access.
- `rqc_runtime` receives `CONNECT`, Runtime-schema DML and sequence access, plus read-only Content
  table access. It receives only the public-schema access needed to read `alembic_version`.
- No application role receives schema ownership, schema `CREATE`, or grant options.
- The grant transaction first revokes legacy database, schema, table, sequence, and owner-default
  ACLs from `PUBLIC` and all three application roles, then reapplies the exact matrix. Repeated
  execution therefore converges rather than preserving an old broad grant.
- Owner-scoped `ALTER DEFAULT PRIVILEGES` statements apply the same table/sequence policy to
  future Admin, Content, Runtime, and public-schema objects.
- The production grant command now applies the complete three-role policy atomically after
  verifying that it is connected as the actual database owner.
- Canary reset now requires four distinct role identities and fences against the current
  `0004_authoring_workspace` migration revision.

### Runtime deployment

- The relationship-service Compose topology no longer contains the Admin API, Admin grant job, or
  Content publish job and no long-lived runtime service receives Admin or Content-writer DSNs or
  artifact-writer configuration.
- Runtime API/workers use only `RQC_DATABASE_URL`; their database role has Runtime DML and Content
  read access.
- Local Compose creates the three application roles on a fresh PostgreSQL volume, hardens their
  role attributes, runs migration plus the owner grant command as a one-shot local bootstrap, and
  runs long-lived services as `rqc_runtime`.

### Backoffice deployment

- Added a single hardened `chat-authoring-api` Compose service. It requires independently supplied
  `ADMIN_DATABASE_URL` and `CONTENT_DATABASE_URL`, trusted `CONTENT_ENVIRONMENT`, api-svc base URL
  and Admin token, JWT secret, allowed hosts, and the exact
  `0004_authoring_workspace` schema fence.
- The service has a health check, read-only root filesystem, bounded temporary storage, dropped
  capabilities, and no migration or publish startup command/job.
- `.env.example` keeps local development usable with separate `rqc_admin` and `rqc_content`
  identities on the same local `rqc` database. Its values are explicitly local placeholders;
  deployed credentials remain required environment secrets.

## TDD evidence

Executable contract tests were added before the implementation:

- The first relationship RED run had `3 failed`: missing PUBLIC/default revocation, obsolete
  runtime writer/Admin services, and owner credentials in long-lived services.
- The expanded relationship RED run had `4 failed`: incomplete legacy privilege convergence,
  Admin-only production grants, missing local role bootstrap, and broad local SQL grants.
- The new backoffice deployment suite initially had `3 failed` because its Compose contract did
  not exist.
- Additional fail-closed tests first failed on the stale `0003` migration fence and aliased role
  credentials, then passed after the production guards were corrected.

The real PostgreSQL test deliberately seeded unsafe existing and future-default ACLs before
running the grant command twice. It proves:

- runtime can read the current Content head and write existing and future Runtime objects;
- runtime cannot update the Content head or any future Content table;
- Content can write Content objects but cannot delete existing or future Runtime objects;
- Admin can write Admin objects but cannot mutate Content or Runtime objects;
- none of the application roles can create tables in its schema;
- a fresh outsider cannot connect or inherit schema/table access through `PUBLIC`; and
- identity sequences on future tables retain only the role-specific access needed for inserts.

## Final verification

- Relationship Task 10 unit/Compose suite:
  `133 passed in 0.52s`.
- Fresh isolated PostgreSQL gate using a newly created `rqc_test_3c4b56b9f991` database:
  migration, publication, verification, and `pytest -m pg` all succeeded with
  `300 passed, 2854 deselected`; the gate then removed the database.
- Disposable local Compose/PostgreSQL bootstrap: all three roles existed with
  `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, and `NOBYPASSRLS`; PUBLIC database
  connect access was absent. The isolated container, network, and volume were removed afterward.
- Backoffice full chat-svc suite: `240 passed, 60 skipped in 3.08s`.
- Relationship `uv run ruff check .`: passed.
- Relationship changed-file `uv run ruff format --check ...`: 7 files already formatted.
- Backoffice `uv run ruff check .`: passed; `uv run ruff format --check .`: 57 files already
  formatted.
- Both repositories compiled successfully with `python -m compileall`.
- Both Compose files rendered successfully with distinct dummy credentials.
- `git diff --check` passed in both repositories.

## Sequenced follow-up and concerns

The relationship repository's broad non-PostgreSQL run reports `2838 passed, 300 deselected, 16
failed`. These are stale contracts intentionally superseded by Task 10 and assigned to Task 11;
they are not failures of the new role or deployment suites:

- 12 failures in `tests/test_admin_deployment_contract.py` still require the removed runtime
  `chat-admin-api`, `chat-admin-grant`, Content publish/artifact bind, and their legacy dependency
  topology.
- 4 failures in `tests/test_chat_svc_contract_docs.py` still require pre-authoring catalog/schema
  prose and migration head `0003_ordered_terminal_delivery`.
- A focused confirmation of those two legacy files produced exactly `16 failed, 71 passed`.

Task 11 must delete/update those legacy runtime-Admin contracts and bring the operational/schema
documentation to `0004_authoring_workspace`. There is no remaining Task 10 implementation or
live-PostgreSQL blocker.
