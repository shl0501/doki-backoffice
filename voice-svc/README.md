# voice-svc 백오피스

내부 관리 화면과 백오피스 백엔드를 함께 관리하는 저장소다. 제품 API(제품 저장소 `sm-doki-labs/voice-svc`)와는 HTTP/WS로만 연결된다.

## 구성

- `backoffice/frontend`: React+Vite 관리 화면 (pnpm)
- `backoffice/backend`: **Python 3.12 + uv** 프로젝트 하나. FastAPI 백오피스 API와 생성 worker·
  파이프라인·평가 명령이 전부 여기 있고, 진입점은 `voice-backoffice <명령>` 하나다
- `api-tests`: Fish Audio TTS API 파라미터 탐침 CLI와 그 자동 테스트 (Node, 별도 워크스페이스)
- `archive/voice-lab-research-20260916/`: 옛 Voice Lab 의 **연구·실험 자료**(축 검증, 임베딩 프로브,
  분류 벤치, 감정 오디오 프로브와 그 데이터·문서). 읽기 전용 기록이며 테스트·린트·이미지에서 빠진다.
  경로별 SHA-256 은 그 안의 `MANIFEST.md` 에 있다

백오피스 API의 책임은 넷이다 — run 메타데이터·평가·산출물, **생성 잡 우편함**(폐기 2026-10-21 — 옛 잡을 읽고 닫기만 한다),
**잡 청취 자산**(worker 가 올렸던 후보 오디오·검토 클립을 S3의 `generation-jobs/*`에 두고 `GET /objects`로
재생한다), **Voice 제작 원장**(성우 UUID 발급·baseline·**base 후보**·감정 정의·후보 검수·draft·publish/retire·후보 청취·**목소리 디자인**).
제품 API에는 publish 로 넘긴 발행본만 있다. 백오피스 API의 과금 면은 둘 — 후보 청취와 목소리 디자인
(지시문 → Fish voice-design 후보 → 고른 후보 클론 → baseline)이다. 경계는
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), 계약은
[backoffice/backend/docs/contract/v1.md](backoffice/backend/docs/contract/v1.md)에 있다.

> **Node 백엔드와 `voice-lab/` 패키지는 없어졌다.** 무엇이 어디로 갔는지, 의도적으로 바꾼 동작이
> 무엇인지는 [backoffice/MIGRATION.md](backoffice/MIGRATION.md)에 있다.

## 로컬 실행

```powershell
Copy-Item .env.example .env
docker compose up -d postgres minio minio-init

# 백엔드 (backoffice/backend 에서)
uv sync
uv run voice-backoffice db-apply
uv run voice-backoffice seed-voices
uv run voice-backoffice seed-emotion-scripts   # 감정 대본(ko) — Stage 3 가 읽는 표
uv run voice-backoffice serve          # 8788

# 화면 (저장소 루트에서)
pnpm.cmd install --frozen-lockfile
pnpm.cmd dev                            # 5173
```

전체 컨테이너는 `docker compose up -d --build`로 실행한다. API 이미지의 빌드 컨텍스트는
`backoffice/backend/`다. 최초 한 번은 다음 명령으로 스키마를 적용한다.

```powershell
docker compose run --rm backoffice-api voice-backoffice db-apply
docker compose run --rm backoffice-api voice-backoffice seed-voices
docker compose run --rm backoffice-api voice-backoffice seed-emotion-scripts
```

화면은 백오피스 API 하나만 부른다. Runs·Scores·GenerationJobs·Voices는 백오피스 API만 있으면 뜬다. Studio(제작실)와 제품 API를 거친 런(`audio_asset_id`)의 Blind 오디오는 백오피스 API 의 **Studio 중계**(`/api/v1/studio/*`)를 거치므로, 백오피스 API 가 `VOICE_SVC_BASE`의 제품 API 에 닿아야 한다(제품 API 는 내부 전용 — 브라우저가 직접 부르지 않는다). 화면 설계는 [docs/BACKOFFICE-UI.md](docs/BACKOFFICE-UI.md)에 있다.

