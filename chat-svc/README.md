# Chat authoring service

This service owns the Admin authoring workspace and promotes validated Quest v4 character
packs into the immutable Content release store. The authoring web UI is deferred; Task 9
provides a guarded command-line import for onboarding already-published git content.

## Prerequisites

- Python 3.12 and `uv`; install dependencies with `uv sync --group dev`.
- Separate `ADMIN_DATABASE_URL` and `CONTENT_DATABASE_URL` PostgreSQL connections with the
  current service migrations applied (`EXPECTED_ALEMBIC_REVISION=0004_authoring_workspace`).
- `API_SVC_BASE_URL` and `API_SVC_ADMIN_TOKEN` with access to the authoritative platform
  character-ledger endpoint.
- An active Admin principal matching `--actor`.
- An explicit canonical git `data/` directory containing
  `pointers/content-pointers-v1.json` and every revision referenced by its active Quest v4
  packs.
- A verified Content HEAD whose deterministic manifest is exactly the manifest compiled
  from that git directory.

See `.env.example` for the complete environment variable set. Run the command from
`chat-svc/`; it never discovers or imports a source checkout implicitly.

## Import existing git authoring

Always run the explicit dry-run first:

```bash
uv run python scripts/import_git_authoring.py \
  --data-dir /absolute/path/to/relationship-quest-chat/data \
  --platform-character-id 42 \
  --actor migration-agent \
  --dry-run
```

The default is also dry-run, but spelling out `--dry-run` makes operational intent visible.
After the command reports a matching Content release and manifest, apply the same input with
the mutually exclusive write flag:

```bash
uv run python scripts/import_git_authoring.py \
  --data-dir /absolute/path/to/relationship-quest-chat/data \
  --platform-character-id 42 \
  --actor migration-agent \
  --apply
```

Safety invariants:

- The platform ID must resolve an authoritative character UID and ordered chapter ledger;
  the importer does not invent or activate platform identities.
- The full active git snapshot is parsed and compiled with the service's canonical validators
  and compiler before any Admin transaction starts.
- Content is independently verified in a PostgreSQL `READ ONLY` transaction. Its HEAD and all
  Content rows remain unchanged; the importer never invokes the publisher.
- A git/Content manifest mismatch, missing or invalid ledger, invalid pack, incomplete Content
  projection, inactive actor, or existing-row conflict fails closed.
- `--apply` creates the project, canonical workspace documents, reserved immutable
  `PLATFORM_LEDGER/authoritative` snapshot, and initial immutable revision in one transaction.
  It writes only `admin.authoring_*` tables. Exact reruns return the same deterministic IDs;
  non-exact reruns fail instead of merging.
- The import does not create legacy drafts, reviews, promotions, Content releases, chat runtime
  data, platform sync records, or platform activation.

## Disposable PostgreSQL rehearsal

Set `RQC_TEST_DATABASE_URL` to a disposable PostgreSQL database, then run the initial-character,
persona-only, chapter-only, and FREE_CHAT-addition release rehearsal:

```bash
RQC_TEST_DATABASE_URL="$RQC_TEST_DATABASE_URL" \
  uv run pytest -m pg tests/test_release_rehearsal_pg.py -q
```

The rehearsal drops and recreates the `content` schema in that database. Never point it at a
shared or persistent environment.
