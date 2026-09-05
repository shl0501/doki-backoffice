# Task 9 — Safe git authoring import and PostgreSQL release rehearsal

## Status

Complete on `codex/chat-authoring-backoffice`.

Implementation commit:

- `8724b41e8f3d976cf2638519be7d41a27e6f19af` —
  `feat: import and rehearse authored releases`

No deployment/RBAC grant, chat runtime, platform activation, source-repository, or Content
publication change was made.

## Delivered behavior

### Explicit canonical git compiler

- Added `scripts/import_git_authoring.py`, which accepts only the operator-supplied `--data-dir`.
  It has no source-checkout discovery, absolute fallback, `sys.path` mutation, or runtime import
  from `relationship-quest-chat`.
- The loader requires the explicit `content-pointer-manifest-v1` manifest, canonical UTF-8/LF
  JSON, known quest/chapter-asset pointer kinds, existing active targets, exact pointer identity,
  canonical revision filenames, and globally unique revisions per kind. Unknown pointers,
  malformed/duplicate definitions, and mismatched active asset identities fail closed.
- All active Quest v4 packs are compiled, not only the requested target. Their character,
  chapter, generation-profile, and release-membership material produces one deterministic global
  manifest for comparison with the complete current Content HEAD.
- The requested target character uses the authoritative platform ledger returned for
  `--platform-character-id`. Exact ordered chapter UID/mode/stage closure is validated before it
  can become an Admin project. Other active characters are needed only to calculate the global
  manifest; their source-declared UIDs are statically validated and never imported or persisted.
- Canonical source bodies map to the approved immutable authoring keys:
  `PERSONA/character`, `QUEST/main`, and per-chapter `CHAPTER_DEFINITION/{uid}`,
  `RELATIONSHIP_PROFILE/{uid}`, `SPLIT_PROMPT_BUNDLE/{uid}`,
  `GENERATION_PROFILE/{uid}`, plus one or more `CHAPTER_ASSET/{uid}:{background}` documents.
  FREE_CHAT background keys are canonicalized to lowercase document suffixes.
- Generation profiles materialize the canonical prompt frame, split-prompt roles, and the four
  currently pinned application-policy model configurations. The self-contained backoffice
  validators and `_compile_revision` aggregate compiler are reused. Activity references are
  rejected because `ACTIVITY` is outside the approved authoring document-key contract.

### Read-only verification and atomic Admin import

- Import order is authoritative ledger read, full git compile/validation, independent Content
  verification, exact manifest comparison, and only then (for `--apply`) the Admin transaction.
- The Content connection begins its own transaction and issues `SET TRANSACTION READ ONLY` as its
  first statement. It independently joins the HEAD snapshot, rejects incomplete FK projections,
  recomputes every character/chapter/generation payload hash, rejects conflicting generation
  revisions, and recomputes the complete stored release manifest. No publisher or Content write
  method is called.
- Manifest mismatch exposes only the source and Content digests through
  `ImportDigestMismatch`; it cannot reach the Admin importer.
- Apply takes a character-scoped PostgreSQL advisory transaction lock, requires an active Admin
  principal, revalidates the canonical pack against the authoritative ledger, and creates the
  project, canonical workspace documents, reserved immutable
  `PLATFORM_LEDGER/authoritative` document, initial validated immutable revision, and revision
  documents in one transaction.
- The only write statements target `admin.authoring_projects`,
  `admin.authoring_documents`, `admin.authoring_revisions`, and
  `admin.authoring_revision_documents`. Legacy drafts/reviews/promotions, Content, platform sync,
  and audit tables are not changed.
- Project, revision, and revision-document IDs are deterministic SHA-256-derived identifiers.
  An exact rerun verifies every project/document/revision field and returns the same IDs with
  `replayed=true`. Extra, missing, or changed rows fail as `ImportAdminConflict`; no merge or
  partial repair is attempted.

### CLI safety

- `--data-dir`, a positive `--platform-character-id`, and a nonblank `--actor` are required.
- Dry-run is the default and `--dry-run` documents that intent explicitly. Writes require
  `--apply`; argparse makes the flags mutually exclusive with deterministic error text.
