# Chat Admin surface migration

The backoffice chat-authoring service is the sole HTTP mutation control plane for
chat content. The chat runtime retains the PostgreSQL schema migrations and public
read/session/message APIs, but it no longer ships an Admin API, content-control
router, role-grant executable, or content publisher executable.

## HTTP coverage

All paths in the first column were formerly served by the chat runtime.
The current backoffice chat-authoring OpenAPI registers 33 `/admin/v1/*` operations; the
revision-only Draft bridge below is the operation added after the prior 32-operation inventory.

| Retired chat method and path | Backoffice equivalent or superseding workflow |
| --- | --- |
| `GET /admin/v1/drafts` | `GET /admin/v1/drafts`, with the same bounded opaque cursor contract. |
| `POST /admin/v1/drafts` | `POST /admin/v1/authoring/projects`, document or bundle writes, and `POST /admin/v1/authoring/projects/{project_id}/revisions` first create an immutable full snapshot. Then `POST /admin/v1/drafts` accepts only that stored `authoringRevisionId` (plus optional release notes) and derives the legacy draft identity/digest; arbitrary artifact URI/hash/body input remains retired. |
| `GET /admin/v1/drafts/{draft_id}` | `GET /admin/v1/drafts/{draft_id}`. |
| `PATCH /admin/v1/drafts/{draft_id}` | Superseded by `PUT`/`DELETE /admin/v1/authoring/projects/{project_id}/documents/{document_type}/{document_key}` or atomic `PUT /admin/v1/authoring/projects/{project_id}/bundle`, followed by a new immutable revision. |
| `POST /admin/v1/drafts/{draft_id}/validate` | `POST /admin/v1/drafts/{draft_id}/validate`; validation reads the pinned authoring revision and records a bounded validation report. |
| `POST /admin/v1/drafts/{draft_id}/submit` | `POST /admin/v1/drafts/{draft_id}/submit`. |
| `POST /admin/v1/drafts/{draft_id}/approve` | `POST /admin/v1/drafts/{draft_id}/approve`. |
| `POST /admin/v1/drafts/{draft_id}/reject` | `POST /admin/v1/drafts/{draft_id}/reject`. |
| `POST /admin/v1/drafts/{draft_id}/promotions` | `POST /admin/v1/environments/{environment}/promotions`; the request names the draft, immutable revision, expected release head, and optional source lineage. |
| `GET /admin/v1/promotions/{promotion_id}` | `GET /admin/v1/promotions/{promotion_id}`. |
| `GET /admin/v1/promotions` | `GET /admin/v1/promotions`, with a bounded opaque cursor. |
| `GET /admin/v1/rbac/principals` | `GET /admin/v1/rbac/principals`; OWNER only. |
| `POST /admin/v1/rbac/principals/{actor_id}/roles` | Same method and path; OWNER only, with `Idempotency-Key` and optional `X-Request-Id`. |
| `DELETE /admin/v1/rbac/principals/{actor_id}/roles/{role}` | Same method and path; OWNER only, with last-active-OWNER protection. |
| `POST /admin/v1/rbac/principals/{actor_id}/activate` | Same method and path; OWNER only. |
| `POST /admin/v1/rbac/principals/{actor_id}/deactivate` | Same method and path; OWNER only, with last-active-OWNER protection. |
| `GET /admin/v1/audit` | `GET /admin/v1/audit`; OWNER only, with `actorId`, `action`, `targetType`, and `targetId` filters plus a bounded opaque cursor. |
| `GET /internal/content/v1/head` | `GET /admin/v1/content/head`, authenticated through the backoffice Admin contract. |
| `POST /internal/content/v1/validate` | Immutable authoring revision creation plus `POST /admin/v1/drafts/{draft_id}/validate`. The candidate is reconstructed from revision documents; the API accepts no filesystem artifact URI. |
| `POST /internal/content/v1/publish` | `POST /admin/v1/environments/{environment}/promotions`. Backoffice connects directly to the content database with the dedicated `rqc_content` role and publishes an immutable full-overlay release. |
| `POST /internal/content/v1/reconcile` | `POST /admin/v1/promotions/{promotion_id}/reconcile`, keyed by the durable promotion attempt and planned manifest hash. |

Evidence is now first-class rather than embedded in an artifact workflow:
`POST`, `GET`, and `DELETE /admin/v1/drafts/{draft_id}/evidence...`. Platform
chapter synchronization is deliberately separate from publication at
`POST /admin/v1/promotions/{promotion_id}/platform-sync`; publication does not
implicitly activate or synchronize platform state.

## Behavioral guarantees carried over

