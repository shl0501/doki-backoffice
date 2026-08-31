# Architecture

이 저장소는 운영 화면과 실험 도구를 소유하고, 제품 서버는 외부 서비스로 취급한다.

## 실행 경계

| 구성 | 포트 | 책임 |
|---|---:|---|
| Backoffice Web | 8080/5173 | 운영·검수 UI |
| Backoffice API | 8788 | run 메타데이터, 평가, run 산출물, 생성 잡 우편함 |
| Voice Lab | 없음 | 생성·A/B 평가·분석 CLI |
| Voice Lab Runner | 없음 | 생성 잡 폴링·파이프라인 실행·state push CLI |
| 외부 product API | 8787 | 분류, 레시피, 성우와 TTS asset, Studio·폴백 평가 TTS |
| 외부 Fish API | 없음 | Voice Lab이 직접 부르는 TTS 합성 |

브라우저와 Voice Lab은 제품 API(8787)·백오피스 API(8788)를 HTTP/WS로 호출한다. 이 저장소는 product server 코드나 패키지를 import하지 않는다.

제품 API(8787)는 두 면이다 — 제품 면 `/api/v1/…`([product-api-v1.md](product-api-v1.md))과
성우 제작·운영의 backoffice 면 `/api/v1/backoffice/…`([backoffice-api-v1.md](backoffice-api-v1.md)).
이 저장소의 호출자는 화면(`backoffice/frontend/src/api/emotionVoice.js`)과
Voice Lab(`voice-lab/lib/product-api.mjs`) 둘이고, 양쪽 다 두 면을 쓴다.

```text
browser ── 제품 기능 ───────────────▶ 8787 product API
browser ── run 조회·평가 ──────────▶ 8788 Backoffice API ──▶ Backoffice DB/S3
browser ── 생성 잡 등록·조회 ──────▶ 8788 Backoffice API
Voice Lab ── 분류·레시피·성우 조회 ─▶ 8787 product API
Voice Lab ── 평가 TTS ──────────────▶ Fish Audio API
Voice Lab ── run 기록·산출물 ─────▶ 8788 Backoffice API
Voice Lab Runner ── 잡 폴링·state push ──▶ 8788 Backoffice API
```

제품 API(8787) 경유로 만든 오디오(과거 런·Studio 런)는 `audio_asset_id`로만 기록하고 제품 API(8787)에서 재생한다. Voice Lab이 직접 만든 줄별 오디오와 run 합본은 백오피스 API(8788)가 전용 S3의 `runs/*`에 두고 `object_key`로 기록한다.

평가 TTS는 Voice Lab 프로세스가 Fish를 직접 부른다. 요청 조립의 정본은 제품 API(8787)의
`GET /tts/recipe`([product-api-v1.md](product-api-v1.md) §`GET /tts/recipe`)이고, 키는 이
저장소 `.env`의 `FISH_AUDIO_API_KEY`다. 레시피가 없으면 평가를 돌리지 않는다 — 기본값을 지어내지 않는다.
**백오피스 API(8788)는 어느 경로에서도 키를 갖지 않는다.**

### 저장소는 분리돼 있다

백오피스 API(8788)는 **전용 PostgreSQL·S3**를 쓴다. 제품 서버(8787)의 저장소와는 물리적으로도 논리적으로도
분리돼 있고, 두 백엔드는 HTTP로만 만난다 — 들어오는 `PUT /runs/:id/studio-session`,
나가는 `audio_asset_id` 조회(제품 API(8787) 경유 런에 한한다. voice-lab이 직접 만든 줄별
오디오는 `runs/*`의 `object_key`다). run 메타데이터와 run이 직접 만든 산출물의 읽기·쓰기는 백오피스
API(8788)가 단독으로 소유한다(스키마 설계는 [DB-SCHEMA.md](DB-SCHEMA.md)).

`DATABASE_URL`·`S3_BUCKET`이 없으면 이 노드는 뜨지 않는다. 빈 카탈로그를 조용히 내주는 것보다
부팅 실패가 낫다.

### 코드 접점 0 정책

`auth.mjs`·`cors.mjs` 같은 경계 유틸은 이 저장소 안에 두고 공유 패키지로 빼지 않는다 —
소스를 공유하는 순간 배포와 버전이 얽히고, "공유 유틸"이 한 번 생기면 그 뒤로 무엇이든
그리로 흘러간다. 공유하고 싶은 것이 생기면 소스가 아니라 API로 내보낸다.