## Voice 생성 방식 — base 하나 (감정 클론 생성 잡은 폐기)

발행 후보는 Voice 상세 › **후보 만들기**에서 baseline 을 그대로 올려 만든다(`POST /voices/:id/baselines/:baseline_id/base-candidate`,
Fish 과금 없음). 그다음 후보 검수 → 발행이다. 제품이 drama-3 + 목소리 하나 + 감정 지시문으로 말하므로 감정마다
만들 모델이 없다 — 근거는 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) §Voice 생성 방식.

s2.1 감정 클론 생성 잡(worker·파이프라인)은 **2026-10-21 폐기**됐다. 새 잡·재개는 `410` 이고, `backoffice-worker`
는 compose profile `legacy-worker` 로 빠져 `docker compose up` 이 띄우지 않는다. 아래 "운영자 PC" 절과 파이프라인
설명은 옛 런 기록을 해석하기 위해 남긴다.

## 운영자 PC 에서 돌릴 때 (선택) — worker·파이프라인·평가 명령

API 는 컨테이너로 돌지만 **생성과 평가는 운영자 기계에서 돈다.** 그 기계에만 ML 의존과 ffmpeg,
Fish·OpenAI 키가 있다.

```powershell
cd backoffice\backend
uv sync --extra ml        # torch(CPU)·torchaudio·speechbrain·soundfile·parselmouth·msgpack
```

- **ffmpeg·ffprobe 가 PATH 에 있어야 한다.** 없으면 `.env`의 `FFMPEG_PATH`·`FFPROBE_PATH`에
  절대경로를 넣는다. 변환·probe·결합·커버 이미지가 이 바이너리를 부른다.
- **`.env` 는 저장소 루트(`voice-svc/`)에서 읽는다** — API 프로세스와 같은 로더다.
- 화자 임베딩(ECAPA)과 운율 측정은 **같은 프로세스 안의 모듈**이다. 별도 Python venv 도
  jsonl 왕복도 없다. 체크포인트는 처음 한 번 내려받아 `<VOICE_WORK_ROOT>/hf-cache/` 에 캐시된다
  (`VOICE_ML_CACHE_DIR`로 옮길 수 있다).
- `msgpack` 은 Fish 가 `reference_id` 를 거부할 때 쓰는 인라인 레퍼런스 경로에 필요하다.
  없으면 일회용 부트스트랩 클론으로 폴백하는데 **모델 생성 1회가 더 든다.**

## CLI — `uv run voice-backoffice <명령>`

`backoffice/backend/` 에서 돌린다. 옛 pnpm 스크립트와의 대응은 다음과 같다.

| 옛 명령 | 지금 | 하는 일 |
|---|---|---|
| `pnpm serve` | `serve` | 백오피스 API (8788) |
| `pnpm db:apply` | `db-apply` | `app/db/schema/*.sql` 적용 (멱등) |
| `pnpm db:seed-voices` | `seed-voices` | 고정 UUID 성우 seed 적재 |
| — | `seed-emotion-scripts` | 언어별 감정 대본 seed 적재(`emotion_script_lines`) |
| `pnpm storage:migrate` | `migrate-storage` | DB·버킷 이전 (기본 dry-run) |
| `pnpm voice-lab` | `pipeline --config=<세트> --voice-id=<uuid>` | 생성 파이프라인 1회 |
| `pnpm voice-lab:runner` | `worker` | 잡 폴링 → 파이프라인 자식 프로세스 |
| `pnpm fish-voice-router` | `ab-batch --voice-id=<uuid>` | 블라인드 A/B 배치 |
| `tools/eval-battery.mjs` | `battery --voice-id=<uuid>` | 여러 시나리오 A/B + 통합 채점 |
| `tools/score-router-run.mjs` | `score-speaker --run-id=<id> --profile=` 또는 `--profile-run=` | 화자 유사도 채점 |
| `tools/score-prosody-run.mjs` | `score-prosody --runs=<id>[,<id>]` | 억양 구간 채점 |
| `tools/accept-emotion-model.mjs` | `accept-model --config=<세트> --voice-id=` | 인수 증거 수집 (리포트만) |
| `tools/prosody-stress-test.mjs` | `stress-test --config=<세트> --voice-id=` | 억양 스트레스 게이트 (실패 시 exit 2) |
| `tools/prune-registry.mjs` | `prune-registry --config=<세트> --voice-id= [--apply]` | 활성 상한 초과 모델 정리 |
| `tools/apply-asset-deletions.mjs` | **없앴다** | 오디오 삭제 대기열 — 폐기 |

