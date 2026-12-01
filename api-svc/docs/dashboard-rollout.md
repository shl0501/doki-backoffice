# 운영 대시보드 배포 준비

## 현재 구현

- `/admin/dashboard`: 기존 관리자 JWT로 집계 API를 읽는 화면. 기본 범위는 2026-10-23 KST부터 현재까지.
- 자동 새로고침은 없다. 사용자가 조회를 누를 때만 DB 쿼리가 실행된다.
- `/api/v1/admin/dashboard/overview`: API DB의 가입, 통화, 메시지, 단계 정산, PAID 주문, 크레딧 내역, 앱 안 피드백 집계.
- 날짜별 흐름, 가입 후 행동, 지역 코드, 정산·크레딧 분포를 차트와 표로 표시한다. 라이트·다크 모드는 두 관리자 화면에서 공유한다.
- 지역 코드 분포는 `member.preferred_locale`에 명시된 지역 부분으로 계산한다. `en`처럼 언어만 저장된 값은 `미상`이며, 설치·거주 국가 통계로 해석하지 않는다. 실제 국가 통계는 Firebase/GA4의 country 차원 연동이 필요하다.
- `/api/v1/admin/dashboard/retention`: 가입일(KST) 코호트의 D1·D7·D30 잔존율, 일별 활동 회원, 종료일 기준 DAU·WAU·MAU. 활동은 그날 통화를 시작했거나(`video_chatting.started_at`) 사용자 채팅 메시지를 보낸 것(`chatting_history.sender_type = 'user'`)이다. 앱만 열고 아무것도 하지 않은 방문은 DB에 없어 빠진다. D*N*은 가입일 + N일이 KST로 다 지난 코호트만 분모에 넣는다.
- `/api/v1/admin/dashboard/usage`: 기간 안에 시작한 통화 수, 통화한 회원 수, 1인당 통화 수와 분포, 분 과금 통화(`billed_minutes`). 통화 길이는 재지 않는다. 통화 행은 화면을 나갔다 다시 들어와도 `/end`·`/abandon` 전까지 열려 있어(이어하기) `ended_at − started_at` 에 자리를 비운 시간이 섞인다.
- `/api/v1/admin/dashboard/content`: 캐릭터별 통화·클리어·분 과금·채팅 메시지(통화 중 발화 제외)·단계 정산, 캐릭터 × `mission_stage` 별 도전·클리어·멈춤 회원. 멈춤은 기간 안에서 그 회원의 마지막 도전 단계이고 클리어하지 못한 경우다.
- 외부 배포 이미지는 `uvicorn app.dashboard_main:app`으로 실행한다. 기존 `app.main:app`은 DB 뷰어·수정 API가 있으므로 공개 관리자 주소에 연결하지 않는다.
- 집계 쿼리는 별도 PostgreSQL 연결을 사용하고 서버 측에서 읽기 전용 트랜잭션 및 5초 문장 제한을 건다.
- `/admin/members`: 회원 ID 검색, 최근 회원 목록, 현재 지갑 잔액, 기간별 크레딧·결제·통화·API 대화 원문·단계 정산·앱 내 피드백 상세 조회. 각 목록은 50건씩 이어 읽는다.
- 대화 원문은 한 번에 20건을 표시한다. `chatting_room.member_id`와 기존 `ix_chatting_history_room_created` 인덱스를 사용해 해당 회원의 채팅방마다 최대 21건의 ID와 시각을 먼저 찾고, 최종 페이지에 들어가는 메시지만 원문을 가져온다. 다음 페이지는 `(created_at, id)` 커서로 읽으며 조회 결과는 서버 메모리에 2분간 보관한다.
- 문자 대화는 API DB `chatting_history`, 통화 대화는 chat DB `runtime.chapter_runs`와 `runtime.dialogue_turns`에서 회원별로 읽는다. 통화 세션은 20건, 턴은 30건씩 커서로 이어 읽으며 chat DB 연결은 별도 읽기 전용 계정·최대 2개 연결·3초 문장 제한을 사용한다.

## dev 배포에 필요한 작업

