# 힌디어 콘텐츠 저작·검토·발행

2026-10-07 로컬 검증 기록이다. Backoffice `chat-svc`가 실제 제품 data tree의 힌디어
closure를 immutable authoring revision으로 저장하고, validation·evidence·독립 review를 거쳐
기존 ko/en/ja membership에 hi를 추가할 수 있도록 보완했다. 운영 발행과 언어 품질 승인은
이 기록과 별도다.

## 해결한 계약 차이

기존 canonical validator는 root `locale`을 알 수 없는 field로 거절했다. 현행 콘텐츠의
`character-persona-v6`, 비어 있는 `enabledLoopRefs`, frame의 `personaSectionsV6`도 기존
Backoffice 계약과 달랐다. 이제 원문 body와 digest를 유지하면서 해당 구조를 검증한다.
locale이 없으면 ko이며, ko/en/ja/hi/es만 허용한다(es는 2026-10-22 추가). Quest, Persona, definition, profile,
asset, bundle, generation profile의 nested prompt frame이 서로 다른 locale이면 실패한다.
publisher도 `VALIDATED` 상태만 믿지 않고 이 locale 일관성을 확인한다.

제품 migration `0025_release_chapter_locale`와 `0027_release_character_locale`에는 이미 locale
membership 축이 있다. Backoffice metadata와 startup fence를 제품의
`0027_release_character_locale`에 맞췄다. Backoffice가 새 migration owner가 되거나 기존
migration을 수정하지 않았다. character membership은 `(releaseId, characterUid, locale)`,
chapter membership은 `(releaseId, characterUid, chapterUid, locale)`로 복사·조회·추가·교체한다.
다른 언어의 version ID와 membership은 그대로 복사한다.

manifest는 현행 제품 compiler 계약을 따른다. chapter membership material에는 locale이
들어가고 character membership material에는 들어가지 않는다. payload hash와 revision을
언어 추가라는 이유만으로 다시 계산해 운영 자산을 덮어쓰는 절차는 없다.

## 저작 요청 준비

기존 `DocumentKey`와 API를 그대로 쓴다. workspace 하나는 한 언어의 전체 closure를 담으며,
승인된 과거 revision은 immutable snapshot으로 유지된다. 같은 프로젝트에서 언어를 바꿀 때는
전체 bundle을 `expectedWorkspaceVersion` CAS로 교체한다. 여러 언어 편집을 동시에 수행하려면
같은 workspace의 version 충돌을 먼저 해소해야 한다.

`scripts/prepare_locale_authoring.py`는 명시한 v2 pointer manifest에서
`characterUid + locale`에 해당하는 ACTIVE Quest 하나를 선택하고 모든 참조를 닫는다.
자산 종류별 revision namespace를 유지한다. DB나 네트워크에 연결하지 않고, 검증을 통과한
기존 PUT bundle 요청 body를 새 파일에만 쓴다. 원본 data tree는 바꾸지 않는다.

```bash
# chat-svc 디렉터리에서 실행한다. 경로와 workspace version은 실제 승인 입력으로 바꾼다.
uv run python scripts/prepare_locale_authoring.py \
  --data-dir /approved/relationship-quest-chat/data \
  --locale hi \
  --ledger-file /approved/authoritative-ledger.json \
  --workspace-version 7 \
  --output /approved/hindi-bundle-request.json
```

ledger 파일은 플랫폼의 실제 authoring-ledger 응답 또는 프로젝트 응답의 `ledgerSnapshot`을
쓴다. `tests/fixtures/hindi-closure`의 platform ID는 테스트용이므로 운영 입력으로 쓰지 않는다.
출력은 `PUT /admin/v1/authoring/projects/{id}/bundle`의 body다. AUTHOR가 최신 workspace
version을 조회한 뒤 PUT한다. CAS 실패 시 최신 bundle을 다시 읽어 변경을 조정한다.

