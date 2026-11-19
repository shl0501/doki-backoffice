# backoffice/api-svc

도키랩스 운영 백오피스. api-svc 에서 어드민(관리자) 기능을 떼어낸 별도 앱이다.

- **같은 DB를 쓰지만 스키마는 소유하지 않는다.** 마이그레이션(alembic)의 정본은
  api-svc 에 있고, 이 앱은 읽기·쓰기만 한다. `app/models/` 는 api-svc 의 사본이며,
  api-svc 쪽 스키마가 바뀌면 여기도 맞춰 복사해야 한다.
- **공유 라이브러리 없음.** DB 세션·S3 접속·서비스 코드는 의도적으로 중복 복사했다
  (완전히 별개의 앱으로 돌리는 게 목표).
- 어드민 JWT 는 이 앱이 발급하고 이 앱만 검증한다. `JWT_SECRET` 을 api-svc 와
  맞출 필요가 없다(별도 값 권장).

## 실행

```bash
uv sync
uv run uvicorn app.main:app --port 8001   # api-svc(8000)와 포트 충돌 방지
```

- 관리 화면: `http://localhost:8001/admin` (미디어·DB뷰어), `/admin/actions`, `/admin/photos`
- 운영 대시보드: `uv run uvicorn app.dashboard_main:app --port 8002` → `http://localhost:8002/admin/dashboard`. KST 날짜별 가입·통화·정산·결제·크레딧·앱 내 피드백을 조회 버튼을 누를 때만 집계한다. 기존 DB 뷰어·수정 경로는 이 앱에 등록되지 않는다.
- 관리 API: `/api/v1/admin/*` — `POST /api/v1/admin/login` (비밀번호는 `ADMIN_PASSWORD`)
- `GET /api/v1/admin/voices/{voice_id}/characters` — 음성 묶음의 어느 언어 행이든 그 Voice
  UUID 를 쓰는 캐릭터 목록(활성 여부 무관, id 순, `{"items": [{id, name, handle}]}`). 백오피스
  voice-svc 가 Voice retire 전에 사용처를 확인하는 용도. 인증은 다른 관리 API 와 같은 어드민 Bearer JWT.
- `/api/v1/admin/character-voices` — 캐릭터 음성 묶음(api-svc ADR-0025). 묶음은 언어별로
  voice-svc Voice UUID 를 한 벌 들고, 캐릭터는 `voiceId`(묶음 id)로 묶음 하나를 가리킨다.
  `GET`·`POST {name, languages: {ko: uuid}}`·`GET/PATCH/DELETE /{id}`·
  `PUT/DELETE /{id}/languages/{language} {voiceId}`. 캐릭터가 쓰는 묶음은 지울 수 없다(409).
  계정 콘텐츠 언어(`member.content_locale`)의 행이 없는 캐릭터는 제품에서 통화가 409 로 거절된다.

## 설정 (.env)

`app/config.py` 참고. 핵심: `ADMIN_PASSWORD`, `JWT_SECRET`, `POSTGRES_*`,
`AWS_*`/`CDN_BASE_URL`(S3), `CHAT_SVC_BASE_URL`(캐릭터 원장 저장 시 카탈로그 대조용).

대시보드는 `REPORTING_POSTGRES_USER`와 `REPORTING_POSTGRES_PASSWORD`를 별도 DB 연결에 사용한다.
운영 모드(`DEBUG=false`)에서는 두 값과 관리자 DB 계정과 다른 읽기 전용 역할이 없으면
대시보드 API가 503을 반환한다. 다른 관리자 기능은 계속 실행된다.
그 역할에는 API DB의 `member`, `user_credit`, `video_chatting`, `chatting_room`,
`chatting_history`, `member_stage_settlement`, `payment`, `credit_history`,
`member_feedback`의 집계와 회원별 상세 조회에 필요한 열만 `SELECT`로 부여한다.
로컬 개발 모드에서는 값이 없으면 기존 `POSTGRES_*` 연결을 사용한다.

이 화면은 API DB 집계와 회원별 크레딧·결제·통화·대화·정산·앱 내 피드백을 제공한다.
전체 현황 화면의 Firebase `first_open` 집계는 연결 전이며, 화면에도 이를 표시한다.

`/admin/members?view=journeys`는 Firebase/GA4의 일별 BigQuery 내보내기에서 익명 설치별
화면·버튼·결과를 시간순으로 읽는다. 기본값은 미연결이며 관리자 로그인은 기존과 같다.
운영 앱 버전과 최대 7일 범위를 지정해 최근 50명 또는 정확한 익명 설치 ID를 조회한다.
기본은 가입·회원 이용이 확인되지 않은 방문자이며, 첫 실행만 남긴 방문도 포함한다.
방문자 구분, 도달 단계, 마지막 행동·문제와 접속 국가(IP 추정)·앱 언어·기기 언어를 표시한다.
선택 기간에 기록된 상태이므로 과거 가입 여부와 실제 종료 이유를 단정하지 않는다.
조회 시 첫 실행 코호트의 가입률·가입 미확인 단계별 인원·국가/언어별 가입률을 전체 집계한다.
단계를 누르면 같은 모집단의 개별 방문자를 볼 수 있다. 집계에는 50명 목록 제한이 없다.
서비스 DB에 이벤트를 적재하거나 회원 번호와 임의로 연결하지 않는다.
설정·권한·조회 한도는 `docs/dashboard-rollout.md`의 User Activity 절을 참고한다.
`payment`는 현재 상태가 `PAID`인 주문을
`approved_at` 날짜로 집계한다. 취소액을 뺀 순매출이 아니다. `member_feedback`은
앱 안 피드백이며 스토어 리뷰가 아니다.

## 테스트

```bash
uv run pytest   # aiosqlite in-memory, 실제 DB 불필요
```

## 주의

- api-svc 의 통화 클립 캐시는 TTL(60초)로 갱신된다 — 여기서 클립을 올리면
  api-svc 에 최대 60초 뒤 반영된다.
