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

## Fix Round 1 — Startup fence, DSN identity, role safety, TEMP, and readiness

### Status and commits

Complete.

- `relationship-quest-chat`: `8dd3a7e41f41e703c959e9f07a4cbdf9e24fc9e5` —
  `fix: harden chat database role deployment`
- `backoffice`: this section is included in the follow-up implementation commit
  `fix: validate chat authoring database identities`.

### Corrections

- The exact public-schema exception now grants both `rqc_runtime` and `rqc_admin` `USAGE` plus
  `SELECT` on `public.alembic_version`. Admin receives no public-wide table or future-default
  access. A real FastAPI lifespan run connected as exact role `rqc_admin` and passed the pinned
  `0004_authoring_workspace` startup fence.
- Backoffice settings now parse both database URLs before any engine is created, normalize the
  PostgreSQL family, hostname, default port, and database, and require the same target with exact
  distinct `rqc_admin` and `rqc_content` usernames. Identical DSNs, the same username with a
  different password, different host/port/database, a different database family, and wrong role
  names fail closed. Validation rendering suppresses input values so credentials do not appear in
  errors.
- The owner grant transaction now inspects all three application roles before changing ACLs. It
  rejects a missing role, any `SUPERUSER`, `CREATEDB`, `CREATEROLE`, `REPLICATION`, or `BYPASSRLS`
  attribute, and any direct or recursively inherited membership. The failure remains the bounded
  deployment-stop error and occurs before the first revoke/grant statement.
- The local bootstrap explicitly resets every dangerous role attribute and, because it runs as the
  local cluster owner, removes every direct membership edge for all application roles. Removing
  those edges also removes transitive access.
- Database ACL convergence now revokes all database privileges, including `CONNECT` and
  `TEMPORARY`, from `PUBLIC` and all application roles before restoring only `CONNECT` to the
  three application roles. Real role sessions could still perform their allowed schema operations
  but could not create temporary tables.
- Local PostgreSQL readiness now uses explicit TCP
  `pg_isready -h 127.0.0.1 -p 5432 -U rqc -d rqc`; `chat-migrate` remains gated on
  `service_healthy`, so the temporary initialization Unix-socket server cannot release migration.
- Runtime Admin/content-writer services remain removed. This fix did not restore any Admin surface
  to the relationship-service Compose topology.

### RED evidence

- The smallest generated-policy/Compose group failed `4/4`: Admin lacked the Alembic fence grant,
  database policy revoked only `CONNECT`, readiness did not specify TCP, and local SQL did not
  revoke all database privileges.
- The backoffice DSN matrix failed `6/6`: identical DSNs, same user with a changed password,
  different database, host, port, and database family were all accepted.
- The role-safety matrix failed `6/6` before implementation because every dangerous attribute and
  membership row was ignored and ACL changes proceeded.
- The local membership-removal contract failed before the bootstrap gained an executable
  `pg_auth_members` cleanup.

### PostgreSQL and Compose evidence

- Fresh relationship PostgreSQL gate: created `rqc_test_94f6cc63268f`, migrated, published,
  verified, ran `300 passed, 2861 deselected`, then removed the database.
- The privilege test granted `rqc_content` directly to the runtime role, then through an
  intermediate role, and separately added `CREATEDB`. Each grant attempt failed before ACL
  mutation. After cluster-admin cleanup and a successful rerun, runtime remained unable to update
  Content.
- That test also proved Admin could read `public.alembic_version` but not another public table,
  every application role and a PUBLIC-only outsider lacked database TEMP, every application role
  was denied `CREATE TEMP TABLE`, and all role-specific allowed reads/writes still succeeded.
- A fresh isolated Compose project deliberately gave `rqc_runtime` membership in `rqc_content` and
  `CREATEDB`, reran the mounted bootstrap, and proved all dangerous attributes and memberships were
  gone. It then completed the migration/grant job, passed the Admin fence, created a separate
  `rqc_test_68fc21b2` database, and passed the real backoffice lifespan test as `rqc_admin`.
- The disposable database, Compose container, volume, network, and locally built verification
  image were all removed.

### Final verification

- Relationship focused grant/canary/Compose suite: `152 passed in 0.51s`.
- Relationship live PostgreSQL suite: `300 passed, 2861 deselected in 75.53s`.
- Backoffice full suite: `249 passed, 61 skipped in 0.93s`; the one skipped live startup test was
  run separately against the isolated database and passed `1/1`.
- Relationship and backoffice Ruff lint passed. Changed relationship files and all 58 backoffice
  Python files passed Ruff format checks.
- Both repositories passed `compileall` and `git diff --check`.
- The intentionally sequenced Task 11 failures remain exactly unchanged: 12 obsolete
  `tests/test_admin_deployment_contract.py` topology assertions plus 4 stale
  `tests/test_chat_svc_contract_docs.py` documentation assertions (`16 failed, 71 passed`).

There is no remaining Fix Round 1 implementation or resource-cleanup blocker. Task 11 still owns
removal of the obsolete runtime-Admin tests and the migration/catalog documentation updates.