CORS 쪽은 정책이 하나 더 붙는다. **허용 오리진은 `ALLOWED_ORIGINS`로 명시해서 받고
`*`를 기본값으로 두지 않는다** — `*`면 토큰이 있어도 아무 페이지나 브라우저를 시켜 이 API를
부를 수 있다. 컨테이너를 둘로 나눠 배포하므로 화면(nginx)과 이 프로세스는 실제로 다른
오리진이고, CORS는 장식이 아니라 동작 조건이다.

이 정책은 주장이 아니라 검사다. `backoffice/backend/tests/api-boundary.test.mjs`가 백오피스의
import 그래프를 정적으로 훑어 `fish-audio-server`·`../server/…` 계열 참조가 하나도 없음을
단언한다. 같은 테스트가 프론트/백엔드 상호 침범(화면이 `pg`를 끌거나 백엔드가 `react`를 끄는 것)도
막는다. 한계도 분명하다 — **동적 import(`await import("pg")`)는 잡히지 않는다.** 백엔드가
`pg`·`@aws-sdk`를 동적으로 부르는 것이 그 예외이고, 무거운 것을 지연 로딩하는 규약이다.

### `API_TOKEN`을 제품 API(8787)와 공유하는 이유

백오피스 API(8788)는 제품 API(8787)와 **같은 `API_TOKEN` 값**을 검사한다. 화면이 토큰 하나만 들고 두 백엔드에 모두
붙기 위해서다. 브라우저에 박히는 것은 `VITE_API_TOKEN` 하나이고, 토큰을 둘로 나누면 빌드 인자·
배포 시크릿·프론트 코드가 전부 두 벌이 된다.

백오피스 API(8788) 자체는 과금하지 않는다(Fish·OpenAI를 부르지 않는다). 그래도 토큰을 거는 것은 런 기록·
정답지·채점 결과가 사내 자료이고, 생성 잡을 넣는 **쓰기 면**이기도 하기 때문이다.

`API_TOKEN`이 없으면 검사를 끄되 부팅 때 크게 경고한다 — 로컬에서 바로 돌려보는 흐름을 막지
않으면서, 열린 상태를 모르고 지나치지 않게 한다.

제품 API(8787)의 backoffice 면은 `BACKOFFICE_TOKEN`을 요구하되 그 값이 없으면 `API_TOKEN`으로
연다. 이 저장소는 아직 폴백에 얹혀 한 토큰만 보내며, 분리는 [ROADMAP](ROADMAP.md) §2.6이다.

## 코드 경계

- `backoffice/frontend`는 정적 브라우저 코드이며 DB·S3 드라이버를 import하지 않는다.
- `backoffice/backend`는 화면 코드를 import하지 않고 run 스키마와 객체 저장소를 단독 소유한다.
  **API 프로세스는 정적 파일도 서빙하지 않는다** — 화면은 nginx가 따로 내주고 이 API를 URL로만
  안다. 그래서 이 프로세스와 화면 사이에도 코드 접점이 없다.
- `voice-lab`은 8787(제품 API)과 8788(백오피스 API)의 API client만 사용하며 두 서비스의 디스크나 패키지를 참조하지 않는다.
- Voice Lab의 실험용 분류·프로필 검증 규칙은 `voice-lab/lib/internal`에 고정한다. 제품과의 호환성은 공유 소스가 아니라 API 계약 테스트로 확인한다.

### 커밋되는 데이터 클래스

코드도 산출물도 아니면서 저장소에 커밋되는 데이터가 있다. 실행할 때마다 다시 만들면 비용
(외부 API 호출)이 들거나 결과가 흔들려서, **한 번 만들고 고정해 두는 입력**이다.
`voice-lab/data/` 아래가 그 자리다.

| 경로 | 무엇 |
|---|---|
| `voice-lab/data/axis-validation/` | 축 검증 세트 |
| `voice-lab/data/emotion-reference/` | 감정 기준 통계 |
| `voice-lab/data/classification/` | 분류 실험 데이터 |
| `voice-lab/data/calibration/speaker-calibration.<lang>.json` | 화자 보정 아티팩트 |

**화자 보정 아티팩트**는 `node voice-lab/tools/build-speaker-calibration.mjs`가 만들고
(`--out` 기본값이 위 경로다), 파이프라인 Stage 1이 `calibration.artifact` 설정으로 로드한다.
로드에 성공하면 그 런은 보정을 위한 TTS를 한 번도 부르지 않는다 — 이것이 아티팩트를 커밋하는
이유다. 아티팩트의 `meta`에는 생성 조건(임베딩 모델·검색 조건·통계 파라미터)이 들어 있고,
로드 시 현재 config와 대조해 **불일치하면 차단한다.** 다른 조건으로 만든 임계를 조용히 쓰는
것이 가장 나쁜 실패이기 때문이다. 형식은 `docs/JSON-FORMATS.md`, 설계 근거는
`voice-lab/docs/emotion/calibration.md`가 맡는다.