- Missing/mismatching authoritative ledgers return the stable safe Admin error code/message
  without a traceback. Known source, Content, digest, actor, and Admin conflicts also return a
  concise nonzero CLI error.
- `chat-svc/README.md` documents prerequisites, the dry-run-first command, the apply command,
  destructive-test warning, write/read boundaries, deterministic replay, fail-closed conditions,
  non-activation, and the deferred web UI.

## Four-path release rehearsal

`tests/test_release_rehearsal_pg.py` uses the representative canonical Persona v5 / Quest v4 /
chapter definition / relationship profile / split bundle / generation profile / multi-background
asset fixture from the onboarding validation contract. Every candidate is passed through
`validate_snapshot` before publication.

Each parameter starts from a real release containing an unrelated sentinel character/chapter,
then exercises `OverlayPublisher.plan -> publish -> verify`:

1. `initial_character` adds the canonical four-chapter character.
2. `persona_only` advances only its character membership and preserves all chapter membership
   version IDs.
3. `chapter_only` advances one chapter membership, while preserving the character and the other
   three chapter memberships exactly.
4. `free_chat_addition` adds a second canonical FREE_CHAT chapter with two backgrounds via a
   quest overlay and a five-slot ledger.

All paths assert a complete projection, planned/published/verified manifest equality, final
release equals current HEAD, expected character/chapter counts, and exact preservation of the
unrelated character/chapter membership and immutable version IDs.

## TDD evidence

Work began with executable failures before implementation:

1. `tests/test_import_git_authoring.py` first failed collection with
   `ModuleNotFoundError: No module named 'scripts'`.
2. Compiler tests then failed to import `CanonicalGitCompiler`; subsequent read-only SQL, Admin
   transaction, and CLI tests failed on their missing interfaces before each slice was added.
3. The first digest-mismatch and no-Content-head-change contracts proved Admin mutation was not
   reachable before the real importer was implemented.
4. The first live rehearsal run produced four setup errors because fixture `rehearsal` did not
   exist—one for each required parameter. The implemented fixture then passed all four paths on
   real PostgreSQL.
5. The strict source-boundary expansion produced `4 failed, 8 passed, 4 skipped`: unknown pointer
   kind, active asset identity mismatch, duplicate source revision, and unsupported activity
   reference were all initially accepted. Inventory/pointer validation and explicit activity
   rejection made the same suite green.
6. Blank-actor and safe missing-ledger CLI probes initially produced two failures (accepted blank
   actor and uncaught `PlatformLedgerMismatch`). Parser validation and stable `AdminApiError`
   handling made both green.

## PostgreSQL and compatibility evidence

A disposable `postgres:16-alpine` container named `rqc-task9-pg` ran on
`127.0.0.1:55439`, database `rqc_task9`. Tests dropped/recreated isolated `admin` and/or `content`
schemas and exercised real constraints, FK projections, JSONB equality, transactions, advisory
locks, identity columns, read-only transaction state, rollback, and HEAD behavior. The container
was stopped and removed after verification; `docker ps -a --filter name=rqc-task9-pg` returned no
container.

The importer was also checked against the real explicit source tree at
`relationship-quest-chat/.worktrees/chat-authoring-control-plane/data`. With the current
application model policy:

- backoffice importer manifest:
  `221271310097496d00126c64045ecc54b31115ba1c40dd1fc686bb5317a0cd03`
- source `AggregateCompiler` manifest:
  `221271310097496d00126c64045ecc54b31115ba1c40dd1fc686bb5317a0cd03`
- imported target document count: `24`
- source aggregate counts: `5` characters, `20` chapters, `20` generation profiles

The first parity-command attempt used the source repository's environment and failed before any
compile with `ModuleNotFoundError: pydantic_settings`, because that environment does not contain
the backoffice CLI dependency. Re-running the identical read-only comparison with the backoffice
service virtualenv succeeded with the exact hashes and counts above. This was a verification
environment correction, not a product-code change.

## Final verification

- Import suite with real PostgreSQL:

  `RQC_TEST_DATABASE_URL=postgresql+asyncpg://... uv run pytest tests/test_import_git_authoring.py -q`

  Result: `19 passed in 1.44s`.