기존 `import_git_authoring.py`의 전체 git bootstrap compiler는 v1 pointer와 기존 UID 유일성
전제를 가진다. 다언어 v2 tree 전체를 그 CLI의 `--apply`로 import하는 경로까지 확장한 것은
아니다. 힌디어는 위 prepare → 기존 authoring/review/promotion API 경로를 사용한다. 기존
import의 Content HEAD reader는 현행 locale projection을 같은 read-only transaction과
advisory lock 아래 검증하도록 공용 publisher projection을 재사용한다.

## Revision부터 promotion까지

1. 플랫폼 원장을 조회하고 기존 authoring project를 선택한다. 아직 project가 없으면
   `POST /admin/v1/authoring/projects`에 실제 `platformCharacterId`를 보내 생성한다.
2. 준비된 hi bundle을 전체 PUT한다. 이미 승인된 이전 revision이 있는 프로젝트는
   `POST /admin/v1/authoring/projects/{id}/revisions`에
   `{"changeType":"QUEST_REVISION","targetKey":"main"}`을 보낸다. locale 전환은 Persona와
   전체 chapter를 포함하는 scope로 계산된다. 승인 이력이 없는 초기 workspace는
   `{"changeType":"INITIAL_CHARACTER"}`으로 전체 snapshot을 만든다. 이 initial publish도
   기존 canonical UID의 아직 없는 hi membership을 추가할 수 있다.
3. revision을 만든 같은 AUTHOR가 `POST /admin/v1/drafts`에 `authoringRevisionId`와
   `releaseNotes`를 보낸다. `/drafts/{id}/validate`에는 최신 `expectedDraftVersion`을 보낸다.
4. 새 언어의 전체 Persona·Quest 변경은 실제 progression 전체를 순서대로 포함하는
   `FULL_JOURNEY` 두 건과 모든 실제 `FREE_CHAT_BACKGROUND` evidence를 요구한다. 서로 다른
   run ID와 실제로 다른 transcript body를 제출한다. 이 테스트에서는 각 캐릭터의 실제
   background 목록을 closure report에서 읽었다. `/submit`과 독립 REVIEWER의 `/approve`는
   최신 `draftVersion`을 pin한다. self-review는 허용하지 않는다.
5. `GET /admin/v1/content/head`의 최신 `releaseId`를 읽고, PROMOTER가
   `POST /admin/v1/environments/staging/promotions`에 `draftId`, 승인된 `draftVersion`,
   `expectedReleaseId`를 보낸다. production은 기존 `PRODUCTION_PUBLISHER` 역할과
   `sourceEnvironment`·`sourceReleaseId` 검증을 그대로 적용한다. reviewer와 publisher는
   서로 다른 actor다. 각 Draft/review/promotion mutation에는 `Idempotency-Key`가 필요하다.
6. promotion의 `PUBLISHED`와 `verifyStatus=PASSED`, HEAD, 새 hi membership 및 기존 ko/en/ja
   version ID 보존을 확인한다. head 충돌은 새 head와 계획을 확인한 뒤 처리한다. 플랫폼 sync와
   activation은 기존 절차의 별도 단계다.

project 생성·bundle PUT·revision 생성은 `Idempotency-Key`를 처리하지 않는다. 특히 revision
생성 응답을 잃었다면 조회/diff로 생성 여부부터 확인한다. 이미 발행한 revision, versioned
asset, release, HEAD를 수동으로 수정하지 않는다. rollback도 이전 내용을 복원한 새 revision의
validation·evidence·review·promotion으로 진행한다.

## 검증 결과

전용 로컬 컨테이너 `rqc-hi-test-20261007`의 별도 `rqc_test_*` DB만 사용했다. DB URL과
credential은 로그에 남기지 않았고, 생성한 검증 DB는 종료 후 제거했다. 부모 API 검증에 쓰는
컨테이너는 유지한다. 운영 migration, commit, push, deploy, 유료 model call은 수행하지 않았다.

