# worker 프로토콜 — 잡 우편함과 파이프라인 사이

> **폐기(2026-10-21).** 생성 잡(s2.1 감정 클론)은 더 쓰지 않아 worker 를 켜지 않는다 — 새 잡·재개는 410 이다.
> 현행 생성 방식은 [`docs/ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md#voice-생성-방식) §Voice 생성 방식.
> 이 문서는 옛 잡 기록을 해석하기 위해 남긴다.

> 잡 행의 계약은 [`contract/v1.md`](contract/v1.md) §생성 잡, 실행 경계는
> [`docs/ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md#생성-잡),
> 파이프라인 쪽 설계는 [`pipeline-design.md`](pipeline-design.md)에 있다.
> 이 문서는 **worker 가 왜 그렇게 행동하는가**를 담는다.

껍데기 `app/worker/runner.py` (폴링·spawn·파일 감시) ·
판단 `app/domain/voice/runner_decisions.py` (순수 함수) · 실행 `uv run voice-backoffice worker`

**한 줄**: worker 는 백오피스 DB의 잡 우편함에서 잡을 하나씩 꺼내 생성 파이프라인을
자식 프로세스로 돌리고, 디스크의 `state.json`을 그 잡 행에 되밀어 준다.

## 0. HTTP 는 없다

예전 러너는 백오피스 API 를 HTTP 로만 불렀고, 그것을 위해 러너 전용 엔드포인트가 12개 있었다.
지금 worker 는 **같은 패키지 안에 있다** — claim·하트비트·상태 저장·청취 자산 업로드·후보 등록이
전부 저장소 객체 직접 호출이다.

| 옛 엔드포인트 | 지금 |
|---|---|
| `POST /generation-jobs/claim` | `GenerationJobsRepository.claim_job(runner_id, config_sets)` |
| `PUT /generation-jobs/:id/state` | `.save_job_state(job_id, body)` |
| `PUT /generation-jobs/:id/assets/:name` | `.save_job_asset(job_id, name, bytes, content_type)` |
| `POST /voices/:id/emotion-models/bulk` | `VoiceLedgerRepository.register_candidates(voice_id, body)` |

**API 프로세스가 죽어 있어도 worker 는 돈다.** 둘이 공유하는 것은 DB 와 버킷이지 서로의
프로세스가 아니다. 대신 worker 에게는 `DATABASE_URL`·`S3_*` 가 있어야 한다 — 예전에는
`RUN_CATALOG_SERVER`·`API_TOKEN` 이면 됐다.

---

## 1. 왜 worker 가 따로 있는가

**생성을 돌리는 것은 이 프로세스뿐이다.** 백오피스 API는 잡 행을 읽고 쓰고, 생성·평가를
위해 Fish 를 부르는 것은 worker 가 띄운 자식이다. 백오피스 API가 Fish 를 부르는 경로는 후보 청취(audition) 하나이고
그것도 사람이 화면에서 누를 때뿐이다 — 백오피스 API를 로컬 밖에 열어도 생성 과금은 worker 기계에서만 일어난다.

worker 는 **백오피스 구성의 한 컨테이너**다(`docker-compose.yml` 의 `backoffice-worker`, `Dockerfile` 의
`worker` 단계 — ml extra + ffmpeg). API 이미지에는 torch·ffmpeg 가 없다. 운영자 PC 에서
`uv run voice-backoffice worker` 로 돌려도 코드는 같다.

**worker 의 디스크(`VOICE_WORK_ROOT`)는 캐시다.** 런의 기록은 DB 잡 행의 `snapshot.state` 와 S3
`generation-work/*` 의 런 파일이다(§5 진실의 방향). 그래서 컨테이너를 새로 만들어도, 다른 worker 가
재개 잡을 집어도 이어서 돈다 — 공유 디스크(EFS)가 필요 없다.

### 한 번에 자식 하나

worker 는 잡을 **동시에 하나만** 돌린다. 파이프라인 예산(`state.budget`)은 프로세스가
`state.json`에 적어 가며 세는데, 둘이 같은 런을 밀면 그 셈이 깨진다. 다른 런이라도
같은 기계의 Fish 레이트리밋과 CPU(임베딩·prosody)를 나눠 쓰므로 병렬의 이득이 적다.

여러 worker 가 동시에 폴링하는 것은 안전하다 — claim 이 `for update skip locked`라
같은 잡을 두 번 집지 않는다.

### 판단과 껍데기의 분리

`app/domain/voice/runner_decisions.py`에는 **순수 함수만 둔다** — 디스크·DB·자식 프로세스는
껍데기(`app/worker/runner.py`)가 다룬다.
"잡을 어떤 argv로 옮기는가", "종료코드와 state.json을 어떤 상태로 읽는가",
"무엇을 스냅샷에 실어 보내는가" 셋이 전부 순수 함수라서, 자식을 띄우지 않고 시험된다
(`tests/test_domain_runner_decisions.py`, `tests/test_worker_runner.py`).

---

## 2. worker 이름

```
VOICE_LAB_RUNNER_ID=workstation-1   # 없으면 socket.gethostname()
```

**이름은 기계마다 고정이다.** pid가 섞이면 재시작한 worker 가 **자기가 남긴** `running` 잡을
알아보지 못하고, 그 잡은 화면에서 계속 도는 것처럼 보인 채 닫힐 곳을 잃는다.
이름이 기계에 고정되어야 시작 복구(§7)가 성립한다.

환경변수 이름은 옛것을 그대로 쓴다 — 운영자 PC 의 `.env` 를 고치게 만들 이유가 없었다.

---

## 3. 잡 → argv

`build_pipeline_args(job, config_set, decisions_path=…)`가 잡 한 행을
`voice-backoffice pipeline`의 argv로 옮긴다. 자식은
`uv run voice-backoffice pipeline <argv> --voice-id=<uuid>` 로 뜬다.

| 잡 필드 | argv | 새 런 | 재개 |
|---|---|---|---|
| `config_set` | `--config=<세트 이름>` | ○ | ✕ |
| — | `--run-id=<id>` | ○ | ✕ |
| `voice_id` | `--voice-id=<uuid>` | ○ | ○ |
| `flags.resume` | `--resume=<run-id>` | ✕ | ○ |
| `flags.base_reference_id` | `--base-reference-id=` | ○ | ✕ |
| `flags.voice_actor_name` | `--voice-actor-name=` | ○ | ✕ |
| `flags.select_candidate` | `--select-candidate=` | ○ | ○ |
| `flags.auto_select` | `--auto-select` | ○ | ○ |
| `flags.rebuild_axis` / `rebuild_mode` | `--rebuild-axis=` / `--rebuild-mode=` | ○ | ○ |
| `review.decisions` | `--clip-decisions=<경로>` | ✕ | ○ |

**`--config`은 파일 경로가 아니라 세트 이름이다.** 예전에는 러너가 자기 디스크의 파일 경로를
조립해 넘겼다. 지금은 이름만 넘기고 파이프라인이 allowlist 로 푼다(§4).

**`--voice-id`는 env 가 아니라 인자다.** JS 는 `VOICE_ID` 환경변수를 자식에게 심었고,
`BASELINE_VERSION_ID`·`GENERATION_JOB_ID` 도 함께 심었지만 아무도 읽지 않았다. 지금은
Voice 만 명시 인자로 넘기고 나머지 둘은 없앴다.

### run_id를 worker 가 먼저 정한다

새 런의 ID를 **worker 가** `format_run_id()`로 만들어 `--run-id`로 넘긴다.
자식이 뜨는 순간부터 `state.json` 경로를 알아야 감시를 시작할 수 있기 때문이다.
자식이 스스로 ID를 정하면 worker 는 그 값을 알기 위해 로그를 파싱하거나 디렉터리를
훑어야 하고, 그 사이의 진행은 화면에 보이지 않는다. 재개 잡은 `flags.resume`이
곧 run_id다.

> **동작 변경**: run id 없이 argv 를 만들려 하면 명시적으로 실패한다. JS 는
> `--run-id=undefined` 를 그대로 넘겼다.

### 재개에는 `--config`를 얹지 않는다

재개는 **그 런이 시작한 설정으로 도는 것**이 파이프라인의 규칙이다
(`state.config_path`). worker 가 `--config`를 덧붙이면 그 규칙을 우회해 다른 세트의
레지스트리·산출물을 오염시킬 수 있다.

### base 오버라이드는 새 런에만

재개 잡의 base는 그 런의 `state.base_override`가 같은 값으로 재적용한다. 두 경로가 있으면 어긋날 수 있고, 어긋남은 산출물이
나온 뒤에야 보인다.

### 클립 결정은 파일로 전달한다

`review.decisions`는 축마다 클립 id 수십 개와 재샘플 수가 담긴다. argv에 실으면
명령줄 길이 제한과 인용 문제에 걸린다. 껍데기가 런 state 폴더
(`<VOICE_WORK_ROOT>/state/<run-id>/`)에 `clip-decisions.json`으로 떨궈 두고 경로만 넘긴다.

---

## 4. 자식을 띄우기 전에 접는 검사

잘못된 잡은 **자식이 뜨기 전에** 거절한다. 자식이 뜬 뒤 죽으면 그 실패가 Fish 호출을
동반했는지 아닌지 사람이 로그를 봐야 알 수 있다.

| 검사 | 규칙 |
|---|---|
| `validate_config_set` | 형식(`^[A-Za-z0-9_-]+$`) **그리고** 이 기계에 실제로 그 파일이 있는가 |
| `validate_base_override_flags` | `base_reference_id`는 `^[A-Za-z0-9_-]{1,128}$`. `voice_actor_name`은 비지 않고 100자 이하이며 **`=`를 포함하지 않는다** |
| `load_config` | 설정이 스키마를 통과하는가. 통과하면 `budget`을 화면 진행률의 눈금으로 쓴다 |

- 설정 세트 이름은 **경로가 된다**(`resources/voice/config/pipeline-config.<세트>.json`).
  화면에서 온 문자열이 경로로 내려가는 유일한 자리라 형식 검사가 순수 모듈에 산다.
- 형식만 보면 `1ai`처럼 생겼지만 이 기계에 없는 세트가 통과한다. 그래서 형식과 실존을
  한자리에서 본다. 돌릴 수 있는 세트 목록은 매 폴링마다 `resources/voice/config/` 를 다시 읽는다 —
  설정 파일을 추가하면 다음 폴링부터 그 세트를 받는다. 이 목록이 곧 claim 의 필터다.
- `voice_actor_name`의 `=` 금지는 argv `--voice-actor-name=<값>` 파싱이 깨지기 때문이다.

거절은 `status: "failed"` + 사람이 읽을 문장(`note`) + `finished: true`다.

### 원장 실존 제약

잡은 `voice_id`·`baseline_version_id` 로 Voice 제작 원장의 성우·baseline 을 가리킨다. worker 는 실행 전에
원장에서 Voice 를 읽어 둘을 대조하고, 거기서 `base_reference_id`(baseline 의 Fish 참조)와
`voice_actor_name`(성우 이름)을 **파생**해 파이프라인 argv 로 넘긴다. 파이프라인은 `--voice-id` 로
레지스트리를 읽고(`LedgerRegistryStore`, 원장에 없으면 실패), 게이트를 통과한 모델은 worker 가
원장에 직접 등록한다 — 새 후보 행을 만드는 유일한 경로다. 둘 중 하나라도 없는 legacy 잡은
자식을 띄우기 전에 거절한다.

---

## 5. 보고와 취소

### 진실의 방향 — 디스크는 캐시, 기록은 DB+S3

```
실행 중:  자식 ─쓴다─▶ 디스크 state.json·runs/<run>/…
                         │ worker 가 2초마다 본다
                         ├─▶ DB 잡 행 snapshot.state   (state 전체)
                         └─▶ S3 generation-work/runs/<run>/…·state/<run>/runner.log
                               ·runs/acceptance-*·runs/stress-*   (새로 생기거나 바뀐 파일만)
재개 전:  디스크에 state.json 이 없으면 ← 그 런의 가장 최근 snapshot.state 로 복원
          디스크에 없는 런 파일          ← S3 에서 내려받기
끝(done): 전부 올라갔으면 디스크의 runs/<run>/·state/<run>/ 를 지운다(캐시만 남는다)
```

**자식은 여전히 디스크의 `state.json` 에 쓰고 읽는다** — 파이프라인은 바뀌지 않았다. 달라진 것은
그 파일과 그것이 가리키는 파일(클론 재료 클립·centroid·게이트 클립)이 **디스크에만 있지 않다**는 것이다.
state 는 DB 사본이 이미 전체였고(지금까지는 재개 때 읽지 않았을 뿐이다), 파일은 S3 에 같은 상대경로로
올라간다(`app/worker/sync.py`). 재개 잡은 자식을 띄우기 전에 이 둘로 디스크를 채운다. 교차 런 캐시
(인수·스트레스 음원)도 올린다 — 잃으면 Fish 를 다시 부르고 예산을 이중으로 센다.

**보고·동기화가 실패해도 자식은 계속 돈다** — DB·S3 가 잠깐 안 되어도 생성은 이어지고, 다음 틱이 다시
싣는다. 실패는 콘솔 한 줄이다. 동기화가 한 번이라도 실패한 채 끝난 런은 디스크에서 지우지 않는다.

보고 주기는 `state.json`의 mtime을 2초마다 보고 바뀌었을 때다. 상태가 안 바뀌어도
10초마다 keepalive 보고를 한 번 낸다 — 화면이 "멈춘 것"과 "조용한 것"을 구분해야 하고, 취소도 이
응답으로 닿는다.

### 하트비트와 멈춘 잡 회수

worker 는 **잡을 돌리는 동안에도 10초마다** `generation_runners.last_seen_at` 을 갱신한다(예전에는 claim 때만
갱신해서 긴 런 동안 화면이 "러너 응답 없음" 이었다). 폴링할 때마다 먼저 **하트비트가 10분 넘게 끊긴 러너의
`running` 잡**을 `failed "worker 가 응답하지 않아 닫았습니다 — resume 가능"` 으로 닫는다 — worker 가 죽었거나
다른 컨테이너로 바뀐 경우다. 기록이 DB+S3 에 있으므로 그 재개는 어느 worker 에서도 된다. 같은 이름으로 다시
뜬 worker 의 부팅 복구(§4)도 그대로다. 그래서 컨테이너는 `VOICE_LAB_RUNNER_ID` 를 고정한다.

`state.json`을 읽다 실패할 수 있다. 쓰는 쪽이 임시 파일 + `rename`이라 그 순간을 만나면
파일이 잠깐 없다. 150ms 간격으로 세 번 다시 보고, 그래도 안 되면 `null`이다
(아직 안 만들어졌을 수도 있다).

### 취소는 응답으로 온다

**상태 저장이 돌려주는 `cancel_requested`가 취소가 worker 에 닿는 유일한 경로다.**
화면의 `POST /generation-jobs/:id/cancel` 은 DB에 플래그를 세울 뿐이고, 그 플래그를 읽어
자식을 죽이는 쪽은 언제나 worker 다(worker 는 API 와 다른 프로세스·컨테이너·기계에 있고, API 프로세스는
그 프로세스를 죽일 수단이 없다). 자식은 worker 와 같은 인터프리터로 띄운다(`python -m app.cli pipeline`) — `kill`
이 중간 `uv` 프로세스가 아니라 파이프라인에 바로 닿는다. 그래서 취소는 폴링의 반대 방향에 얹어 보낸다.
잡을 집자마자 내는 첫 보고에서도 이 값을 보므로, 큐에서 기다리는 동안 취소된 잡은
자식을 띄우지 않고 `cancelled` 로 닫힌다.

`awaiting_user`·`needs_attention` 은 이 경로 밖이다 — 자식이 끝나 worker 가 `finished: true` 로 최종 보고를 낸 뒤라
그 잡 id 로는 상태 저장이 다시 오지 않는다. 그래서 API 가 `queued` 와 같이 여기서 바로 `cancelled` 로 닫는다
(worker 로직 무변경). 그 런을 잇는 재개 잡은 별개의 새 잡이다.

취소를 받으면 자식을 `kill`한다. win32에서 `kill`은 사실상 강제 종료지만
`state.json`이 임시 파일 + `rename`으로 갈아 끼워지므로 반쪽짜리 파일이 남지 않는다.
**그래서 여기서 접어도 `--resume`이 산다.**

### 종료코드는 거부권이다

```
map_result_to_status(state, exit_code)
  exit_code ≠ 0                                         → failed
  state.status ∈ {done, awaiting_user, needs_attention} → 그 값
  그 외 (state 없음·모르는 상태)                        → failed
```

**자식이 남긴 `state.json`(실행 중 디스크, 같은 내용이 DB 에 있다)이 판정의 근거이고 종료코드는 거부권이다.** 0으로 끝났어도 state가
없거나 모르는 상태면 실패로 본다 — 파이프라인이 상태를 남기지 못했다는 것 자체가
사람이 봐야 할 일이다.

### 스냅샷 — state는 그대로, 로그만 가공

```jsonc
{ "state": { /* 디스크에서 읽은 그대로 */ },
  "budget_caps": { /* load_config가 읽은 상한 */ },
  "log_tail": "…" }
```

`state`는 **디스크에서 읽은 그대로 싣는다.** 그 스키마의 주인은 `app/generation/run_state.py`이고,
필드가 늘어도 이 계약은 그대로다. 안의 경로는 `VOICE_WORK_ROOT` 기준 상대경로다.

로그만 손댄다. 자식의 stdout에 키가 섞여 나올 수 있고 이 스냅샷은 **DB에 남기** 때문이다
(`redact_secrets` 가 설정된 시크릿 값을 지운다). DB로 가는 것은 마지막 200줄뿐이고, 전문은
`<VOICE_WORK_ROOT>/state/<run-id>/runner.log` 에 쌓여 S3 `generation-work/state/<run-id>/runner.log` 로 올라간다.

---

## 6. 청취 자산

후보 오디오와 검토 대상 클립은 **worker 기계의 디스크에** 있고 화면은 백오피스 API만 본다.
사람이 들어 보고 결정해야 하는 두 멈춤 지점(§[pipeline-design](pipeline-design.md) 5)이
성립하려면 그 오디오가 화면까지 가야 한다. 그래서 worker 가 잡 자산으로 올린다.

```
worker → save_job_asset(job, name, …)   → object_key "generation-jobs/<job>/<name>"
화면의 <audio src>                       → GET /objects?key=…&token=…
```

state 안의 상대경로를 이 기계의 작업 루트로 풀어 파일을 읽는다.

### 이름 규칙

| 대상 | 이름 | 유일성 |
|---|---|---|
| voice-design 후보 | `design-round-<라운드>-cand-<인덱스>.wav` | 라운드를 섞는다 — 재설계로 라운드가 돌면 이전 후보와 충돌한다 |
| 검토 대기 클립 | `clip-<클립id>.mp3` | 클립 id가 축·세대·슬롯·시도를 이미 품고 있어(`emotionClipId`) 전역에서 유일하다 |

### object_key는 스냅샷 사본에만 접목한다

`with_candidate_assets` / `with_clip_review_assets`는 state **사본에만** `object_key`를 달아
스냅샷에 싣는다. 디스크에서 읽은 원본이 진실이고, 그 파일의 스키마는 파이프라인이 소유한다.

- 후보: `state.design.candidates[].object_key`
- 클립: `state.emotions.<축>.passed_clips[].object_key` (검토 대기 축만)

업로드 기록(`{자산 이름 → object_key}`)은 **잡마다 새로 든다.** 같은 이름을 두 번
올리지 않기 위한 worker 프로세스 메모리 안의 표다.

### 실패는 비치명이다

업로드가 실패해도 잡은 계속 돈다. 청취는 편의이고, 결정 자체는 클립 id로 할 수 있다
(worker 기계에서 파일을 직접 들어도 된다). 실패는 worker 콘솔에 한 줄 남는다.

### 마지막 업로드 기회

`awaiting_user`로 끝난 자식의 후보·검토 클립은 **잡을 닫기 직전이 마지막 기회**다.
잡이 `finished`로 닫히면 그때 실은 스냅샷이 화면이 보는 전부가 된다. 그래서 루프를
빠져나온 뒤 한 번 더 `upload_listenables`를 돌리고 나서 최종 보고를 낸다.

---

## 7. 시작·정지

### 시작 복구

부팅 시 **이 worker 이름으로 남아 있는 `running` 잡**은 지난 생의 잔해다. 그 자식은
이미 죽었으므로 화면이 계속 도는 것으로 보지 않게 `failed` + `"runner 재시작으로
중단 — resume 가능"`으로 닫는다. `state.json`은 남아 있으니 사람은 그대로 재개할 수 있다.

이 첫 목록 조회는 **저장소에 닿는지 확인하는 일**도 겸한다. 못 닿으면 폴링을 시작하기
전에 여기서 끝난다 — 닿지 않는 worker 가 조용히 도는 것보다 즉시 실패하는 게 낫다.

### 정지

`SIGINT`/`SIGTERM`에 도는 자식이 있으면 `kill`하고, 최대 10초를 기다린 뒤
같은 `resume 가능` 문장으로 잡을 닫고 나간다.

### 부팅 조건

| 변수 | 없으면 |
|---|---|
| `FISH_AUDIO_API_KEY` | **부팅 실패.** 파이프라인을 실제로 돌리는 것은 이 프로세스다 |
| `DATABASE_URL` · `S3_BUCKET` | **부팅 실패.** 잡 우편함과 청취 자산이 거기 있다 |
| `VOICE_WORK_ROOT` | `voice-svc/.voice-work` 를 쓴다 |
| `VOICE_LAB_RUNNER_ID` | 호스트명을 쓴다 |
| `FFMPEG_PATH` · `FFPROBE_PATH` | PATH 에서 찾는다(둘 다 없으면 자식이 실패한다) |

`API_TOKEN` 줄은 없어졌다 — worker 는 HTTP 를 쓰지 않는다.

폴링은 5초 간격이다. 단 **잡을 하나 처리했으면 곧바로 다음을 본다** — 큐가 쌓여 있을 수 있다.
`SIGINT`/`SIGTERM` 은 §정지 경로로 간다.
