# Voice Lab

> 이 프로젝트가 다루는 모든 JSON 형식(config/state/registry/산출물/리포트/자산)의 **주석 달린 예시**는 [`../docs/JSON-FORMATS.md`](../docs/JSON-FORMATS.md) 참조.

Voice Lab은 감정 보이스를 제작하는 **Generation**과 완성된 보이스·분류 라우팅을 검증하는 **Evaluation**을 담당하는 CLI 패키지입니다.

- **Generation**: 중립·슬픔·기쁨·화남·걱정불안·애정·아쉬움 7개 감정축의 Fish Audio 클론 모델을 구축하고, 화자 동일성·감정 표현·운율을 검증합니다.
- **Evaluation**: 중립 보이스와 감정 라우팅 보이스를 A/B로 생성하고, 분류 정확도·지연시간·음향 특성을 측정합니다.

Generation의 화자 동일성은 ECAPA-TDNN 임베딩 코사인 유사도로 판정하며, 임계값은 일본어 성우의 동일·상이 화자 분포로 보정합니다.

## Generation

### 스테이지

| 스테이지 | 하는 일 | 외부 작업 |
|---|---|---|
| 1 `calibration` | 성우별 감정 TTS → 동일·상이 화자 쌍 EER 보정 → 운용 임계값 T_op | 성우 조회, TTS. **`calibration.artifact`가 있으면 로드만 — TTS 0회** |
| 2 `design-base` | 베이스 후보 선택·클론 → KO centroid → JA→KO 재앵커링 | 설정에 따라 voice-design, TTS, 클론 생성 |
| 3 `emotion-loop` | 감정 cue 발화 수집 → 화자·감정·운율 게이트 → (검토) → 감정별 클론 → held-out 최종 게이트 | TTS, 클론 생성. `base.promotion=neutral_clone`이면 neutral 클론을 base로 승격하고 centroid·재앵커링을 다시 확정. `emotion_loop.human_review`면 클론 전에 사람이 클립을 승인/제외 |
| 4 `finalize` | 인수 증거·운율 스트레스 측정 → 보이스 세트와 리포트 산출 | 설정에 따라 TTS |

정확한 호출 상한은 설정에 따라 달라집니다. `pnpm.cmd voice-lab -- --dry-run`이 현재 설정의 호출 계획과 예산을 출력합니다.

설계와 근거(임의 base·승격·클립 검토·세대 레이아웃·대본 임계 출처)는
[`docs/generation/pipeline-design.md`](docs/generation/pipeline-design.md)에 있습니다.

## 준비

1. 저장소 루트 `.env`에 `FISH_AUDIO_API_KEY` (대본 재생성 시 `OPENAI_API_KEY`,
   Gemini 모델을 쓰는 분류 벤치·축 검증 도구는 `GEMINI_API_KEY`)
2. Python venv (최초 1회, ~2GB 다운로드):
   ```powershell
   powershell -File voice-lab/py/setup-venv.ps1
   ```
   venv는 `voice-lab/py/.venv`에 생성됩니다 (`VOICE_PIPELINE_VENV`로 변경 가능). 마지막에 selftest가 자동 실행됩니다.
3. 새 베이스 보이스를 설계할 때 `generation/config/pipeline-config.<set>.json`의 `voice_design.instruction`에 원하는 목소리를 설명합니다. `base.reference_id`가 설정돼 있으면 기존 베이스를 사용합니다.

### 환경 파일 — `APP_ENV` 오버레이

`loadRepoEnv`(`lib/internal/fish-tts-lib.mjs`)가 저장소 루트에서 환경 파일을 읽습니다.

| `APP_ENV` | 읽는 순서 |
|---|---|
| 없음 | `.env` |
| `local` | `.env.local` → `.env` |
| `prod` | `.env.prod` → `.env` |

`loadEnvFile`은 **이미 있는 값을 덮지 않습니다.** 그래서 먼저 읽은 파일이 이기고 `.env`는
부족분만 채우는 바닥이 됩니다 — 키(Fish·OpenAI·Gemini)는 `.env`에 한 번만 두고
`local`/`prod` 파일에는 갈리는 것(DB·S3·토큰)만 적으면 됩니다. 셸에서 직접 export한
변수는 무엇보다 우선합니다(같은 이유).

