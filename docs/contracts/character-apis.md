# 캐릭터 API 계약

백오피스 프론트(`character-new.html` · `character-chat.html`)가 붙는 정본이다. 계획서 초안의 `/drafts` prefix 등은 구현과 다르다 — **구현이 진실**이다.

온보딩 순서의 정본은 [AI 에이전트 캐릭터 온보딩](../runbooks/character-onboarding.md)이다.
api-server 세부 계약은 [api-server `docs/character-onboarding.md`](../../../api-server/docs/character-onboarding.md),
로컬 chat admin 기동은 [relationship-quest-chat `docs/runbooks/local-admin-api.md`](../../../relationship-quest-chat/docs/runbooks/local-admin-api.md)를 본다.

상대 링크(`../../../api-server/...`, `../../../relationship-quest-chat/...`)는 형제 저장소가 같은 부모 디렉터리에 체크아웃돼 있다는 전제다.

---

## 1. 개요

캐릭터는 두 저장소가 나눈다. FK는 두지 않는다.

| 소유자 | 소유물 | 키 |
|---|---|---|
| platform (`character`·`character_chapter`) | 원장: 캐릭터·챕터 정체성, 프로필·voice·미디어 | UUID·숫자 `id` |
| chat admin | 페르소나·챕터·퀘스트 v4·관계 프로필 | UUID 사본·슬러그 |

`characterUid`와 `chapterUid`는 원장과 발행 콘텐츠의 대응을 검증한다.
`chatCharacterId`는 라우팅 별칭이며 `null`이면 위임하지 않고 로컬 LLM으로 폴백한다.
chat은 backend2 숫자 id를 모르고, platform은 프롬프트 본문을 모른다.

제안서 [D1](../../frontend/BACKOFFICE-PLATFORM-PROPOSAL.md): 프론트가 두 백엔드를 **직접** 부른다. BFF 없음.

브라우저 직접 호출 한계: chat admin-api(`:8081`)는 사설 컨트롤 플레인이라 CORS가 없다. 다른 origin의 프론트는 `X-RQC-Admin-Token` / `X-Actor-Id` / `Idempotency-Key` preflight에서 막힌다. backend2도 `cors_origins` 설정 전에는 CORS가 off이므로, 로컬 개발은 same-origin 프록시(예: 프론트 dev server proxy)를 쓰거나 명시적 로컬 CORS 결정이 필요하다.

| 서비스 | 로컬 origin | 인증 (현재) |
|---|---|---|
| platform admin | `http://localhost:8000/api/v1/admin` | `Authorization: Bearer` — `POST /login`으로 획득 |
| chat admin-api | `http://localhost:8081` | `X-RQC-Admin-Token` + `X-Actor-Id` (로컬: `local-admin-token` / `local-owner`) |

슬러그 실존 검증은 **chat admin-api(8081)가 아니라** 런타임 chat-svc 카탈로그 `GET /v1/characters/{slug}`(보통 :8010)다. 원장에 슬러그를 넣기 전에 콘텐츠가 발행돼 있어야 한다.

---

## 2. platform: 캐릭터 원장

Base: `http://localhost:8000/api/v1/admin`
코드: `backend2/app/api/routes/admin.py`, `backend2/app/api/schemas/admin.py` (브랜치 `codex/admin-character-crud`).

이 절은 원장 CRUD만 다룬다. 기존 `/characters/{id}/media|clips|photos|...` 는 공존하나 이 계약 밖이다.

### 인증

`POST /api/v1/admin/login`은 인증 없이 연다. 나머지 원장 라우트는 `require_admin`이다.

요청:

```http
POST /api/v1/admin/login HTTP/1.1
Host: localhost:8000
Content-Type: application/json

{
  "password": "<ADMIN_PASSWORD>"
}
```