| Guarantee | Backoffice implementation and evidence |
| --- | --- |
| Non-hierarchical roles | Each operation checks its exact role. OWNER does not imply AUTHOR, REVIEWER, PROMOTER, or PRODUCTION_PUBLISHER. Covered by `tests/test_authoring_api.py`, `tests/test_governance_service.py`, and the existing review/promotion suites. |
| Active-principal authentication | The bearer credential is compared in constant time with the configured Admin secret, `X-Admin-Actor-Id` identifies the actor, and the ACTIVE principal plus unrevoked role bindings are loaded from PostgreSQL on every request. Existing `tests/test_auth_errors.py` remains authoritative. |
| Serialized first OWNER bootstrap | Startup locks `admin.principals`, creates exactly one ACTIVE OWNER/binding/audit only when the table is empty, and fails closed when an empty database has no `RQC_ADMIN_BOOTSTRAP_OWNER_ID`. Concurrent PostgreSQL evidence is in `tests/test_governance_pg.py`. |
| Last active OWNER | Grant/revoke/status mutations take a transaction-scoped advisory lock, re-authorize the calling OWNER inside that transaction, lock affected rows, and reject the mutation that would remove the final active OWNER. Concurrent revoke/deactivate coverage is in `tests/test_governance_pg.py`. |
| Idempotency | RBAC and principal-status requests fingerprint operation, actor, target, and normalized payload. Claims and response bodies live in `admin.idempotency_records`; replay is stable, changed reuse is rejected, and an unfinished claim is retryable. Unit and concurrent PostgreSQL coverage is in `tests/test_governance_service.py` and `tests/test_governance_pg.py`; existing review, promotion, and platform-sync tests cover their workflows. |
| Audit atomicity | RBAC/status audit rows and completed idempotency responses commit in the same Admin transaction as the mutation. Existing review/promotion/platform-sync repositories retain the same claim/audit transaction boundaries. |
| Bounded queries and errors | List limits are `1..100`; cursors are opaque, type-scoped, and at most 512 characters; identifiers and correlation values are bounded. All errors use the existing safe `AdminApiError` catalog and hide database/content internals. |
| Immutable revisions and releases | Authoring revisions are full snapshots with canonical digests. Content publication plans and writes a complete overlay release and never edits an existing version. Existing revision, validation, publisher, promotion, and release-rehearsal suites remain authoritative. |
| Crash recovery | A promotion claim durably pins its authoring revision and planned manifest before content writes. Reconcile inspects the expected head and successor set, resumes or finalizes the one valid outcome, and rejects ambiguity. Existing `tests/test_promotion_reconcile.py` PostgreSQL cases cover the crash windows. |

## Reference-only partial revision contract

The revision service classifies the canonical before/after snapshots; the caller's
requested `changeType` never overrides the observed change. A partial update may
change the `QUEST/main` document without becoming a semantic Quest edit only in
these two cases:

- A `PERSONA/character` revision changes and the only Quest delta is
  `personaRevision`, with both the old and new references matching their Persona
  documents. Request `CHARACTER_REVISION` with a null `targetKey`.
- Documents owned by exactly one chapter UID change and the only Quest deltas are
  that chapter binding's `chapterRevision` and/or `profileRevision`, with both old
  and new references matching the corresponding chapter definition or relationship
  profile. Request `CHAPTER_REVISION` with that UID as `targetKey`.

Reference synchronization is excluded only from semantic scope calculation. The
immutable revision and diff still retain the changed Quest document and its full
before/after SHA-256 values, and canonical validation still checks the complete
Persona v5 / Quest v4 / chapter closure. Asset, prompt-bundle, and generation-profile
updates stay chapter-owned; their referenced revision IDs must be advanced through
the chapter definition and generation profile exactly as canonical validation
requires. Reusing an aggregate source revision with a different compiled payload
continues to fail with an immutable-version conflict.

Any other Quest delta—including `questRevision`, display fields, chapter binding
membership/order, an unrelated binding field, or synchronized changes spanning
multiple chapters—is `QUEST_REVISION` impact and requires Quest-level evidence. A
substantive Quest change scopes every current chapter because `questRevision`
participates in compiled aggregate identity. A Persona change mixed with any
chapter change or any non-reference Quest delta is rejected explicitly instead of
being widened or hidden. These rules are the executable partial-update contract for
the Task 12 onboarding and API examples.

Changes to chapter-owned documents under more than one UID are also
`QUEST_REVISION` impact even when `QUEST/main` itself is byte-identical. That scope
has `questChanged=false`, requires Quest-path evidence plus evidence for every
listed chapter, and publishes only those chapter and generation memberships while
preserving the character and unrelated chapters. Publisher preflight accepts this
shape only with at least two scoped UIDs, all of which must already be memberships
of the selected release head; this revision path cannot add a missing chapter.
Conversely, `questChanged=true` is valid only when the scope contains every
compiled chapter, so a semantic Quest revision cannot claim partial evidence or
skip aggregate dependencies.

## Non-HTTP repository operations

The chat repository still owns Alembic migrations and the canonical content
compiler/loader/publication library. Operations that are needed only for disposable
PostgreSQL gates, canary reset, or local validation live outside the runtime wheel:

- `python -m scripts.db_ops.role_grants`
- `python -m scripts.db_ops.content_release pack-validate ...`
- `python -m scripts.db_ops.content_release publish|verify`
- `python -m scripts.chat_canary_reset --confirm-destructive-reset <rqc_test_...>`
- `python -m scripts.postgres_gate`

Production deployment declares no role-grant or publisher job. Role provisioning
and grants are an infrastructure/repository operation, while live authoring and
publication use the backoffice service's separate Admin and content credentials.
