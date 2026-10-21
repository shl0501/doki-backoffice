# Architecture

이 저장소는 운영 화면과 백오피스 백엔드(API·생성·평가)를 소유하고, 제품 API는 백오피스 백엔드가 HTTP/WS로 부르는 외부 서비스로 취급한다.

## 실행 경계

| 구성 | 주소 | 책임 |
|---|---|---|
| 백오피스 화면 | nginx 정적 이미지 · 로컬은 vite dev | 운영·검수 UI |
| 백오피스 API | `RUN_CATALOG_SERVER` (8788, Python FastAPI) | run 메타데이터, 평가, run 산출물, 생성 잡 우편함, **Voice 제작 원장**(UUID 발급·후보·검수·draft·publish), 후보 청취, **Studio 중계**(화면 → 제품 API) |
| 생성 worker | 없음 (compose `backoffice-worker`) | 잡 폴링·파이프라인 자식 프로세스 실행·DB/S3 직접 기록 (`voice-backoffice worker`). 디스크는 캐시, 런 기록은 DB snapshot + S3 `generation-work/*` |
| 생성 파이프라인 | 없음 | 잡 1건 = 프로세스 1회 (`voice-backoffice pipeline`) |
| 평가·운영 명령 | 없음 | A/B 배치·배터리·채점·인수 증거·스트레스·프루닝 (`voice-backoffice ab-batch` 등) |
| 제품 API (외부, **내부 전용**) | `EMOTION_VOICE_SERVER` · `VOICE_SVC_BASE` | 분류, 레시피, **published Voice 원장**과 TTS asset, Studio TTS. 브라우저가 닿지 않는다 |
| Fish API (외부) | 없음 | 파이프라인·평가 명령과 후보 청취가 직접 부르는 TTS 합성 |

**API·worker·파이프라인·평가 명령은 같은 Python 패키지(`backoffice/backend`)의 서브커맨드다.**
별도의 Voice Lab 패키지는 없다. API 와 worker 가 같은 Dockerfile 의 두 이미지(`api`·`worker` 단계)로 돌고,
파이프라인은 worker 가 띄우는 자식이다. 평가 명령은 worker 이미지나 운영자 PC 에서
`uv run voice-backoffice <명령>`으로 돈다(§배포 경계). 프로세스가 갈리는 자리는 하나다 —
API 프로세스와 생성 worker 프로세스.

**브라우저는 백오피스 API 만 부른다.** 제품 API 는 내부 전용이라(클라우드에서 ALB·CDN 오리진이 없다) 화면이 닿을 수 없고,
제작실(Studio)·블라인드의 제품 API 오디오는 백오피스 API 의 Studio 중계(`/api/v1/studio/*`)를 거친다 —
**백오피스 backend 가 제품 backend 를 부른다.** 이 저장소와 제품 저장소(`sm-doki-labs/voice-svc`)는 HTTP/WS로만 연결된다.

제품 API는 두 면이다 — 제품 면 `/api/v1/…`([product-api-v1.md](product-api-v1.md))과
publish·retire 를 받는 backoffice 면 `/api/v1/backoffice/…`([backoffice-api-v1.md](backoffice-api-v1.md)).
제품 면의 호출자는 백오피스 API(Studio 중계·후보 청취의 레시피)와 평가 명령이고, 둘 다
`backoffice/backend/app/clients/voice_svc.py` 한 벌로 부른다. 화면은 제품 API 를 어느 면도 부르지 않는다. backoffice 면에서 이 저장소가 부르는
것은 Voice publish·retire·발행 이력 조회 셋뿐이고, 같은 클라이언트가 보낸다. 오프닝 발행은 제품 저장소
운영 CLI(`ops:openings:reissue`)가 부른다.
**운영 큐(asset-deletions)는 이 저장소에서 폐기했다** — 부르는 코드가 없다.

```text
browser ── Studio 소켓·asset 재생 ─▶ 백오피스 API ──Studio 중계──▶ 제품 API 제품 면
browser ── run 조회·평가 ──────────▶ 백오피스 API ──▶ 백오피스 DB/S3
browser ── 생성 잡 등록·조회 ──────▶ 백오피스 API
browser ── Voice 제작·검수·publish ▶ 백오피스 API ──publish/retire──▶ 제품 API backoffice 면
browser ── 후보 청취 ──────────────▶ 백오피스 API ──▶ Fish Audio API (레시피는 제품 API)
browser ── 목소리 디자인 ──────────▶ 백오피스 API ──▶ Fish voice-design·모델 생성 ──▶ 백오피스 DB/S3·원장 baseline
백오피스 API ── retire 가드(캐릭터 조회) ─▶ backoffice api-svc 어드민
평가 명령 ── 분류·레시피 조회 ─────▶ 제품 API
평가 명령 ── 평가 TTS ─────────────▶ Fish Audio API
평가 명령 ── run 기록·산출물 ──────▶ 백오피스 DB/S3 (직접)
worker ── 잡 claim·state·청취 자산·후보 등록 ──▶ 백오피스 DB/S3 (직접)
파이프라인 ── 생성 TTS·클론 ───────▶ Fish Audio API
```

제품 API를 거쳐 만든 오디오(Studio 런 등)는 `audio_asset_id`로만 기록하고 제품 API에서 재생한다 — 화면은 백오피스 API 의
`GET /studio/assets/:id/content` 를 거친다. 평가 명령이 직접 만든 줄별 오디오와 run 합본은 전용 S3의 `runs/*`에 두고 `object_key`로 기록한다.