이후 통합 검증을 마친 부모 작업에서 남은 `rqc_test_*` DB가 0개임을 확인하고 전용 컨테이너와
연결정보 파일을 제거했다.

| 검증 | 결과와 의미 |
| --- | --- |
| 전체 suite, 추가 타깃 실행 전 | `691 passed, 5 skipped`; 이전 `bo-full-pg.log`의 `6 failed, 83 passed, 3 skipped`는 과거 실패 기록이다 |
| 실제 hi authoring·review·promotion | 5개 캐릭터 전체 closure와 ko/en/ja 보존, immutable 이전 revision, idempotent promotion replay 확인 |
| locale publisher 회귀 | 새 locale 추가 및 mixed-locale 발행 거절을 포함해 7개 PG 테스트 통과 |
| 실제 제품 schema·publisher 연동 | 제품 Alembic head 0027로 만든 DB에 실제 제품 ko/en/ja release를 발행한 뒤 hi 5개 추가; 기존 membership ID 보존, 제품 verify drift 0, 전체 manifest 일치 |
| 실제 tree import/reply 타깃 | 실제 data 경로를 지정한 opt-in 2개를 포함해 12개 통과 |
| 위 schema·locale·import 타깃 합계 | `20 passed`; 추가 실행에서 skip 없음 |
| startup fence | 실제 migration과 rqc_admin/rqc_content role 분리 구성에서 `2 passed` |
| seed manifest 회귀·release rehearsal·locale authoring·문서 타깃 | `29 passed`; seed HEAD 검증도 통과 |
| 기존 9단계 acceptance 타깃 | 환경을 구성해 실행했으나 runtime materialization에서 1개 실패; 아래 원본 main 비교로 기존 fixture 문제 확인 |
| 최종 Ruff·diff 검사 | 변경 Python 파일 22개 Ruff check와 `chat-svc` 전체 Ruff check 통과; diff whitespace 검사 통과 |

실제 데이터는 5개 캐릭터, hi chapter 20개, `*-hi-*.json` 자산 101개다. fixture는 source body의
root locale을 보존한다. 실제 data tree의 20개 ko/en/ja/hi Quest와 80개 chapter를 제품 compiler와
독립 대조해 character/chapter/generation payload hash와 전체 manifest 일치를 확인했다.
locale PG 단위 fixture의 ko/en/ja는 DB 보존 회귀를 위한 합성 baseline이며, 실제 제품 release
보존 증명은 별도의 제품 migration·publisher 연동 테스트가 담당한다.

red 단계에서 실제 hi root locale 거절, 기존 UID에 hi를 추가할 때 충돌, 전체 언어 전환 scope,
FULL_JOURNEY evidence 누락 허용, mixed-locale publisher 입력 허용을 각각 확인한 뒤 수정했다.
golden을 구현 출력으로 덮어쓴 방식이 아니라 DB storage projection과 제품 compiler를 독립
기대값으로 사용했다. 기존 test-only importer manifest 기대값도 chapter membership의 ko 추가로
달라진 것이며, 운영 release나 versioned asset은 recompute하지 않았다.

기존 rehearsal/acceptance seed에도 chapter membership material의 `ko`가 빠져 있었다. seed HEAD
검증을 추가해 `STORED_MANIFEST_MISMATCH`를 먼저 재현하고 테스트 fixture의 명시적 material만
수정했다. 이 회귀와 acceptance의 최종 결과는 아래 추가 기록에 기재한다.

acceptance runner의 migration·role grants·실제 process 준비 단계를 기존 전용 컨테이너의 새 DB에
적용했다. 실행 파일 자체는 별도 컨테이너를 만드는 구조라 이 검증에서는 그 준비 단계와 동일한
환경으로 기존 acceptance test를 호출했다. 제품 API probe에는 `DEBUG=true`와 합성 JWT 설정을
명시했다. initial authoring, validation, evidence, review, promotion, verify, platform sync는
진행했고, `/v1/runs`의 materialization에서 `CONTENT_RELEASE_INVALID`가 발생했다.