1. `infra` shared 스택에 `influencer/backoffice` ECR 저장소와 전용 GitHub 이미지 발행 역할을 적용한다. GitHub 저장소 ID는 `1341831044`다.
2. `infra` dev platform 스택을 적용한다. 새 `influencer-dev-backoffice` 서비스는 처음에 태스크 0개로 생성된다. 기존 ALB에 관리자 호스트 규칙 50·51을 추가하고, 다른 관리자 호스트 경로는 404로 막는다. DNS는 `dashboard_dns_enabled=false`가 기본값이라 아직 공개되지 않는다.
3. provisioning의 `provision-db --env dev --service api-svc`를 실행해 `dashboard_reader` 역할과 `backoffice` SSM 미러를 만든다. 그다음 `grant-dashboard-reader --env dev`를 실행해 7개 테이블의 집계에 필요한 열만 SELECT 허용한다. 적용 전 `--dry-run`으로 계획을 확인한다.
4. deployments 저장소의 GitHub Environment `dev`에 `DASHBOARD_ADMIN_PASSWORD`(12자 이상, 영문·숫자·`_ . ! -` 허용)와 별도의 `DASHBOARD_JWT_SECRET`(32자 이상 URL-safe)을 등록한다. 관리자는 대시보드 화면에서 비밀번호 하나로 로그인한다. 실패한 로그인은 접속 IP별로 15분에 5회까지 허용한다. 배포 job이 임시 `backoffice` env 프로필을 만들고 `DEBUG=false`, `ALLOWED_HOSTS=admin.internal.example.com`을 넣는다. DB 호스트·DB명·읽기 계정은 provisioning의 SSM 미러가 주입하므로 중복하지 않는다. 비밀 값은 Git이나 Terraform state에 적지 않는다.
5. `backoffice` 이미지 발행 CI와 `deployments` manifest로 배포한다. 배포 전 일회성 check 태스크가 보안 설정·DB 읽기 권한을 검사한다. 통과하면 새 서비스의 desired count만 1로 올린다. ARM64 이미지가 필요하다.
6. 대상그룹 정상 상태와 관리자 비밀번호 로그인을 확인한 뒤 `dashboard_dns_enabled=true`로 DNS를 붙인다.
7. 첫 조회에서 기존 CloudShell 가입 집계와 `/api/v1/admin/dashboard/overview?start=2026-10-23`의 수치를 대조한다. 결제는 현재 `payment.status = 'PAID'`이고 `approved_at`이 범위 안인 주문 기준이다.

## 통화 대화 연결 배포 순서

1. infra dev platform에 대시보드 태스크에서 chat DB로 향하는 SG 규칙을 적용한다.
2. provisioning `provision-db --env dev --service chat-svc --dry-run`을 확인한 뒤 적용한다. 새 `chat_dashboard_reader` 계정과 `backoffice` SSM 미러의 `_provisioned-chat` 표식이 생성된다. 기존 API DB 자격은 `_provisioned` 표식이 계속 소유한다.
3. `grant-dashboard-reader --env dev --service chat-svc --dry-run` 확인 뒤 적용해 runtime 스키마와 두 테이블의 필요한 열만 SELECT 허용한다.
4. 백오피스 이미지를 배포한다. 일회성 `dashboard_check`가 두 DB의 읽기 전용 연결과 열 권한을 확인하며, 실패하면 서비스 교체가 중단된다.

## 후속 데이터 연결

- Firebase/GA4 서비스 계정에 Analytics Data API 조회 권한을 주고, 시간별 `first_open`과 최근 30분 실시간 수치를 별도 집계로 표시한다. 두 수치의 갱신 지연을 분리한다.
- chat-svc의 정산 결과를 API DB `member_stage_settlement`과 대조한다.
- 운영(prod)은 dev 검증 뒤 같은 배포 경로와 관리자 도메인 정책으로 별도 적용한다. 두 환경의 수치를 합치지 않는다.

## User Activity

- `/admin/members?view=journeys`: 최근 활동한 익명 설치 목록, 유저 한 명의 시간순 화면·버튼·결과,
  버튼만 보기, 실패·취소·제한 보기. 기존 관리자 로그인과 테마를 사용한다.