## 생성 잡

Generation 파이프라인은 화면에서 트리거하고 운영자 머신에서 실행한다. 백오피스 API(8788)는 잡 우편함이다 — 잡 행을 저장·중계만 하고 Fish·OpenAI를 부르지 않는다(과금 0 유지). API 키는 러너(`voice-lab/runner`, `pnpm voice-lab:runner`)에만 있다.

- 잡 1건 = 파이프라인 프로세스 1회 실행. `awaiting_user` 응답(후보 선택·클립 검토·재개)은 기존 잡 수정이 아니라 `resume` 플래그를 담은 새 잡 등록이다.
- DB의 잡 상태는 화면용 미러이고, 디스크의 `voice-lab/state/<run-id>/state.json`이 진실이다. `queued`는 실행 중을 의미하지 않는다 — 러너가 오프라인일 수 있고 화면은 heartbeat로 이를 표시한다.
- 설정은 경로가 아니라 세트 이름으로만 오간다. 러너가 자기 디스크의 `generation/config/pipeline-config.<set>.json` allowlist에 매핑한다.

### 사람이 멈추는 자리는 둘이다

`awaiting_user`는 한 종류가 아니다. 어느 쪽인지는 `snapshot.state.review.stage`가 말한다.

| 멈춤 | `state` 표식 | 사람이 하는 일 | 재개 잡에 싣는 것 |
|---|---|---|---|
| 후보 선택 | `state.design.candidates` | voice design 후보 오디오를 듣고 하나 고른다 | `flags.select_candidate` |
| 클립 검토 | `state.review.stage === "clips"` | 축별 통과 클립을 듣고 제외할 것을 고른다 | `review.decisions` |

클립 검토는 감정 루프가 **클론 전에** 멈추는 자리다. 결정은 축별
`{ approved, rejected, resample }`이고, 백오피스 API(8788)는 내용을 해석하지 않고 저장·중계만 한다.
러너가 claim에서 받아 런 state 폴더에 `clip-decisions.json`으로 떨궈 파이프라인에
`--clip-decisions`로 전달한다. 화면 쪽 기본값(미결정만 표시·기본 승인)은
[BACKOFFICE-UI.md](BACKOFFICE-UI.md) §7에 있다.

### base 오버라이드

`flags.base_reference_id`(+ 필수 `flags.voice_actor_name`)는 **새 런 한정** 플래그로, 임의의
base 보이스로 감정성우 세트를 만든다. 러너는 이 둘을 형식만 검사해 새 런의 argv로 옮기고,
`--resume`과 함께 오면 거부한다 — 이미 시작된 런의 base를 바꾸면 그 런에 이미 쌓인 클립·
centroid·임계가 전부 다른 화자의 것이 되기 때문이다. `voice_actor_name`을 강제하는 것은
만들어진 세트가 원장에 실존하는 성우로 귀속돼야 하기 때문이다.

### 청취 자산은 러너가 올린다

후보 WAV와 검토 대상 클립 MP3는 **운영자 기계의 디스크에** 있고 화면은 백오피스 API(8788)만 본다.
그래서 소유권이 이렇게 갈린다.

1. 러너가 파일을 `PUT /generation-jobs/:id/assets/:name`으로 올린다. 키는
   **`generation-jobs/<job-id>/<name>`** — `runs/*`와 다른 접두다.
2. 백오피스 API(8788)는 S3에 넣기만 하고 **DB 행을 만들지 않는다.** 없는 잡이면 404를 돌려 고아 객체를
   막는다.
3. 러너가 스냅샷에 실을 **state 사본**을 만들어 그 안의 후보·클립에만 `object_key`를 접목한다
   (`withCandidateAssets` / `withClipReviewAssets`). **디스크의 `state.json` 원본은 손대지
   않는다** — 그 스키마의 주인은 파이프라인이고, 백오피스 API(8788)용 표시를 파일에 섞으면
   진실이 흐려진다.
4. 화면의 `<audio>`는 그 키로 `GET /objects?key=…`를 재생한다.

자산 이름은 후보가 `design-round-<N>-cand-<i>.wav`(라운드를 섞어 재설계 시 충돌을 막는다),
클립이 `clip-<클립id>.mp3`(클립 id가 축·세대·슬롯을 품어 전역 유일하다)다.
업로드 실패는 비치명이다 — 오디오가 없으면 화면에 재생 버튼이 안 뜰 뿐 잡은 계속 간다.

### "승격"이라는 말이 두 곳에서 쓰인다

혼동을 막기 위해 구분해 둔다. 둘은 서로 다른 단계의 서로 다른 행위다.