원인은 기존 합성 fixture의 `assessment.responseSchemaVersion=assessment-response-v1`과
`compilerOptions.assessorVocabulary=v3` 조합이다. 현행 제품 parser는 이 조합에
`turn-assessment-v1`을 요구한다. 원본 main의 publisher와 이번 publisher로 같은 acceptance
문서를 각각 compile했을 때 character, 모든 chapter, generation payload hash가 모두 일치했다.
같은 payload를 제품 parser에 넣어 위 `SplitPromptBundleError`를 독립 재현했다. 따라서 이 실패는
locale 변경으로 발생한 payload 회귀가 아니다. 요청된 범위에 따라 기존 fixture/parser 계약
정비로 확장하지 않았고, acceptance 전체 통과라고 보고하지 않는다. 실제 제품 Hindi 자산은
이 합성 fixture가 아닌 별도 actual closure 경로에서 검증했다.

검증 로그는 작업 루트의 `bo-all-tests.log`, `bo-targeted-contract.log`,
`bo-startup-targeted.log`, `bo-freeze-targeted.log`, `bo-acceptance-targeted.log`,
`bo-acceptance-baseline.log`, `bo-seed-red.log`, `bo-ruff-final.log`다. 과거 실패 로그를 성공 로그로
덮어쓰지 않았다. 전체 suite는 요청에 따라 반복하지 않았으므로 `691 passed, 5 skipped`는
추가 타깃 이전의 전체 결과로 남긴다.

원래 skip 5개는 데이터베이스 안전 guard의 거절이 아니라 설정되지 않은 별도 환경의 결과였다.
acceptance 1개는 `RQC_ACCEPTANCE_*` process harness, startup 2개는 같은 disposable DB의
`RQC_ADMIN_DATABASE_URL`/`RQC_CONTENT_DATABASE_URL`과 실제 migration·role grants, source tree 2개는
`RQC_CHAT_AUTHORING_TEST_DATA_DIR`가 필요했다. acceptance와 startup은 서로 다른 새 DB로
격리해야 한다. startup의 OWNER를 acceptance DB에 남기면 acceptance OWNER 인증이 실패한다.

이전 Ruff 19개 오류는 추가한 `test_localized_authoring.py`와 `test_localized_publisher_pg.py`의
중간 편집본 줄 길이·import 정렬 문제였다. 수정 후 `chat-svc` 전체 Ruff check는 통과했다.
전체 format check에서 보이는 기존 파일의 formatting 차이는 기능 변경에 섞지 않았다.

## 변경 경로와 운영에 남은 절차

주요 구현은 `chat-svc/app/services/canonical_content.py`, `validation.py`, `revisions.py`,
`chat-svc/app/db/schema.py`, `publisher.py`, `chat-svc/scripts/import_git_authoring.py`,
`prepare_locale_authoring.py`다. fence 설정은 `app/config.py`, `.env.example`, `docker-compose.yml`에
반영했다. 회귀 증거는 `tests/test_localized_authoring.py`, `test_localized_publisher_pg.py`,
`test_localized_runtime_schema_pg.py`, 실제 closure fixture 및 관련 importer/schema/deployment
tests에 있다. 기존 Hindi prose 테스트도 보존했다.

운영자는 실제 chat DB head가 0027인지 확인하고 필요하다면 기존 제품 migration·role grants를
먼저 적용한 뒤 Backoffice를 배포한다. 실제 원장으로 요청을 다시 준비하고 힌디어 evidence와
독립 review를 거쳐 staging, production 순서로 promotion한다. 자연스러운 힌디어, 관계 표현,
문화 맥락 품질은 eval-svc와 사람이 실제 evidence로 승인해야 한다. 여기서 사용한 deterministic
synthetic evidence는 승인·발행 계약 검증용이며 언어 품질 승인이 아니다. Voice 발행과 API/native
통합 및 캐릭터 언어 매핑은 해당 작업의 통합 보고서에서 별도로 확인한다.
