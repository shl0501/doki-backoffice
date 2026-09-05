# Chat authoring release runbook

이 런북은 backoffice를 유일한 HTTP mutation control plane으로 전환한다. 운영 RDS, credential,
activation은 별도 승인 없이 건드리지 않는다.

## Cutover 순서

1. **migration** — 별도 migration owner로 Alembic upgrade.
2. **schema fence** — chat/backoffice 모두 `0004_authoring_workspace` 확인.
3. **git import dry-run** — 명시적 checkout, platform ID, ACTIVE actor로 read-only Content 검증.
4. **git import apply** — 동일 입력으로 Admin project/workspace/initial revision만 atomic 생성.
5. **disposable PostgreSQL** — `rqc_test_*` local DB에서 initial, Persona-only, chapter-only,
   FREE_CHAT addition 네 시나리오.
6. **old mutation block** — old publisher를 quiesce하고 inflight attempt가 없음을 확인.
7. **writer secret** — backoffice에만 distinct `rqc_admin`/`rqc_content` 연결.
8. **smoke** — health/schema/role/workspace/Content head와 승인된 staging lifecycle 확인.
9. **old surface** — 성공 후 구 route/job/secret/mount 제거.

```bash
uv run python -m scripts.import_git_authoring \
  --data-dir /approved/relationship-quest-chat/data \
  --platform-character-id 42 --actor migration-agent --dry-run
uv run python -m scripts.import_git_authoring \
  --data-dir /approved/relationship-quest-chat/data \
  --platform-character-id 42 --actor migration-agent --apply

RQC_TEST_DATABASE_URL="$RQC_TEST_DATABASE_URL" \
RQC_ALLOW_DESTRUCTIVE_TEST_DB=1 \
uv run pytest -m pg tests/test_release_rehearsal_pg.py -q
```

Importer apply는 Content advisory lock 아래 `READ ONLY` 검증을 유지하며 Admin만 쓴다.
`CONTENT_ENVIRONMENT`는 promotion path와 같아야 한다. 두 DB URL은 같은 database의 exact
`rqc_admin`/`rqc_content` role이며 TLS allowlist는 `ssl=require|verify-ca|verify-full`이다.

## OWNER와 credential rotation

빈 principal table에서만 `RQC_ADMIN_BOOTSTRAP_OWNER_ID`로 최초 OWNER를 만든다. 두 번째 OWNER를
먼저 확보하고 마지막 OWNER 보호를 확인한 뒤 bootstrap 값/shared bearer를 rotation한다. OWNER는
다른 role을 포함하지 않고 asserted actor header는 bearer-bound identity가 아니다. migration owner는
API에, writer secret은 chat runtime에 주지 않는다.

## Recovery

validation process death는 `IDEMPOTENCY_IN_PROGRESS`, platform-sync death는 `PENDING`을 남길 수
있고 자동 lease/takeover는 없다. 이전 process/attempt가 죽었음을 먼저 확인한다. durable audit,
idempotency, revision/draft digest, Content HEAD/release, platform ledger/sync state를 read-only로
대조한 뒤 담당자 한 명만 bounded recovery한다. key를 무작정 바꾸거나 중복 live execution하지
않는다.

Promotion은 revision, approval/evidence/closure, planned manifest, expected head를 pin한다.
`POST /admin/v1/promotions/{id}/reconcile`은 expected head 그대로거나 matching successor가 하나인
경우만 안전하게 종결한다. 모호하면 중단한다. platform sync 실패는 Content rollback이 아니므로
같은 promotion의 sync만 새 key로 재시도한다. activation은 별도 operator action이다.

## Rollback

Content rollback은 `content_release_head` UPDATE나 과거 release/version 수정이 아니다. 현재
candidate selection 때문에 **이전 승인 revision**을 그대로 재발행할 수 있다고 가정하지 않는다.
이전 승인 내용을 workspace에 복원하고 현재 ledger/reference를 맞춘 **새 revision**을 만든다.
canonical validation/evidence/독립 review를 다시 거쳐 현재 head를 pin한 **새 release**로 promotion한다.

application rollback, Content rollback, DB PITR은 별도다. PITR은 새 격리 target에 복원해 검증하고
live DB를 덮어쓰지 않는다. 다음이면 즉시 중단한다: head가 `0004_authoring_workspace`가 아님,
disposable safety 거부/시나리오 실패, old writer 미정지, writer secret 중복, importer drift,
promotion successor 모호성.