- `/api/v1/admin/dashboard/journeys/status`, `/users`, `/timeline`: 기존 관리자 JWT가
  필요하다. 서비스 PostgreSQL 연결·쓰기·새 마이그레이션은 없다.
- 기록의 정본은 Firebase 프로젝트 `example-gcp-project`의 GA4 속성 `551192403`에서
  BigQuery로 내보낸 `analytics_551192403.events_YYYYMMDD`다. 집계 Data API로
  유저별 원본 경로를 복원하려고 하지 않는다.
- 원본 내보내기는 Android 앱만 서울 리전 일별 내보내기로 연결했다(2026-11-19). 앱 1.0.85 (86)는
  심사 중이며, 새 버튼 기록은 해당 버전 설치 이후에 수집된다. 내보내기 연결만으로
  과거에 수집하지 않은 버튼 기록이 생기지 않는다.
- 익명 `user_pseudo_id`는 회원 번호가 아니다. 회원별 기록의 `member.id`와 직접
  연결하지 않았다. 앱에서 별도 식별 연결을 넣기 전에는 이름이나 회원 번호로 찾을 수 없다.
- 조회 화면은 `events_*`의 숫자 날짜 접미사만 읽는다. `events_intraday_*`를
  포함하지 않아 일별·스트리밍 자료가 중복되지 않는다. 오늘 기록은 바로 보이지 않을 수 있다.

### Configuration

```dotenv
ANALYTICS_BIGQUERY_ENABLED=true
ANALYTICS_BIGQUERY_PROJECT=example-gcp-project
ANALYTICS_BIGQUERY_DATASET=analytics_551192403
# 내보내기를 만들 때 선택한 실제 위치와 일치시킨다.
ANALYTICS_BIGQUERY_LOCATION=asia-northeast3
ANALYTICS_BIGQUERY_MAX_BYTES=268435456
```

운영 인증은 실행 역할과 연결된 Workload Identity Federation을 사용한다.
로컬 개발은 Google Application Default Credentials를 사용할 수 있다. 키·토큰을 코드, 이미지, 브라우저 응답에 넣지 않는다. 기존 FCM 발송용
자격을 임의로 재사용하지 않는다.

데이터가 생성된 뒤 관리자 실행 주체에는 해당 데이터셋의
`roles/bigquery.dataViewer`와 쿼리를 실행하는 프로젝트의
`roles/bigquery.jobUser`만 부여한다. 운영자 계정의 로그인 권한을 바꾸거나
서비스 DB의 읽기 권한을 늘릴 필요가 없다.

### Limits and Validation

- 한 조회는 최대 7일, 최근 설치 50개, 타임라인 500개다. 잘렸을 때 화면에 표시하며,
  날짜를 좁혀 조회한다. 앱 패키지·Android·명시한 버전으로 제한한다.
- 최근 방문자 목록은 자동 `first_open`만 남긴 설치도 포함한다. 회원 DB 조인이나
  `analytics_schema=1` 필수 조건을 사용하지 않는다.
- 기본 구분 `no_signup`은 선택 기간에 가입·로그인 성공·회원 상태가 없고,
  `first_open` 또는 anonymous/guest 상태가 확인된 설치다. 과거 회원 여부나 영구 이탈을
  확정하지 않는다. 신규 가입(`sign_up`), 회원 이용, 정보 부족, 모든 방문자, 첫 실행이
  포함된 가입 미확인 방문을 별도로 조회할 수 있다. 구분 조건은 50명 제한 전에 적용한다.
- 목록은 도달 단계, 마지막 관측 행동, 최근 실패·취소·제한을 보여준다. 도달 단계는
  관측된 가장 뒤 단계이며 순차 퍼널 전환율이 아니다. 마지막 행동이 이탈 이유를 증명하지 않는다.
- `geo.country`는 IP 기반 접속 국가(국적 아님), `device.language`는 OS 언어,
  `app_language`는 앱 설정 언어다. 목록은 최신 비어 있지 않은 값, 타임라인은 각 이벤트의
  값을 보여준다. 미수집 값은 미확인으로 표시하며 언어로 국가를 추정하지 않는다.
  타임라인에는 허용한 행동 이벤트와 매개변수만 반환한다. 대화·이메일·프로필 입력값·
  결제 토큰·원본 `event_params` 전체를 반환하지 않는다.