세트·성우를 고르는 방식이 바뀌었다. **설정은 세트 이름만**(`--config=3ai`, 임의 경로 불가),
**성우는 UUID**(`--voice-id=…`)다. 옛 `--set`/`--voice-set`/`--profiles`는 안내와 함께 거절한다.

`pipeline` 과 평가 명령은 옛 `--flag=value` argv 를 그대로 받는다. `--help` 로 플래그 목록을 본다.

### 파이프라인 플래그

| 플래그 | 뜻 |
|---|---|
| `--config=<세트>` | `resources/voice/config/pipeline-config.<세트>.json`. 재개에서도 state 의 값보다 우선한다 |
| `--voice-id=<uuid>` | 원장의 Voice. 레지스트리를 읽고 쓰는 열쇠다 |
| `--dry-run` | 호출 계획·예산만 출력 (네트워크·키 없이 돈다) |
| `--resume=<run-id>` | 중단 지점부터 재개 |
| `--stage=<이름>` | `calibration`\|`design-base`\|`emotion-loop`\|`finalize` 하나만 |
| `--select-candidate=<n>` / `--auto-select` | Stage 2 후보 선택 |
| `--run-id=<id>` | 새 런의 ID. worker 가 `state.json` 경로를 자식보다 먼저 알기 위해 준다 |
| `--base-reference-id=<id>` | **새 런 한정** base 오버라이드. `set_name`·`output_file`이 `-b<앞 8자>`로 파생된다. `--resume`과 함께 쓸 수 없다 |
| `--voice-actor-name=<이름>` | 제작 이력이 달릴 원장 성우. `--base-reference-id`와 짝으로만 |
| `--seed-calibration-from=<run-id>` | 기존 런의 보정 결과를 복사하고 Stage 2로 건너뛴다 |
| `--rebuild-axis=<csv>` `--rebuild-mode=recollect\|reclone` | 지정한 감정축의 새 세대. `--resume`과 함께만 |
| `--clip-decisions=<경로>` | 클립 검토 결정 JSON. 검토 멈춤의 재개와 함께 |

### 멈춤 지점 — 두 종류

파이프라인이 `awaiting_user`로 멈추는 자리는 둘이다.

1. **Stage 2 후보 선택** — voice-design 후보를 듣고 고른다. (화면의 생성 잡은 늘 baseline 을 base 로 넘겨 이 단계를
   건너뛴다. 화면에서 새 목소리를 디자인하는 길은 Voice › 새 Voice/개요의 **목소리 디자인** 이다 — 파이프라인과 별개.)
   `--resume=<id> --select-candidate=<n>` 또는 `--auto-select`로 재개한다.
2. **Stage 3 클립 검토**(`emotion_loop.human_review`) — 클론 전에 축별 통과 클립을 듣고
   승인/제외/추가 샘플링을 정한다. `--resume=<id> --clip-decisions=<경로>`로 재개한다.
   결정 안 된 클립이 남으면 다시 멈춘다 — 재수집분도 반드시 사람을 거친다.

`needs_attention`은 멈춤이 아니라 "일부 축이 접힌 채 끝남"이다. 접힌 축의 재료·정의를 손본 뒤
`--resume`하면 그 축만 다시 시도한다.

