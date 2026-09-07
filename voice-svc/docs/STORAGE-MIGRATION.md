# Backoffice DB/S3 이전

이 절차는 소스 PostgreSQL의 `runs`, `run_*`, `generation_*` 데이터와 Backoffice 소유 S3 객체(`runs/*`, `generation-jobs/*`)를 새 전용 인프라로 옮긴다. 제품 API(8787)가 소유하는 `audio_asset_id` 객체는 옮기지 않는다.

도구는 `backoffice/backend/commands/migrate-storage.mjs`(`pnpm.cmd storage:migrate`)다.

> **파일 저장 엔진은 폐지됐다.** 예전에는 `DATABASE_URL`·`S3_BUCKET`이 없으면 로컬 디스크에
> 런을 쌓는 파일 엔진으로 떨어졌다. 지금은 그 경로가 없고, 저장 설정이 없으면 백엔드가 아예
> 뜨지 않는다(`store/catalog.mjs`의 `assertStorageConfig`). 빈 카탈로그를 조용히 내주는 것보다
> 부팅 실패가 낫다는 판단이다. 로컬은 `docker compose up -d`로 Postgres·MinIO를 띄우고
> `APP_ENV=local`로 실행한다. 이 도구가 다루는 이전은 **DB→DB, S3→S3**다.

## 준비

1. 새 PostgreSQL과 S3 버킷을 만들고 새 저장소의 `pnpm db:apply`를 실행한다.
2. 소스와 대상 자격증명을 아래 접두 변수로 설정한다. 값은 로그나 셸 기록에 남기지 않는다.
3. **대상 DB의 이전 대상 테이블이 모두 비어 있어야 한다.** 하나라도 행이 있으면 실행을 거부한다.

필수 변수는 `SOURCE_DATABASE_URL`, `SOURCE_S3_BUCKET`, `TARGET_DATABASE_URL`, `TARGET_S3_BUCKET`이다. 각 S3 쪽은 필요에 따라 `_S3_ENDPOINT`, `_S3_REGION`, `_S3_ACCESS_KEY_ID`, `_S3_SECRET_ACCESS_KEY`, `_S3_FORCE_PATH_STYLE`을 추가한다.

소스와 대상의 `DATABASE_URL`이 같거나, 엔드포인트와 버킷이 모두 같으면 시작 전에 거부한다.

## 무엇을 옮기나

### 테이블 — run 계열만이 아니다

`migrate-storage.mjs`의 `TABLES` 상수가 대상 목록이고, 백오피스 API(8788)가 소유하는 **전 테이블**이 들어 있다.

```
runs · run_lines · run_blind_mappings · run_calls · run_outputs
run_evaluations · run_speaker_scores · run_prosody_segments
generation_jobs · generation_runners
voices · voice_baselines · voice_emotions · voice_emotion_models
voice_drafts · voice_draft_emotions · voice_publications
```

생성 잡 메일함(`generation_jobs`)과 러너 하트비트(`generation_runners`)도 포함된다 —
잡 이력과 스냅샷이 화면의 "지난 생성" 목록이라 빠지면 이전 후에 이력이 사라진다.
Voice 제작 원장(`voices`·`voice_*`, `docs/DB-SCHEMA.md` §8)도 포함된다 — 성우 UUID 와 후보·발행 이력의
정본이 이 DB 라 빠지면 제품 API 의 발행본이 가리키는 id 가 고아가 된다. 순서는 부모 → 자식이다.
복사는 부모 → 자식 순서(`TABLES` 배열 순서)로 돌아 FK를 만족한다.

> ⚠ **`TABLES`는 손으로 관리하는 목록이다.** `database/schema/`에 SQL 파일을 더해도 자동으로
> 따라오지 않는다. 빠지면 **오류 없이** 그 테이블만 조용히 남고, 검증 단계도 목록에 없는
> 테이블은 세지 않으므로 `ok: true`가 나온다. 새 테이블을 만들 때 이 배열을 함께 고친다.

### 객체 — 두 갈래로 센다

이전 대상 객체 목록은 두 출처를 합쳐 만든다(`objectManifest`).

