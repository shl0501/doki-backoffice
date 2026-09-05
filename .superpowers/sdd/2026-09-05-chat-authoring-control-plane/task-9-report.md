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
