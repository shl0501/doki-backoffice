# Voice Lab 통합과 Node → Python 백엔드 이관

2026-09-16, 백오피스 `voice-svc/`. 두 가지를 한 번에 했다.

1. **Voice Lab(`voice-lab/`)을 백오피스 백엔드 안으로 코드 수준 통합**했다. 둘 사이의 HTTP
   프로토콜(러너·실험실 전용 엔드포인트 12개)과 복제 코드 13쌍이 그 대가로 없어졌다.
2. **백엔드를 Node에서 Python 3.12 + uv 로 옮겼다.** 형제 서비스 api-svc·chat-svc·eval-svc 와
   같은 스택이고, 화자 임베딩·운율 측정이 이미 Python 이라 `execFile` + jsonl 왕복이 사라졌다.

화면(`backoffice/frontend`, React)은 **그대로 두었다.** 프론트엔드와 제품 API(8787)가 쓰는 HTTP
계약 — 포트 8788, `API_TOKEN` 인증, CORS allowlist, 응답 형태, `PUT /runs/:id/studio-session`,
publish·retire 발신 — 은 유지했다.

분리를 폐기한 근거는 [`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md) §코드 경계 → 폐기한 규칙에
있다. 한 줄로: **타당한 분리는 "API 프로세스와 생성 worker 프로세스는 다르다"
하나뿐이었고, 그 분리는 지금도 유효하다.**

## 출처와 보관

기준 커밋은 **`3721603`**(`docs(voice-svc): describe current state and align voice publish and
character mapping design`)이다. 이관 시작 시점에 진행 중인 생성 런은 없었다
(`voice-lab/{state,runs,results,py/.venv,corpora}` 모두 부재).

연구·실험 자료는 지우지 않고 **`archive/voice-lab-research-20260916/`** 로 옮겼다. 그 안의
`MANIFEST.md` 가 파일마다 원본 경로·SHA-256·원본 커밋을 담고, 이동 전후 해시가 43개 전부
일치함을 기록한다. 보관물은 **어떤 자동 절차에도 포함되지 않는다** — pytest `testpaths`, ruff
`extend-exclude`, 두 Docker 이미지의 컨텍스트, Python 패키지 탐색 모두 이 경로에 닿지 않는다.
다시 돌리려면 Node 24와 당시 의존성(`voice-lab/package.json`, 삭제됨)을 직접 갖춰야 한다.
보관 디렉터리는 설치 가능한 호환 패키지인 척하지 않는다.

## 활성 위치와 이력 위치

경로는 `voice-svc/` 기준이다. "이력"은 `3721603` 의 경로이며, 표시가 없으면 **삭제됐고 git 이력에만
남는다**.

| 무엇 | 활성 위치 | 이력 위치 |
| --- | --- | --- |
| HTTP 면 (라우터·인증·CORS·오류) | `backoffice/backend/app/api/` | `backoffice/backend/http/` |
| 저장 계층 (런·잡·Voice 원장·seed) | `backoffice/backend/app/db/` | `backoffice/backend/store/` |
| 객체 저장소 | `backoffice/backend/app/storage/` | `backoffice/backend/store/object-store.mjs` |
| 운영 CLI (스키마·seed·이전) | `backoffice/backend/app/commands/` | `backoffice/backend/commands/` |
| 2단계 발행·후보 청취·잡 등록 | `backoffice/backend/app/services/` | `backoffice/backend/services/` |
| 외부 클라이언트 (제품 API·Fish·OpenAI·api-svc) | `backoffice/backend/app/clients/` | `backoffice/backend/adapters/` + `voice-lab/lib/{product-api,internal/fish-tts-lib}.mjs` |
| 스키마 SQL | `backoffice/backend/app/db/schema/` | `backoffice/backend/database/schema/` |
| 순수 도메인 규칙 (감정 맵·게이트·임계·보정·대본 린트·A/B 배정·레시피 병합·프로필·승격·클립 검토·재생성) | `backoffice/backend/app/domain/voice/` | `voice-lab/lib/`, `voice-lab/lib/internal/`, `voice-lab/generation/{promotion,clip-review,rebuild}.mjs`, `voice-lab/evaluation/ab/` |
| 생성 파이프라인·상태·작업공간·스테이지 | `backoffice/backend/app/generation/` | `voice-lab/generation/` |
| 생성 worker | `backoffice/backend/app/worker/runner.py` | `voice-lab/runner/{serve-runner,runner-lib}.mjs` |
| 평가·운영 명령 | `backoffice/backend/app/evaluation/` | `voice-lab/evaluation/`, `voice-lab/tools/` |
| 화자 임베딩·운율 측정 | `backoffice/backend/app/ml/` | `voice-lab/py/{speaker_embed,prosody_check}.py` + `voice-lab/lib/{embedding-client,prosody-client}.mjs` |
| ffmpeg 변환·probe·결합·커버 | `backoffice/backend/app/media/ffmpeg.py` | `voice-lab/lib/audio.mjs` 등 |
| 파이프라인 설정·산출물·대본 자산·감정 기준 | `backoffice/backend/resources/voice/{config,artifacts,assets,data}/` | `voice-lab/{generation/config,generation/artifacts,assets,data}/` |
| 성우 seed 데이터 | `backoffice/backend/resources/voice/seed-data/voices/` | `backoffice/backend/database/seed-data/voices/` |
| 파이프라인·러너 설계 문서 | `backoffice/backend/docs/{pipeline-design,runner-protocol}.md` | `voice-lab/docs/generation/` |
| Voice Lab README | 이 저장소 [`README.md`](../README.md) 에 흡수 | `voice-lab/README.md` |
| 연구 도구·데이터·실험 문서 | 활성 사용처 없음 | **`archive/voice-lab-research-20260916/`** (MANIFEST.md 에 SHA-256) |
| 런타임 스크래치 (state·runs·results·HF 캐시) | `VOICE_WORK_ROOT`(기본 `.voice-work/`, gitignore) | `voice-lab/{state,runs,results}` |

복사한 리소스 16개는 이동 전후 SHA-256 이 원본과 같음을 확인했다. 스키마 SQL 도 **내용을 바꾸지
않고 옮기기만** 했다 — 마이그레이션 도구 도입은 범위 밖이었다.

## 명령 대응표

전부 `uv run voice-backoffice <명령>`(작업 디렉터리 `backoffice/backend/`)으로 모였다.

| 옛 명령 | 지금 | 비고 |
| --- | --- | --- |
| `pnpm serve` | `serve` | FastAPI/uvicorn, 8788 |
| `pnpm db:apply` | `db-apply` | 멱등 |
| `pnpm db:seed-voices` | `seed-voices` | `--dry-run`·`--files` |
| `pnpm storage:migrate` | `migrate-storage` | 기본 dry-run, `--execute`·`--verify-only` |
| `pnpm voice-lab` | `pipeline --config=<세트> --voice-id=<uuid>` | 세트 이름만, 경로 불가 |
| `pnpm voice-lab:runner` | `worker` | HTTP 없이 DB·S3 직접 |
| `pnpm fish-voice-router` | `ab-batch --voice-id=<uuid>` | `--set`/`--voice-set`/`--profiles` 폐기 |
| `tools/eval-battery.mjs` | `battery --voice-id=<uuid>` | 자식 node 프로세스 대신 in-process |
| `tools/score-router-run.mjs` | `score-speaker --run-id= --profile=` 또는 `--profile-run=` | 프로필 지정이 **필수**가 됐다 |
| `tools/score-prosody-run.mjs` | `score-prosody --runs=<id>[,<id>] --out=` | |
| `tools/accept-emotion-model.mjs` | `accept-model --config=<세트> --voice-id=` | 리포트만 낸다(합불 아님) |
| `tools/prosody-stress-test.mjs` | `stress-test --config=<세트> --voice-id=` | 게이트다 — 실패 시 exit 2 |
| `tools/prune-registry.mjs` | `prune-registry --config=<세트> --voice-id= [--apply]` | `--apply` 가 원장에 닿는다 |
| `tools/apply-asset-deletions.mjs` | **없다** | 오디오 삭제 대기열 폐기(아래) |
| 연구 도구 12종 (`axis-definition-kit`, `build-axis-validation-set`, `build-emotion-reference`, `build-speaker-calibration`, `classify-latency-bench`, `classify-context-bench`, `label-axis-validation`, `probe-*`, `probe-emotion-audio`) | **없다** | 보관 디렉터리에 원본이 있다 |

지원하지 않는 옛 플래그(`--set`·`--voice-set`·`--profiles`)는 조용히 무시하지 않고 **안내와 함께
거절한다.** 보관한 연구 도구를 위한 호환 서브커맨드는 만들지 않았다 — CLI 에 미구현 스텁은 0개다.

### 오디오 삭제 대기열 폐기

`tools/apply-asset-deletions.mjs` 와 그 클라이언트는 이식하지 않았다. `cli.py` 의
`apply-asset-deletions` 명령도, `clients/voice_svc.py` 의 asset-deletions 경로도 만들지 않았다.
제품 API 의 `GET/POST /api/v1/backoffice/operations/asset-deletions…` 를 이 저장소에서 부르는 코드는
이제 없다(제품 쪽 경로 제거는 그쪽 일이다). 문서의 언급도 함께 지웠다 —
`docs/backoffice-api-v1.md` 의 운영 큐 행, 계약 v1 의 "없는 것" 표.

## 동등성 확인 방법 — 골든 패리티

기존 테스트를 폐기해도 좋다는 결정이 있었기 때문에, 이식 중 동작이 조용히 바뀌는 것을 막는 장치를
따로 세웠다.

1. **Task 0 에서 JS 현재 동작을 골든으로 캡처했다.** 순수 함수의 입출력 JSON 골든 35개
   (`backoffice/backend/tests/fixtures/parity/`)와 과금 0 인 dry-run 계획 JSON 6개
   (`fixtures/parity/dry-run/`, `index.json` 에 argv). 재캡처 2회가 바이트 동일이었다.
   태그 인코딩(`$undefined`·`$map`·`$bytes`), 시각 고정(`<NOW>`·`TZ=UTC`), 경로 플레이스홀더,
   난수 주입 방식은 그 디렉터리의 `README.md` 에 있다.
2. **대조 하네스는 `backoffice/backend/tests/parity/`** 다. `golden.py` 가 골든을 읽고,
   `spec_*.py` 가 케이스를 Python 구현에 이어 붙이고, **`inventory.py`** 가 "골든 케이스 하나하나가
   어떻게 처리됐는가"를 세어 미분류가 0 임을 단언한다.
3. **최종 집계: TOTAL 1,395 = 통과 1,330 · superseded 7 · covered 58 · 미이식 0 · 미분류 0.**
   - *통과* = 같은 입력에 같은 출력.
   - *superseded* = 아래 "의도적으로 바꾼 동작"에 해당해 새 동작을 별도 테스트로 단언한 케이스.
   - *covered* = 골든이 아니라 전용 테스트로 덮은 영역(voice-seed 43, registry store 7, batch-run
     store 9 등 저장소 기반이라 순수 캡처가 불가능했던 것).
4. dry-run 골든 5개는 `tests/parity/test_parity_dry_run.py` 가 **바이트 동일**로 대조한다.
5. JS 고유 동작은 그대로 재현했다 — `toFixed` 반올림(0.03125 → `"0.0313"`), UTF-16 길이·슬라이스,
   `\p{L}\p{N}`, `localeCompare` 정렬, 안정 정렬. 공용 헬퍼는 `app/domain/voice/_js.py` 와
   `app/domain/js_values.py` 에 모았다.

Task 0 에서 캡처하지 못한 것도 적어 둔다: I/O 함수(설정·state 파일 입출력, Fish·ffmpeg·python 호출),
`serve-runner.mjs`(export 가 없었다), `run-ab-batch --dry-run`(dry-run 에서도 8787 을 불렀다),
rebuild-axis dry-run(기존 state 필요). 이들은 골든 대신 가짜 전송·가짜 저장소 테스트로 덮었다.

현재 상태: `uv run ruff check` 통과, `uv run pytest` **2,362 passed · 33 skipped**.

## 의도적으로 바꾼 동작

같은 입력에 다른 결과를 내는 것들이다. 골든에서는 superseded 로 표시하고 새 동작을 테스트로
단언했다.

### 저장 계층

| 바뀐 것 | 전 | 후 |
| --- | --- | --- |
| 없는 잡에 state 저장 | 조용히 `200` | `404` |
| 산출물·잡 자산 이름 검증 | 없음 | 빈 값·`/`·`\`·`..`(URL 디코딩 후 포함)는 `400` |
| claim 의 `config_sets` | 무시하고 아무 잡이나 집었다 | 지킨다(`None`=전부, 빈 목록=없음, 문자열 목록이 아니면 `400`) |
| 커넥션 풀 | `max: 2` 하드코딩 | `DATABASE_POOL_SIZE`(기본 5, 1–100) |
| `runner_id` 누락 검사 | 라우터 | 저장소 |
| `migrate-storage` | 단일 업로드 | multipart 업로드, 마이크로초 유지, 모르는 플래그 거부 |

보존한 동작: claim 의 `for update skip locked`, state 저장의 `coalesce` 와 `cancel_requested` 반환,
같은 resume 잡 중복 시 `409`, bulk 등록의 멱등성과 불일치 `409`, `update_model` 의 `retired_at` 기록과
사유 이어 붙이기, advisory lock 세션 고정과 경합 시 `409`, 평가자 면에는 `runs_blind` 뷰만.

### HTTP 면

| 바뀐 것 | 전 | 후 |
| --- | --- | --- |
| 오류 몸통 | 라우터는 `{error}`, 던져진 오류는 `{name, message, status}` 두 형태 | **`{error}` 하나.** FastAPI 검증 오류도 같은 형태 |
| 본문 > 1 MiB | `500` | `413` |
| 잘못된 JSON 본문 | `500` | `400` |
| `timestamptz` 직렬화 | node-postgres + `JSON.stringify` | 같은 모양(`…Z`, 밀리초)을 `app/api/wire.py` 가 직접 낸다 — FastAPI 기본 인코더의 `+00:00` 을 피한다 |
| 오류의 추가 필드 | `publication_id`·`revision` 등이 실렸다 | 싣지 않는다. 예외는 retire `409` 의 `characters` |
| 미조립 상태의 `501` | health 계열만 | runs·jobs·objects 까지(운영에서는 도달 불가) |

### 발행·retire

| 바뀐 것 | 전 | 후 |
| --- | --- | --- |
| 재시도에서 알 수 없는 원격 `publication_status` | 일반 `502` "제품 API 에 닿지 못했습니다" 로 삼켜졌다(자기 `catch` 안에서 던졌다) | 상태 이름을 담은 `502`, `last_error` 에도 기록. 발행은 `pending` 유지 |
| retire 의 캐릭터 확인 | 없었다 | **fail-closed 가드.** 잠금 안에서 로컬 준비 → api-svc 조회 → 원격 retire → 로컬 반영. 사용 중이면 `409 {error, characters[]}`, 클라이언트 미설정 `503`, 401·5xx·타임아웃 `502` — 어느 경우도 원격 retire 에 닿지 않는다 |
| publisher 생성자 가드 | 느슨 | `ValueError`(골든 2건 superseded) |

원격 500 → 재전송은 그대로다.

### 파이프라인

| 바뀐 것 | 전 | 후 |
| --- | --- | --- |
| `--config` | 임의 파일 경로 | **세트 이름만**(allowlist). state 의 옛 절대경로도 세트 이름만 뽑아 푼다 |
| Voice 지정 | `VOICE_ID` 환경변수 | `--voice-id=<uuid>` 인자 |
| `state.json` 안의 경로 | 만든 기계의 절대경로 | **작업 루트(`VOICE_WORK_ROOT`) 기준 상대경로.** 옛 절대경로는 존중 |
| 레지스트리 | HTTP 저장소, 없으면 조용히 빔 | `LedgerRegistryStore`(DB 직접). DB 가 없으면 `MissingRegistry` 로 명시 실패 |
| 파이프라인 TTS 의 ffprobe 계측 | 결과를 버리면서 3회 호출 | 하지 않는다(A/B 계측 경로는 유지) |
| 임베딩·운율 | 자식 python + jsonl 왕복, Windows 전용 venv 경로 | **in-process 모듈**(지연 import). centroid 산출물은 그대로 기록 |
| `output_file` 의 `generation/` 접두 | 경로의 일부 | `app/resources.py` 가 떼고 `resources/voice/` 아래로 푼다(설정 파일은 그대로) |
| 실패 | `SystemExit` | `StageError`/`PipelineError` |
| 재개 안내 문구 | `pnpm voice-lab -- --resume=…` | `uv run voice-backoffice pipeline --resume=…` |
| `applyClipDecisions` | 뒤쪽 미지 축에서 던지기 전에 앞쪽 축을 이미 썼다 | **전 축을 먼저 검증한 뒤 적용**(원자적) |
| `buildPipelineArgs(null)` | `--run-id=undefined` 를 넘겼다 | run id 가 없으면 명시적 실패 |
| 레시피 병합 두 벌 | A/B 는 빈 `prosody: {}` 도 보내고 후보 청취는 뺐다 | `merge_tts_request` 한 벌, 빈 prosody 는 뺀다 |
| clip-review 부분 적용 | 위 `applyClipDecisions` 와 같은 결함 | 위와 같음 |
| 감정 대본의 허용 태그 `LAB_CUES` | 23개 | **36개**(2026-10, 골든 대본이 쓰는 13개 추가). parity 골든 `emotion-map.json` 도 같이 갱신 |
| 감정 대본·클립 길이 하한 | 5초(42자), 경고선 45자 | **2초(17자), 경고선 20자**(어드민 규칙·출고 설정 5세트). 옛 파일 lint 의 상수·문구는 parity 고정이라 그대로 |
| 감정 게이트 | 각성 게이트(f0·음량·속도 3 중 2, 문장별 중립 기준본), 전 축 observe | **다섯 축은 문헌 게이트**(2026-10, `emotion_gate.kind: literature` — 성우별 중립 풀에서 잡은 합격선, 미달 차단). `emotion_gate.py` 와 그 parity 골든은 그대로 두고 옆에 `literature_gate.py` 를 뒀다. wistful(아쉬움) 축은 2026-10-06 은퇴 — 축은 여섯, sad 가 맡는다 |
| `emotion_loop.emotion_gate` 설정 키 | `enabled` 만 | `kind`·`extractor`·`mode`·`transcript`·`mos` 추가. 모르는 키 거절 문구는 그대로 |
| 전사·자연스러움 게이트 | 없음(대본 텍스트를 그대로 전사로 썼다) | **ASR 전사(faster-whisper)·UTMOS 로 클립을 판정**(2026-10, `quality_gate.py`). `ml` extra 에 `faster-whisper` 추가, 모델은 작업 볼륨에 내려받는다 |
| dry-run 계획의 Stage 3 줄 | `감정 게이트 중립본 ~70회` | 출고 4세트는 `중립본 ~20회 + 감정 게이트 기준(중립 풀) ~150회`. dry-run 골든 4개의 그 한 줄을 갱신(smoke 는 JS 출력 그대로) |
| `attempts[].emotion_delta` | 늘 `null`(원본이 없는 키를 읽었다) | 문헌 게이트의 투영값. 상세는 `attempts[].emotion_gate` |

`base.reference_id: null` 은 **동작을 유지했다** — "기존 base 없음(새로 설계)"의 의미로 쓰이므로
명시적 `None` 처리로 옮겼고 골든은 전부 통과한다(숫자 id 는 JS 의 `String()` 강제 변환 그대로라
`123` 이 통과한다).

### worker

| 바뀐 것 | 전 | 후 |
| --- | --- | --- |
| 프로토콜 | 러너 전용 HTTP 12개 | 저장소·객체 저장소 직접 호출 |
| 자식에게 주는 것 | `VOICE_ID`·`BASELINE_VERSION_ID`·`GENERATION_JOB_ID` env | `--voice-id=<uuid>`·`--config=<세트>` 인자 (나머지 둘은 아무도 읽지 않아 삭제) |
| 자식 실행 | `node voice-lab/generation/run-pipeline.mjs` | `uv run voice-backoffice pipeline` |
| 시작 시 연결 확인 | 백오피스 API 목록 호출 | DB 잡 목록 조회 |
| 부팅 경고 | `API_TOKEN` 없으면 경고 | 그 줄은 없어졌다(HTTP 를 쓰지 않는다). `FISH_AUDIO_API_KEY` 없으면 여전히 부팅 실패 |

보존한 동작: 한 번에 자식 하나, 이름 고정(`VOICE_LAB_RUNNER_ID`→호스트명), 5초 폴링에 잡 처리 뒤
즉시 재폴링, mtime 2초 감시 + 30초 keepalive, state 읽기 3회 재시도(150ms), 종료코드 거부권,
로그 마지막 200줄만 스냅샷에, 청취 자산 이름 규칙, 스냅샷 사본에만 `object_key` 접목, 업로드 실패는
비치명, 잡 닫기 직전 마지막 업로드, 시작 복구와 `SIGINT`/`SIGTERM` 정리.

### 평가·운영 명령

| 바뀐 것 | 전 | 후 |
| --- | --- | --- |
| 목소리 정보 출처 | 제품 `GET /voices` 응답의 `sets[]`(제품이 UUID 원장으로 바뀌며 **지금은 실패한다**) | 백오피스 원장의 **발행본**에서 조립. 세트 이름 대신 `--voice-id` |
| `--classification-file` | 인자 3개로 불려 **항상** "허용 cue 어휘가 필요합니다" 로 실패했다 | 동작한다. cue 어휘는 `GET /voices` → 없으면 `GET /voice-capabilities`, 둘 다 없으면 중단 |
| 분류 요청 몸통 | `set` 을 실었다(제품이 `400`) | `{voice_id, text, …}` |
| `has_openai_key` 사전 확인 | 있었다 | 제거 |
| Fish 모델 기본값 | 별도 기본값 | 레시피의 `model` |
| `--dry-run` | 8787 의 `/tts/recipe`·`/voices` 를 불렀다 | **완전 로컬**(과금·네트워크 0) |
| `writeEvaluationCsv`·`writeSummary` | no-op 이었다(아무것도 저장하지 않았다) | 이식하지 않았다. 평가 수집은 화면 Blind 뷰 → `POST /runs/:id/evaluation` |
| 기록기 `engine` | `"http"` | `"pg"`(골든 1건 superseded) |
| `score-router-run` 의 기본 프로필 경로 | 존재하지 않는 경로를 기본값으로 들었다 | 제거. `--profile=` 또는 `--profile-run=` **필수**(원장에 centroid 가 없다) |
| `eval-battery` | 자식 node 프로세스를 띄웠다 | in-process 함수 호출 |
| `prune-registry` | 로컬만 건드렸다 | `--apply` 가 원장에 닿는다 |
| 런 복원 | `GET /runs/:id/export` + HTTP 다운로드 | 저장소 + `ObjectStore.get_bytes`. 제품 시대 `audio_asset_id` 만 8787 |
| 캐시 위치 | `voice-lab/results/` | `<VOICE_WORK_ROOT>/results/` |

`accept-model` 은 리포트만 내고 합불을 내지 않는다(`verdict_by: "human"`), `stress-test` 는 게이트로
exit 2 를 낸다 — 둘 다 JS 와 같다.

### 클라이언트·어댑터

- Fish 호출 세 벌(`voice-lab/lib/internal/fish-tts-lib.mjs` + `voice-lab/generation/fish-api.mjs` +
  `backoffice/backend/adapters/fish-tts.mjs`)을 `app/clients/fish.py` 한 벌로 합쳤다. Fish SDK 대신
  httpx REST 를 쓴다(`voices.search`→`GET /model`, `delete`→`DELETE /model/{id}`).
- 8787 클라이언트 두 벌(`voice-lab/lib/product-api.mjs` + `backoffice/backend/adapters/voice-svc.mjs`)을
  `app/clients/voice_svc.py` 한 벌로 합쳤다. 토큰 우선순위는 `VOICE_SVC_BACKOFFICE_TOKEN` →
  `API_TOKEN`(폴백 시 부팅 경고).
- reference-id 정규식 4벌 → `app/domain/voice/reference_id.py` 하나.
- env 로더 두 벌 → `app/config.py` 의 `load_repo_env` 하나. Node 의 dotenv 파서
  (`src/node_dotenv.cc`) 문법을 그대로 따라 같은 `.env` 가 양쪽에서 같은 값으로 풀린다.
- 타임아웃은 JS 가 하드코딩이던 값을 생성자 인자로 옮겨 유지했다(백오피스 면 30s, 제품 면·TTS 120s,
  clone 240s, voice-design 300s, api-svc 3s).
- 오류 형태는 backoffice 어댑터 모양(`502` + `upstream_status`/`upstream_body`)으로 통일했다.
- ffmpeg 호출에 **타임아웃 300s 기본**을 넣었다(JS 는 없었다). 길이 미확인은 `None`(JS 의 `NaN` →
  JSON `null` 과 같다), 바이너리 없음은 `FfmpegMissingError`(probe 안에서는 JS 와 같은 사유 문자열로
  흡수). `calibrate`/`centroid` 오류는 `SystemExit` 대신 `MlError`. `HF_HOME` 은 setdefault.

## 제거한 HTTP 엔드포인트 12개

worker·파이프라인·평가 명령이 같은 패키지에 들어오면서 둘 사이의 HTTP 가 통째로 없어졌다.
이 경로들은 이제 토큰이 없으면 `401`, 있으면 `404 {"error": "not found"}` 다 — `405` 도 `500` 도
아니고 저장소를 건드리지도 않는다(`tests/test_routes_removed.py`).

`POST /generation-jobs/claim` · `PUT /generation-jobs/:id/state` ·
`PUT /generation-jobs/:id/assets/:name` · `POST /voices/:id/emotion-models/bulk` ·
`PUT /runs/:id` · `PUT /runs/:id/calls/:repetition/:letter/:line_index` ·
`PUT …/calls/:repetition/:letter/:line_index/audio` · `PUT /runs/:id/outputs/:name` ·
`PUT /runs/:id/blind-mappings` · `PUT /runs/:id/scores/speaker` ·
`PUT /runs/:id/scores/prosody` · `GET /runs/:id/export`

화면이 쓰는 경로는 하나도 바뀌지 않았다. 대응표는
[`backend/docs/contract/v1.md`](backend/docs/contract/v1.md#제거된-것--러너실험실-전용-12개) §제거된 것에 있다.

## 환경 변수 변화

값은 이 문서에 적지 않는다. 이름만 적는다.

**새로 생긴 것**

| 이름 | 누가 |
| --- | --- |
| `API_SVC_BASE_URL` · `API_SVC_ADMIN_TOKEN` | 백오피스 API 의 retire 가드(캐릭터 조회). chat-svc 와 같은 이름 |
| `VOICE_WORK_ROOT` | worker·파이프라인·평가 명령의 스크래치 루트 |
| `FFMPEG_PATH` · `FFPROBE_PATH` · `FFMPEG_FONT_PATH` | 미디어 바이너리·커버 폰트 경로 |
| `VOICE_ML_CACHE_DIR` | 화자 임베딩 체크포인트 캐시 |
| `DATABASE_POOL_SIZE` | 백오피스 API 프로세스당 Postgres 연결 수 |

**없어진 것**

| 이름 | 왜 |
| --- | --- |
| `GEMINI_API_KEY` | 쓰던 도구(축 검증·라벨 상한·분류 벤치·텍스트 임베딩)가 전부 연구 자료로 보관됐다 |
| `VOICE_ID` | `--voice-id` 인자가 대신한다 |
| `BASELINE_VERSION_ID` · `GENERATION_JOB_ID` | 러너가 자식에게 심었지만 아무도 읽지 않았다 |
| `VOICE_PIPELINE_VENV` | 별도 Python venv 가 없다 — ML 은 같은 프로세스 안에 있다 |

**이름·의미가 그대로인 것**: `API_TOKEN`, `ALLOWED_ORIGINS`, `PORT`, `DATABASE_URL`, `S3_*`,
`RUN_CATALOG_SERVER`, `EMOTION_VOICE_SERVER`, `VOICE_SVC_BASE`, `VOICE_SVC_BACKOFFICE_TOKEN`,
`FISH_AUDIO_API_KEY`, `OPENAI_API_KEY`, `VOICE_LAB_RUNNER_ID`, `APP_ENV`.
`VOICE_LAB_RUNNER_ID` 는 이름만 옛것이다 — 운영자 PC 의 `.env` 를 고치게 만들 이유가 없었다.

## 알려진 한계

- **`localeCompare` 는 stdlib 근사다.** 캡처한 케이스는 전부 일치하지만 완전한 ICU 구현은 아니다.
  정렬이 문제가 되는 새 데이터가 나오면 여기가 먼저 의심 대상이다.
- **`\p{L}\p{N}` 은 Python 3.12 의 Unicode 15.0 기준이다.** Node 의 유니코드 버전과 다른 글자가
  들어오면 분류가 갈릴 수 있다.
- **`remap_legacy_config_path` 의 한 케이스는 Windows 에서만 통과한다.** 경로 구분자 의미론이
  플랫폼마다 달라서다.
- **retire 가드의 조회 → retire 사이에 잠금이 없다.** 그 사이에 어드민이 이 Voice 를 새 캐릭터에
  지정하면 retire 가 통과한다. 사용자가 감수하기로 한 한계이고 api-svc ADR-0018 에 기록돼 있다.
- **`msgpack` 이 없으면 인라인 레퍼런스가 폴백한다.** Fish 가 `reference_id` 를 거부할 때 쓰는
  경로인데, `msgpack` 은 `ml` extra 에만 있다. 없으면 일회용 부트스트랩 클론으로 돌아가고
  `model_creates` 가 1 늘어난다 — 조용한 과금 증가다.
- **`score-speaker` 는 프로필 출처가 있어야 돈다** (`--profile=` 또는 `--profile-run=`). 원장에
  centroid 가 없어서 기본값을 만들 수 없다.
- **실제 ffmpeg·ECAPA 를 쓰는 테스트는 opt-in 이다.** 바이너리·체크포인트가 없는 기계에서는 skip
  된다(기본 33 skipped 중 다수가 이것과 `pg` 마커다). Postgres 통합 테스트도
  `VOICE_BACKOFFICE_TEST_DATABASE_URL` 이 일회용 DB 를 가리킬 때만 돈다.
- **화자 보정 아티팩트를 만드는 도구가 없다.** `build-speaker-calibration.mjs` 는 연구 자료로
  보관했고 Python 대체가 없다. 로더·검증기는 그대로 있으므로 아티팩트를 만들려면 그 도구를
  먼저 이식해야 한다.
- **`state.json` 은 여전히 디스크가 정본이다.** DB 정본 전환은 이번 범위 밖으로 미뤘다.
- **정적 import 경계 검사가 없다.** JS 시절 `api-boundary.test.mjs` 가 하던 일을 지금은 패키지
  경계와 "무거운 것은 함수 안에서 import 한다" 규약이 대신한다. 규약이지 검사가 아니다.

## 폐기한 테스트 스위트

기존 테스트는 전부 지웠다(`backoffice/backend/tests/`, `backoffice/tests/`, `voice-lab/tests/`).
지우기 전 `3721603` 에서 `node --test --test-reporter=tap` 으로 잰 기준선은 다음과 같다.

| 스위트 | 테스트 | 통과 | skip | 실패 |
| --- | ---: | ---: | ---: | ---: |
| backoffice | 93 | 79 | 14 (pg 통합, opt-in env 없음) | 0 |
| voice-lab | 243 | 242 | 0 | 1 |

voice-lab 의 실패 1건은 **기존 실패**다 — `FFmpeg는 두 MP3 사이에 무음을 넣은 결합 파일을 실제로
생성한다` 가 그 기계에 ffmpeg 이 없어 떨어졌다. TAP 원본은 이관 작업의 스크래치에만 남겼고 저장소에
커밋하지 않았다.

대체 스위트는 `backoffice/backend/tests/`(pytest)다. 화면 쪽 옛 뷰 테스트도 함께 지웠고 다시 쓰지
않았다 — 화면은 이번 이관에서 바뀌지 않았다.