평가 TTS는 평가 명령 프로세스가 Fish를 직접 부른다. 요청 조립의 정본은 제품 API의
`GET /tts/recipe`([product-api-v1.md](product-api-v1.md) §`GET /tts/recipe`)이고, 키는 이
저장소 `.env`의 `FISH_AUDIO_API_KEY`다. 레시피가 없으면 평가를 돌리지 않는다 — 기본값을 지어내지 않는다.

**백오피스 API도 같은 Fish 키를 갖는다 — 과금 면은 둘이다.**

- **후보 청취**(`POST /voices/:id/audition`) — 발행 전 후보는 이 저장소의 원장에만 있어 제품 API 가 대신 들려줄 수 없다.
  요청 조립은 역시 `GET /tts/recipe` 를 따르고(`backoffice/backend/app/clients/fish.py`), 아무것도 저장하지 않는다.
- **목소리 디자인**(`POST /voice-designs`·`/rounds`·`/clone`) — 이미 있는 Fish 모델 없이 Voice 를 시작하는 길이다.
  지시문으로 Fish voice-design 후보를 만들어 S3(`voice-designs/*`)에 두고, 고른 후보 오디오를 그대로 클론해 baseline 으로
  등록한다(`app/services/voice_design.py`). ffmpeg·msgpack 이 필요 없어 API 이미지에서 돈다. 세션당 3라운드·클론 1회이고,
  클론은 Fish reference 를 먼저 세션에 적는 2단계라 원장 등록 실패 뒤 재시도가 모델을 다시 만들지 않는다.
  파이프라인 Stage 2 의 voice-design 과는 별개다 — 화면의 생성 잡은 늘 baseline 을 base 로 넘긴다.

키가 없으면 두 면만 503 이고 나머지 면은 그대로 산다.

### 소유가 분리돼 있다 — 제작 원장은 여기, 발행본은 제품

백오피스 API는 **전용 PostgreSQL·S3**를 쓴다. 제품 API의 DB 와는 논리적으로 분리돼 있고
(클라우드에서는 같은 RDS 인스턴스의 다른 논리 DB), 두 백엔드는 HTTP로만 만난다.

| 원장 | 소유 | 무엇 |
|---|---|---|
| Voice 제작 원장 | **백오피스 API** (`voices`·`voice_baselines`·`voice_emotions`·`voice_emotion_models`·`voice_drafts`·`voice_publications`) | Voice UUID 발급, baseline, 감정 정의, 생성 잡 후보, 검수, draft, 발행 이력 |
| published Voice 원장 | 제품 API | publish 로 받은 불변 버전과 그 번호, 서비스 상태(active/inactive) |
| run·생성 잡 | 백오피스 API | run 메타데이터·평가·산출물, 잡 우편함·청취 자산 |

seed 성우(1-ai·3-ai·4-ai·1-en·1-ja)는 양쪽 seed 가 같은 UUID 로 각자 만든다(`uv run voice-backoffice seed-voices` ↔ 제품 저장소의 seed) —
한쪽만 돌리면 화면에 없거나 제품에 없는 반쪽 성우가 된다. 제품 seed 는 publish 를 거치지 않고 발행본을 직접
넣는다 — 발행본은 publish 로만 생긴다는 규칙의 설계 예외다.

캐릭터↔Voice 연결은 두 원장 어디에도 없다 — 플랫폼 api-svc 의 `character.voice_id` 가 다룬다. retire 는 그 연결을
**바꾸지는 않지만 읽는다** — 그 Voice 를 쓰는 캐릭터가 하나라도 있으면 거절한다(§retire 는 사용 중이면 막는다).

접점은 셋이다 — 나가는 `PUT /api/v1/backoffice/voices/:id/publish`·`POST …/retire`(백오피스 API → 제품 API),
Studio 중계(제작실 소켓·발행 Voice 목록·제품 API 경유 런의 `audio_asset_id` 재생 — 백오피스 API → 제품 API), 그리고 retire 가드가 읽는 api-svc 의 캐릭터 조회. 발행 결과는 응답으로만
전달된다 — publish·retire 를 시작하는 쪽이 이 저장소다. **제품 API 가 이 API 를 부르는 일은 없다.** 제작실(Studio)
세션 요약은 제품 API 가 브라우저에 `done` 프레임으로 내려주고 화면이 localStorage 에만 남긴다 — 옛 `PUT
/runs/:id/studio-session` 수신 창구와 실시간(realtime) 런 적재는 2026-09-22 에 없앴다.
스키마 설계는 [DB-SCHEMA.md](DB-SCHEMA.md) §6.

### 발행은 2단계다

publish 는 원격 쓰기라 실패가 반쯤 남을 수 있다. 그래서 `backoffice/backend/app/services/voice_publisher.py` 는

1. 로컬 트랜잭션에서 draft 를 검증하고 `voice_publications(status='pending', payload)` 를 만든다 —
   payload 는 보낼 몸통 그대로(발행본 스냅샷). 네트워크는 트랜잭션 밖이다.
2. `PUT …/publish` 에 몸통의 `source.publication_id = publication.id` 로 보낸다(헤더 `Idempotency-Key` 는 같은 값을 싣는다).
3. 2xx 면 응답의 `version`·`voice_version_id` 를 기록하고 draft 를 닫는다. 4xx 면 `failed` — draft 는 열린 채로
   고쳐서 새 publication 으로 다시 보낸다. 5xx·연결 실패면 `pending` 그대로 두고 화면의 재시도가
   같은 payload 를 다시 보낸다(제품 API 는 몸통의 같은 `source.publication_id` 를 같은 버전으로 답한다). 재시도는 먼저 제품 API 의
   발행 이력에서 같은 `publication_id` 를 찾아, 응답만 유실됐던 경우는 로컬만 닫는다.