- Four-path release rehearsal with real PostgreSQL:

  `RQC_TEST_DATABASE_URL=postgresql+asyncpg://... uv run pytest -m pg tests/test_release_rehearsal_pg.py -q`

  Result: `4 passed in 0.74s`.

- Combined Task 9 import and rehearsal suite after formatting: `23 passed in 2.06s`.
- Full chat-svc suite with real PostgreSQL: `279 passed in 10.65s`.
- `uv run ruff check .` — `All checks passed!`
- `uv run ruff format --check .` — `53 files already formatted`
- `uv run python -m compileall -q app scripts tests` — exit 0
- `git diff --check` and staged diff check — exit 0
- Runtime-boundary scan found no `relationship_quest_chat` import, source fallback, `sys.path`
  mutation, publisher call, Content write, activation, or legacy workflow write in the importer.
- Generated `chat-svc/scripts/__pycache__` was removed before commit.

## Self-review and concerns

- Model configuration revisions are intentionally pinned to the current canonical application
  policy. A future policy revision requires an importer update; until then the global digest
  comparison fails closed instead of importing a different compilation.
- Packs with activity references fail closed because Task 9's approved document keys have no
  ACTIVITY representation. Supporting activities requires an explicit contract/schema decision,
  not silent omission.
- Existing Admin authoring state is accepted only as a byte-for-byte/digest-equivalent replay.
  Operators must resolve any preexisting divergent project rather than expecting this one-time
  importer to merge it.
- The rehearsal intentionally mutates a disposable database schema and the README warns against
  using a shared or persistent database URL.
- No remaining Task 9 implementation, verification, cleanup, or commit blocker was found.

# Fix Round 1

## Status and commit

The three requested P1 findings are fixed in implementation commit
`605d546` (`fix: harden git authoring import safety`). This round did not change deployment/RBAC,
chat runtime behavior, platform activation, the source repository, or the importer write scope.

## 1. Canonical full-tree parity

- `_GitSource` now inventories and parses every discovered revision before it reads active
  pointers. The self-contained `app/services/git_source_validation.py` validates Persona v1-v5,
  Quest v1-v4, chapter definitions/assets, relationship profiles, activities, split prompt
  bundles, prompt frames, and model configurations using the backoffice canonical validators plus
  the source loader's required legacy compatibility rules.
- Every non-chapter-asset definition keeps the authoritative loader's filename/body revision
  identity rule. Chapter assets retain the source loader's documented filename exception, while
  their `chapterAssetId` body identity and duplicate revision identity remain mandatory.
- Validation covers unused definitions, bundle-to-frame/model references, chapter-to-asset/bundle/
  activity references and ownership, mode/role agreement, historical Quest persona/profile/
  chapter references, relationship-profile compatibility, stage chains, and chapter-UID ownership
  across all historical Quest v3/v4 revisions. Only after this succeeds are active Quest v4
  pointers selected for deterministic compilation.
- Source-only migration fields that the authoritative parser intentionally ignores
  (`runtime.beats`, `runtime.turnLimit`, and split-bundle `beatInstructions`) are removed only from
  the validation copy. Their original JSON bodies remain unchanged for digesting and compilation.
- There is still no runtime `relationship_quest_chat` import, checkout discovery, or implicit
  fallback in product code.

The executable RED was:

- `2 failed, 19 deselected`: an unreferenced invalid model configuration and a historical Quest
  that reassigned existing chapter UIDs to another character were both accepted before the fix.
- The same focused selection passed after the full-tree validator was connected, and the complete
  importer suite covers both negative contracts.

An independent, read-only diagnostic loaded the representative real tree with the source
repository's actual `AggregateCompiler` and separately with the self-contained importer:

- Positive tree: both produced
  `221271310097496d00126c64045ecc54b31115ba1c40dd1fc686bb5317a0cd03`.
- Added unreferenced `models/unused-invalid.json`: the real compiler raised
  `AggregateCompileError`; the importer raised `ImportSourceInvalid` at `MODEL_CONFIG`.
- Added historical Quest v4 with a different character UID but reused chapter UIDs: both rejected
  the tree with `chapter owner changed`.

