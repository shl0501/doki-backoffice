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

## 테스트

```bash
uv run pytest   # aiosqlite in-memory, 실제 DB 불필요
```

## 주의

- api-svc 의 통화 클립 캐시는 TTL(60초)로 갱신된다 — 여기서 클립을 올리면
  api-svc 에 최대 60초 뒤 반영된다.