같은 Voice의 publish·retry·retire 전체는 PostgreSQL 세션 advisory lock으로 직렬화하고, 잠금 경합은 기다리지
않고 `409`로 닫는다. 잠금 세션에서 짧은 로컬 트랜잭션은 같은 client를 재사용하지만 원격 호출 중에는
트랜잭션을 열어 두지 않는다. retire는 원격 호출 전에 durable pending 행이 없는지 다시 확인하므로, 크래시 뒤
pending은 먼저 retry로 복구해야 한다. retry가 같은 원격 버전을 찾았는데 현재 원격 상태가 `inactive`이면 로컬도
그 발행을 `retired`/`inactive`로 맞추며, **알 수 없는 상태는 그 상태 이름을 담은 오류로 실패하고 pending을
유지한다** — "제품 API 에 닿지 못했다"와 "제품 API 가 모르는 상태를 답했다"는 사람이 할 일이 다르다.
이 잠금 경로의 DB 연결은 같은 PostgreSQL backend session에 고정돼야 한다 — transaction-pooling 프록시 뒤에
두지 않는다.

원격을 먼저 부르면 200 뒤 크래시 때 제품에 기록 없는 버전이 남고, 트랜잭션 안에서 부르면 잠금이
타임아웃 내내 걸린다. pending 행 하나가 "동시 발행 1건"(부분 유니크)·"보낸 바이트"·"재개 가능 상태" 를 준다.

### retire 는 사용 중이면 막는다

retire 순서는 잠금 안에서 **로컬 준비 → api-svc 캐릭터 조회 → 원격 retire → 로컬 반영**이다.
`GET /api/v1/admin/voices/{voice_id}/characters`(어드민 JWT, `API_SVC_BASE_URL`·`API_SVC_ADMIN_TOKEN`)가
**200 이고 목록이 비었을 때만** 원격 retire 에 닿는다. 캐릭터가 있으면 `409` 와 그 목록을 돌려주고
(화면은 이름 → handle → id 순으로 표시한다), 클라이언트 미설정은 `503`, 401·5xx·타임아웃·연결 실패는
`502` 다 — **fail closed**. 어느 경우에도 원격 retire 는 부르지 않는다.

조회와 retire 사이에는 잠금이 없다. 그 사이에 어드민이 이 Voice 를 새 캐릭터에 지정하면 retire 가
통과한다 — 감수하기로 한 한계이고 api-svc ADR-0018 에 적혀 있다. "조회 → retire" 순서가 이 가드의
전부다.

### 삭제는 제품 먼저, 원장 나중, 객체는 그 뒤

`DELETE /voices/:id` 는 같은 잠금 안에서 **로컬 준비(pending·active·열린 잡이면 409) → 같은 캐릭터 가드 →
제품 `DELETE`(발행된 적 있을 때만; 404 는 "이미 없다") → 원장 삭제** 순서다. 제품을 먼저 지우는 이유는
실패 지점이 어디든 재실행이 되게 하려는 것이다 — 제품 뒤·원장 전에 죽으면 원장 행이 남아 같은 요청을
다시 보내면 되고(제품은 404 로 통과), 반대 순서면 원장 없이 제품에 `inactive` 유령이 남아 화면에서 더는
지울 수 없다. 원장은 `restrict` FK 때문에 자식부터 명시 순서로 지운다(캐스케이드에 맡기면
`voice_emotion_models → voice_baselines` 에서 터진다 — 실측).

원장이 커밋된 뒤 잠금 밖에서 제작 S3 prefix 와(옵션) Fish 모델을 best-effort 로 지운다. 이 둘은 행이 사라진
뒤라 재실행할 수 없으므로 지우기 직전 `voice.delete.intent`, 끝난 뒤 `voice.delete.result` 를 JSON 한 줄씩
남긴다 — 묘비 표 대신 로그가 수동 청소의 근거다. Fish 는 `voice_baselines`·`voice_emotion_models`·
`voice_designs` 어디에도 더는 없는 `provider_reference_id` 만 지운다(커밋 뒤에 판정해야 `voice_designs.
voice_id is null` 을 "사용 중"으로 오독하지 않는다).

`DATABASE_URL`·`S3_BUCKET`이 없으면 이 노드는 뜨지 않는다. 빈 카탈로그를 조용히 내주는 것보다
부팅 실패가 낫다.

### 코드 접점 0 정책

`app/api/auth.py`·`app/api/cors.py` 같은 경계 유틸은 이 저장소 안에 두고 공유 패키지로 빼지 않는다 —
소스를 공유하는 순간 배포와 버전이 얽히고, "공유 유틸"이 한 번 생기면 그 뒤로 무엇이든
그리로 흘러간다. 공유하고 싶은 것이 생기면 소스가 아니라 API로 내보낸다.

CORS 쪽은 정책이 하나 더 붙는다. **허용 오리진은 `ALLOWED_ORIGINS`로 명시해서 받고
`*`를 기본값으로 두지 않는다** — `*`면 토큰이 있어도 아무 페이지나 브라우저를 시켜 이 API를
부를 수 있다. 컨테이너를 둘로 나눠 배포하므로 화면(nginx)과 이 프로세스는 실제로 다른
오리진이고, CORS는 장식이 아니라 동작 조건이다.