The diagnostic imported source code only in its one-off verification process. The shipped
backoffice module remains self-contained.

## 2. Content HEAD and platform-ledger TOCTOU closure

- Dry-run still performs one authoritative ledger read, compiles, and verifies Content in a
  transaction whose first statement is `SET TRANSACTION READ ONLY`; it never calls Admin.
- Apply opens the Content transaction, makes `SET TRANSACTION READ ONLY` its first statement,
  takes the exact publisher `LOCK_KEY` with `pg_advisory_xact_lock`, recomputes and compares HEAD,
  and keeps both transaction and lock open until the Admin import commits or rolls back.
- While that lock is held, apply re-fetches the authoritative api-svc ledger immediately before
  entering the Admin import. Platform character ID, canonical character UID, flags, and exact
  ordered slot closure are covered by the canonical ledger digest comparison. Any change raises
  `ImportAdminConflict` before the Admin importer is called.
- The importer still has no Content mutation or publisher invocation. The advisory lock is only a
  read-side coordination mechanism shared with `OverlayPublisher.publish`.

The executable TOCTOU RED was `2 failed, 21 deselected`: Admin was reached without the Content
guard held, and a changed second ledger was not detected. Both unit contracts are now green. On
real PostgreSQL, statement capture proved the read-only statement precedes the advisory-lock
statement, and a concurrently started real `OverlayPublisher.publish` remained blocked while the
Admin importer was deliberately paused. It advanced HEAD only after the Admin transaction
completed and the read-only Content transaction released its lock.

There is no distributed transaction with api-svc. The second fetch makes the ledger check as late
as possible before the Admin transaction, but an external platform-ledger change after that fetch
and before Admin commit remains an unavoidable upstream race. The imported immutable ledger
snapshot records exactly which closure was checked, so later platform reconciliation can detect
such drift; the importer does not claim stronger cross-service atomicity.

## 3. Destructive PostgreSQL safety interlock

- Both Task 9 schema-recreating fixtures call the shared `tests.pg_safety` guard before any
  `DROP`, `CREATE`, metadata DDL, or seed write.
- The guard requires `RQC_ALLOW_DESTRUCTIVE_TEST_DB=1`, parses the configured URL and requires a
  strict `rqc_test_*` database name, executes only `SELECT current_database()`, and requires that
  live name to match the URL and the same test-only pattern.
- Tests prove refusal for a missing opt-in even with a test-like name, refusal for a common
  production-like name even with opt-in, refusal for a spoofed URL/live-name mismatch, and
  acceptance only when both gates and the live identity agree.
- The first safety-test RED failed collection with
  `ModuleNotFoundError: No module named 'tests.pg_safety'`. The completed guard suite passes all
  four cases. The README now documents the opt-in, naming rule, live identity check, and guarded
  command.

## Fix Round 1 verification

A disposable `postgres:16-alpine` container named `rqc-task9-fix1-pg` used database
`rqc_test_task9_fix1` on `127.0.0.1:55449`. Every destructive command below included
`RQC_ALLOW_DESTRUCTIVE_TEST_DB=1`.

- Importer plus destructive-safety tests: `29 passed in 1.90s`.
- Four-path release rehearsal: `4 passed in 0.65s`.
- Full chat-svc suite: `289 passed in 9.77s`.
- `ruff check .`: all checks passed.
- `ruff format --check .`: 56 files already formatted.
- `python -m compileall -q app scripts tests`: exit 0.
- `git diff --check` and staged diff check: exit 0.
- The real-source positive/negative compiler diagnostic passed as described above.
- Generated `__pycache__` files were removed. The disposable container was stopped and its
  automatic removal was verified with an empty `docker ps -a --filter name=rqc-task9-fix1-pg`.

## Deferred findings and remaining concerns

The review's P2 items—symlink containment, unrealizable hand-built persona/chapter scopes, and
duplicate-key/unexpected-CLI hardening—remain explicitly deferred and were not folded into this
P1 fix. The cross-service post-refetch ledger race described above is the only known safety limit;
there is no remaining Fix Round 1 test, cleanup, or implementation blocker.