200:

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer"
}
```

이후 `Authorization: Bearer <access_token>`. 토큰 `type=admin`, HS256, 기본 만료 12시간(`admin_token_expire_minutes=720`).

401:

| 상황 | `detail` |
|---|---|
| 비밀번호 불일치 | `비밀번호가 올바르지 않습니다.` |
| 헤더 없음 | `관리자 인증이 필요합니다.` |
| 토큰 손상·만료·type 불일치 | `Authentication failed` |

```json
{
  "detail": "비밀번호가 올바르지 않습니다."
}
```

### 원장 필드

요청은 camelCase alias를 정본으로 쓴다(`populate_by_name=True`라 snake_case도 받지만 프론트는 camelCase). UID는 응답 전용이다.

| 필드 | 생성 | 수정 | 응답 | 메모 |
|---|---|---|---|---|
| `id` | — | path | int | DB PK |
| `characterUid` | — | — | UUID string | 원장이 발급하는 읽기 전용 정체성 |
| `chapterSlots` | — | — | `{number, chapterUid, chapterSlug, mode, entryStage}` 4개 | 원장이 발급하는 읽기 전용 슬롯. 1~3은 `CHAPTER`, 4는 `FREE_CHAT` |
| `name` | 필수 | 생략 가능 | string 또는 null | |
| `handle` | 필수 | 생략 가능 | string 또는 null | unique |
| `gender` `age` `job` `description` `hobby` `likes` `tmi` | 생략 가능 | 생략 가능 | string 또는 null | |
| `chatCharacterId` | 생략 → `null` | 생략=유지, `null`=해제 | string 또는 null | 슬러그. 채우면 발행 검증 |
| `voiceId` | 생략 시 placeholder Voice 생성 | 생략=유지 | int (NOT NULL) | 잘못된 FK는 409 |
| `isActive` | 생략 → `false` | 생략=유지, `null`=422 | bool (NOT NULL) | 공개 노출 여부. 활성으로 끝나는 요청만 슬러그를 검증한다 |

`height`는 Character 모델·ledger에 있으나 **이 API 스키마에 없다**. 읽고 쓸 수 없다. [^1]

단건 응답 예:

```json
{
  "id": 12,
  "characterUid": "11111111-1111-4111-8111-111111111111",
  "name": "한서윤",
  "handle": "han-seoyun",
  "gender": "female",
  "age": "24",
  "job": "디자이너",
  "description": "차분한 말투",
  "hobby": "사진",
  "likes": "커피",
  "tmi": null,
  "chatCharacterId": null,
  "voiceId": 4,
  "isActive": false,
  "chapterSlots": [
    {"number": 1, "chapterUid": "21111111-1111-4111-8111-111111111111", "chapterSlug": null, "mode": "CHAPTER", "entryStage": "STRANGER"},
    {"number": 2, "chapterUid": "31111111-1111-4111-8111-111111111111", "chapterSlug": null, "mode": "CHAPTER", "entryStage": "ACQUAINTANCE"},
    {"number": 3, "chapterUid": "41111111-1111-4111-8111-111111111111", "chapterSlug": null, "mode": "CHAPTER", "entryStage": "FLIRTING"},
    {"number": 4, "chapterUid": "51111111-1111-4111-8111-111111111111", "chapterSlug": null, "mode": "FREE_CHAT", "entryStage": "DATING"}
  ]
}
```

`voiceId` 생략 생성 시 Voice.description 은 `"{handle} default voice"` (예: `han-seoyun default voice`).

### `GET /characters`

원장 목록. 공개 API와 달리 매핑 상태(`chatCharacterId`)를 노출한다. 페이지네이션 없음.

```http
GET /api/v1/admin/characters HTTP/1.1
Host: localhost:8000
Authorization: Bearer <access_token>
```

200:

```json
{
  "items": [
    {
      "id": 12,
      "characterUid": "11111111-1111-4111-8111-111111111111",
      "name": "한서윤",
      "handle": "han-seoyun",
      "gender": "female",
      "age": "24",
      "job": "디자이너",
      "description": "차분한 말투",
      "hobby": "사진",
      "likes": "커피",
      "tmi": null,
      "chatCharacterId": "han-seoyun",
      "voiceId": 4,
      "isActive": true,
      "chapterSlots": [
        {"number": 1, "chapterUid": "21111111-1111-4111-8111-111111111111", "chapterSlug": "han-seoyun-first-meeting", "mode": "CHAPTER", "entryStage": "STRANGER"},
        {"number": 2, "chapterUid": "31111111-1111-4111-8111-111111111111", "chapterSlug": "han-seoyun-getting-closer", "mode": "CHAPTER", "entryStage": "ACQUAINTANCE"},
        {"number": 3, "chapterUid": "41111111-1111-4111-8111-111111111111", "chapterSlug": "han-seoyun-flirting", "mode": "CHAPTER", "entryStage": "FLIRTING"},
        {"number": 4, "chapterUid": "51111111-1111-4111-8111-111111111111", "chapterSlug": "han-seoyun-video-call", "mode": "FREE_CHAT", "entryStage": "DATING"}
      ]
    }
  ]
}
```

빈 목록은 `{"items": []}`.

Admin 목록은 비활성 행도 그대로 포함한다. 공개 API `GET /api/v1/characters`는 활성 행만 돌려주므로, 백오피스가 보는 목록과 사용자가 보는 목록은 서로 다를 수 있다.

### `POST /characters` — 201

```http
POST /api/v1/admin/characters HTTP/1.1
Host: localhost:8000
Authorization: Bearer <access_token>
Content-Type: application/json

