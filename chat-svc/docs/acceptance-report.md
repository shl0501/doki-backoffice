# Chat authoring control-plane acceptance report

Date: 2026-09-06

Repository-local verdict: **PASS**. The approved authoring extraction is executable through the real
backoffice and chat runtime service boundaries on isolated fixtures. This is not a production release
or live-system certification; the operator prerequisites and unexercised live boundaries are listed
below.

## 2026-09-07 upstream-main reconciliation

이 절은 아래의 2026-09-06 acceptance history를 바꾸지 않고, upstream-main 정합화 뒤의 현재 결과를
별도로 기록한다. 세 feature branch의 검증 HEAD는 backoffice
`18f5d541768dca6fd1aebd6e747595fa124c2b8f`, api-svc
`5768704bf5eed78114f77ac9cea83bcb6c0e0296`, relationship-quest-chat
`fbd50772ef06d85b04f41b311070195aad62f019`였다.

최종 schema owner head는 platform api-svc의 `057_drop_stage_opening_columns`와 chat-svc의
`0007_authoring_workspace`다. backoffice는 chat schema consumer/writer일 뿐 migration owner가
아니다. 운영 RDS를 조회하거나 migration하지 않았으므로 배포 직전에 두 live head와 구 authoring
migration의 미배포 전제를 확인해야 한다. `057` downgrade는 세 opening column을 다시 만들지만 이미
삭제된 값은 복구하지 못한다.

### Current integrated evidence

| Lane | Result |
| --- | --- |
| BO chat default | `347 passed, 86 skipped` |
| BO API default | `137 passed`, 기존 범주의 warning 55건 |
| Product API default | `572 passed, 20 skipped`, 기존 범주의 warning 273건 |
| CHAT default | `2448 passed, 237 skipped`, 기존 warning 2건 |
| BO role-separated PostgreSQL 16 | `432 passed, 1 skipped`; acceptance는 아래 별도 lane에서 실행됨 |
| Product API PostgreSQL 16.14 migration | `29 passed, 34 warnings`, skip 0; 기존 Alembic `missing-path_separator` deprecation이며 fresh head `057_drop_stage_opening_columns`, legacy opening column 0개 |
| CHAT PostgreSQL 16.14 gate | `240 passed, 2445 deselected, 1 warning`, skip 0; 기존 Starlette/httpx TestClient deprecation이며 publish/verify 5 characters, 20 chapters, head `0007_authoring_workspace` |
| Cross-service control-plane acceptance | `1 passed`, skip 0; disposable platform SQLite와 runner-owned PostgreSQL 사용 |

실제 product gate는 별도 Python process가 동일한 disposable platform DB를 열고 product api-svc의
`chat_allowed`를 직접 호출했다. 관찰값은 `productChatAllowedBeforeActivation=false`, 명시적인
`{"isActive":true,"chatEnabled":true}` 뒤 `productChatAllowedAfterActivation=true`였다. 같은 실행은
`runtimeRunOwner="acceptance-user"`, authored turn 0, initial/restart release pin, chapter-head lineage와
9개 stage PASS를 확인했다.

이 실행의 `synthetic evidence` 5건은 workflow 검수용 transcript fixture다. API route/service 응답,
DB 상태, product predicate, authored opening, runtime owner, release pin과 restart pin은
`actual process/runtime observations`다. synthetic transcript를 runtime 관찰로 표현하지 않는다.

### Preserved Task 2 historical supplement

Task 2의 CHAT merge `9a4c307a71aab18c18ed0479d695e7cbbbd5ceee`는 first parent
`d0e37412513399272fbc9da54ce9f5cddd857e1c`와 pinned upstream
`861e4d8a55e2dcc49086effa0952b8220eb02c91`을 합쳤다. BO paired-fence commit은
`127ef3eca5deef8ccecb33dcedee249a828bf0ed`였다. upstream runtime 계보는
`0006_drop_quest_playthroughs`까지 보존했고, 미배포 authoring migration의 DDL body는 바꾸지 않은 채
그 뒤의 `0007_authoring_workspace`로 직렬화했다. runtime `quest_playthroughs`,
`chapter_runs.playthrough_id`와 chat-local Admin package/entrypoint를 복원하지 않았다.

PostgreSQL 16.14의 task-owned container에서 다음 CHAT gate를 실행했다.

```bash
RQC_PG_TEST_ADMIN_URL='postgresql://postgres:<disposable-password>@127.0.0.1:<port>/postgres' \
  ./scripts/gate_postgres.sh
```

결과는 `240 passed, 2445 deselected, 1 warning`, skip 0이었고 warning은 기존
Starlette/httpx TestClient deprecation이었다. 5 characters/20 chapters publish/verify와 drift 0을
확인한 뒤 child DB를 제거했다. 같은 일회용 server에서 당시 product API migration lane을 다음과 같이
실행했다.

```bash
MIGRATION_TEST_DATABASE_URL='postgresql://postgres:<disposable-password>@127.0.0.1:<port>/postgres' \
  uv run pytest -q tests/migrations
```

결과는 `33 passed, 34 warnings`, skip 0이었고 모든 warning은 기존
Alembic `missing-path_separator` deprecation이었다. task-owned child DB와 container를 모두 제거했다.
당시 platform `056` 검증은 역사적 중간 상태이며 현재 platform 배포 head는
`057_drop_stage_opening_columns`다.

현재 cross-service acceptance는 source 위치를 명시하여 다음과 같이 재현한다.

```bash
uv run python scripts/run_control_plane_acceptance.py \
  --runtime-repo /absolute/path/to/relationship-quest-chat \
  --product-api-dir /absolute/path/to/api-svc
```