이 정책을 정적으로 단언하던 `backoffice/backend/tests/api-boundary.test.mjs`는 JS 백엔드와 함께
지웠다. 지금 이 경계를 지키는 것은 **패키지 경계 자체**다 — 백엔드는 자기 `pyproject.toml`·`uv.lock`을
가진 uv 프로젝트라 제품 저장소 코드가 의존성에 들어올 자리가 없고, 화면은 pnpm 쪽에 따로 산다.
무거운 것(`app.ml`·`app.generation`·`app.evaluation`)은 **함수 안 지연 import** 규약으로 API 프로세스에
끌려 들어오지 않게 한다 — `app/main.py`의 import 목록은 `app.api`·`app.clients`·`app.services`·
`app.storage`·`app.config` 뿐이고, 무거운 모듈은 `app/cli.py`의 각 명령 함수 안에서만 import 된다.
한계도 같은 모양이다 —
**지연 import 는 정적 스캔으로 잡히지 않으므로 이 규약은 규약일 뿐 검사가 아니다.**

### 토큰 — 브라우저는 백오피스 토큰 하나, 제품 토큰은 서버에만

화면이 부르는 백엔드는 백오피스 API 하나라서 브라우저에 박히는 것은 이 API 의 `VITE_API_TOKEN`(= `API_TOKEN`)
하나다. **제품 API 의 토큰은 브라우저에 없다** — Studio 중계가 서버에서 `VOICE_SVC_BACKOFFICE_TOKEN` 으로 붙는다.
그래서 `API_TOKEN` 을 제품 API 와 같은 값으로 맞출 이유가 없다(예전에는 화면이 토큰 하나로 두 백엔드에 붙느라
같은 값을 썼다). 로컬에서 값이 같아도 동작은 같다.

백오피스 API의 과금 면은 후보 청취와 목소리 디자인 둘이다. 토큰을 거는 것은 런 기록·정답지·채점 결과가 사내
자료이고, 생성 잡과 Voice 발행을 넣는 **쓰기 면**이기도 하기 때문이다.

`API_TOKEN`이 없으면 검사를 끄되 부팅 때 크게 경고한다 — 로컬에서 바로 돌려보는 흐름을 막지
않으면서, 열린 상태를 모르고 지나치지 않게 한다.

제품 API의 backoffice 면(`/api/v1/backoffice`)은 `BACKOFFICE_TOKEN`을 요구하되 그 값이 없으면 `API_TOKEN`으로
연다. `BACKOFFICE_TOKEN` 은 제품 면도 통과하는 superset 이라 백오피스 API 는 이 값 하나(`VOICE_SVC_BACKOFFICE_TOKEN`)로
publish·retire 와 Studio 중계를 모두 부른다. 브라우저 번들에는 들어가지 않는다.
Studio 중계가 **투명 프록시가 아니라 다섯 경로만** 여는 것은 이 superset 토큰의 사정거리를 화면에 그대로 넘기지 않기 위해서다.
**배포에서는 `VOICE_SVC_BACKOFFICE_TOKEN`을 `API_TOKEN`과 다른 값으로 둔다.** 비어 있으면 `API_TOKEN`으로
폴백하고 부팅 때 경고한다(`backoffice/backend/app/clients/components.py`).

api-svc 어드민 조회는 이 둘과 다른 자격증명이다 — chat-svc 와 같은 이름의
`API_SVC_BASE_URL`·`API_SVC_ADMIN_TOKEN`(어드민 JWT)을 쓰고 retire 가드만 읽는다.

## 코드 경계

- `backoffice/frontend`는 정적 브라우저 코드이며 DB·S3 드라이버를 import하지 않는다.
- `backoffice/backend`는 화면 코드를 import하지 않고 run·Voice 제작 스키마와 객체 저장소를 단독 소유한다.
  **제품 저장소 코드는 어디서도 import하지 않는다** — 제품과의 호환성은 공유 소스가 아니라 API 계약
  테스트로 확인한다.
  **API 프로세스는 정적 파일도 서빙하지 않는다** — 화면은 nginx가 따로 내주고 이 API를 URL로만
  안다. 그래서 이 프로세스와 화면 사이에도 코드 접점이 없다.
- Fish·제품 API·OpenAI·api-svc 클라이언트는 각각 한 벌이다(`app/clients/`). 후보 청취도 파이프라인도
  평가 배치도 같은 `app/clients/fish.py`를 쓴다.
- 감정 맵·게이트·임계·레시피 병합 같은 순수 규칙은 `app/domain/voice/`에 고정하고, I/O 를 하는
  계층(`app/api`·`app/services`·`app/generation`·`app/evaluation`·`app/worker`)이 그것을 부른다.

### 폐기한 규칙 — "Voice Lab 은 별도 패키지·HTTP 클라이언트 전용"

예전에는 규칙이 셋 더 있었다: Voice Lab 은 별도 pnpm 패키지다 · 백오피스 API 를 HTTP 로만
부른다 · Voice Lab 의 Fish 라이브러리는 디스크·ffprobe 의존이라 API 이미지에 들어올 수 없다.
셋 다 없앴다. 근거를 다시 따져보니 **타당한 분리는 "API 프로세스와 생성 worker 프로세스는 다르다"
하나뿐이었다.**