자식 프로세스가 `APP_ENV`를 상속하므로 배터리 → 라우터 → 채점기 사슬에서도 같은 환경이
유지됩니다. `APP_ENV`를 지정했는데 그 파일이 없으면 조용히 `.env`로 도는 대신 경고가 나옵니다.

### Python 의존 선택

`py/setup-venv.ps1`이 까는 것들이 왜 그 조합인지:

- **`speechbrain` 모델 캐시는 `LocalStrategy.COPY`로 복사합니다**(`py/speaker_embed.py`).
  기본 SYMLINK 페처 전략은 Windows에서 심볼릭 링크 생성에 관리자 권한이 필요해 실패합니다.
  이 인자를 모르는 speechbrain 버전에서 `TypeError`가 나면 기본 전략으로 돌아갑니다.
- **wav 읽기는 `torchaudio`가 아니라 `soundfile`입니다.** torchaudio 2.11+가 디코딩을
  `torchcodec`에 위임하는데, 그 의존을 더 끌어오는 것보다 soundfile로 직접 읽는 편이 가볍습니다.
  리샘플만 `torchaudio.functional.resample`을 씁니다(입력은 Node 전처리가 16kHz mono를
  보장하므로 보통 타지 않는 경로입니다).
- **감정 임베딩은 speechbrain이 아니라 `transformers`로 직접 부릅니다**
  (`py/emotion_embed.py`). speechbrain 경로는 `k2` 의존을 끌어오는데 Windows 휠 사정이
  나쁩니다. 필요한 것은 분류 헤드가 아니라 그 앞의 백본 표현뿐이라
  `Wav2Vec2Model`을 직접 로드합니다.

## 실행

저장소 루트(`voice-svc`)에서 — 아래 명령은 루트 `package.json`의 워크스페이스
스크립트입니다:

```powershell
# 호출 계획/예산만 확인 (네트워크 없음)
pnpm.cmd voice-lab -- --dry-run

# 전체 실행 (사람을 기다리는 지점에서 멈춤 — 아래 '멈춤 지점')
pnpm.cmd voice-lab

# 후보 오디오를 들어보고 선택해 재개
pnpm.cmd voice-lab -- --resume=<run-id> --select-candidate=2

# 사람 확인 없이 완전 자동 (임베딩 중심성으로 후보 선택)
pnpm.cmd voice-lab -- --auto-select

# 특정 스테이지만 / 축소 E2E
pnpm.cmd voice-lab -- --resume=<run-id> --stage=calibration
pnpm.cmd voice-lab -- --config=voice-lab/generation/config/pipeline-config.smoke.json

# 백오피스 화면에서 잡을 넣고 이 기계에서 돌리기 (키는 이 프로세스에만 있습니다)
pnpm.cmd voice-lab:runner
```

### 플래그

| 플래그 | 뜻 |
|---|---|
| `--config=<path>` | 설정 파일. 재개에서도 이 값이 state의 `config_path`보다 우선합니다 |
| `--dry-run` | 호출 계획·예산만 출력 |
| `--resume=<run-id>` | 중단 지점부터 재개 |
| `--stage=<이름>` | `calibration`\|`design-base`\|`emotion-loop`\|`finalize` 하나만 |
| `--select-candidate=<n>` / `--auto-select` | Stage 2 후보 선택 |
| `--run-id=<id>` | 새 런의 ID를 지정합니다. 러너가 `state.json` 경로를 자식이 뜨기 전에 알기 위해 줍니다 |
| `--base-reference-id=<id>` | **새 런 한정** base 오버라이드. `set_name`·`output_file`이 `-b<앞 8자>`로 파생됩니다. `--resume`과 함께 쓸 수 없습니다 |
| `--voice-actor-name=<이름>` | 제작 이력이 달릴 원장 성우. `--base-reference-id`와 짝으로만 씁니다 |
| `--seed-calibration-from=<run-id>` | 기존 런의 보정 결과를 복사하고 Stage 2로 건너뜁니다 |
| `--rebuild-axis=<csv>` | 지정한 감정축의 새 세대를 만듭니다. `--resume`과 함께만 |
| `--rebuild-mode=recollect\|reclone` | 재수집(기본) 또는 flat 클립 제외 후 재클론 |
| `--clip-decisions=<path>` | 클립 검토 결정 JSON. 검토 멈춤의 재개와 함께 씁니다 |

