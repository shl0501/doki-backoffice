# Chat authoring release runbook

이 런북은 backoffice를 유일한 HTTP mutation control plane으로 전환한다. 운영 RDS, credential,
activation은 별도 승인 없이 건드리지 않는다.

현행 다언어 v2 pointer tree의 locale 추가는
[힌디어 콘텐츠 발행 런북](../../docs/runbooks/hindi-content-promotion.md)의 prepare →
authoring → review → promotion 순서를 따른다. 아래 git bootstrap import 단계는 기존 v1
pointer source를 가져오는 절차다.

## Backoffice 실행 계약

backoffice `chat-svc`는 asyncpg URL 두 개로 같은 database에 접속하되 application role은 분리한다.
아래 여덟 setting은 모든 운영 기동에 필요하다. `JWT_SECRET`은 trusted internal bearer이고
`API_SVC_ADMIN_TOKEN`은 platform Admin service credential이다. 서로 대체하지 않는다.

```bash
export ADMIN_DATABASE_URL='postgresql+asyncpg://rqc_admin:<password>@127.0.0.1:<port>/<database>'
export CONTENT_DATABASE_URL='postgresql+asyncpg://rqc_content:<password>@127.0.0.1:<port>/<database>'
export CONTENT_ENVIRONMENT=staging
export API_SVC_BASE_URL='http://127.0.0.1:8000'
export API_SVC_ADMIN_TOKEN='<platform-admin-service-token>'
export JWT_SECRET='<backoffice-trusted-bearer-at-least-32-characters>'
export DEBUG=false
export ALLOWED_HOSTS='chat-authoring.internal.example'
```

`DEBUG=false`가 운영 계약이며 nonempty `ALLOWED_HOSTS`가 `TrustedHostMiddleware`를 설치한다.
`DEBUG=true`는 명시적으로 격리된 일회용 local 개발에서만 허용한다.

### Schema owner 선행 조건

최종 owner head는 platform api-svc의 `058_file_store_service_prefix`와 chat-svc의
`0027_release_character_locale`다. backoffice는 chat schema consumer/writer이고 새 migration owner가
아니다. 운영자는 각 live schema head와 구 `0004_authoring_workspace`의 미배포 전제를 migration
직전에 확인한다. 전제가 다르면 renumber 기반 rollout을 중단한다. 이 로컬 검증은 live schema를
조회하거나 인증하지 않았다. 앞선 platform `057_drop_stage_opening_columns` downgrade는
opening column을 다시 만들지만 삭제된 값을
복구하지 못하므로 데이터 복구 절차가 아니다.

### 최초 OWNER 기동 순서

1. migration owner로 `alembic upgrade head`와 application-role grant를 먼저 적용하고 schema
   fence가 `0027_release_character_locale`인지 확인한다. application role에는 schema CREATE/ownership을
   주지 않는다.
2. migration owner의 read-only query로 `admin.principals`가 정확히 비었는지 확인한다. 비었을 때만
   첫 기동 process에 `export RQC_ADMIN_BOOTSTRAP_OWNER_ID='bootstrap-owner'`를 추가한다.
3. 같은 process에서 다음을 시작한다.

   ```bash
   uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8081
   ```

4. 정확히 한 ACTIVE `OWNER` principal, OWNER binding, `ROLE_GRANTED` audit를 확인한다. OWNER는
   AUTHOR 등 다른 role을 자동 포함하지 않으므로 필요한 비계층 role을 명시적으로 부여한다.
5. 두 번째 OWNER를 확보한 뒤 `unset RQC_ADMIN_BOOTSTRAP_OWNER_ID`하고 재배포한다. 기존
   `principal history`가 하나라도 있으면 bootstrap 값은 새 OWNER를 만들거나 사라진 ACTIVE
   OWNER role을 자동 복구하지 않는다. principal은 있으나 ACTIVE OWNER가 없으면 기동을 복구
   수단으로 쓰지 말고 중단하여 승인된 DB/PITR 또는 governance recovery를 수행한다.

설정 없이 빈 principal table로 기동하면 fail closed한다. 반대로 기존 principal이 있는 환경에
다른 bootstrap ID를 넣어 OWNER 교체 수단으로 사용하지 않는다.

## Cutover 순서

1. **migration** — 별도 migration owner로 Alembic upgrade.
2. **schema fence** — platform `058_file_store_service_prefix`, chat/backoffice
   `0027_release_character_locale`를 각 owner 경계에서 확인.