화면에서 등록한 잡이면 이 명령들을 손으로 칠 일은 없다 — 재개는 `flags.resume` 을 담은 **새 잡 등록**이고
worker 가 같은 argv 를 만든다. 자세한 규약은
[backoffice/backend/docs/runner-protocol.md](backoffice/backend/docs/runner-protocol.md),
파이프라인 설계는
[backoffice/backend/docs/pipeline-design.md](backoffice/backend/docs/pipeline-design.md)에 있다.

### 판정 로직 요약

- **T_op** = max(EER 임계값 + margin(0.05), μ_diff + 3σ_diff) — 세트 config 의
  `calibration.margin`/`sigma_mult`
- **재앵커링**: 보정은 일본어, 운용은 한국어이므로 base 클론의 KO within 분포 p10이 T_op+0.02
  미만이면 비율 보정. 보정값이 diff 대역(μ+2σ)까지 내려가면 실패로 중단
- **클립 통과** = cosine(base centroid) ≥ T_op AND 길이 ≥ `emotion_loop.min_clip_seconds`
- **최종 게이트** = 감정 클론 모델로 held-out 대본 4줄 생성 → mean ≥ T_op AND min ≥ T_op−0.03.
  실패 시 최저 클립 제외 후 1회 재클론

## 산출물이 남는 자리

런타임 스크래치는 `VOICE_WORK_ROOT`(기본 `voice-svc/.voice-work`, gitignore) 아래에 있다.

| 경로 | 무엇 |
|---|---|
| `<work>/state/<run-id>/state.json` | 중단·재개의 단일 진실. 원자적 교체, **경로는 작업 루트 기준 상대** |
| `<work>/state/<run-id>/runner.log` | 자식 stdout/stderr 전문 |
| `<work>/runs/<run-id>/` | 클립·`report.json`·`similarity-report.md`, 재생성 가능한 것은 `.work/` |
| `<work>/results/<실행시각>/` | A/B 배치의 세그먼트·합본. 채점 명령의 복원 캐시(`manifest.json`)도 여기 |
| `<work>/hf-cache/` | 화자 임베딩 체크포인트 |

커밋되는 산출물은 `backoffice/backend/resources/voice/artifacts/emotion-voices.<세트>.json` 하나다
(finalize 가 쓴다. 경로는 config 의 `output_file`이 정한다).