모든 2026-09-07 fixture는 localhost 전용으로 생성됐고 runner의 `finally` 또는 명시적인 exact-name
cleanup으로 제거됐다. live RDS, remote activation, production seed, push, PR, 배포는 실행하지 않았다.
default lane의 warning/환경 opt-in skip과 invalid-escape warning은 숨기지 않았으며, 이 문서 작업에서
dependency upgrade나 warning suppression을 수행하지 않는다.

> Historical record: 아래의 나머지 절은 2026-09-06 당시 결과와 rollout 전제를 그대로 보존한다.
> 아래 `0004_authoring_workspace` 참조를 현재 운영 지침으로 사용하지 않고, 현재 두 owner head와
> 선행 조건은 위 2026-09-07 절을 따른다.

## Audited revisions

| Repository | Audited revision | Meaning |
| --- | --- | --- |
| backoffice | `b34b5de` | Independently approved Task 12 base |
| backoffice | `4a49b1c` | Meeting-context producer guard plus repeatable integrated acceptance harness |
| backoffice | `787e7ad` | Final-review corrections, regression coverage, and amended acceptance harness |
| relationship-quest-chat | `d0e3741` | Final modifier schema/migration mirror and corrected production/operations guidance |
| api-svc original checkout | `6edaa27d58dab967b5cf9033c5c1e040aa3e9d07` | Read-only inventory revision; the original checkout was clean and had not advanced |
| api-svc audit worktree | `3e052e2` | LLMWiki metadata maintenance on top of `6edaa27` |

The final-fix report was committed at `f1c1c98`; the final closure commit adds review/verification
bookkeeping and removes this plan's temporary SDD reports, without changing production code.
No original checkout, remote branch, deployment, credential, RDS database, or live platform character
was changed.

## Final independent review and closure

The broad whole-branch review covered the BO, chat, and api-svc branch ranges and produced three
Important and six Minor findings. One combined fix wave and one scoped independent re-review followed.
The final reviewer inspected BO `0f390a8..f1c1c98` and chat `d9b12a7..d0e3741`; api-svc stayed at
`3e052e29d4b9988cce336f93e5301ab60461268a`.

All nine findings in the disposition table below were independently marked **ADDRESSED**. The
re-review found no new Critical, Important, or Minor defect and no new out-of-scope observation.
Its verdicts were **Spec Compliance: PASS**, **Code quality: APPROVED**, and **Ready to merge: YES**,
subject to the production prerequisites and accepted limitations documented here. No second fix wave
was required or performed.

The controller independently refreshed the amended trees before closure:

| Gate | Fresh controller result |
| --- | --- |
| BO chat `uv run pytest -q` | `307 passed, 85 skipped in 5.48s` |
| BO api-svc `uv run pytest -q` | `121 passed, 38 known warnings in 4.56s` |
| chat runtime `uv run pytest -q` | `2457 passed, 252 skipped, 1 known warning in 57.58s` |
| standalone api-svc `uv run pytest -q` | `510 passed, 10 skipped, 205 known warnings in 18.89s` |
| Disposable nine-stage acceptance runner | `1 passed in 3.85s`; 109 grants, 32 audits, five explicitly synthetic evidence records |
| BO Ruff, API wiki/skill policies, and diff checks | Passed; the same three documented wiki source-newer warnings remain |

The finishing pass repeated all four full default suites after the bookkeeping edit and scratch
cleanup: BO chat `307 passed, 85 skipped in 3.66s`; BO api-svc `121 passed, 38 warnings in 3.97s`;
chat runtime `2457 passed, 252 skipped, 1 warning in 57.81s`; standalone api-svc
`510 passed, 10 skipped, 205 warnings in 17.74s`. BO/chat Ruff, both API policy checks, and diff checks
also passed again with only the previously documented warnings. Production source did not change
after the reviewed implementation commits.

The independent runner re-queried the durable runtime pin after restart: it stayed at initial release
`release-44410036a50d4cdb937a48fe815fa446` while the new chapter release was
`release-3581b8181bb346019fd1f1a9a5cca6c5`. Its container cleanup was verified. Default-lane skips are
not counted as executed database tests; the separate final BO 85-case and chat 254-case PostgreSQL
gates below both completed with zero skips.

Process-evidence caveat: the final fix's new PostgreSQL regressions were authored before the fixes but
first executed after implementation. Unit-level failing-before-fix evidence exists for the functional
defects; strict PostgreSQL RED-before-GREEN execution chronology is not evidenced. The reviewer
classified this as an evidence limitation, not an unresolved functional finding.

All controller rulings, task commit ranges, deferred-finding dispositions, verification results, and
release prerequisites remain in this durable report. Only this plan's temporary SDD workspace is
removed. The named branches and worktrees are retained pending the user's integration choice:
`codex/chat-authoring-backoffice`, `codex/chat-authoring-control-plane`, and
`codex/chat-authoring-audit`. No push, merge, deployment, real RDS write, or live activation was performed.

## Repeatable acceptance boundary

Current invocation (not a historical execution record), run from `backoffice/chat-svc`:

```bash
uv run python scripts/run_control_plane_acceptance.py \
  --runtime-repo /path/to/relationship-quest-chat \
  --product-api-dir /path/to/api-svc
```

The runner creates a fresh `postgres:16-alpine` container bound only to `127.0.0.1`, a database named
`rqc_test_chat_authoring_acceptance`, and the four unprivileged application identities
`rqc_migration`, `rqc_runtime`, `rqc_content`, and `rqc_admin`. It applies the real chat Alembic head,
runs the real role-grant helper (109 statements in the recorded run), passes every destructive safety
guard explicitly, and removes the container even when a command fails.