1. **DB의 `object_key` 컬럼** — `run_calls`와 `run_outputs`에서 `object_key is not null`인 행을
   `union all`로 모은다. `bytes`가 함께 나오므로 크기 대조에 쓴다.
2. **S3의 `generation-jobs/` 접두 열거** — `ListObjectsV2`로 버킷을 직접 훑는다.

**잡 청취 자산(후보 오디오·검토 클립)은 DB 행이 없다.** 백오피스 API(8788)는 잡 자산을 S3에 넣기만 하고
키는 스냅샷 jsonb 안(`state.design.candidates[].object_key`,
`state.emotions.<축>.passed_clips[].object_key`)에 달린다. jsonb 안을 SQL로 파고들어 키를
긁는 대신 **버킷 접두로 세는 쪽**을 골랐다 — 키 규칙(`generation-jobs/<job-id>/<name>`)이
`pg-catalog.mjs`의 `saveGenerationJobAsset` 한 곳에서만 나오므로 접두 열거가 더 안정적이고,
스냅샷 구조가 바뀌어도 이전 도구를 고칠 필요가 없다.

그 결과 **객체 수가 DB 행 수와 일치하지 않는다.** dry-run이 보고하는 `objects`는
`run_calls`/`run_outputs` 행 수의 합이 아니라 거기에 접두 열거분을 더하고 같은 키를 하나로
합친 값이다. 같은 `object_key`에 서로 다른 크기가 기록돼 있으면 그 자리에서 중단한다.

### json/jsonb 컬럼은 문자열로 되돌려 싣는다

`pg` 드라이버는 `json`(OID 114)·`jsonb`(3802) 컬럼을 **이미 파싱된 JS 값**으로 돌려준다.
그 값을 그대로 INSERT 파라미터에 넣으면 드라이버가 JS 배열을 **Postgres 배열 리터럴**
`{…}`로 직렬화해 버려서, 받는 쪽 json 파싱이 실패한다. 배열이 든 jsonb 컬럼에서 바로 터진다
(예: `generation_runners.config_sets`).

그래서 복사 루프가 필드의 `dataTypeID`를 보고 json 계열 컬럼만 `JSON.stringify`로 되돌려
싣는다(`encodeColumn`). 나머지 타입은 손대지 않는다 — 문자열로 바꾸면 그쪽이 깨진다.

## 사전 점검

기본 실행은 쓰기 없는 dry-run이다.

```powershell
pnpm.cmd storage:migrate
```

출력의 테이블별 행 수와 객체 수를 기록한다. `objects`는 위 "객체 — 두 갈래로 센다"의 규칙으로
센 **중복 제거된 키 수**이지 DB 행 수의 합이 아니다.

## 전환

1. Voice Lab과 Backoffice API를 중지하고, 제품 API(8787)도 잠시 중지해 그쪽이 보내는
   `PUT /runs/:id/studio-session` 수집을 멈춘다.
2. `pnpm.cmd storage:migrate -- --execute`를 실행한다.
3. `pnpm.cmd storage:migrate -- --verify-only`로 테이블별 행 수, 객체 키와 크기를 다시 확인한다.
4. 새 Backoffice API를 전용 DB/S3 설정으로 시작하고 `/api/v1/health`, run 목록, 샘플 오디오를 확인한다.
5. server와 Voice Lab의 `RUN_CATALOG_SERVER`를 새 백오피스 API(8788) 주소로 설정한다.
6. server와 Voice Lab을 재시작한 뒤 새 Studio 세션 하나가 run으로 수집되는지 확인한다.

객체 복사는 재실행 가능하다. 같은 키와 크기의 대상 객체는 건너뛰며 다른 크기면 중단한다. DB 복사는 단일 트랜잭션이고 대상에 기존 run 데이터가 있으면 실행을 거부한다.

## 롤백

트래픽을 재개하기 전에 검증이 실패하면 새 서비스를 내리고 기존 Backoffice API와 기존 `RUN_CATALOG_SERVER` 설정을 복구한다. 새 인프라에 쓰기가 시작된 뒤에는 양쪽 데이터가 갈리므로 단순 롤백하지 말고 추가 이전 계획을 세운다.
