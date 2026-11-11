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