### 멈춤 지점 — 두 종류

파이프라인이 `awaiting_user`로 멈추는 자리는 둘입니다.

1. **Stage 2 후보 선택** — voice-design 후보를 듣고 고릅니다.
   `--resume=<id> --select-candidate=<n>` 또는 `--auto-select`로 재개합니다.
2. **Stage 3 클립 검토** (`emotion_loop.human_review`) — 클론 전에 축별 통과 클립을 듣고
   승인/제외/추가 샘플링을 정합니다. `--resume=<id> --clip-decisions=<path>`로 재개합니다.
   결정 안 된 클립이 남으면 다시 멈춥니다 — 재수집분도 반드시 사람을 거칩니다.

`needs_attention`은 멈춤이 아니라 "일부 축이 접힌 채 끝남"입니다. 접힌 축의 재료·정의를
손본 뒤 `--resume`하면 그 축만 다시 시도합니다.

중단(예산 캡, 오류) 시 `--resume=<run-id>`로 재개하면 이미 생성된 클립은 파일 존재 기준으로 건너뜁니다. 상태 정본은 `state/<run-id>/state.json` 하나이며 원자적으로 교체됩니다. WAV·임베딩·운율 측정 같은 재생성 가능한 파일은 `runs/<run-id>/.work/`에 두고 성공 시 지우며, 실패 시 진단을 위해 남깁니다.

## 판정 로직 요약

- **T_op** = max(EER 임계값 + margin(0.05), μ_diff + 3σ_diff) — `generation/config/pipeline-config.1ai.json`의 `calibration.margin`/`sigma_mult`
- **재앵커링**: 보정은 일본어, 운용은 한국어이므로 base 클론의 KO within 분포 p10이 T_op+0.02 미만이면 비율 보정. 보정값이 diff 대역(μ+2σ)까지 내려가면 실패로 중단
- **클립 통과** = cosine(base centroid) ≥ T_op AND 길이 ≥ `emotion_loop.min_clip_seconds`
- **최종 게이트** = 감정 클론 모델로 held-out 대본 4줄 생성 → mean ≥ T_op AND min ≥ T_op−0.03. 실패 시 최저 클립 제외 후 1회 재클론

## 산출물

- `generation/artifacts/emotion-voices.<세트>.json` — base + 7감정 reference_id, 게이트 점수, 8×8 centroid 유사도 행렬 (커밋 대상). 경로는 `config.output_file`이 정합니다
- `runs/<run-id>/report.json`, `similarity-report.md` — 보정 결과, 감정별 통과율, 예산 사용 내역
- `data/calibration/speaker-calibration.<lang>.json` — 사전 생성 화자 보정 세트. `tools/build-speaker-calibration.mjs`로 생성하면 이 경로에 두고 커밋하며, 런은 `calibration.artifact`로 참조합니다

**이름 규칙.** 잡이 base를 덮으면(`--base-reference-id`) `set_name`과 `output_file`에
`-b<reference_id 앞 8자>` 접미사가 붙습니다 — `3ai` → `3ai-babcd1234`,
`emotion-voices.3ai.json` → `emotion-voices.3ai-babcd1234.json`. `set_name`이 검증 캐시와
레지스트리 폴더를 가르므로, base가 다르면 세트도 달라야 산출물이 섞이지 않습니다.
`voice_actor_name`은 원장에 실존해야 하는 이름이라 잡이 그대로 명시합니다.

## Evaluation

### 배치 A/B

같은 대본을 두 조건으로 생성해 감정 라우팅의 효과를 블라인드 비교합니다.

- **baseline** — 중립 성우 + cue 없는 원문
- **routed** — 분류가 고른 감정 성우 + 고른 cue

#### 실행