{
  "name": "한서윤",
  "handle": "han-seoyun",
  "gender": "female",
  "age": "24",
  "job": "디자이너",
  "description": "차분한 말투",
  "hobby": "사진",
  "likes": "커피",
  "isActive": false
}
```

201 본문은 단건 응답과 같고 `isActive`를 포함한다. 위 예는 매핑 없이 비활성 원장만 만든다(온보딩 권장 순서). `isActive`를 생략해도 기본값이 `false`이므로 결과는 같다.

구현상 `POST`에 `isActive: true`를 실을 수도 있으며, 그 경우에도 `PATCH`와 동일한 chat-svc 검증을 통과해야 201이 된다. 다만 운영 절차로는 콘텐츠 발행 전에 활성 행을 만들지 않도록 생성 요청에 `isActive: true`를 넣지 않는다.

### `PATCH /characters/{character_id}`

보낸 필드만 바꾼다(`model_fields_set`). 생략은 유지, `chatCharacterId: null` 은 매핑 해제.

`voiceId`는 스키마상 `null`이 허용되지만 DB가 NOT NULL이라 409로 끝난다. voiceId는 null로 지울 수 없다. 유지하려면 필드를 생략하라.

`isActive`도 `null`을 받지 않는다. 스키마는 `null`을 통과시키지만 라우트가 422로 막는다. 값을 바꾸지 않으려면 필드를 생략한다.

```http
PATCH /api/v1/admin/characters/12 HTTP/1.1
Host: localhost:8000
Authorization: Bearer <access_token>
Content-Type: application/json