The following boundaries are real production code:

- backoffice `chat-svc` FastAPI routes, authentication, persisted RBAC, repositories, validation,
  evidence/review gates, publication, audit/idempotency, platform sync, and schema fence;
- relationship-quest-chat HTTP runtime in a separate Uvicorn process, including PostgreSQL content
  loading, run creation, snapshot persistence, process restart, and run rehydration;
- backoffice `api-svc` login, character create/update, authoring-ledger, and chapter-sync routes and
  their service implementations, in another process so the two top-level Python packages named
  `app` cannot contaminate each other.

The isolated substitutions are explicit:

- api-svc persistence is a temporary file-backed SQLite database wired through its normal session
  dependency. This preserves actual route/service behavior without a platform RDS connection.
- Five typed evidence artifacts are deterministic synthetic provider results: two distinct
  `FULL_JOURNEY` runs, `CAFE` and `PARK` `FREE_CHAT_BACKGROUND` runs, and one `CHAPTER_FLOW` run. They
  verify protocol, digest, completeness, provenance, and review gates, not narrative quality.
- `_seed_untouched_head` creates only a disposable baseline release and unrelated character/chapter
  membership needed to prove overlay preservation. The primary character starts from a real empty
  authoring workspace. No approved draft is seeded, no approval row is forged, and no `ChangeScope`
  is hand-constructed.
- The runtime receives an unmistakably non-live provider key, and the scenario never calls message
  generation. Platform activation is an actual api-svc route call against the temporary database,
  never a live activation endpoint.

The provider and runtime seams also retain their focused contract coverage in
`api-svc/tests/test_character_chapter_sync.py`, `api-svc/tests/test_character_ledger.py`,
`chat-svc/tests/test_review_api.py`, runtime `tests/test_run_content_snapshot.py`, and runtime
`tests/test_aggregate_content_repository.py`.

## Nine-stage result

| Stage | Executed proof | Result |
| --- | --- | --- |
| 1 | Logged in through api-svc, created an inactive character, fetched its authoritative character UID and three `CHAPTER` plus one `FREE_CHAT` slot UIDs | PASS |
| 2 | Created an AUTHOR-owned project through authenticated backoffice routes, exercised document PUT/DELETE, and atomically stored a complete UID-remapped Character Pack bundle under workspace CAS; durable modifier and authoring audit records followed the real actor | PASS |
| 3 | Created a real `INITIAL_CHARACTER` immutable revision, then called the revision-only `POST /admin/v1/drafts` bridge, validation, and all four required initial evidence writes | PASS |
| 4 | Submitted as `acceptance-author` and approved as separately persisted `acceptance-reviewer`; self-review was not bypassed | PASS |
| 5 | Promoted as `acceptance-promoter` against the exact baseline head; state was `PUBLISHED`, verification `PASSED`, and the planned manifest/revision pin were present | PASS |
| 6 | Synced all four platform slots, replayed the same sync idempotency key, and observed `chatReady=true` while `isActive=false` | PASS |
| 7 | Updated one chapter definition and only its matching Quest binding reference; the real diff service derived `CHAPTER_REVISION`, one target UID, and `questChanged=false`; a new draft/evidence/review/promotion lifecycle passed | PASS |
| 8 | Proved every character membership and every non-target chapter membership byte-for-byte equal across the overlay. A real runtime run stayed pinned to the initial release; after head advance and runtime process restart it rehydrated the old chapter title while the current catalog exposed the new title | PASS |
| 9 | Synced the chapter release, then invoked api-svc activation as the explicit operator step; only then did the platform ledger report both active and chat-ready | PASS |

The representative final run emitted:

```text
CREATE ROLE (x4)
CREATE DATABASE
{"event":"admin_privileges_granted","statementCount":109,...}
ACCEPTANCE_RESULT={"apiSvc":"real routes/services + disposable SQLite","auditEvents":32,
"nineStages":"PASSED","platformActiveOnlyAfterReady":true,
"releaseLineage":["release-00000000000000000000000000000009","<initial>","<chapter>"],
"runtimePinAfterRestart":"<initial>","syntheticEvidenceCount":5}
1 passed in 3.66s
```

System-generated UUIDs and release IDs intentionally vary. Assertions bind their identities and
lineage rather than hard-code a successful response. Draft creation, first evidence, promotion, and
platform sync were replayed with the same idempotency keys. The audit query returned exactly 32
records and asserted project create, document PUT, document DELETE, bundle PUT, revision create,
Draft, evidence, review, promotion, and platform-sync actions. Keyed mutations retained request
correlation and replay produced only one audit row for each replayed Draft and promotion mutation.

## Final-review fix-wave dispositions

The single approved final fix wave resolved all three Important and six adjacent Minor findings.
It did not add leases, a distributed transaction, or a new authentication trust architecture.