3. **git import dry-run** — 명시적 checkout, platform ID, ACTIVE+AUTHOR actor로 read-only Content 검증.
4. **git import apply** — 동일 입력으로 Admin project/workspace/initial revision/modifier/audit를
   atomic 생성; exact replay는 audit를 중복하지 않음.
5. **disposable PostgreSQL** — `rqc_test_*` local DB에서 initial, Persona-only, chapter-only,
   FREE_CHAT addition 네 시나리오.
6. **old mutation block** — old publisher를 quiesce하고 inflight attempt가 없음을 확인.
7. **writer secret** — backoffice에만 distinct `rqc_admin`/`rqc_content` 연결.
8. **smoke** — health/schema/role/workspace/Content head와 승인된 staging lifecycle 확인.
9. **old surface** — 성공 후 구 route/job/secret/mount 제거.

```bash
# OWNER가 import 전에 chosen actor를 ACTIVE로 확인하고 AUTHOR를 부여한다.
curl -fsS -X POST "$BACKOFFICE_ORIGIN/admin/v1/rbac/principals/migration-agent/roles" \
  -H "Authorization: Bearer $JWT_SECRET" \
  -H "X-Admin-Actor-Id: $OWNER_ACTOR" \
  -H 'Idempotency-Key: grant-import-author-1' -H 'Content-Type: application/json' \
  --data '{"role":"AUTHOR","reason":"legacy import revision owner"}'

uv run python -m scripts.import_git_authoring \
  --data-dir /approved/relationship-quest-chat/data \
  --platform-character-id 42 --actor migration-agent --dry-run
uv run python -m scripts.import_git_authoring \
  --data-dir /approved/relationship-quest-chat/data \
  --platform-character-id 42 --actor migration-agent --apply

RQC_TEST_DATABASE_URL="$RQC_TEST_DATABASE_URL" \
RQC_ALLOW_DESTRUCTIVE_TEST_DB=1 \
uv run pytest -m pg tests/test_release_rehearsal_pg.py -q

# import 결과의 revisionId를 같은 migration-agent가 명시적으로 Draft로 연결한다.
curl -fsS -X POST "$BACKOFFICE_ORIGIN/admin/v1/drafts" \
  -H "Authorization: Bearer $JWT_SECRET" \
  -H 'X-Admin-Actor-Id: migration-agent' \
  -H 'Idempotency-Key: bridge-imported-revision-1' -H 'Content-Type: application/json' \
  --data '{"authoringRevisionId":"revision-from-import-output"}'
```

Importer apply는 Content advisory lock 아래 `READ ONLY` 검증을 유지하며 Admin만 쓴다.
Admin transaction 안에서 chosen actor의 ACTIVE principal과 active AUTHOR binding을 잠그고 확인하며
project/revision과 `AUTHORING_IMPORT_APPLIED` audit를 함께 commit하고 Draft를 자동 생성/승인하지
않는다. exact replay는 두 번째 audit를 만들지 않는다. immutable revision의 `created_by`와 project
modifier는 `--actor` 그대로이므로 bridge에서도 반드시 같은 actor를 사용한다.
`CONTENT_ENVIRONMENT`는 promotion path와 같아야 한다. 두 DB URL은 같은 database의 exact
`rqc_admin`/`rqc_content` role이며 TLS allowlist는 `ssl=require|verify-ca|verify-full`이다.

## OWNER와 credential rotation

빈 principal table에서만 `RQC_ADMIN_BOOTSTRAP_OWNER_ID`로 최초 OWNER를 만든다. 두 번째 OWNER를
먼저 확보하고 마지막 OWNER 보호를 확인한 뒤 bootstrap 값/shared bearer를 rotation한다. OWNER는
다른 role을 포함하지 않고 asserted actor header는 bearer-bound identity가 아니다. migration owner는
API에, writer secret은 chat runtime에 주지 않는다.

## Recovery

외부 ledger timeout/503 같은 일반 validation dependency 실패는 side effect 전에 exact
`IN_PROGRESS` claim을 삭제하므로 같은 key로 안전하게 재시도한다. cancellation/process death는
여전히 `IDEMPOTENCY_IN_PROGRESS`, platform-sync death는 `PENDING`을 남길 수 있고 자동
lease/takeover는 없다. 이전 process/attempt가 죽었음을 먼저 확인한다. durable audit,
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
live DB를 덮어쓰지 않는다. 다음이면 즉시 중단한다: head가 `0027_release_character_locale`가 아님,
disposable safety 거부/시나리오 실패, old writer 미정지, writer secret 중복, importer drift,
promotion successor 모호성.