{
  "chatCharacterId": "park-sera",
  "isActive": true
}
```

200: 단건 응답(`chatCharacterId`가 `"park-sera"`, `isActive`가 `true`인 상태).

PDF 정본 다섯 캐릭터의 슬러그는 `lee-seoyeon`, `lee-haeun`, `han-somin`, `park-sera`, `seo-jian`이며 각 캐릭터의 `handle`과 같은 값이다. 활성화 본문은 위 예에서 슬러그만 바꾸면 된다. 숫자 ID는 환경마다 다르므로 `GET /characters`에서 handle로 찾아 사용한다.

### 슬러그 검증과 활성화 (POST/PATCH)

검증이 걸리는 기준은 슬러그를 채우는지가 아니라 **요청이 끝난 뒤에 행이 활성인지**다. 비활성 행에 슬러그만 넣어 두는 요청은 검증하지 않고, 활성화 경로만 검증한다.

| 요청 | 검증 여부 |
|---|---|
| `POST`, `isActive` 생략 또는 `false` | 슬러그를 함께 보내도 검증하지 않는다 |
| `POST`, `isActive: true` | 검증한다 |
| `PATCH`, 최종 상태가 비활성 | 검증하지 않는다 |
| `PATCH`, 활성 행의 일반 프로필 필드만 수정 | 검증하지 않는다 |
| `PATCH`, `isActive: true`를 명시 | 검증한다 |
| `PATCH`, 활성 행의 슬러그를 다른 값으로 변경 | 검증한다 |

검증 절차는 다음과 같다.

1. 최종 상태가 활성인데 슬러그가 비어 있으면 chat-svc를 호출하기 전에 422로 거부한다. 활성 행의 슬러그를 `null`로 지우려는 요청도 여기에 걸리므로, 활성 상태와 슬러그 부재가 동시에 성립하는 조합은 만들어지지 않는다.
2. backend2가 런타임 chat-svc `GET {chat_svc_base_url}/v1/characters/{slug}` 를 호출한다. 헤더는 `X-User-Id: admin-slug-check`와 `X-RQC-Internal-Token`이다.
3. **200만 통과**한다. 404는 미발행이므로 422다.
4. 검증이 불가능한 경우에는 저장을 막는다(fail-closed). `chat_svc_base_url` 미설정, 네트워크·타임아웃 예외, 200과 404가 아닌 응답(5xx 포함)은 모두 503으로 거부한다. 이전 계약 문서는 이 상황에서 검증을 생략하고 저장한다고 기술했으나, 현재 구현은 활성화 경로에서 검증을 생략하지 않는다.

422와 503 모두 예외가 커밋 이전에 발생하므로 변경이 저장되지 않고 행은 기존 상태 그대로 남는다. 따라서 절반만 완성된 캐릭터가 공개되지 않는다.

카탈로그의 `characterUid`나 `chapterUid`가 누락됐거나 형식이 잘못됐거나 원장과
다르면 422 `uid_mismatch`로 거부한다. 챕터 수가 원장의 전체 슬롯 수와 달라도 같은 오류
계열이며, 동기화는 슬롯을 만들거나 지우지 않는다.

재시도할 때는 `POST`를 다시 보내지 않는다. `GET /characters`로 같은 handle의 기존 행을 찾은 뒤 그 행에 `PATCH`를 보낸다. `POST`를 반복하면 handle 유일 제약에 걸려 409가 나거나 고아 행이 남는다.

422 (미발행):

```json
{
  "detail": "chat-svc에 발행되지 않은 슬러그입니다: han-seoyun"
}
```

422 (슬러그 없이 활성화):

```json
{
  "detail": "활성화하려면 chatCharacterId가 필요합니다."
}
```

503 (카탈로그 검증 불가):

```json
{
  "detail": "chat-svc 슬러그를 검증할 수 없습니다."
}
```

### `POST /characters/{character_id}/chapters/sync`

비활성 행에도 호출할 수 있다. 원장의 `characterUid`로 런타임 카탈로그를 읽고 UID를
대조한 뒤, 전체 슬롯의 콘텐츠 열을 한 트랜잭션에서 갱신한다. 1~3번은 고정 stage의
`CHAPTER`와 양의 `turnLimit`, 4번 이후는 연속된 `FREE_CHAT`·`DATING`·`turnLimit: null`이어야
한다. 성공 응답에는 `synced: 4`(추가 FREE_CHAT이 있으면 전체 행 수)와 각 슬롯의
`number`·`chapterUid`·`chapterSlug`·`mode`·`entryStage`·동기화된 콘텐츠가 포함된다.
예를 들어 4번 행은 다음과 같다.

```json
{
  "number": 4,
  "chapterUid": "51111111-1111-4111-8111-111111111111",
  "chapterSlug": "han-seoyun-video-call",
  "title": "영상통화",
  "goal": "자유롭게 통화한다",
  "turnLimit": null,
  "mode": "FREE_CHAT",
  "entryStage": "DATING"
}
```

활성화는 정확히 세 개의 `CHAPTER`와 하나 이상의 연속된 `FREE_CHAT`이 모두 동기화되어
`chatReady: true`일 때만 커밋된다. UID 오류와 챕터 수 불일치는 422,
미발행 슬러그는 422, 카탈로그 조회 불가는 503이다.

### 비활성 행의 가시성

`isActive: false`인 행은 공개 목록·검색·탐색·프로필·팔로우 목록·신규 대화 진입점 어디에도 나타나지 않는다. 공개 프로필을 숫자 ID로 직접 조회해도 404다. 반면 Admin 목록·생성·수정은 비활성 행을 그대로 다루므로, 백오피스는 초안 상태의 캐릭터를 계속 편집하고 활성화할 수 있다.

### 에러 (원장)

공통 FastAPI 형태 `{"detail": ...}`.

| 코드 | 언제 | 본문 |
|---|---|---|
| 401 | 인증 실패 | 위 인증 절 |
| 404 | PATCH 대상 id 없음 | `{"detail": "캐릭터를 찾을 수 없습니다."}` |
| 409 | `IntegrityError` (handle/슬러그 unique **또는** voiceId FK) | `{"detail": "고유값 충돌 또는 참조 무결성 위반(handle/슬러그 중복 또는 잘못된 voiceId)"}` |
| 422 | 미발행 슬러그 | 위 문자열 `detail` |
| 422 | 슬러그 없이 활성화, 또는 `isActive: null` | 위 문자열 `detail` |
| 503 | 카탈로그 검증 불가 | 위 문자열 `detail` |
| 422 | Pydantic 필수값 누락 등 | FastAPI 기본 배열 `detail` [^2] |

GET은 없는 id를 받지 않는다(목록만). 삭제 API 없음.

---

## 3. chat: 콘텐츠 저작

Base: `http://localhost:8081`
Prefix: **`/admin/v1`** — `/drafts` 는 404. 코드 정본 `admin_app.py` `APIRouter(prefix="/admin/v1")`.
로컬 기동·스모크: runbook. Python은 Task B가 수정하지 않았다.

### 인증·헤더

모든 `/admin/v1/*` 에 필수:

| Header | 규칙 |
|---|---|
| `X-RQC-Admin-Token` | `RQC_ADMIN_AUTH_TOKEN`과 비교. 로컬 `local-admin-token` |
| `X-Actor-Id` | ACTIVE principal. 로컬 bootstrap owner는 `local-owner` |