| Finding | Disposition and verified boundary |
| --- | --- |
| Important 1 — modifier identity and atomic authoring/import audit | **Resolved.** `admin.authoring_projects.updated_by` is required and references `admin.principals` in unreleased migration `0004` and both schema mirrors. Authenticated actors now reach every project/document/bundle/revision mutation. Project create, document PUT/DELETE, bundle PUT, revision create, and successful import append audit rows in the same database transaction as their mutation. Import locks and requires an ACTIVE principal plus an active AUTHOR binding in that transaction; exact replay returns without a second audit. Real PostgreSQL tests inject audit failure and stale CAS/conflict and prove rollback with no modifier, workspace, revision, document, or audit debris. |
| Important 2 — transient validation dependency failure | **Resolved for ordinary failures.** A mapped platform timeout/503 deletes only the exact still-`IN_PROGRESS` validation claim for actor, operation, key, request hash, and claim ID, then returns the dependency error. Same-key retry can complete; the revision is not marked INVALID and no success audit is written. Real PostgreSQL coverage proves an unrelated/concurrent winner is not deleted. Cancellation or process death remains the separately documented operational limitation because no lease/takeover was added. |
| Important 3 — unsafe production default/recipe | **Resolved.** Settings now default to `DEBUG=false`. The exact documented production environment includes `DEBUG=false` and nonempty `ALLOWED_HOSTS`, rejects a weak/default secret, installs `TrustedHostMiddleware`, and constructs production `ReviewService` behavior. Local `DEBUG=true` guidance is explicitly disposable development only. |
| Minor 1 — reconciliation executor attribution | **Resolved.** A reconciled terminal audit uses the current executor and preserves the original promoter as `initiatorActorId`. |
| Minor 2 — missing revision error | **Resolved.** Revision GET, diff, and validation now return `AUTHORING_REVISION_NOT_FOUND` (404), with focused route/service coverage. |
| Minor 3 — stale Alembic grant comment | **Resolved.** The SQL comment now matches executable runtime-plus-Admin visibility. |
| Minor 4 — removed bump entrypoint in active guidance | **Resolved.** Active guidance uses `uv run python -m scripts.db_ops.content_release bump` and keeps the repository-only/no-production-writer qualification. |
| Minor 5 — post-restart pin diagnostic | **Resolved.** Acceptance re-queries `runtime.run_content_snapshots` after restart and emits that value as `runtimePinAfterRestart`. |
| Minor 6 — acceptance maintainability | **Resolved.** Stable baseline seed/membership fixtures are shared through `release_fixture_support.py`; named platform/initial-release/chapter-release/audit stages shorten the same single real orchestrated journey. No substitute framework or split fake journey was introduced. |

## Acceptance defect found and corrected

The first real service run reached initial revision, evidence, independent review, promotion, and
platform sync, then `POST /v1/runs` returned HTTP 500:

```text
ChapterDefinitionError: unsupported meeting context: CHANCE_ENCOUNTER
```

The canonical test pack used `meetingContexts={"DEFAULT": ...}` and the backoffice validator accepted
arbitrary string keys. The runtime contract defaults any nonempty authored map without an explicit
request value to `CHANCE_ENCOUNTER`; it accepts only `CHANCE_ENCOUNTER` and
`ARRANGED_INTRODUCTION`. An `ARRANGED_INTRODUCTION`-only map was therefore also unusable for default
run creation even though its key was legal.

The focused producer-side regression was RED first (`Failed: DID NOT RAISE`). After initially checking
only the enum closure, the `ARRANGED_INTRODUCTION`-only case remained RED. The final fail-closed rule is:

- an empty map is valid and means no meeting-context fact;
- every nonempty map contains only the two runtime enum keys; and
- every nonempty map contains `CHANCE_ENCOUNTER`, so runtime default resolution is closed.

The runtime behavior was not weakened or special-cased. Final focused coverage is `4 passed, 49
deselected`, including both invalid forms and the valid empty form, and the real service acceptance is
green.

Repairing the canonical test fixture changed its generated import-manifest expectation from
`6a47a2bd...` to
`1fc05d10ff1adf397bbbe8f30df3578ea81f623532129f0be7c4b189f832be77`. This hash belongs only to the
deterministic test fixture compiled in temporary directories. No repository canonical content file,
relationship-quest-chat runtime data, live database row, or release head was rewritten. The first
full BO suite correctly exposed the stale fixture constant as three RED hash assertions; the focused
compiler rerun was `3 passed, 29 deselected`, followed by the green full suite below.

## Route extraction inventory

The removed source was read from api-svc Git history. `fffc001^` resolves exactly to
`cb3141346216cba518660a67405b3d5feb529d06`. AST extraction found these 28 legacy API operations:

| Method | Path |
| --- | --- |
| GET, POST | `/api/v1/admin/characters` |
| PATCH | `/api/v1/admin/characters/{character_id}` |
| GET, POST | `/api/v1/admin/characters/{character_id}/actions` |
| DELETE | `/api/v1/admin/characters/{character_id}/actions/{asset_id}` |
| POST | `/api/v1/admin/characters/{character_id}/chapters/sync` |
| GET, POST | `/api/v1/admin/characters/{character_id}/clips` |
| DELETE | `/api/v1/admin/characters/{character_id}/clips/{clip_key}` |
| POST | `/api/v1/admin/characters/{character_id}/clips/{clip_key}/reverse` |
| POST | `/api/v1/admin/characters/{character_id}/gallery` |
| DELETE | `/api/v1/admin/characters/{character_id}/gallery/{gallery_id}` |
| GET, POST | `/api/v1/admin/characters/{character_id}/media` |
| DELETE, PATCH | `/api/v1/admin/characters/{character_id}/media/{asset_id}` |
| GET, POST | `/api/v1/admin/characters/{character_id}/photos` |
| DELETE | `/api/v1/admin/characters/{character_id}/photos/{photo_key}` |
| POST | `/api/v1/admin/characters/{character_id}/shorts` |
| GET | `/api/v1/admin/db/schema` |
| GET | `/api/v1/admin/db/tables` |
| GET | `/api/v1/admin/db/tables/{name}` |
| POST | `/api/v1/admin/login` |
| POST | `/api/v1/admin/media/{media_id}/original` |
| POST | `/api/v1/admin/media/{media_id}/thumbnail` |
| POST | `/api/v1/admin/media/{media_id}/variant` |