- KST 시각으로 필터링하되 속성의 다른 시간대를 고려해 날짜 테이블은 앞뒤 하루를
  더 읽는다. 사용자 입력은 쿼리 매개변수로 전달하며 테이블 식별자는 검증한다.
- 쿼리마다 256 MiB의 청구 바이트 상한, 10초 결과 대기 및 서버 작업 제한을 둔다.
  결과 대기 시간이 지나면 취소를 요청한다. BigQuery의 취소는 최선형 동작이다.
- 프로세스당 동시 쿼리 최대 2개, 동일 조회 중복 실행 차단, 2분 메모리 캐시 최대
  64개, 자동 새로고침 없음. 기존 현황 화면의 강제 새로고침은 이 별도 캐시를 비우지 않는다.
- 미연결·첫 내보내기 대기·권한 부족·용량 제한을 구분해 안내한다. 미연결은 빈
  이용자 수로 오해하지 않도록 상태와 오류로 표시한다.

배포 전에는 관리자 화면과 API 테스트, 기존 dashboard 테스트를 실행한다. 실제
연결 후에는 테스트 설치의 버튼·로그인·실패·복귀 기록을 GA4와 이 타임라인에서
대조한다. BigQuery 데이터 생성과 읽기 권한 부여 전에는 실데이터 조회 검증이 불가능하다.

### Enablement Order

1. Firebase 프로젝트의 BigQuery 일별 내보내기를 연결한다. 대상은 같은 프로젝트의
   Android 앱이다. 위치는 내보내기 생성 전 확정하며 요금제 전환은 별도 결정한다.
2. 첫 `events_YYYYMMDD` 생성과 실제 데이터 위치를 확인한다. 무료 Sandbox는 제한이
   있으므로 운영 보존 기간·조회량을 확인한다.
3. 관리자 서버에 위 최소 읽기 권한을 가진 인증 주체를 연결한다. 새 데이터 접근
   권한 부여는 승인 후 진행한다.
4. 검증된 백오피스 소스를 기존 배포 경로로 반영하고 위 설정을 주입한다.
5. 관리자 로그인 후 실제 테스트 설치 ID로 한 흐름을 대조하고 기존 현황·회원 기록이
   정상인지 확인한다. 실패 시 `ANALYTICS_BIGQUERY_ENABLED=false`로 이 기능만 끈다.