mutation(GET 제외)은 **`Idempotency-Key` 필수** (trim 후 1–200자). 없으면 422 `ADMIN_INPUT_INVALID`. 같은 키·같은 body는 replay, 같은 키·다른 body는 409 `IDEMPOTENCY_KEY_REUSED`.

`X-Request-Id`는 선택(1–200자). 없으면 서버가 만든다. 역할 헤더/쿼리로 권한을 주장할 수 없다.

JSON은 camelCase. unknown/snake_case 필드는 422(`extra=forbid`). 에러 봉투:

```json
{
  "error": {
    "code": "ADMIN_AUTHENTICATION_FAILED",
    "message": "admin authentication failed"
  }
}
```

`metadata`는 코드가 허용한 키만 붙는다.

| 코드 | HTTP | message |
|---|---|---|
| `ADMIN_AUTHENTICATION_FAILED` | 401 | admin authentication failed |
| `ADMIN_FORBIDDEN` | 403 | role or separation policy denied |
| `DRAFT_NOT_FOUND` / `PROMOTION_NOT_FOUND` / `PRINCIPAL_NOT_FOUND` | 404 | admin resource not found |
| `IDEMPOTENCY_KEY_REUSED` · `DRAFT_VERSION_CONFLICT` · `DRAFT_STATE_CONFLICT` · `ROLE_BINDING_CONFLICT` · `CONTENT_RELEASE_HEAD_CONFLICT` 등 | 409 | admin conflict |
| `ADMIN_INPUT_INVALID` | 422 | admin input invalid |
| `CHARACTER_PACK_INVALID` | 422 | character pack invalid |
| `ADMIN_DEPENDENCY_UNAVAILABLE` | 503 | admin dependency unavailable |

목록 쿼리: `limit` 기본 20 / 최대 100, opaque `before` cursor. 응답 `{"items":[...],"nextCursor": null}`.

### RBAC

역할 상속 없음. **OWNER는 AUTHOR/REVIEWER/PROMOTER를 갖지 않는다.** bootstrap owner로 draft를 만들려면 먼저 AUTHOR를 grant한다.

| Role | 허용 |
|---|---|
| `AUTHOR` | draft create / edit / validate / submit |
| `REVIEWER` | submit된 현재 version approve / reject |
| `PROMOTER` | non-production(`RQC_DEPLOY_ENV` ≠ `production`) promote |
| `PRODUCTION_PUBLISHER` | production promote |
| `OWNER` | principal·role·audit |

ACTIVE principal은 draft/promotion **summary**를 읽는다. content 본문은 어떤 응답에도 없다.

로컬에서 AUTHOR grant (OWNER가 호출. 같은 키면 replay, 새 키인데 이미 AUTHOR면 409 `ROLE_BINDING_CONFLICT`):

```http
POST /admin/v1/rbac/principals/local-owner/roles HTTP/1.1
Host: localhost:8081
X-RQC-Admin-Token: local-admin-token
X-Actor-Id: local-owner
Idempotency-Key: local-grant-author-1
Content-Type: application/json

{
  "role": "AUTHOR",
  "reason": "local admin-api smoke"
}
```

200:

```json
{
  "actorId": "local-owner",
  "role": "AUTHOR"
}
```

전체 라이프사이클을 한 actor로 돌리려면 `REVIEWER` · `PROMOTER`도 따로 grant한다. 로컬 `RQC_DEPLOY_ENV=local` 이라 production 두 사람 규칙(approver ≠ publisher)은 적용되지 않는다.

### 아티팩트 반입 (B-1)

업로드 API 없음. 호스트 디렉터리(`_workspace/artifacts` → 컨테이너 `/srv/relationship-quest/artifacts`)에 tar 파일을 둔다.

- URI 스킴: `artifact://...` (mount root 상대). 예: 파일 `smoke-pack.tar` → `artifact://smoke-pack.tar`.
- `artifactSha256`: tar **원본 바이트**의 lowercase hex 64자.
- tar member는 **`data/` prefix**가 있어야 한다. `tar -C data -cf pack.tar .` 는 member가 `quests/...`가 되어 validate가 422 `ADMIN_INPUT_INVALID`.
- 로컬 권장: `COPYFILE_DISABLE=1 tar --format=ustar -cf _workspace/artifacts/pack.tar data`

### Draft 라이프사이클

상태: `DRAFT` → `VALIDATED` → `SUBMITTED` → `APPROVED` 또는 `REJECTED`.