The same file also registered exactly three non-OpenAPI GET pages: `/admin`, `/admin/actions`, and
`/admin/photos`. Thus the legacy total is 31 = 28 API operations + 3 pages.

Recursive traversal of every FastAPI `_IncludedRouter.original_router` in current backoffice found all
31 legacy method/path tuples plus exactly one addition:

```text
GET /api/v1/admin/characters/{character_id}/authoring-ledger
```

The current total is 32 = 29 API operations + the same 3 pages, and generated OpenAPI independently
contains 29 admin operations. Counting only top-level `app.routes` would incorrectly report zero
because the installed FastAPI version registers lazy included routers. Import produced the already
known Starlette HTTP-422-constant deprecation warning.

Immediately before recording this inventory, the original api-svc checkout was still clean at exact
HEAD `6edaa27d58dab967b5cf9033c5c1e040aa3e9d07`. Its generated OpenAPI contained zero
`/api/v1/admin/` paths, and source search found no admin route literal. The audit worktree's later
`3e052e2` changes documentation metadata only.

## Policy audit

The actual api-svc policy commands are:

```bash
uv run python scripts/llmwiki validate
uv run python scripts/sync-agent-skills --check
```

The first LLMWiki run was RED only because
`llmwiki/raw/2026-07-15-chat-v1-1-bubble-split-task-1.md` referenced deleted scratch metadata
`../../.superpowers/sdd/task-1-brief.md`. Commit `3e052e2` removed that dead metadata link, updated the
raw record date, and appended the required maintenance log without altering its historical body. The
skill mirror required no change.

Final result is exit 0, `LLMWiki validation passed.` and `Skill copies are synchronized.` The validator
still reports these three pre-existing source-newer warnings; they are not represented as clean or
silently repaired:

- `llmwiki/contracts/CONTRACT-0001-conversation-send-message.md` versus
  `tests/routes/test_conversations_send.py`;
- `llmwiki/decisions/ADR-0008-character-chat-port.md` versus
  `tests/services/character_chat`;
- `llmwiki/decisions/ADR-0009-reply-bubble-segmentation.md` versus
  `tests/services/character_chat/test_segmentation.py`.

## Verification record

### Task 13 historical record

These results remain the historical evidence recorded before final review; they are not relabeled as
the amended final-fix run.

| Worktree / gate | Result |
| --- | --- |
| Task 13 integrated runner | `1 passed in 3.17s`; PostgreSQL 16, four roles, 109 grants, 25 audit rows |
| BO meeting-context regression | `4 passed, 49 deselected in 0.15s` |
| BO canonical importer hash regression | `3 passed, 29 deselected in 0.30s` |
| BO chat full default lane | `299 passed, 80 skipped in 2.59s` |
| BO chat separate PG lane, with all acceptance-specific variables opted in | `80 passed, 299 deselected, 0 skipped in 15.20s` |
| BO api-svc full suite | `121 passed, 38 warnings in 3.59s` |
| relationship-quest-chat full default lane | `2454 passed, 251 skipped in 56.17s` |
| relationship-quest-chat supported `scripts/gate_postgres.sh` | `252 passed, 2453 deselected, 0 skipped, 1 warning in 76.11s`; publish/verify passed and child DB removed |
| api-svc audit full suite | `510 passed, 10 skipped, 205 warnings in 20.12s` |
| BO chat Ruff | `All checks passed!` |
| relationship-quest-chat Ruff | `All checks passed!` |
| New api-svc acceptance fixture checked with the BO Ruff executable | `All checks passed!` |
| api-svc wiki / skill policy | exit 0 with the three warnings itemized above |

The 80 and 251 default-suite skips are not described as executed by those default lanes. They are
accounted for by the separate zero-skip BO PG lane and the supported 252-case chat PG gate,
respectively. BO PG included `RQC_ACCEPTANCE_*` paths, `RQC_TEST_DATABASE_URL`, and explicit
`RQC_ALLOW_DESTRUCTIVE_TEST_DB=1`, so the new integrated test ran rather than skipping.

The first manually assembled full BO PG fixture used the still-disposable but contract-invalid name
`rqc_test_task13_bopg_40968`. The startup guard correctly rejected it: 78 tests passed and two setup
cases failed the exact `rqc_test_[a-z0-9]+` identity check. Renaming the fresh database to
`rqc_test_41207` produced the final 80/80 green result. This was a fixture invocation error and did not
require a product-code bypass. Both containers and the chat gate's child database were removed; a
filtered Docker lookup returned no Task 13 resources.

### Final-fix amended record

| Worktree / gate | Result |
| --- | --- |
| BO focused unit/contract regressions | `157 passed, 13 deselected in 0.71s` |
| BO focused migrated PostgreSQL transaction regressions | `9 passed, 0 skipped in 3.83s`; modifier/audit commit and injected-failure rollback, stale CAS no debris, import ACTIVE+AUTHOR/replay/audit rollback, transient same-key retry and concurrent-winner safety, reconciliation executor |
| BO shared release-fixture rehearsal after extraction | `6 passed in 0.92s` against the guarded local PostgreSQL fixture |
| BO chat full default lane | `307 passed, 85 skipped in 1.23s` |
| BO chat full PostgreSQL lane with every acceptance opt-in | `85 passed, 307 deselected, 0 skipped in 15.98s` |
| Amended real nine-stage runner | `1 passed in 3.66s`; PostgreSQL 16, four roles, 109 grants, exactly 32 audit rows, five explicitly synthetic evidence records, and a freshly re-queried post-restart runtime pin |
| relationship-quest-chat full default lane | `2457 passed, 252 skipped, 1 warning in 54.89s` |
| relationship-quest-chat supported `scripts/gate_postgres.sh` | migration/publish/verify passed; `254 passed, 2455 deselected, 0 skipped, 1 warning in 75.46s`; child database removed |
| BO chat Ruff and diff whitespace check | `All checks passed!`; `git diff --check` clean |
| relationship-quest-chat Ruff and diff whitespace check | `All checks passed!`; `git diff --check` clean |
| api-svc audit worktree | Source remained unchanged at `3e052e2`; its standalone suite was intentionally not rerun because no code or policy metadata changed in this wave |