배치 A/B는 분류를 **제품 API**에 요청하고, 평가 TTS는 Fish를 직접 부릅니다.
제품 API는 제품 저장소(`sm-doki-labs/voice-svc`)에서 먼저 띄웁니다. 이 저장소의
`pnpm.cmd serve`는 **백오피스 API**(런 카탈로그·생성 잡 우편함, 과금 0)를 띄웁니다.

```powershell
# 호출 수만 확인 (과금 0)
pnpm.cmd fish-voice-router -- --dry-run

# 분류만, 생성 없음 (OpenAI 1)
pnpm.cmd fish-voice-router -- --classify-only

# 전체 A/B — 16줄이면 OpenAI 1 + Fish 32
pnpm.cmd fish-voice-router -- --temperature=0.3 --top-p=0.4

# 3-ai 세트로. 세트는 이름으로 고른다 (GET /voices가 정본)
pnpm.cmd fish-voice-router -- --set=3-ai --temperature=0.3 --top-p=0.4

# 다른 대본 — 비어 있지 않은 한 줄이 한 발화
pnpm.cmd fish-voice-router -- --text-file=.\voice-lab\assets\emotion-coverage-script.txt --repeat=1

# 사람이 검토한 분류를 고정해 재분류 없이 생성 (OpenAI 0)
pnpm.cmd fish-voice-router -- --classification-file=.\reviewed-classification.json

```

제품 API 주소는 `--server` 또는 `EMOTION_VOICE_SERVER`, 기본 `http://127.0.0.1:8787`. 제품 API에 `API_TOKEN`이 설정돼 있으면 같은 값을 이쪽 `.env`에도 둔다.

Voice 제작 원장(성우·baseline·후보 등록·프루닝)은 **백오피스 API**이고 `voice-lab/lib/run-catalog-api.mjs`와
`lib/registry.mjs`가 부른다([`../backoffice/backend/docs/contract/v1.md`](../backoffice/backend/docs/contract/v1.md)
§Voice 제작 원장). 제품 API는 `voice-lab/lib/product-api.mjs`가 부른다 — 분류·TTS·asset·`GET /voices`는
제품 면(`/api/v1/…`, [`../docs/product-api-v1.md`](../docs/product-api-v1.md)), 오디오 삭제 큐만 backoffice 면
(`/api/v1/backoffice/operations/…`)이다.

##### 평가 TTS — Fish 직접 호출, 조립 정본은 레시피

평가 TTS는 Voice Lab 프로세스가 **이 저장소 `.env`의 `FISH_AUDIO_API_KEY`**로 Fish를 직접 부릅니다.
요청 몸통의 고정값(`format`·`chunk_length`·`sample_rate`·prosody 기반값 등)과 `endpoint`·`model`은
제품 API의 `GET /tts/recipe`가 주고, `reference_id`·`prosody`·`model_version_id`는 `GET /voices`의
세트 스냅샷에서 옵니다(계약: [`../docs/product-api-v1.md`](../docs/product-api-v1.md) §`GET /tts/recipe`).
최종 prosody는 `{ ...recipe.request.prosody, ...프로필.prosody }`로 키 단위 병합하고, `--temperature`·`--top-p`를
생략하면 레시피의 `evaluation_defaults`를 씁니다. 레시피를 받지 못하면 실행기가 멈춥니다 —
**Fish 요청 기본값은 레시피에서만 옵니다.** 줄별 오디오는 백오피스 API의 `runs/*` 객체에 남습니다.

런의 호출 기록에는 `tts_via: "direct"`·`recipe_version`·`reference_id`·`model_version_id`가 남아,
나중에 "제품과 다른 요청이었나"를 버전 차이로 따질 수 있습니다. `tts_via: "product"`로 기록된 런은
오디오가 제품 API의 asset에 있고, 복원(`lib/run-restore.mjs`)도 그쪽에서 받습니다.

`--generate-script`를 사용할 때만 Voice Lab 프로세스가 `OPENAI_API_KEY`로 평가 대본을 생성합니다.

#### 평가 대본 생성

`--generate-script`는 감정 흐름이 이어지는 한국어 1인 대본 16줄을 생성합니다. 생성 원문은 감정 태그를 포함하지 않으며, 분류 단계가 routed 조건에 사용할 태그를 결정합니다. 따라서 baseline과 routed는 같은 원문을 공유합니다.