- 이미지 크기 근거는 원래 제품 서버 쪽 얘기였고, 이 저장소에는 해당하지 않았다.
- 과금 격리 근거는 커밋 `53437f2`에서 이미 폐기됐다 — 그때부터 백오피스 API 도 Fish 키를 갖는다.
- 남은 비용은 컸다. 러너·실험실 전용 HTTP 엔드포인트 12개와 복제 코드 13쌍(env 로더,
  redact·serialize, Fish 호출, 레시피 병합, 8787 클라이언트 두 벌, reference-id 정규식 네 벌 등)이
  그 분리를 유지하기 위해 존재했다.

그래서 통합했다. 프로세스 분리는 지금도 유효하다 — worker 는 자기 프로세스에서 돌고, 파이프라인은
그 worker 가 띄우는 **또 다른 자식 프로세스**다(kill 가능성과 격리). API 이미지에 torch·ffmpeg 가
없다는 사실도 그대로다. 달라진 것은 그것을 *패키지 경계*가 아니라 *의존성 extra 와 이미지 빌드*로
지킨다는 점이다(§배포 경계).

### 커밋되는 데이터 클래스

코드도 산출물도 아니면서 저장소에 커밋되는 데이터가 있다. 실행할 때마다 다시 만들면 비용
(외부 API 호출)이 들거나 결과가 흔들려서, **한 번 만들고 고정해 두는 입력**이다.
운영 코드가 읽는 것은 `backoffice/backend/resources/voice/` 아래에, 연구 자료는 보관 디렉터리에 있다.

| 경로 | 무엇 |
|---|---|
| `backoffice/backend/resources/voice/config/pipeline-config.<세트>.json` | 파이프라인 설정 세트 |
| `backoffice/backend/resources/voice/artifacts/emotion-voices.<세트>.json` | finalize 가 쓰는 세트 산출물 |
| `backoffice/backend/resources/voice/assets/` | 보정·coverage·인수·스트레스 대본(파일, ko/ja). 감정 줄·검증 줄은 DB(`emotion_script_lines`) |
| `backoffice/backend/resources/voice/data/emotion-reference/` | 감정 기준 통계 |
| `backoffice/backend/resources/voice/seed-data/voices/` | 고정 UUID 성우 seed |
| `backoffice/backend/resources/voice/seed-data/emotion-scripts/` | 언어별 감정 대본 seed(`seed-emotion-scripts`) |
| `archive/voice-lab-research-20260916/voice-lab/data/{axis-validation,classification}/` | 축 검증 세트·분류 실험 데이터(보관) |

**화자 보정 아티팩트**(`speaker-calibration.<lang>.json`)는 아직 커밋된 것이 없다. 만들던 도구
(`build-speaker-calibration.mjs`)는 연구 자료로 보관했고, 파이프라인 Stage 1 은 `calibration.artifact`
설정이 가리키면 그 파일을 로드한다. 로드에 성공하면 그 런은 보정을 위한 TTS를 한 번도 부르지 않는다 —
이것이 아티팩트를 커밋하려는 이유다. 아티팩트의 `meta`에는 생성 조건(임베딩 모델·검색 조건·통계
파라미터)이 들어 있고, 로드 시 현재 config와 대조해 **불일치하면 차단한다.** 다른 조건으로 만든 임계를
조용히 쓰는 것이 가장 나쁜 실패이기 때문이다. 형식은 `docs/JSON-FORMATS.md`, 설계 근거는
[`archive/voice-lab-research-20260916/voice-lab/docs/emotion/calibration.md`](../archive/voice-lab-research-20260916/voice-lab/docs/emotion/calibration.md)가 맡는다.

## Voice 생성 방식

발행 후보(`voice_emotion_models` 행)를 어떻게 만드는가. 방식은 `app/services/voice_production.py` 의
`VoiceProduction` 하나의 꼴이고, 검수·초안·발행은 어느 방식이든 같다.

| 방식 | 상태 | 무엇을 하나 | 어디서 |
|---|---|---|---|
| **base 하나** (`BaseOnlyProduction`) | 현행 | baseline 의 Fish 모델을 그대로 승인된 `neutral` 후보 하나로 올린다. Fish 호출 0 | 백오피스 API `POST /voices/:id/baselines/:baseline_id/base-candidate` (멱등) |
| **감정 클론 생성 잡** (`EmotionCloneJobsProduction`) | **폐기 2026-10-21** | s2.1 파이프라인이 감정 축마다 클립을 모아 클론 모델을 만들었다 | 운영자 PC 의 worker. 새 잡·재개는 `PUT /generation-jobs/:id` 가 410 |

**왜 base 하나인가.** 감정 클론은 s2.1-pro 의 태그만으로는 감정이 충분히 드러나지 않아 만든 것이다.
제품은 2026-10-19 부터 drama-3 + 목소리 하나(기준 profile `neutral`) + jev 가 고른 감정 지시문으로 말한다
(제품 voice-svc `b3a738d`, `CLASSIFY_STRATEGY=jev`). 그 전제가 바뀌었는지 2026-10-21 에 쟀다 — 1-ai,
drama-3 고정, 같은 지시문으로 감정 클론과 base 하나를 대사 10줄 × 3회 합성해 쌍으로 들었을 때 사람이 가르지
못했고, 문헌 감정 게이트(v15, drama-3 로 지은 중립 풀)로 재도 통과가 클론 17/30 · base 15/30 이었다(회차 간
흔들림이 조건 차이보다 컸다). 그래서 감정마다 만들 것이 없다.

**폐기의 범위.** 코드(파이프라인·worker·잡 우편함)는 지우지 않는다 — 옛 잡·런 기록과 그 후보를 읽고,
끝나지 않은 잡을 닫는 데 쓴다. 아래 §생성 잡, `backoffice/backend/docs/pipeline-design.md`,
`runner-protocol.md` 는 그 기록을 해석하는 문서다. compose 의 `backoffice-worker` 는 켜지 않는다.