The amended default-suite skips are only environment-gated PostgreSQL cases. They are accounted for
by the separate 85-case BO lane and supported 254-case chat gate, both with zero skips. The BO lane
set every acceptance opt-in and used the exact safe `rqc_test_[a-z0-9]+` database policy.

Two setup/invocation failures are retained as evidence rather than hidden. The first amended runner
invocation incorrectly pointed `--api-svc-dir` at the standalone api-svc audit worktree, which lacks
the BO-owned acceptance fixture; it failed before platform startup, cleaned its container, and the
supported default BO provider path then passed. The first full BO PG assembly reported `82 passed, 1
failed, 2 skipped`: the new audit test fixture had replaced schema ACLs and required startup settings
were omitted. The fixture was corrected to preserve schema ACLs and truncate only its own rows; a
fresh valid disposable database with all opt-ins produced the 85/85 result without weakening a guard.

Existing warnings remain visible: the relationship-quest-chat default and PostgreSQL lanes each
report the pre-existing Starlette/httpx TestClient deprecation. Historical BO/api-svc warning families
remain itemized above. No warning was suppressed.

## Commit boundaries

The approved task ranges remain independently reviewable:

| Task | Repository range |
| --- | --- |
| 1 | chat `e0e4519..ff52819` |
| 2 | BO `9961cf2..f049391` |
| 3 | BO `f049391..86c895e` |
| 4 | BO `86c895e..ed54657` |
| 5 | BO `ed54657..9ccc162` |
| 6 | BO `9ccc162..b33ea47` |
| 7 | BO `b33ea47..0fa04d6`; chat `ff52819..8d4e0e5` |
| 8 | BO `0fa04d6..377c8ad` |
| 9 | BO `377c8ad..f2e60aa` |
| 10 | BO `f2e60aa..f22338f`; chat `8d4e0e5..fe2d300` |
| 11 | BO `f22338f..5e1c058`; chat `fe2d300..c4ddc61` |
| 13-scope | BO `5e1c058..849527d` |
| 12 | BO `849527d..b34b5de`; chat `c4ddc61..d9b12a7` |
| 13 | BO `b34b5de..4a49b1c` plus this report; api-svc `6edaa27..3e052e2`; no chat change |
| Final fix | BO `0f390a8..787e7ad` plus this durable-report commit; chat `d9b12a7..d0e3741`; api-svc unchanged at `3e052e2` |

No empty commit was created. Final status/diff checks are part of this handoff; ignored SDD scratch
reports are not release artifacts.

## Deferred-finding classification

Every ledger item previously labeled `minor (deferred)` is classified here.

| Origin | Finding | Final classification |
| --- | --- | --- |
| Task 1 | Migration test names overstate database-level immutability/soft-delete | **Accepted residual naming debt, not a release blocker.** Actual soft-delete writes, atomic audit, validation mutation, approval digest pinning, and immutable-key rollback are covered by service/PG tests. The migration test titles themselves were not rewritten. |
| Task 1 | Migration tests do not assert every evidence/platform-sync check and partial index | **Accepted residual coverage hardening.** The real migrated 85-case BO PG lane and integrated lifecycle exercised the behavior, but there is still no one exhaustive assertion for every DDL check/index. |
| Task 1 | Metadata parity was a one-off diagnostic because repository-wide Alembic autogenerate is noisy | **Resolved for the supported gate.** `test_schema_contract.py` has committed Admin/Content metadata signatures, startup requires exact `0004_authoring_workspace`, and the PG lanes migrate the real schema. Repository-wide `alembic check` remains unsuitable and is not claimed. |
| Task 6 | Validation process death can leave `IDEMPOTENCY_IN_PROGRESS` without lease recovery | **Accepted operational limitation, distinct from the resolved ordinary-failure defect.** Timeout/503 dependency failures now release the exact pre-side-effect claim for safe same-key retry. Cancellation/process death can still strand a claim; the runbook requires confirming the old attempt is dead and comparing durable audit/idempotency/revision/draft/head/ledger state before one bounded recovery. Automatic takeover remains future schema/policy work. |
| Task 7 | Terminal promotion replay rechecks mutable publisher roles | **Resolved.** Current `PromotionService.promote` performs exact stored replay before mutable role/draft preflight; unit and PostgreSQL tests cover replay after role and draft revocation. |
| Task 7 | `OverlayPublisher.publish` permits a missing planned-manifest pin | **Resolved.** The publisher now requires keyword-only `planned_manifest_hash: str`, compares it under the advisory lock before writes, and rolls back mismatches. |
| Task 8 | Process death/cancellation after platform-sync claim can leave `PENDING` | **Accepted operational limitation.** The same documented single-operator bounded recovery applies; automatic lease/attempt takeover is still absent. |
| Task 9 | Explicit `--data-dir` discovery follows symlinks outside the resolved tree | **Accepted trusted-operator hardening backlog.** Release use must point at the explicitly approved checkout; adding filesystem containment would change local importer policy and is not needed to validate this service extraction. |
| Task 9 | Persona/chapter rehearsal hand-constructed unrealizable scopes | **Resolved.** Independently approved Task 13-scope made reference-only Persona/chapter updates realizable, and this primary acceptance uses real bundle diff/revision creation with no forged scope. |
| Task 9 | Duplicate JSON keys and unexpected Settings/Admin DB failures lack dedicated CLI normalization | **Accepted CLI error-normalization backlog.** Existing parsing/settings/database failures remain fail-closed; the gap is dedicated stable operator error mapping, not a mutation bypass. |
| Task 9 | Platform ledger may change after final refetch and before Admin commit | **Accepted distributed-race limitation.** There is no cross-database transaction. Immutable imported ledger closure, validation refetch, pre-sync identity checks, and explicit readiness/activation separation provide detection and safe stopping points. |
| Task 10 | DSN normalization treats explicit port 0 as 5432 and does not canonicalize equivalent IPv6 spellings | **Accepted uncommon endpoint-normalization backlog.** Production still requires exact database and role identities and an allowed TLS mode; release configuration must use an explicit conventional endpoint. |
| Task 10 | Local role SQL comment says only runtime receives Alembic access | **Resolved.** The adjacent SQL comment now states runtime and Admin visibility, matching the executable grants and startup fence. |
| Task 12 | API error envelope and onboarding JSON were inaccurate | **Resolved** in the approved Task 12 fix rounds; current contract has the top-level `error` object and parseable bundle JSON. |
| Task 12 | Onboarding used `PERSONA/persona-example-v1` instead of `PERSONA/character` | **Resolved** in the approved Task 12 second fix round and exercised by the canonical bundle path. |
| Task 13 | Post-restart pin diagnostic emitted the pre-restart sample | **Resolved.** The acceptance reads the durable pin again after runtime restart and emits that value. |
| Task 13 | Acceptance imported private rehearsal helpers and contained one long linear body | **Resolved.** Stable shared fixture helpers and named stages now structure the same single real journey. |