| 순서 | 메서드 | 경로 | 역할 |
|---|---|---|---|
| 1 | POST | `/admin/v1/drafts` | AUTHOR, 201 |
| 2 | PATCH | `/admin/v1/drafts/{draftId}` | AUTHOR, CAS edit → 다시 `DRAFT` |
| 3 | POST | `/admin/v1/drafts/{draftId}/validate` | AUTHOR |
| 4 | POST | `/admin/v1/drafts/{draftId}/submit` | AUTHOR |
| 5a | POST | `/admin/v1/drafts/{draftId}/approve` | REVIEWER |
| 5b | POST | `/admin/v1/drafts/{draftId}/reject` | REVIEWER |
| 6 | POST | `/admin/v1/drafts/{draftId}/promotions` | PROMOTER (로컬) |
| 7 | GET | `/admin/v1/promotions/{promotionId}` | ACTIVE principal |

PATCH는 `artifactUri` · `artifactSha256` · `questRevision` · `releaseNotes` **전체**와 `expectedDraftVersion`을 보낸다. version +1, 상태를 `DRAFT`로 되돌린다. reject된 version은 먼저 edit해야 다시 validate할 수 있다.

아래 mutation은 공통 헤더를 생략하지 않는다.

```
X-RQC-Admin-Token: local-admin-token
X-Actor-Id: local-owner
Idempotency-Key: <mutation마다 새 키, replay만 재사용>
```

GET에는 Idempotency-Key를 넣지 않는다.

#### `GET /admin/v1/drafts`

```http
GET /admin/v1/drafts HTTP/1.1
Host: localhost:8081
X-RQC-Admin-Token: local-admin-token
X-Actor-Id: local-owner
```

200 (스모크 직후 빈 목록):

```json
{
  "items": [],
  "nextCursor": null
}
```

항목이 있으면:

```json
{
  "items": [
    {
      "draftId": "draft_71d26b8539c54293b00b2ff9bd4c512d",
      "state": "VALIDATED",
      "draftVersion": 1,
      "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "questRevision": "han-seoyun-quest-v8",
      "closureDigest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "createdBy": "local-owner",
      "submittedBy": null,
      "createdAt": "2026-08-26T01:40:00+00:00",
      "updatedAt": "2026-08-26T01:41:00+00:00",
      "validatedAt": "2026-08-26T01:41:00+00:00",
      "submittedAt": null
    }
  ],
  "nextCursor": null
}
```

`draftId` 형식은 `draft_` + uuid4 hex. 타임스탬프는 서버 UTC isoformat. [^3]

#### `POST /admin/v1/drafts` — 201

`questRevision`은 identifier (`^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`, 공백 불가). `releaseNotes`는 선택, 최대 2000자.

```http
POST /admin/v1/drafts HTTP/1.1
Host: localhost:8081
X-RQC-Admin-Token: local-admin-token
X-Actor-Id: local-owner
Idempotency-Key: local-create-draft-1
Content-Type: application/json

{
  "artifactUri": "artifact://smoke-pack.tar",
  "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "questRevision": "han-seoyun-quest-v8",
  "releaseNotes": "local backoffice candidate"
}
```

201 (create mutation — `closureDigest`는 아직 null):

```json
{
  "draftId": "draft_71d26b8539c54293b00b2ff9bd4c512d",
  "draftVersion": 1,
  "state": "DRAFT",
  "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "closureDigest": null
}
```

AUTHOR 없이 호출하면 403 `ADMIN_FORBIDDEN`. 로컬 스모크 실측 draftId: `draft_71d26b8539c54293b00b2ff9bd4c512d`.

#### `GET /admin/v1/drafts/{draftId}`

본문은 목록 항목과 동일(summary). 없으면 404 `DRAFT_NOT_FOUND`.

#### `PATCH /admin/v1/drafts/{draftId}`

```json
{
  "artifactUri": "artifact://smoke-pack.tar",
  "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "questRevision": "han-seoyun-quest-v8",
  "releaseNotes": "notes updated",
  "expectedDraftVersion": 1
}
```

200: create와 같은 mutation 형태, `draftVersion`은 2, `state`는 `DRAFT`, `closureDigest`는 null로 리셋. 버전이 안 맞으면 409:

```json
{
  "error": {
    "code": "DRAFT_VERSION_CONFLICT",
    "message": "admin conflict",
    "metadata": {
      "expectedDraftVersion": 1,
      "currentDraftVersion": 2
    }
  }
}
```

#### `POST /admin/v1/drafts/{draftId}/validate`

```json
{
  "expectedDraftVersion": 1
}
```

