# voice-svc 백오피스

내부 관리 화면, 백오피스 API, Voice Lab을 함께 관리하는 저장소다. 제품 API(제품 저장소 `sm-doki-labs/voice-svc`)와는 HTTP/WS로만 연결된다.

## 구성

- `backoffice/frontend`: React+Vite 관리 화면
- `backoffice/backend`: PostgreSQL+S3 기반 백오피스 API — run 카탈로그, 생성 잡 우편함, 잡 청취 자산, **Voice 제작 원장**
- `voice-lab`: 제품 API와 백오피스 API의 run 카탈로그를 사용하는 생성·평가 도구
- `voice-lab/runner`: 화면에서 등록한 생성 잡을 운영자 머신에서 실행하는 러너(`pnpm.cmd voice-lab:runner`)
- `api-tests`: Fish Audio TTS API 파라미터 탐침 CLI와 그 자동 테스트

백오피스 API의 책임은 넷이다 — run 메타데이터·평가·산출물, **생성 잡 우편함**(잡을 저장·중계만 한다),
**잡 청취 자산**(러너가 올린 후보 오디오·검토 클립을 S3의 `generation-jobs/*`에 두고 `GET /objects`로
재생한다), **Voice 제작 원장**(성우 UUID 발급·baseline·감정 정의·후보 검수·draft·publish/retire·후보 청취).
제품 API에는 publish 로 넘긴 발행본만 있다. 백오피스 API의 과금 경로는 후보 청취 하나다. 경계는
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), 계약은
[backoffice/backend/docs/contract/v1.md](backoffice/backend/docs/contract/v1.md)에 있다.

## 로컬 실행

```powershell
Copy-Item .env.example .env
pnpm.cmd install --frozen-lockfile
docker compose up -d postgres minio minio-init
pnpm.cmd db:apply
pnpm.cmd db:seed-voices
pnpm.cmd serve
pnpm.cmd dev
```

전체 컨테이너는 `docker compose up -d --build`로 실행한다. 최초 한 번은 다음 명령으로 스키마를 적용한다.

```powershell
docker compose run --rm backoffice-api node backoffice/backend/commands/apply-database.mjs
docker compose run --rm backoffice-api node backoffice/backend/commands/seed-voices.mjs
```

화면의 Runs·Scores·GenerationJobs·Voices는 백오피스 API만 있으면 뜬다. Studio(제작실)는 `VITE_EMOTION_VOICE_BASE`가 가리키는 제품 API가 필요하다. Blind는 런 데이터를 백오피스 API에서 읽고, 제품 API를 거친 런(`audio_asset_id`)의 오디오는 제품 API에서 재생한다. 화면 설계는 [docs/BACKOFFICE-UI.md](docs/BACKOFFICE-UI.md)에 있다.

## Voice Lab CLI

```powershell
pnpm.cmd voice-lab            # 생성 파이프라인 (voice-lab/run-pipeline.mjs)
pnpm.cmd voice-lab:runner     # 생성 잡 러너 — 잡을 폴링해 파이프라인을 돌린다
pnpm.cmd fish-voice-router    # A/B 배치 실행 (voice-lab/tools/run-ab-batch.mjs)
```

이 셋과 백오피스 API의 후보 청취(`POST /voices/:id/audition`)가 외부 API를 부른다(과금 있음).

## 환경 변수

`.env.example`을 복사해 채운다. 외부 키는 Voice Lab과 백오피스 후보 청취 경로에 필요하며, 정확한 범위는 아래 표를 따른다.

| 변수 | 누가 쓰나 | 없으면 |
|---|---|---|
| `API_TOKEN` | 백오피스 API + 화면 (제품 API와 **같은 값**) | 인증을 끄고 경고 |
| `DATABASE_URL` · `S3_*` | 백오피스 API | 백엔드가 뜨지 않는다 |
| `RUN_CATALOG_SERVER` | Voice Lab → 백오피스 API, compose 화면 빌드(`VITE_RUN_CATALOG_BASE`) | 기본 `http://127.0.0.1:8788` |
| `EMOTION_VOICE_SERVER` · `VOICE_SVC_BASE` | Voice Lab·compose 화면 빌드(`VITE_EMOTION_VOICE_BASE`) → 제품 API · 백오피스 API → 제품 API publish/retire/레시피(`VOICE_SVC_BASE`) | 기본 `http://127.0.0.1:8787`. `VOICE_SVC_BASE`는 `EMOTION_VOICE_SERVER`로 폴백 |
| `VOICE_SVC_BACKOFFICE_TOKEN` | 백오피스 API → 제품 API의 backoffice 면(`/api/v1/backoffice`) | `API_TOKEN`으로 폴백(부팅 경고) |
| `FISH_AUDIO_API_KEY` | Voice Lab(생성 파이프라인·러너·평가 배치) · api-tests · **백오피스 API의 후보 청취** | TTS 경로 실패, 청취는 503 |
| `OPENAI_API_KEY` | Voice Lab (분류·임베딩) | 해당 경로 실패 |
| `GEMINI_API_KEY` | Voice Lab의 Gemini 경로 — 축 검증 세트 생성(`tools/build-axis-validation-set.mjs`), 라벨 상한 프로브(`tools/probe-label-ceiling.mjs`), 분류 벤치(`tools/classify-latency-bench.mjs`·`classify-context-bench.mjs`), Gemini 텍스트 임베딩(`lib/text-embed-client.mjs`) | 그 도구들이 "GEMINI_API_KEY가 없습니다"로 중단 |

## 검증

```powershell
pnpm.cmd test
pnpm.cmd build
docker compose config
```

백오피스 DB·S3를 다른 인프라로 옮기는 도구는 `pnpm.cmd storage:migrate`(`backoffice/backend/commands/migrate-storage.mjs`)이고, 사용법은 그 파일 머리 주석에 있다.