The new Task 13 meeting-context producer/runtime mismatch is **resolved** by `4a49b1c` and the RED/GREEN
plus real-service evidence above.

## Preserved controller rulings

The following lines are copied verbatim and remain in chronological order, including the recorded
cost if a ruling is wrong:

- Ruling: Task 2의 “admin 10개 table”은 개수 상수가 아니라 chat-svc `admin_schema.py`에 export된 전체 table을 뜻하는 것으로 집행한다 — Task 1 이후 실제 개수는 기존 7개와 신규 5개를 합친 12개이므로 숫자를 따르면 복제 누락이 생긴다 — 잘못 판단하면 schema signature 테스트가 누락된 table을 잡는다.
- Ruling: revision 생성·validation 때 api-svc authoring ledger를 다시 조회해 모든 플랫폼 UID를 대조한다 — 프로젝트 생성 시 저장된 snapshot만 신뢰하면 추가 FREE_CHAT 슬롯을 놓칠 수 있다 — 잘못 판단하면 의존 서비스 가용성 요구가 revision 단계까지 넓어진다.
- Ruling: Task 5의 INITIAL_CHARACTER 완전성은 canonical 문서 종류·키와 최신 ledger UID closure까지만 검사하고, payload의 Quest v4 의미 검증과 compile은 Task 6에서 수행한다 — 두 태스크의 책임을 분리해 revision snapshot/diff가 validator 구현에 결합되지 않게 한다 — 잘못 판단하면 Task 5에서 불완전한 구조가 snapshot될 수 있으나 review/promotion은 Task 6 검증 전에는 불가능하다.
- Ruling: authoring document key는 `PERSONA/character`, `QUEST/main`, chapter별 `CHAPTER_DEFINITION/{uid}`, `RELATIONSHIP_PROFILE/{uid}`, 하나 이상의 `CHAPTER_ASSET/{uid}:{backgroundKey}`를 구조적 최소로 삼고, 존재하는 `SPLIT_PROMPT_BUNDLE/{uid}`와 `GENERATION_PROFILE/{uid}`도 chapter scope로 분류한다 — canonical data ownership을 그대로 드러내고 FREE_CHAT 다중 배경을 허용하기 위함이다 — 잘못 판단하면 향후 source importer가 key 변환 계층을 추가해야 한다.
- Task 7: Ruling: persist `authoring_revision_id` and the planned manifest/correlation needed for reconciliation in `admin.environment_promotions`, updating the unreleased chat-svc `0004_authoring_workspace` migration and backoffice schema mirror together — the spec requires digest/release comparison after a crash, and mutable draft state is not sufficient — if this is wrong, the migration gains fields that could instead have been derived at reconciliation time.
- Task 11: Ruling: `src/relationship_quest_chat/admin/`와 admin 실행 진입점은 삭제하되 migration 권한 설정·canary reset·일회용 PostgreSQL gate가 사용하는 DB 운영 helper는 wheel 밖 `scripts/db_ops/`로 옮기고 관련 검증도 보존한다 — 스키마 소유권과 Task 10의 권한 회귀 보장을 유지하려면 운영 도구까지 삭제할 수 없다 — 잘못 판단하면 저장소 전용 운영 코드가 남지만 런타임 wheel에는 admin 패키지가 포함되지 않는다.
- Task 11: Ruling: 삭제 전 route/property 대조에서 확인된 RBAC 관리, principal 활성화, draft/promotion 목록·상세, audit 조회와 최초 OWNER bootstrap을 backoffice에 이관하고 회귀를 검증한다. 기존 artifact create/patch는 새 workspace/revision API와 명시적으로 대응시킨다 — 사용자가 요청한 admin API 전체 이관을 만족하려면 Task 6의 역할 검사만으로는 부족하다 — 잘못 판단하면 Task 11 구현 범위와 API 유지 부담이 늘어난다.
- Task 11: Ruling: `deploy/roles.yaml`의 admin-grant/content-publish/admin-api 배포 역할과 `relationship-quest-content` 발행 console entrypoint를 제거하고 canonical compiler·loader 및 회귀 fixture용 publication library는 보존한다. 일회용 PG gate/canary 초기화는 저장소 운영 도구로 명시적으로 연결한다 — 배포 publisher를 backoffice로 단일화하면서 schema/runtime 회귀 검증을 계속 실행하기 위함이다 — 잘못 판단하면 fixture용 저수준 publication 코드가 패키지에 남지만 배포 작업과 writer 자격 증명은 갖지 않는다.
- Task 13: Ruling: 부분 revision 인수 경로 수정·리뷰를 Task 11 뒤, Task 12 문서 작성 전에 독립된 13-scope 작업으로 수행한다 — 실제 실행 가능한 참조 갱신 계약을 먼저 확정해야 운영 문서와 최종 인수가 이를 따를 수 있다 — 잘못 판단하면 구현 계획의 실행 순서와 리뷰 한 회가 늘어난다.
- Task 12: Ruling: 문서의 실행 가능성 대조에서 발견한 revision→draft 연결 누락을 이번 태스크에서 보완한다. 기존 `POST /admin/v1/drafts`를 임의 artifact 생성이 아닌 불변 `authoringRevisionId` 전용 생성으로 제공하고 기존 검증·증거·검수 gate를 그대로 적용한다 — 현재 production 코드에는 content_drafts INSERT가 전혀 없어 승인된 전체 흐름을 시작할 수 없고, 명시적인 연결은 importer가 만든 revision에도 적용할 수 있다 — 잘못 판단하면 문서 태스크가 API 구현·리뷰까지 확대되고 draft 생성 계약 하나를 유지해야 한다.
- Ruling: 최종 수정에서 프로젝트 수정자 식별자와 저작 mutation의 원자적 감사 기록을 추가하고, 아직 배포하지 않은 `0004_authoring_workspace` migration과 양쪽 schema mirror를 함께 보완한다 — 계획의 schema 예시는 수정자를 누락했지만 승인된 설계 7.1·8절은 수정자 메타데이터와 모든 mutation의 감사 규칙을 요구하며 importer도 같은 저장 경계를 사용해야 한다 — 잘못 판단하면 migration·repository 계약과 검증 범위가 넓어지고 프로젝트별 수정자 필드 하나를 유지해야 한다.