200 (라이브 스모크: `state=VALIDATED`, tar가 `data/` prefix일 때):

```json
{
  "draftId": "draft_71d26b8539c54293b00b2ff9bd4c512d",
  "draftVersion": 1,
  "state": "VALIDATED",
  "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "closureDigest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "closureReport": {
    "schemaVersion": "character-pack-closure-v1",
    "characterId": "han-seoyun",
    "questRevision": "han-seoyun-quest-v8",
    "personaRevision": "han-seoyun-persona-r1",
    "chapterIds": ["CHAPTER_A"],
    "relationshipProfileRevisions": ["han-seoyun-profile-r1"],
    "chapterDefinitionRevisions": ["han-seoyun-chapter-r1"],
    "chapterAssetRevisions": ["han-seoyun-asset-r1"],
    "splitPromptBundleRevisions": ["han-seoyun-split-r1"],
    "promptFrameRevision": "shared-frame-r1",
    "modelConfigRevisions": ["model-config-r1"],
    "activityRevisions": ["activity-r1"],
    "definitionDigests": [
      {
        "kind": "quest",
        "revision": "han-seoyun-quest-v8",
        "digest": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
      }
    ],
    "closureDigest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}
```

`closureReport` 키 집합은 도메인 스키마가 강제한다. 위 revision 문자열은 예시이며, 라이브 스모크는 top-level `state` / `closureDigest` / (report 안) `questRevision=han-seoyun-quest-v8`만 기록했다. [^4]

`tar -C data` 아카이브는 422 `ADMIN_INPUT_INVALID`.

#### `POST /admin/v1/drafts/{draftId}/submit`

```json
{
  "draftVersion": 1
}
```

200:

```json
{
  "draftId": "draft_71d26b8539c54293b00b2ff9bd4c512d",
  "draftVersion": 1,
  "state": "SUBMITTED",
  "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "closureDigest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "auditId": "audit_0123456789abcdef0123456789abcdef"
}
```

`auditId` 형식은 `audit_` + uuid4 hex. [^3]

#### `POST .../approve` · `POST .../reject`

`reason`은 1–500자, 서버가 trim. 공백·NUL이면 422.

```json
{
  "draftVersion": 1,
  "reason": "closure digest matches candidate pack"
}
```

200 approve:

```json
{
  "draftId": "draft_71d26b8539c54293b00b2ff9bd4c512d",
  "draftVersion": 1,
  "state": "APPROVED",
  "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "closureDigest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "auditId": "audit_0123456789abcdef0123456789abcdef",
  "reviewId": "review_0123456789abcdef0123456789abcdef",
  "decision": "APPROVED"
}
```

reject는 `state`/`decision`이 `REJECTED`. 한 `(draftId, draftVersion)`에 terminal review는 하나. 이미 review됐으면 409 `DRAFT_REVIEW_CONFLICT`.

#### `POST /admin/v1/drafts/{draftId}/promotions`

target 환경은 body에 없다. 프로세스의 `RQC_DEPLOY_ENV`가 정본(로컬은 `local`). local/비프로덕션에서는 `sourceEnvironment`·`sourceReleaseId`를 아예 보내지 않는다(둘 다 보내면 정책 422, 하나만 보내면 스키마 422).

`expectedReleaseId` 패턴: `^release-[0-9a-f]{32}$`. 현재 content head와 같아야 한다. **head를 돌려주는 admin GET은 없다** — content DB/배포 기록에서 읽는다. [^5]

로컬(non-production) 요청 예:

```json
{
  "draftVersion": 1,
  "expectedReleaseId": "release-11111111111111111111111111111111"
}
```

production이면 `sourceEnvironment` + `sourceReleaseId`를 함께 보내고, caller는 `PRODUCTION_PUBLISHER`, approver는 다른 ACTIVE `REVIEWER`여야 한다.

200 (promote 결과; GET detail보다 필드가 적다):

```json
{
  "promotionId": "promotion_0123456789abcdef0123456789abcdef",
  "state": "PUBLISHED",
  "environment": "local",
  "sourceEnvironment": null,
  "sourceReleaseId": null,
  "targetReleaseId": "release-33333333333333333333333333333333",
  "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "closureDigest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "verifyStatus": "PASSED",
  "errorCode": null
}
```

상태: `PENDING` · `PUBLISHED` · `CONFLICT` · `FAILED`. `verifyStatus`: `PASSED` · `FAILED` · `null`.

stale head 409:

