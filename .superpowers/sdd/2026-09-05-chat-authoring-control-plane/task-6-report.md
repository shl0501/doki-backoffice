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

## Fix Round 1

Implementation commit: `985472b fix: enforce canonical authoring review gates`

### Review findings resolved

1. Replaced the backoffice-only revision/reference checks with a self-contained copy of the
   canonical authoring contracts. Validation now enforces Quest v4 exact fields and ordered
   progression/FREE_CHAT closure; Persona v5 structure, unique IDs, and behavior-loop references;
   chapter terminal/gate/runtime rules; relationship-profile ownership and loop closure; chapter
   asset ownership; split-role/mode/model/frame rules; and compiled generation-profile/model-config
   rules. No runtime import, source checkout access, or filesystem fallback was added.
2. Replaced client `passed`/`status` trust with `authoring-evidence-artifact-v1` and
   `authoring-evidence-result-v1` parsing. Each passing check must cite stored assistant transcript
   text. Ingestion and approval validate the pinned revision, character UID, chapter UID, and
   FREE_CHAT background. Full journeys require ordered progression transcripts plus
   `ENTRY`/`PROGRESS`/`EXIT`, dialogue-quality, and safety/style checks; each FREE_CHAT background
   requires both basic-dialogue and character-initiative checks. Partial requirements are proven
   by their scenario-specific check payloads.
3. Approval now locks and rereads the authoritative authoring revision/report in the same
   transaction as evidence locking and the review write, and derives evidence requirements from
   that locked revision. A concurrent `INVALID` revision blocks approval. Draft validation now
   persists the idempotency winner before calling the external ledger and atomically completes the
   revision state, draft state, audit event, and idempotency response. Terminal validation failures
   use the same atomic failure lifecycle and replay without a second external call.

### RED evidence

- Canonical positive fixture:

  `uv run pytest tests/test_pack_validation.py -q`

  Result before the fix: `1 failed, 20 passed`; the old validator rejected the canonical compiled
  generation-profile payload because it expected a noncanonical local revision stub.
- Evidence assertions and scope:

  `uv run pytest tests/test_evidence_gate.py tests/test_review_api.py -q`

  Result before the fix: `4 failed, 19 passed`; a bare fabricated PASS, incomplete full-journey
  checks, a FREE_CHAT artifact without initiative coverage, and spoofed revision/character scope
  were accepted.
- Validation ordering:

  `uv run pytest tests/test_review_api.py::test_validate_draft_claims_idempotency_before_external_validation_and_commits_once -q`

  Result before the fix: `1 failed`; external validation ran before an idempotency claim and used
  the independently mutating `validate_revision` path.

### GREEN evidence

- Focused Task 6 suite:

  `uv run pytest tests/test_pack_validation.py tests/test_evidence_gate.py tests/test_review_api.py -q`

  Result: `49 passed in 0.38s`.
- Full suite: `uv run pytest -q` -> `139 passed in 0.55s`.
- Static/format checks: `uv run ruff check app tests` -> `All checks passed!`;
  `uv run ruff format --check app tests` -> `37 files already formatted`.
- Bytecode/import check: `uv run python -m compileall -q app tests` -> exit 0.
- Patch hygiene: `git diff --check` -> exit 0.
- PostgreSQL was unavailable (`RQC_TEST_DATABASE_URL` unset), so the real SQL repository methods
  were exercised with an instrumented async engine. Tests assert the authoring-revision
  `FOR UPDATE` precedes evidence reads on approval and that revision, draft, audit, and idempotency
  completion statements share one ordered transaction.

### Concerns

- Evidence saved under the former unstructured payload convention deliberately no longer satisfies
  approval; it must be regenerated under `authoring-evidence-artifact-v1`.
- A process crash after the durable validation claim but before atomic completion leaves a safe
  `IDEMPOTENCY_IN_PROGRESS` record and no revision/draft mutation. Automatic lease recovery for
  abandoned claims would require an idempotency schema/operations policy change and is outside
  Task 6.

## Fix Round 2

Implementation commit: `9e574ad fix: align authoring validation evidence scope`

### Review findings resolved

1. Restored canonical `chapter-definition-v2` parity for the optional authored `opening`. The
   backoffice now accepts the exact `{text, audioRef}` object, requires non-empty text, permits a
   null audio reference, and applies the canonical relative media-object-key safety rules to a
   present audio reference.
2. Ported the complete canonical required/allowed placeholder table for every character-context
   template. This includes relationship profile, chapter-start relationship, behavior-loop blocks,
   scene/meeting blocks, and activity blocks, plus the canonical coupling between
   `speechLevelBlocks` presence and `{speech_level_block}` versus `{speech_level}`.
3. Replaced globally pooled assistant excerpts with transcript excerpts indexed by
   `(chapterUid, background)`. Every chapter-scoped or background-scoped check must now cite an
   assistant message in that exact segment; global journey checks remain bound to actual assistant
   text in the artifact. Duplicate transcript scopes are rejected as ambiguous.

Approval transaction and validate-draft idempotency behavior from Fix Round 1 were not changed.

### RED evidence

- Focused parity/provenance regressions:

  `uv run pytest -q tests/test_pack_validation.py -k 'authored_chapter_opening or prompt_frame' tests/test_evidence_gate.py -k 'authored_chapter_opening or prompt_frame or declared_transcript_scopes or different_chapter_transcript or different_background_scope'`

  Result before the fix: `25 failed, 2 passed, 42 deselected in 0.34s`. The backoffice rejected a
  canonical authored opening; accepted missing/unknown placeholders in all ten previously weak
  sibling templates and both invalid speech-mode combinations; and accepted chapter-2/chapter-3
  checks citing chapter-1 text plus a PARK-scoped check citing only the CAFE segment.

### GREEN evidence

- The same focused parity/provenance command passed: `27 passed, 42 deselected in 0.22s`.
- Focused Task 6 suite:

  `uv run pytest tests/test_pack_validation.py tests/test_evidence_gate.py tests/test_review_api.py -q`

  Result: `80 passed in 0.41s`.
- Full suite: `uv run pytest -q` -> `170 passed in 0.55s`.
- Static/format checks: `uv run ruff check app tests` -> `All checks passed!`;
  `uv run ruff format --check app tests` -> `37 files already formatted`.
- Bytecode/import check: `uv run python -m compileall -q app tests` -> exit 0.
- Patch hygiene: `git diff --check` -> exit 0.
- Canonical-source diagnostics confirmed that the authoritative chapter parser accepts
  `opening={text, audioRef}`, the authoritative prompt parser accepts `split-frame-r5-v12`, and
  rejects its `relationshipProfile` when `{profile_id}` is removed. The backoffice validator also
  accepted the unmodified canonical `split-frame-r5-v12` document. These were read-only
  diagnostics only; no runtime import, source-path lookup, or filesystem fallback was introduced.

### Concerns

No new concerns. Evidence producers must attach check excerpts to the transcript segment matching
the declared chapter/background; artifacts that relied on cross-segment text pooling are now
correctly invalid and must be regenerated.