```powershell
# 대본 생성과 분류만 먼저 검토 (Fish 0)
pnpm.cmd fish-voice-router -- --generate-script --classify-only

# 대본 생성 → 분류·태깅 → A/B 생성
pnpm.cmd fish-voice-router -- --generate-script --temperature=0.3 --top-p=0.4

# 원하는 상황을 직접 지정
pnpm.cmd fish-voice-router -- --generate-script --script-brief="오래 연락하지 못한 연인이 밤에 통화하며 오해를 풀어가는 장면"
```

#### 결과

백오피스 API가 실행 기록과 산출물 카탈로그를 저장합니다. 줄별 오디오는 백오피스 API의 객체에 남습니다(`tts_via: "product"` 런은 제품 API의 asset). 실행 중 임시 파일과 복원 캐시는 `voice-lab/results/<실행시각>/`에 둡니다.

- `classification.json` — 줄별 감정·강도·cue·선택 성우 / `annotated-script.txt` — cue만 붙인 Fish 입력
- `segments/A`, `segments/B` — 줄별 mp3 / `A-01.mp3`, `B-01.mp3` — 줄 사이 120ms를 넣은 합본
- `evaluation.csv` — 감정 적합성·동일 인물성·자연스러움·발음·과장도 평가지
- `answer-key.json` — A/B 조건 정답. **`--repeat` 회차마다 배정이 다르다** — 1회차 답을 알아도 2회차엔 안 통한다
- `manifest.json` — 설정과 **어느 파일이 어느 조건·성우인가**의 대응표 / `calls.jsonl` — 호출 1건 = 1줄(실패 포함)
- `--generate-script`면 `generation.json`·`generated-script.txt`가 더해진다

