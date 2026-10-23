# Chat authoring service

This service owns the Admin authoring workspace and promotes validated Quest v4 character
packs into the immutable Content release store. The authoring web UI is deferred; Task 9
provides a guarded command-line import for onboarding already-published git content.

힌디어·스페인어(es)와 현행 다언어 v2 pointer tree는 `scripts/prepare_locale_authoring.py`로 전체 locale
bundle을 준비한 뒤 기존 authoring·review·promotion API를 사용한다. 실제 migration 0027와
기존 ko/en/ja membership 보존 검증 및 운영 순서는
[힌디어 콘텐츠 발행 런북](../docs/runbooks/hindi-content-promotion.md)을 따른다.
아래 git bootstrap import의 v1 pointer 전제와는 구분한다.

## Prerequisites

- Python 3.12 and `uv`; install dependencies with `uv sync --group dev`.
- Separate `ADMIN_DATABASE_URL` and `CONTENT_DATABASE_URL` PostgreSQL connections with the
  exact `rqc_admin` and `rqc_content` roles on one host, port, and database, with the current
  service migrations applied (`EXPECTED_ALEMBIC_REVISION=0028_authoring_project_locale`). Connection
  identity query parameters are rejected; the only supported URL option is `ssl` with
  `require`, `verify-ca`, or `verify-full`.
- `API_SVC_BASE_URL` and `API_SVC_ADMIN_TOKEN` with access to the authoritative platform
  character-ledger endpoint.
- An active Admin principal matching `--actor`.
- An explicit canonical git `data/` directory containing exactly one pointer manifest
  (`pointers/content-pointers-v2.json` with a `locale` per pointer, or the ko-only
  `pointers/content-pointers-v1.json`) and every revision referenced by its active Quest v4
  packs.
- A verified Content HEAD whose deterministic manifest is exactly the manifest compiled
  from that git directory.
- The platform migration owner must be at `058_file_store_service_prefix`; the chat migration
  owner must be at `0028_authoring_project_locale`. Backoffice is a chat-schema consumer/writer, not
  another migration owner. Confirm both live heads and the unshipped-old-authoring premise before
  rollout; local tests do not certify a live RDS.

See `.env.example` for the complete environment variable set. Run the command from
`chat-svc/`; it never discovers or imports a source checkout implicitly.

## Import existing git authoring

Content is authored per language. One Admin project owns one character in one content locale
(`ko`, `en`, or `ja`), matching the chat-svc language packs that carry their own persona,
relationship profiles, chapters, bundles, and prompt frame. Documents of a non-Korean pack
declare `"locale"` in their source body, and the Quest must declare it; validation compares every
declared locale with the project locale and publishes into that locale's release memberships only.
Pass `--locale` to import a language pack (default `ko`); import each locale separately.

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
- The complete git definition tree is validated before active pointers are selected, including
  unused revisions and historical Quest ownership/references. The active snapshot is then
  compiled with the service's canonical compiler before any Admin transaction starts.
- Every ACTIVE quest and chapter-asset pointer key must be a canonical UUID; Quest keys must match
  their authoritative `characterUid`. Across active Quest packs, character/chapter identities are
  unique per locale, pack shape is canonical, and every chapter of one locale uses one shared
  prompt-frame revision.
- Content is independently verified in a PostgreSQL `READ ONLY` transaction. During apply, that
  transaction holds the publisher's advisory lock through the Admin commit so HEAD cannot advance
  after comparison. Its HEAD and all Content rows remain unchanged; the importer never invokes
  the publisher.
- Apply re-fetches the authoritative platform ledger immediately before the Admin transaction and
  rejects any canonical identity, digest, or ordered-slot change.
- A git/Content manifest mismatch, missing or invalid ledger, invalid pack, incomplete Content
  projection, inactive actor, or existing-row conflict fails closed.
- `--apply` creates the project, canonical workspace documents, reserved immutable
  `PLATFORM_LEDGER/authoritative` snapshot, and initial immutable revision in one transaction.
  It writes only `admin.authoring_*` tables. Exact reruns return the same deterministic IDs;
  non-exact reruns fail instead of merging.
- The import does not create legacy drafts, reviews, promotions, Content releases, chat runtime
  data, platform sync records, or platform activation.

## Disposable PostgreSQL rehearsal

Create a disposable PostgreSQL database whose name starts with `rqc_test_`, set its URL, and opt
in explicitly to destructive test setup. Then run the initial-character, persona-only,
chapter-only, and FREE_CHAT-addition release rehearsal:

```bash
RQC_TEST_DATABASE_URL="$RQC_TEST_DATABASE_URL" \
  RQC_ALLOW_DESTRUCTIVE_TEST_DB=1 \
  uv run pytest -m pg tests/test_release_rehearsal_pg.py -q
```

The rehearsal drops and recreates the `content` schema in that database. Before any destructive
DDL, the shared guard requires the explicit opt-in, verifies the configured `rqc_test_*` name,
queries `current_database()`, and requires the live identity to match. A missing opt-in, a common
or production-like database name, or a URL/live-name mismatch refuses setup. Never point these
tests at a shared or persistent environment.

## Integrated acceptance

Pass both source worktrees explicitly so the runner does not depend on a developer-specific default:

```bash
uv run python scripts/run_control_plane_acceptance.py \
  --runtime-repo /absolute/path/to/relationship-quest-chat \
  --product-api-dir /absolute/path/to/api-svc
```

The runner uses disposable local databases and synthetic evidence artifacts. Its product predicate,
API state, authored opening, runtime owner, release lineage, and restart pin are actual process/runtime
observations; it is not a live-system certification. The platform head is
`058_file_store_service_prefix`, the chat head is `0028_authoring_project_locale`, and downgrading the
preceding `057_drop_stage_opening_columns` cannot recover values deleted from the retired columns.