**A/B 런의 정본은 DB·S3다.** 줄별 오디오·합본·호출 증거·정답지는 백오피스 저장소에 들어가고,
평가 점수는 화면의 Blind 뷰가 `POST /runs/:id/evaluation`으로 넣는다 — `evaluation.csv` 는 만들지 않는다.
블라인드 평가자는 Blind 뷰만 쓴다. `answer-key`·`manifest.json`·실행 로그에는 조건을 판별할 정보가
있으므로 평가자에게 주지 않는다([Architecture §블라인드 평가](docs/ARCHITECTURE.md#블라인드-평가)).

## 환경 변수

`.env.example`을 복사해 채운다. 값은 이 표에 적지 않는다.

| 변수 | 누가 쓰나 | 없으면 |
|---|---|---|
| `API_TOKEN` | 백오피스 API + 화면(`VITE_API_TOKEN`). 제품 API 토큰과 같을 필요 없다 | 인증을 끄고 경고 |
| `ALLOWED_ORIGINS` | 백오피스 API의 CORS allowlist + Studio 소켓의 Origin 검사 | Vite dev 오리진 하나. `*`는 거절한다 |
| `DATABASE_URL` · `S3_*` | 백오피스 API · worker · 평가 명령 | 백엔드가 뜨지 않는다 |
| `DATABASE_POOL_SIZE` | 백오피스 API 프로세스당 연결 수 | 5 (1–100) |
| `RUN_CATALOG_SERVER` | compose 화면 빌드(`VITE_RUN_CATALOG_BASE`) | 기본 `http://127.0.0.1:8788` |
| `EMOTION_VOICE_SERVER` · `VOICE_SVC_BASE` | 평가 명령 → 제품 API · 백오피스 API → 제품 API publish/retire/레시피/Studio 중계(`VOICE_SVC_BASE`) | 기본 `http://127.0.0.1:8787`. `VOICE_SVC_BASE`는 `EMOTION_VOICE_SERVER`로 폴백 |
| `VOICE_SVC_BACKOFFICE_TOKEN` | 백오피스 API → 제품 API(backoffice 면 publish/retire + 제품 면 Studio 중계, superset 토큰). 제품 API 의 `BACKOFFICE_TOKEN` 값 | `API_TOKEN`으로 폴백(부팅 경고) |
| `API_SVC_BASE_URL` · `API_SVC_ADMIN_TOKEN` | 백오피스 API의 **retire 가드** → api-svc 어드민 캐릭터 조회 | retire 가 503 으로 막힌다(fail closed) |
| `FISH_AUDIO_API_KEY` | 파이프라인·worker·평가 명령 · api-tests · **백오피스 API의 후보 청취** | worker 는 부팅 실패, 청취는 503 |
| `OPENAI_API_KEY` | 평가 명령의 분류·대본 생성 | 해당 경로 실패 |
| `VOICE_WORK_ROOT` | worker·파이프라인·평가 명령의 스크래치 루트 | `voice-svc/.voice-work` |
| `VOICE_LAB_RUNNER_ID` | worker 이름 — 하트비트와 잡 소유 판별 | 호스트명 |
| `FFMPEG_PATH` · `FFPROBE_PATH` | 미디어 변환·계측 | PATH 에서 찾는다 |
| `VOICE_ML_CACHE_DIR` · `FFMPEG_FONT_PATH` | 임베딩 체크포인트 캐시 · 커버 이미지 폰트 | `<work>/hf-cache` · `C:\Windows\Fonts\malgunbd.ttf` |
| `APP_ENV` | 환경별 오버레이 | `.env` 만 읽는다 |

### `APP_ENV` 오버레이

`app/config.py` 의 `load_repo_env` 가 저장소 루트에서 환경 파일을 읽는다.

| `APP_ENV` | 읽는 순서 |
|---|---|
| 없음 | `.env` |
| `local` | `.env.local` → `.env` |
| `prod` | `.env.prod` → `.env` |

**이미 있는 값을 덮지 않는다.** 그래서 먼저 읽은 파일이 이기고 `.env`는 부족분만 채우는 바닥이
된다 — 키(Fish·OpenAI)는 `.env`에 한 번만 두고 `local`/`prod` 파일에는 갈리는 것(DB·S3·토큰)만
적으면 된다. 셸에서 직접 export한 변수는 무엇보다 우선한다(같은 이유). 자식 프로세스가 `APP_ENV`를
상속하므로 worker → 파이프라인 사슬에서도 같은 환경이 유지된다. `APP_ENV`를 지정했는데 그 파일이
없으면 조용히 `.env`로 도는 대신 경고가 나온다.

## 검증

```powershell
# 백엔드 (backoffice/backend 에서)
uv run ruff check
uv run pytest

# Postgres 통합 테스트 — opt-in. 일회용 DB 를 띄우고 그 DSN 을 준다
#   (이름 패턴 voice_backoffice_test_*, localhost, 명시 포트만 받는다)
$env:VOICE_BACKOFFICE_TEST_DATABASE_URL = "postgresql://…@127.0.0.1:5499/voice_backoffice_test_db"
uv run pytest -m pg

# 저장소 루트에서
pnpm.cmd --dir backoffice build
docker compose config
```

실제 ffmpeg 과 ECAPA 체크포인트를 쓰는 테스트는 바이너리·모델이 없으면 skip 된다 — 그 둘을
갖춘 기계에서만 돈다. 과금 호출(Fish·OpenAI)은 어떤 테스트도 하지 않는다.