## Production release prerequisites and limits

Repository acceptance does not authorize production mutation. Before release, an operator must satisfy
the executable `release-runbook.md` and `character-apis.md` contract, including all of the following:

1. Pin the reviewed BO, chat, and api-svc commits and begin from clean trees. Run the final supported
   default, PostgreSQL, policy, and route-inventory gates against those exact pins.
2. As the separate migration owner, upgrade to and verify the single Alembic head
   `0004_authoring_workspace`. Apply the audited grant helper. Application roles must not own schemas,
   gain schema `CREATE`, inherit each other, or retain unsafe delegated membership.
3. Configure the exact production environment: distinct `ADMIN_DATABASE_URL` and
   `CONTENT_DATABASE_URL` asyncpg DSNs for the exact `rqc_admin` and `rqc_content` users on the
   same host/port/database; `CONTENT_ENVIRONMENT`; `API_SVC_BASE_URL`; `API_SVC_ADMIN_TOKEN`; a
   separate at-least-32-character `JWT_SECRET`; `DEBUG=false`; and a nonempty `ALLOWED_HOSTS`.
   Never give the migration owner to the API or the content-writer credential to the chat runtime.
4. Bootstrap the first OWNER only after a migration-owner read proves `admin.principals` is exactly
   empty. Verify one ACTIVE OWNER/binding/audit, create a second OWNER, remove the bootstrap setting,
   and prove restart. Do not use bootstrap as OWNER recovery.
5. For import, select an approved explicit checkout and an already ACTIVE+AUTHOR actor. Run dry-run,
   then apply under the Content advisory/read-only validation boundary. The apply transaction must
   recheck and lock ACTIVE+AUTHOR, persist modifier/audit with the import, and leave exact replay at
   one audit. Use that exact immutable revision author for the explicit revision-only Draft bridge.
6. Run disposable initial, Persona, chapter, and FREE_CHAT rehearsal scenarios. Quiesce the old writer
   and verify there is no inflight attempt before installing BO-only writer secrets or removing old
   routes/jobs/mounts.
7. In staging, execute canonical validation, complete typed evidence, independent review, exact-head
   promotion, publication verification, platform sync, runtime smoke, and audit/idempotency queries.
   Keep the platform character inactive until authoritative UID/slot projection, voice/media, and
   chat readiness all match. Activation remains a separate approved operator action.
8. Stop immediately for a non-`0004` head, any disposable-safety rejection/scenario failure, an old
   writer still running, duplicated writer secrets, importer/ledger drift, or ambiguous promotion
   successor. Retry an ordinary pre-side-effect validation dependency failure with the same key only
   after its exact claim release. For cancellation/process-death validation or sync claims, follow the
   bounded single-operator recovery procedure; do not invent a new key or mutate a release head blindly.

This Task 13 run intentionally does not prove managed RDS networking or PITR, deployed private-network
and user identity binding, secret rotation, real external-provider quality/latency, a real platform
activation, deployment rollback, or live canary behavior. Those require separate operator authority
and evidence. The shared trusted bearer still does not cryptographically bind `X-Admin-Actor-Id`; the
release boundary therefore requires the documented private trusted caller network.