```json
{
  "error": {
    "code": "CONTENT_RELEASE_HEAD_CONFLICT",
    "message": "admin conflict",
    "metadata": {
      "expectedReleaseId": "release-11111111111111111111111111111111",
      "currentReleaseId": "release-44444444444444444444444444444444"
    }
  }
}
```

이 409는 terminal. 같은 키 replay는 같은 conflict. 현재 head를 다시 읽고 **새** Idempotency-Key로 보낸다.

로컬 한계: `rqc_content`에 `content` 스키마 USAGE/DML(+ owner default privileges)이 없으면 promotion이 여기서 실패한다. 로컬 role SQL은 `public`만 넓게 주고, grant job은 `admin` 스키마만 `rqc_admin`에 준다. draft/validate는 통과한 상태다.

#### `GET /admin/v1/promotions/{promotionId}`

```http
GET /admin/v1/promotions/promotion_0123456789abcdef0123456789abcdef HTTP/1.1
Host: localhost:8081
X-RQC-Admin-Token: local-admin-token
X-Actor-Id: local-owner
```

200:

```json
{
  "promotionId": "promotion_0123456789abcdef0123456789abcdef",
  "draftId": "draft_71d26b8539c54293b00b2ff9bd4c512d",
  "draftVersion": 1,
  "environment": "local",
  "state": "PUBLISHED",
  "actorId": "local-owner",
  "reviewId": "review_0123456789abcdef0123456789abcdef",
  "artifactSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "closureDigest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "expectedReleaseId": "release-11111111111111111111111111111111",
  "sourceEnvironment": null,
  "sourceReleaseId": null,
  "targetReleaseId": "release-33333333333333333333333333333333",
  "verifyStatus": "PASSED",
  "errorCode": null,
  "createdAt": "2026-08-26T01:45:00+00:00",
  "completedAt": "2026-08-26T01:45:01+00:00"
}
```

503 `ADMIN_DEPENDENCY_UNAVAILABLE` 뒤 `PENDING`이면 발행 실패로 단정하지 말고 같은 키로 재시도한다(배포 문서의 ambiguous PENDING 절차).

---

## 4. 온보딩 시나리오

순서의 정본은 [AI 에이전트 캐릭터 온보딩](../runbooks/character-onboarding.md)이다.
정체성 발급, UID를 넣은 v3 팩 저작, chat admin Draft 발행, 슬러그 연결·동기화·활성화의
네 단계를 따른다. 신규 캐릭터에는 git `data/`와 CLI 발행 경로를 사용하지 않는다.

---

## 5. 후속 확인 항목

| 항목 | 현재 | 다음 |
|---|---|---|
| 아티팩트 업로드 API (B-2) | B-1: 파일 + sha256만. admin-api는 URI만 받음 | 백오피스에서 tar를 고르면 업로드되는 API |
| 운영자 JWT (제안서 D2) | 서비스별 토큰 2종 — backend2 admin Bearer(HS256, `POST /login`) / chat `X-RQC-Admin-Token` | platform 발급 ES256 JWT + JWKS. 서비스는 비밀을 갖지 않음 |
| admin-api 프로덕션 배포 | 로컬 compose overlay, port 8081, `RQC_DEPLOY_ENV=local` | production grant → api 순서, artifact WORM, 두 사람 규칙 |
| content-schema GRANT | 로컬 SQL은 `public`만, grant job은 `admin` 스키마만 | `rqc_content`에 `content` USAGE/테이블·시퀀스 DML 및 owner default privileges. 없으면 promotion 실패 |

---

[^1]: `ledger._MUTABLE_FIELDS`에는 `height`가 있으나 `AdminCharacterCreate/Update/Response`에는 없다. 이 API로 height를 주고받을 수 없다.
[^2]: 원장 라우트의 Pydantic 422 배열 형태는 FastAPI 기본값이다. 슬러그 422만 라우트가 문자열 `detail`로 고정한다. 라우트 레이어 통합테스트는 없다.
[^3]: `createdAt` 등 시각·일부 id는 스키마/생성기(`{prefix}_{uuid4.hex}`)에서 도출. 라이브 create 스모크가 남긴 실측 id는 `draft_71d26b8539c54293b00b2ff9bd4c512d` 하나다.
[^4]: `closureReport` 키는 `admin_control_plane._CLOSURE_FIELDS` + 유닛 테스트 wire. 라이브 validate 스모크는 전체 JSON을 남기지 않았다.
[^5]: 현재 content head를 읽는 admin 엔드포인트는 없다. 빈 DB의 genesis `expectedReleaseId` 값도 이 계약에서 확인하지 못했다. 로컬 promotion 자체는 content GRANT 한계로 스모크하지 못했다.