## 생성 잡

> **폐기(2026-10-21)** — 위 §Voice 생성 방식. 이 절은 옛 잡·런 기록을 해석하기 위해 남긴다.

Generation 파이프라인은 화면에서 트리거하고 운영자 머신에서 실행한다. 백오피스 API는 잡 우편함이다 — 잡 행을 저장·중계만 한다. 생성에 드는 Fish·OpenAI 호출과 그 키는 worker(`uv run voice-backoffice worker`)와 그 자식 파이프라인에 있다.

- 잡 1건 = 파이프라인 프로세스 1회 실행. `awaiting_user` 응답(후보 선택·클립 검토·재개)은 기존 잡 수정이 아니라 `resume` 플래그를 담은 새 잡 등록이다. 답을 받은 `awaiting_user` 잡은 그때 `done` 으로 닫힌다(`docs/DB-SCHEMA.md` §5).
- DB의 잡 상태는 화면용 미러이고, 운영자 PC 디스크의 `<VOICE_WORK_ROOT>/state/<run-id>/state.json`이 진실이다. `queued`는 실행 중을 의미하지 않는다 — worker 가 오프라인일 수 있고 화면은 heartbeat로 이를 표시한다.
- 설정은 경로가 아니라 세트 이름으로만 오간다. worker 가 `resources/voice/config/pipeline-config.<세트>.json` allowlist에 매핑한다.

### worker 는 DB·S3 를 직접 쓴다

**worker 는 HTTP 를 쓰지 않는다.** claim·하트비트·state 보고·청취 자산 업로드·후보 등록은 전부
저장소 객체(`app/db/generation_jobs_repository.py`·`voice_ledger_repository.py`,
`app/storage/object_store.py`) 직접 호출이다. 그래서 러너 전용 HTTP 엔드포인트 12개가 사라졌다
(§[계약 v1](../backoffice/backend/docs/contract/v1.md)의 "제거된 것"). API 프로세스가 죽어 있어도
worker 는 돈다 — 둘이 공유하는 것은 DB 와 버킷이지 서로의 프로세스가 아니다.

그래도 **정본은 여전히 디스크의 `state.json`**이다. worker 는 그 파일의 mtime 을 보고 읽어
`snapshot.state`로 되밀 뿐, 해석하거나 편집하지 않는다. 파일 안의 경로는 `VOICE_WORK_ROOT` 기준
**상대경로**라 작업 루트를 옮겨도 state 가 살아 있다.

**취소는 DB 플래그다.** 화면의 `POST /generation-jobs/:id/cancel`이 `cancel_requested`를 세우고,
worker 는 다음 state 저장의 반환값에서 그것을 읽어 자식을 kill 한다. API 프로세스가 worker 의
자식을 죽일 수단은 없다.

### 사람이 멈추는 자리는 둘이다

`awaiting_user`는 한 종류가 아니다. 어느 쪽인지는 `snapshot.state.review.stage`가 말한다.

| 멈춤 | `state` 표식 | 사람이 하는 일 | 재개 잡에 싣는 것 |
|---|---|---|---|
| 후보 선택 | `state.design.candidates` | voice design 후보 오디오를 듣고 하나 고른다 | `flags.select_candidate` |
| 클립 검토 | `state.review.stage === "clips"` | 축별 통과 클립을 듣고 제외할 것을 고른다 | `review.decisions` |

클립 검토는 감정 루프가 **클론 전에** 멈추는 자리다. 결정은 축별
`{ approved, rejected, resample }`이고, 백오피스 API는 내용을 해석하지 않고 저장·중계만 한다.
worker 가 claim 에서 받아 런 state 폴더에 `clip-decisions.json`으로 떨궈 파이프라인에
`--clip-decisions`로 전달한다. 화면 쪽 기본값(미결정만 표시·기본 승인)은
[BACKOFFICE-UI.md](BACKOFFICE-UI.md) §7에 있다.

### base 오버라이드

`flags.base_reference_id`(+ 필수 `flags.voice_actor_name`)는 **새 런 한정** 플래그로, 임의의
base 보이스로 감정성우 세트를 만든다. worker 는 이 둘을 형식만 검사해 새 런의 argv로 옮기고,
`--resume`과 함께 오면 거부한다 — 이미 시작된 런의 base를 바꾸면 그 런에 이미 쌓인 클립·
centroid·임계가 전부 다른 화자의 것이 되기 때문이다. `voice_actor_name`을 강제하는 것은
만들어진 세트가 원장에 실존하는 성우로 귀속돼야 하기 때문이다.

### 청취 자산은 worker 가 올린다

후보 WAV와 검토 대상 클립 MP3는 **운영자 기계의 디스크에** 있고 화면은 백오피스 API만 본다.
그래서 소유권이 이렇게 갈린다.

1. worker 가 파일을 객체 저장소에 직접 넣는다. 키는
   **`generation-jobs/<job-id>/<name>`** — `runs/*`와 다른 접두다. HTTP 업로드 경로는 없다.
2. **DB 행은 만들지 않는다.** 없는 잡이면 저장소가 거절해 고아 객체를 막는다.
3. worker 가 스냅샷에 실을 **state 사본**을 만들어 그 안의 후보·클립에만 `object_key`를 접목한다
   (`with_candidate_assets` / `with_clip_review_assets`). **디스크의 `state.json` 원본은 손대지
   않는다** — 그 스키마의 주인은 파이프라인이고, 화면용 표시를 파일에 섞으면
   진실이 흐려진다.
