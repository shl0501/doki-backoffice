# Task 3 report: authoritative authoring-ledger detail API

## Status

Implemented and verified on `codex/chat-authoring-backoffice`.

## Files changed

- `api-svc/app/api/schemas/admin.py`: added `AuthoringLedgerResponse` with camelCase serialization aliases.
- `api-svc/app/services/character/ledger.py`: added the `CharacterAuthoringLedger` projection and `get_authoring_ledger` query, including ordered slots and derived `chat_ready`.
- `api-svc/app/api/routes/admin.py`: added the admin-protected `GET /api/v1/admin/characters/{character_id}/authoring-ledger` route with existing 401 and 404 conventions.
- `api-svc/tests/test_character_ledger.py`: added service projection/order, identity, readiness, and missing-character coverage.
- `api-svc/tests/routes/test_admin.py`: added auth, successful authoritative detail, and missing-character route coverage.

## Tests and results

- `cd api-svc && uv run pytest tests/test_character_ledger.py tests/routes/test_admin.py -q` — **37 passed**, 24 warnings.
- `cd api-svc && uv run pytest -q` — **120 passed**, 38 warnings.
- `git diff --check` — passed.

Warnings are existing Starlette deprecation and SQLite foreign-key teardown warnings; no test failures or new error output occurred.

## Commit

- `4f67a22 feat: expose character authoring ledger`

## Self-review

- The detail response uses the platform character ID and stored character UID; no caller-provided UID is accepted or used.
- Slots are selected from the ledger and ordered by `number`, preserving all platform-issued slots, including additional contiguous `FREE_CHAT` slots.
- Slot `mode`, `entryStage`, `turnLimit`, and existing `chapterSlug` are serialized through the existing response schema.
- `chatReady` is derived through the existing availability contract.
- The route uses `require_admin`, returns the existing 401 behavior, and maps an unknown character to 404.
- Existing admin routes and the full api-svc suite remain green.

## Concerns

None identified. Existing suite warnings are unrelated to this change.