| | serving 승격 | base 승격 |
|---|---|---|
| 무엇 | 만들어진 감정 모델을 실제 서빙 대상으로 올린다 | neutral 클론을 그 런의 base 보이스로 갈아 끼운다 |
| 어디 | 파이프라인 **밖**, 사람 주도 CLI | 파이프라인 **안**, Stage 3 자동 전이 |
| 코드 | `voice-lab/tools/accept-emotion-model.mjs` | `voice-lab/generation/promotion.mjs` |
| 조건 | 사람이 인수 증거를 보고 결정 | `config.base.promotion === "neutral_clone"` |

serving 승격은 여전히 사람 주도 CLI다 — 자동화하지 않는다.
base 승격의 설계 근거는 `voice-lab/docs/generation/pipeline-design.md`가 맡는다.

## 블라인드 평가

A/B 평가자는 `A-NN.mp3`, `B-NN.mp3`, `evaluation.csv`만 받는다. `answer-key.json`, `manifest.json`, `calls.jsonl`, 실행 로그에는 조건과 성우를 판별할 정보가 있으므로 평가자에게 전달하지 않는다.

## 배포 경계

Backoffice API와 Web은 별도 이미지다. Voice Lab과 그 러너는 운영 CLI이고 서비스 이미지에 포함하지 않는다. 로컬 Compose의 PostgreSQL·MinIO는 product server 인프라와 다른 포트·볼륨·버킷을 사용한다.

### API 이미지 (`backoffice/backend/Dockerfile`)

- **ffmpeg가 없다.** 이 프로세스는 오디오를 만들지 않고 S3에서 흘려보내기만 한다.
- **키도 없다.** Fish·OpenAI를 부르지 않으므로 과금 경로가 아예 없다. 키가 없다는 사실이
  "과금 0"의 물리적 보증이다. 평가 배치가 Fish를 직접 부르는 경우에도 마찬가지다 —
  키는 이 저장소 `.env`를 읽는 CLI 프로세스(생성 파이프라인·러너·평가 배치)에만 있다.
- 화면은 이 이미지에 들어가지 않는다 — nginx 이미지가 따로 짓는다.
- 저장 설정(`DATABASE_URL`·`S3_*`)은 런타임 env로 받는다.

### 정적 이미지 (`backoffice/frontend/Dockerfile`)

- vite로 빌드한 뒤 nginx가 정적 파일만 서빙한다. **API를 프록시하지 않는다** — 화면이 백엔드를
  절대 URL로 부른다. 프록시를 두면 nginx가 두 백엔드의 경로 지도를 알아야 하고, 그 지도가
  계약과 따로 노는 세 번째 진실이 된다.
- **`VITE_*`는 빌드 시점에 번들에 박힌다.** 런타임 env로는 못 바꾼다. 백엔드 주소가 달라지면
  이미지를 다시 빌드해야 한다:

  ```powershell
  # compose로 — 값은 .env의 EMOTION_VOICE_SERVER·RUN_CATALOG_SERVER·API_TOKEN에서 온다
  docker compose build backoffice-web

  # 값을 직접 주려면
  docker build -f backoffice/frontend/Dockerfile `
    --build-arg VITE_EMOTION_VOICE_BASE=https://api.example.com `
    --build-arg VITE_RUN_CATALOG_BASE=https://runs.example.com -t backoffice-web .
  ```

  ARG는 셋이다 — `VITE_EMOTION_VOICE_BASE`(제품 API 8787), `VITE_RUN_CATALOG_BASE`(백오피스 API 8788),
  `VITE_API_TOKEN`. 기본값은 호스트에 공개된 로컬 포트다.

### 두 Dockerfile이 공유하는 제약

**빌드 컨텍스트는 저장소 루트다.** pnpm 워크스페이스 락파일(`pnpm-lock.yaml`·
`pnpm-workspace.yaml`)이 루트에 있어서 서브디렉터리를 컨텍스트로 잡으면 락파일이 안 보인다.
`docker build`를 손으로 부를 때도 컨텍스트는 루트여야 한다.

**락파일 COPY 블록은 두 파일에서 함께 고친다.** `--frozen-lockfile` 대조는 워크스페이스의
**전 패키지 매니페스트**를 요구한다. 지금은 셋이다:

```dockerfile
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY backoffice/package.json …
COPY voice-lab/package.json voice-lab/package.json
```

워크스페이스에 패키지가 늘면 두 Dockerfile의 이 블록을 **같이** 늘려야 한다. 한쪽만 고치면
그 이미지의 빌드가 락파일 불일치로 깨진다 — 그것도 `pnpm install` 단계에서야 깨지므로
빌드 시간을 다 쓰고 나서 실패한다.