4. 화면의 `<audio>`는 그 키로 `GET /objects?key=…`를 재생한다.

자산 이름은 후보가 `design-round-<N>-cand-<i>.wav`(라운드를 섞어 재설계 시 충돌을 막는다),
클립이 `clip-<클립id>.mp3`(클립 id가 축·세대·슬롯을 품어 전역 유일하다)다.
업로드 실패는 비치명이다 — 오디오가 없으면 화면에 재생 버튼이 안 뜰 뿐 잡은 계속 간다.

### 서빙에 올리기와 base 승격은 다른 행위다

"승격"이라는 말이 둘을 함께 가리키기 쉬워 구분해 둔다. 둘은 서로 다른 단계의 서로 다른 행위다.

| | 서빙에 올리기 | base 승격 |
|---|---|---|
| 무엇 | 승인한 감정 모델 후보를 발행본에 담아 제품 서빙에 올린다 | neutral 클론을 그 런의 base 보이스로 갈아 끼운다 |
| 어디 | 파이프라인 **밖**, Voices 화면에서 사람이 한다 | 파이프라인 **안**, Stage 3 자동 전이 |
| 코드 | `backoffice/backend/app/services/voice_publisher.py`(Publish) | `backoffice/backend/app/domain/voice/promotion.py` |
| 조건 | 사람이 인수 증거를 보고 후보를 승인해 초안에 담는다 | `config.base.promotion === "neutral_clone"` |

지금 서빙에 올리는 방법은 Voices 화면에서 후보 승인 → 초안 저장 → Publish 하나다(§발행은 2단계다).
`voice-backoffice accept-model`은 서빙을 바꾸지 않는다 — 인수 증거를 모으고, `--update-registry`면 그 요약을
원장 후보 행에 기록한다(`PATCH /voice-emotion-models/:id`의 `acceptance`).
base 승격의 설계 근거는 [`backoffice/backend/docs/pipeline-design.md`](../backoffice/backend/docs/pipeline-design.md)가 맡는다.

## 블라인드 평가

A/B 평가자는 화면의 Blind 뷰만 쓴다. 그 뷰는 백오피스 API 의 `GET /runs/:id/blind`를 읽는데,
이 응답에는 `condition`·`profile_id`가 **구조적으로 없다**(`runs_blind` 뷰에 그 컬럼이 없다).
점수는 `POST /runs/:id/evaluation`으로 그 자리에서 들어가 `run_evaluations`에 쌓인다.

**`evaluation.csv`는 더 이상 만들지 않는다.** JS 시절 `writeEvaluationCsv`·`writeSummary`는
이미 no-op 이었고(아무것도 저장하지 않았다), 읽는 코드도 없었다. 평가 수집은 화면이 맡는다.

디스크에 남는 `answer-key.json`·`manifest.json`·`calls.jsonl`과 실행 로그에는 조건과 성우를 판별할
정보가 있으므로 평가자에게 전달하지 않는다. 합본 `A-NN.mp3`·`B-NN.mp3`는 평가자에게 직접 건네도
되는 유일한 파일이다.

## 배포 경계

백오피스는 이미지 셋이다 — API(`backoffice/backend/Dockerfile` 의 `api` 단계, 기본), **worker**(같은 파일의 `worker`
단계), 화면(nginx). worker 는 구성(`docker-compose.yml` 의 `backoffice-worker`)에 들어 있고 파이프라인은 그 worker 가
띄우는 자식이다. 평가 명령은 worker 이미지 안에서나 운영자 PC 에서 CLI 로 돈다. 로컬 Compose의 PostgreSQL·MinIO는 제품 저장소의 로컬 인프라와 다른 포트·볼륨·버킷을 사용한다.

### API 이미지 (`backoffice/backend/Dockerfile`, `api` 단계 — 기본)

- **빌드 컨텍스트는 `backoffice/backend/` 다** — 저장소 루트가 아니다(`docker build -t voice-backoffice backoffice/backend`).
  루트를 컨텍스트로 쓰던 Node 이미지는 없어졌다.
- `python:3.12-slim` 위에 `uv sync --frozen --no-dev`로 짓는다. **`ml` extra 를 켜지 않으므로
  torch·speechbrain·parselmouth 가 들어오지 않고, ffmpeg 도 설치하지 않는다** — 이 프로세스는
  오디오를 만들지 않고 S3에서 흘려보내기만 한다.
- 이미지에 들어가는 것은 `app/`과 `resources/` 둘이다. 실행은 `voice-backoffice serve`(8788).
- **Fish 키는 있되 면은 둘이다.** `FISH_AUDIO_API_KEY` 는 후보 청취(`POST /voices/:id/audition`)와 목소리 디자인
  (`POST /voice-designs`·`/rounds`·`/clone`)만 쓴다.
  OpenAI 는 부르지 않는다. 생성·평가의 Fish·OpenAI 호출은 worker 와 그 자식이 한다.
- `VOICE_SVC_BASE`·`VOICE_SVC_BACKOFFICE_TOKEN` 으로 제품 API에 publish·retire 를 보내고 Studio 중계를 하며
  (클라우드에서는 제품 API 의 내부 주소 `voice.<namespace>:8787` — 이 이미지의 태스크가 그 주소에 닿아야 한다),
  `API_SVC_BASE_URL`·`API_SVC_ADMIN_TOKEN` 으로 retire 가드의 캐릭터 조회를 한다.
