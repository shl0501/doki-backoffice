# Task 6 — Quest v4 validation, evidence gate, and review lifecycle

## Status

Complete on `codex/chat-authoring-backoffice`.

Implementation commit: `6d394f7 feat: validate and review authored character packs`

## Delivered behavior

- Validates Quest v4 exclusively from immutable `authoring_revision_documents`, recomputes every body digest and the snapshot digest, refreshes the api-svc platform ledger, and persists `VALIDATED` or `INVALID` findings.
- Requires exact character/chapter UID closure, ordered `STRANGER`, `ACQUAINTANCE`, and `FLIRTING` progression slots, and one or more contiguous `DATING/FREE_CHAT` slots with no turn limit.
- Validates persona, chapter definition, relationship profile, chapter asset, split-prompt bundle, and generation-profile references without importing relationship-quest-chat at runtime.
- Derives initial and partial evidence requirements from the persisted `ChangeScope` and validation report. Initial revisions require two distinct full-journey run IDs and every FREE_CHAT background.
- Recomputes canonical evidence content SHA-256 server-side. Evidence deletion is an audited soft delete in one transaction.
- Rechecks the submitted draft and evidence under row locks on approval, then pins the sorted active `[evidence_id, content_sha256]` digest to both the draft and review.
- Any evidence add/delete increments `draft_version`, clears a prior approval digest/submission, and requires resubmission and a new review.
- Preserves AUTHOR/REVIEWER role boundaries, creator/submitter self-approval prohibition, request correlation, atomic idempotency replay, and the safe Admin error catalog.
- Production validation rejects legacy drafts without `authoring_revision_id`. Publishing was not added.

## Files

- Added `chat-svc/app/domain/admin.py`
- Added `chat-svc/app/services/validation.py`
- Added `chat-svc/app/services/reviews.py`
- Added `chat-svc/app/api/schemas/reviews.py`
- Added `chat-svc/app/api/routes/reviews.py`
- Added `chat-svc/app/db/review_repository.py`
- Modified `chat-svc/app/db/repository.py`
- Modified `chat-svc/app/main.py`
- Added `chat-svc/tests/test_pack_validation.py`
- Added `chat-svc/tests/test_evidence_gate.py`
- Added `chat-svc/tests/test_review_api.py`

Review persistence was split into the focused `review_repository.py` mixin so the existing authoring repository remains bounded.

## RED evidence

1. Initial contract tests:

   `uv run pytest tests/test_pack_validation.py tests/test_evidence_gate.py tests/test_review_api.py -q`

   Result: collection failed with missing `app.services.validation`, `app.domain.admin`, and `app.api.routes.reviews` (exit 2).

2. Evidence writer boundary:

   `uv run pytest tests/test_evidence_gate.py -q`

   Result: `5 passed, 1 failed`; the actual repository had no `soft_delete_draft_evidence` writer.

3. Review lifecycle:

   `uv run pytest tests/test_review_api.py -q`

   Result: `6 passed, 1 failed`; production validation returned `DRAFT_STATE_CONFLICT` before rejecting the missing authoring revision.

4. Replay, closure, and writer hardening produced focused failures before their fixes:

   - completed approval replay inspected mutable draft state;
   - tampered snapshot digest, a missing referenced split-prompt bundle, and a foreign chapter UID were accepted;
   - a platform-ledger mismatch did not persist `INVALID`;
   - evidence mutation replay lost the original audit ID.

   A proposed strict authored progression `turnLimit` assertion was removed after checking the authoritative parser: progression turn limits are code-owned and legacy authored fields are deliberately ignored.

5. Final self-review regressions:

   `uv run pytest tests/test_pack_validation.py::test_validate_revision_persists_invalid_when_platform_ledger_disappears tests/test_review_api.py::test_approval_requires_the_validated_revision_report_not_a_draft_fallback -q`

   Result: `2 failed`; a ledger 404/mismatch did not persist `INVALID`, and approval accepted a draft-cached report when the revision report was absent.

## GREEN evidence

The final requested suites were run separately:

- `uv run pytest tests/test_pack_validation.py -q` → `11 passed in 0.16s`
- `uv run pytest tests/test_evidence_gate.py -q` → `10 passed in 0.18s`
- `uv run pytest tests/test_review_api.py -q` → `9 passed in 0.28s`
- `uv run pytest -q` → `120 passed in 0.43s`
- `uv run ruff check .` → `All checks passed!`
- `uv run ruff format --check .` → `36 files already formatted`
- `python -m compileall -q app tests` → exit 0
- `git diff --check` → exit 0

An additional compatibility diagnostic loaded the real `park-sera-quest-v15` Quest v4 closure from canonical source documents and validated it against a synthesized exact ledger. It passed and discovered the expected FREE_CHAT backgrounds `CLUB`, `HOTEL_CAFE`, and `HOTEL_LOUNGE`.

## Self-review

- Approval, evidence mutation, audit append, and idempotency completion share one database transaction; draft/evidence rows are locked in a consistent order.
- Completed replays return the original draft/evidence/review and audit correlation without rerunning mutable preflight or appending a second audit event.
- Approval uses only active evidence pinned to the current `authoring_revision_id`; the revision must still have a `VALIDATED` report matching the draft closure.
- Validation reads immutable revision bodies, verifies stored hashes, and has no filesystem/workspace fallback.
- Runtime dependency scan found no relationship-quest-chat import, `sys.path` mutation, or absolute source path.
- No publishing or promotion behavior was introduced.

## Concerns

No task-blocking concerns. The PostgreSQL writer tests execute the real SQL repository methods with an instrumented async engine rather than a live PostgreSQL instance; SQL shape, transaction ownership, soft-delete semantics, locking, audit append, digest persistence, and replay behavior are covered.