`manifest.json`과 `calls.jsonl`은 **역할이 다르다.** 매니페스트는 채점 도구가 읽는 목차라 좁고 안정적이어야 하고, `calls.jsonl`은 나중에 따져보기 위한 실측 원본이라 넓다. 둘은 `repetition`·`letter`·`line_index`로 이어진다. 필드별 설명은 [`docs/JSON-FORMATS.md`](../docs/JSON-FORMATS.md#런-매니페스트).

블라인드 평가자는 `A-NN.mp3`·`B-NN.mp3`·`evaluation.csv`만 사용합니다. `answer-key.json`, `manifest.json`, `calls.jsonl`, 실행 로그에는 조건을 판별할 정보가 있으므로 평가자에게 제공하지 않습니다. 자세한 경계는 [Architecture의 블라인드 평가](../docs/ARCHITECTURE.md#블라인드-평가)를 참고합니다.

분류가 실패하면 생성은 0회이고, 생성이 한 줄이라도 실패하면 그 시점에서 중단하고 합본을 만들지 않는다.

## 파일 구성

- `run-pipeline.mjs` — Generation 호환 엔트리
- `generation/run-pipeline.mjs`, `generation/stages/` — Generation 오케스트레이터와 스테이지 구현
- `generation/config/`, `generation/artifacts/` — 사람이 관리하는 Generation 설정과 커밋할 최종 산출물
- `generation/{fish-api,run-state,rebuild,workspace}.mjs` — Generation 외부 연동, 실행 상태·예산, 감정 재생성·작업공간 규칙
- `generation/promotion.mjs`, `generation/clip-review.mjs` — neutral→base 승격과 사람 클립 검토의 순수 상태 전이
- `runner/serve-runner.mjs`, `runner/runner-lib.mjs` — 백오피스 잡을 폴링해 파이프라인을 자식 프로세스로 돌리는 러너(껍데기)와 그 판단(순수 함수). 프로토콜은 [runner-protocol.md](docs/generation/runner-protocol.md)
- `lib/speaker-calibration.mjs`, `tools/build-speaker-calibration.mjs` — 화자 보정의 쌍 구성·아티팩트 검증과 아티팩트 생성 CLI
- `data/calibration/` — 화자 보정 아티팩트(`speaker-calibration.<lang>.json`)를 생성하면 두는 자리
- `evaluation/run-ab-batch.mjs`, `evaluation/ab/` — 배치 A/B 실행기와 순수 A/B 규칙
- `evaluation/eval-battery.mjs` — 여러 시나리오의 A/B 실행과 통합 채점
- `evaluation/analysis/` — 축 라벨링·검증, 임베딩 분류, 선형 프로브의 재사용 로직
- `tools/run-ab-batch.mjs`, `tools/eval-battery.mjs` — 기존 명령 경로를 유지하는 호환 엔트리
- **축 검증** — 분류가 맞는지 재는 갈래 ([embedding-design.md](docs/classification/embedding-design.md)).
  문제지 `tools/build-axis-validation-set.mjs` → 사람 정답 `tools/label-axis-validation.mjs` →
  만점 기준 `tools/probe-label-ceiling.mjs` → 채점 `tools/probe-{embed-classifier,linear-separability,axis-separability}.mjs`.
  산출물은 `data/axis-validation/`에 역할별 이름으로 둡니다. **전부 `--dry-run`으로 호출 수를 먼저 봅니다.**
- **분류 벤치** — 제품의 분류기를 재는 계측기. `tools/classify-latency-bench.mjs`(스키마 변형 × 모델의
  ttft·first_line·total, [latency-bench.md](docs/classification/latency-bench.md)) ·
  `tools/classify-context-bench.mjs`(문맥 전략 full/accum-last/isolated 일치율 →
  [tagging-samples.md](data/classification/tagging-samples.md)). 어휘를 `GET /voices`에서 받으므로
  **제품 API가 떠 있어야 한다.** 질문지 조립기·응답 검사는 Voice Lab 내부 계약과
  `GET /voices` snapshot만 사용하고, 제품 저장소 코드와는 HTTP로만 연결된다
- **모델 인수·정리** — `tools/accept-emotion-model.mjs`(인수 증거 수집: 전담 성우 vs 중립 성우
  같은 태그, 축당 Fish 36) · `tools/prosody-stress-test.mjs`(새 버전의 억양 위반율) ·
  `tools/prune-registry.mjs`(활성 상한 초과 모델의 정리 후보 목록) ·
  `tools/apply-asset-deletions.mjs`(삭제 결정을 실제 자산에 적용).
  **인수 단계의 출력은 측정 리포트입니다** — 합불은 사람 청취가 정합니다
- **감정 기준·프로브** — `tools/build-emotion-reference.mjs`(외부 코퍼스에서 감정 음향 기준값
  생성, [emotion/reference.md](docs/emotion/reference.md)) · `tools/probe-emotion-audio.mjs`
  (텍스트 통제 짝 비교, [emotion/audio-probe.md](docs/emotion/audio-probe.md)) ·
  `tools/axis-definition-kit.mjs`(축 정의 문서 조립)
- **런 채점** — `tools/score-router-run.mjs`(화자 유사도) · `tools/score-prosody-run.mjs`(억양).
  둘 다 `--run-id`로 DB 런을 백오피스 API에서 복원해 엽니다
- `lib/` — Generation과 Evaluation이 공유하는 API client, 경로, 설정 검증, 임베딩·운율·오디오 처리
- `py/speaker_embed.py` — embed/centroid/score/calibrate/selftest
- `assets/` — JA 보정 대본, KO 감정 대본, held-out 검증 대본,
  `emotion-coverage-script.txt`(배치·벤치 기본 입력), `bench-scripts/`(분류 지연 실험 입력)
- `data/axis-validation/` — 축 검증 문제지·사람 라벨·측정 결과, `data/emotion-reference/` — 감정 음향 기준값
- `docs/generation/` — 파이프라인 설계와 러너 프로토콜, `docs/classification/`·`docs/emotion/` — 실험 설계와 측정 기록
- `data/classification/` — 분류 실험 도구가 읽는 표본 데이터
- venv 설치 검증: `python py/speaker_embed.py selftest` · `python py/emotion_embed.py selftest`

## 테스트

```powershell
pnpm.cmd --filter fish-audio-voice-lab test   # 오프라인, 네트워크 없음
```