- 화면은 이 이미지에 들어가지 않는다 — nginx 이미지가 따로 짓는다.
- 저장 설정(`DATABASE_URL`·`S3_*`·`DATABASE_POOL_SIZE`)은 런타임 env로 받는다.

### worker 이미지 (`backoffice/backend/Dockerfile`, `worker` 단계)

- API 와 같은 패키지에 `uv sync --extra ml`(torch·torchaudio·speechbrain·soundfile·parselmouth·msgpack)과
  `ffmpeg`·`fonts-nanum`(커버 이미지 글꼴, `FFMPEG_FONT_PATH`)을 더한다. 실행은 `voice-backoffice worker`.
  torch·torchaudio 는 lock 버전 그대로 PyTorch **CPU 인덱스**에서 받고 CUDA 스택(nvidia-*·triton)은 설치하지 않는다
  (19.1GB → 4GB; 2026-10 faster-whisper 추가로 약 5GB). lock 의 torch 버전을 올리면 Dockerfile 의 `TORCH_VERSION`·`TORCHAUDIO_VERSION` 도 같이 올린다.
- **`/work`(`VOICE_WORK_ROOT`)는 캐시다.** 런 기록은 DB 잡 snapshot 과 S3 `generation-work/*` 이고
  (`backoffice/backend/docs/runner-protocol.md` §5), 재개 잡이 시작 전에 디스크를 채운다. 그래서 클라우드에서도
  공유 디스크(EFS) 없이 돈다. 볼륨은 화자 모델(`HF_HOME=/work/hf-cache`)과 인수·스트레스 음원 캐시를 데워 두는 용도다.
- `VOICE_LAB_RUNNER_ID` 를 고정한다(부팅 복구가 이름으로 잔해를 찾는다). 하트비트가 10분 끊긴 러너의 잡은 다음
  worker 가 닫는다.
- 자식은 같은 인터프리터로 띄운다(`python -m app.cli pipeline`).

### 운영자 PC (선택 — worker · 파이프라인 · 평가 명령)

구성의 worker 대신 소스 체크아웃에서 돌릴 수도 있다. 코드는 같고, 런 기록도 같은 DB·S3 로 간다.

- `uv sync --extra ml` — torch(CPU)·torchaudio·speechbrain·soundfile·parselmouth·msgpack 이
  여기서만 들어온다. 화자 임베딩과 운율 측정은 **in-process** 라 자식 Python 프로세스도
  jsonl 왕복도 없다.
- **ffmpeg·ffprobe 가 PATH 에 있어야 한다**(없으면 `FFMPEG_PATH`·`FFPROBE_PATH`로 절대경로를 준다).
  변환·probe·결합·커버 이미지가 전부 이 바이너리를 부른다.
- `.env` 는 저장소 루트(`voice-svc/`)에서 읽는다 — API 프로세스와 같은 로더(`app/config.py`의
  `load_repo_env`)이고 `APP_ENV` 오버레이도 같다.
- 런타임 스크래치(state·runs·results·HF 캐시)는 `VOICE_WORK_ROOT`(기본 `voice-svc/.voice-work`,
  gitignore) 아래에 쌓인다.

### 정적 이미지 (`backoffice/frontend/Dockerfile`)

- vite로 빌드한 뒤 nginx가 정적 파일만 서빙한다. **API를 프록시하지 않는다** — 화면이 백엔드를
  절대 URL로 부른다. 프록시를 두면 nginx가 백엔드의 경로 지도를 알아야 하고, 그 지도가
  계약과 따로 노는 세 번째 진실이 된다.
- **`VITE_*`는 빌드 시점에 번들에 박힌다.** 런타임 env로는 못 바꾼다. 백엔드 주소가 달라지면
  이미지를 다시 빌드해야 한다:

  ```powershell
  # compose로 — 값은 .env의 RUN_CATALOG_SERVER·API_TOKEN에서 온다
  docker compose build backoffice-web

  # 값을 직접 주려면
  docker build -f backoffice/frontend/Dockerfile `
    --build-arg VITE_RUN_CATALOG_BASE=https://runs.example.com -t backoffice-web .
  ```

  ARG는 둘이다 — `VITE_RUN_CATALOG_BASE`(백오피스 API), `VITE_API_TOKEN`. 기본값은 호스트에 공개된 로컬 포트다.
  제품 API 주소는 화면이 모른다(Studio 중계).

  **빌드 컨텍스트는 저장소 루트다** — pnpm 워크스페이스 락파일(`pnpm-lock.yaml`·
  `pnpm-workspace.yaml`)이 루트에 있어서다. 락파일 COPY 블록은 워크스페이스의 전 패키지
  매니페스트를 요구하는데, 지금 화면 빌드에 필요한 것은 둘뿐이다:

  ```dockerfile
  COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
  COPY backoffice/package.json backoffice/
  RUN pnpm install --frozen-lockfile --filter voice-svc
  ```

  `--filter voice-svc` 가 `api-tests`를 걸러 낸다. 워크스페이스에 화면이 의존하는 패키지가 늘면
  이 블록도 늘려야 하고, 빠뜨리면 `pnpm install` 단계에서야 락파일 불일치로 깨진다.

**두 이미지의 빌드 컨텍스트가 다르다.** API 는 `backoffice/backend/`, 화면은 저장소 루트다.
하나가 다른 하나의 파일을 볼 일이 없어졌기 때문이고, 그래서 API 이미지는 pnpm 을 아예 모른다.