Sources: [Firebase export](https://firebase.google.com/docs/projects/bigquery-export),
[GA4 schema](https://support.google.com/analytics/answer/7029846),
[BigQuery export setup](https://support.google.com/analytics/answer/9823238),
[Python client](https://docs.cloud.google.com/python/docs/reference/bigquery/latest/google.cloud.bigquery.client.Client).

### Deployed authentication wiring (2026-11-19)

- Canonical admin entry is `/admin/members?view=journeys`, using the existing ALB
  allowlist. `/admin/journeys` remains a local/direct-service alias.
- AWS account `000000000002`, ECS task role `influencer-dev-backoffice-task` is the
  only identity accepted by `doki-admin-analytics/aws-backoffice` in GCP project
  number `000000000000`. The provider checks both AWS account and exact assumed-role
  prefix. No Google service account keys are generated or copied.
- Service account `dashboard-analytics-reader@example-gcp-project.iam.gserviceaccount.com`
  has BigQuery Job User on that project and Data Viewer on only
  `analytics_551192403`. The workload identity binding is on that service account.
- `ANALYTICS_WORKLOAD_PROVIDER=projects/000000000000/locations/global/workloadIdentityPools/doki-admin-analytics/providers/aws-backoffice`
  and `ANALYTICS_SERVICE_ACCOUNT` select keyless authentication. Boto3 resolves and
  refreshes ECS task credentials; each exchange uses one frozen credential snapshot.
  Local development can still use ADC when both settings are absent.
- Deployments' dev Environment variable `DASHBOARD_ANALYTICS_ENABLED=true` injects
  the non-secret connection settings into the existing backoffice env profile.
  Set it to `false` and redeploy backoffice to disable just this reader.
- `dashboard_check` validates a bounded dataset metadata query before service
  replacement. This proves federation, job permission and dataset access even when
  the first daily event table has not arrived. It does not prove new app events have
  arrived; that requires the reviewed Android release to reach users.


### Signup drop-off aggregates

`/api/v1/admin/dashboard/journeys/funnel`은 선택 기간·버전에서 `first_open`이 관측된 설치를
중복 없이 집계한다. 해당 첫 실행 시각 이후부터 선택 기간 끝까지의 기록만 사용한다.
가입(`sign_up`)이 확인되면 신규 가입이며, 신규 가입 기록 없이 회원 이용·로그인 성공이
확인되면 회원 이용만 확인된 설치로 분리한다. 과거 가입 여부를 단정하지 않는다. 나머지는 가입 미확인이다. 관찰 기간 이후의 가입,
다른 버전으로 업데이트한 뒤의 가입, 내보내기에 아직 도착하지 않은 기록은 포함하지 않는다.

가입 미확인 설치는 가장 뒤에 관측된 단계(앱 실행 / 둘러보기·버튼 / 로그인 화면 /
인증·가입 시도) 중 하나로 분류한다. 상세 로그가 전혀 없으면 단계 추정 대신 `unknown`
(상세 기록 부족)에 둔다. 엄격한 순차 퍼널이나 실제 앱 종료 판정이 아닌 마지막 도달 단계다.
최종 가입에 성공한 설치의 과거 실패는 이탈 문제 집계에서 제외한다.

집계는 목록 50명 제한 전에 전체 모집단을 계산한다. 단계 클릭 시 `/users`의
`segment=new_no_signup&dropoff_stage=...`가 동일한 첫 실행 코호트·분류 SQL을 사용한다.
목록만 최근 50명으로 제한되며 초과 안내를 표시한다. 국가·앱 언어·기기 언어별 분석 대상과
가입률은 각 상위 20개를 표시하고, 원본 식별자는 집계 API에서 반환하지 않는다.

집계는 조회할 때 자동 계산하며 기존 2분 캐시·동시 실행·바이트 한도를 사용한다.
별도 주기 작업, 서비스 DB 적재, 실시간 스트리밍이나 유료 요금제 전환은 추가하지 않는다.

### 2026-11-20 guest counts and installation coverage

- The default query covers all Android versions (`app_version=all`) and the default list includes both `no_signup` and `unknown` (`segment=unconfirmed`). Unknown is not asserted to be a nonmember. Selecting a specific version remains supported; all-version queries group by installation before classification, including upgrades.
- `/coverage` counts all observed installations independently of the first-open cohort and the 50-row list. It separates signup, member usage, signup-unconfirmed, unknown, detailed-log coverage, and account-link coverage. Version counts can overlap across upgrades and should not be added as people.
- The DB guest metric is renamed to guest **account creation**. It counts rows created within the window that are currently guests, across DB clients/versions. Guest tokens are not persisted on Android and guest issuance creates a new row. These counts are not a count of unique installations.
- Android 1.0.86 (87) adds `account_link` and the numeric internal `backend_account_id` to Firebase events. It does not export credentials, email, phone number, or conversation text. It does not change Firebase installation identity, persist guest credentials, or add application DB log writes.
- `/users?account_id=...&segment=all` finds installations with that account reference in the selected date/version scope. The timeline preserves anonymous events before the account was issued and later account changes. A member detail link opens this lookup; timeline account links open existing member records.
- Old logs without the account reference cannot be retrospectively joined. An empty account lookup is shown as missing linkage, not proof of inactivity. Availability requires the updated app to be installed, events received, and daily export completed. `account_lookup_supported` describes capability; `member_identity_linked=false` means there is no universal historical identity join.
- Checked with 230 standard tests and 34 focused/synthetic tests. The synthetic BigQuery regression covers version upgrades, multiple guest accounts on one installation, signup recovery, unknown users, and an unmatched account without reading export tables.
