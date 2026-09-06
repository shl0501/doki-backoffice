# 러너 프로토콜 — 백오피스 API(8788)와 파이프라인 사이

> 잡 행의 HTTP 계약은 [`backoffice/backend/docs/contract/v1.md`](../../../backoffice/backend/docs/contract/v1.md)
> §생성 잡, 실행 경계는 [`docs/ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md#생성-잡),
> 파이프라인 쪽 설계는 [`pipeline-design.md`](pipeline-design.md)에 있다.
> 이 문서는 **러너가 왜 그렇게 행동하는가**를 담는다.

껍데기 `voice-lab/runner/serve-runner.mjs` (폴링·spawn·파일 감시) ·
판단 `voice-lab/runner/runner-lib.mjs` (순수 함수) · 실행 `pnpm voice-lab:runner`

**한 줄**: 러너는 백오피스 API(8788)의 우편함에서 잡을 하나씩 꺼내 생성 파이프라인을
자식 프로세스로 돌리고, 디스크의 `state.json`을 백오피스 API(8788)로 되밀어 준다.

---

## 1. 왜 러너가 따로 있는가

**생성을 돌리는 것은 이 프로세스뿐이다.** 8788(백오피스 백엔드)은 잡을 저장·중계만 하고, 생성·평가를
위해 Fish 를 부르는 것은 러너가 띄운 자식이다. 8788 이 Fish 를 부르는 경로는 후보 청취(audition) 하나이고
그것도 사람이 화면에서 누를 때뿐이다 — 백엔드를 로컬 밖에 열어도 생성 과금 사고는 나지 않는다.

러너는 운영자 기계에 산다. 그 기계에만 Python venv·ffmpeg·Fish 키가 있고,
생성 오디오도 그 디스크에만 쌓인다.

### 한 번에 자식 하나

러너는 잡을 **동시에 하나만** 돌린다. 파이프라인 예산(`state.budget`)은 프로세스가
`state.json`에 적어 가며 세는데, 둘이 같은 런을 밀면 그 셈이 깨진다. 다른 런이라도
같은 기계의 Fish 레이트리밋과 CPU(임베딩·prosody)를 나눠 쓰므로 병렬의 이득이 적다.

여러 러너가 동시에 폴링하는 것은 안전하다 — 백오피스 API(8788)의 claim이
`for update skip locked`라 같은 잡을 두 번 집지 않는다.

### 판단과 껍데기의 분리

`runner-lib.mjs`는 **디스크도 네트워크도 자식 프로세스도 만지지 않는다.**
"잡을 어떤 argv로 옮기는가", "종료코드와 state.json을 어떤 상태로 읽는가",
"무엇을 백오피스 API(8788)에 실어 보내는가" 셋이 전부 순수 함수라서, 자식을 띄우지 않고 시험된다
(`voice-lab/tests/runner.test.mjs`).

---

## 2. 러너 이름

```
VOICE_LAB_RUNNER_ID=workstation-1   # 없으면 os.hostname()
```

**이름에 pid를 섞지 않는다.** 섞으면 재시작한 러너가 **자기가 남긴** `running` 잡을
알아보지 못한다. 그러면 그 잡은 화면에서 영원히 도는 것처럼 보이고, 아무도 닫아 주지 않는다.
이름이 기계에 고정되어야 시작 복구(§7)가 성립한다.

---

## 3. 잡 → argv

`buildPipelineArgs(job, configPath, { decisionsPath })`가 잡 한 행을
`run-pipeline.mjs`의 argv로 옮긴다.

| 잡 필드 | argv | 새 런 | 재개 |
|---|---|---|---|
| — | `--config=<path>` | ○ | ✕ |
| — | `--run-id=<id>` | ○ | ✕ |
| `flags.resume` | `--resume=<run-id>` | ✕ | ○ |
| `flags.base_reference_id` | `--base-reference-id=` | ○ | ✕ |
| `flags.voice_actor_name` | `--voice-actor-name=` | ○ | ✕ |
| `flags.select_candidate` | `--select-candidate=` | ○ | ○ |
| `flags.auto_select` | `--auto-select` | ○ | ○ |
| `flags.rebuild_axis` / `rebuild_mode` | `--rebuild-axis=` / `--rebuild-mode=` | ○ | ○ |
| `review.decisions` | `--clip-decisions=<path>` | ✕ | ○ |

### run_id를 러너가 먼저 정한다

새 런의 ID를 **러너가** `formatRunId()`로 만들어 `--run-id`로 넘긴다.
자식이 뜨는 순간부터 `state.json` 경로를 알아야 감시를 시작할 수 있기 때문이다.
자식이 스스로 ID를 정하면 러너는 그 값을 알기 위해 로그를 파싱하거나 디렉터리를
훑어야 하고, 그 사이의 진행은 화면에 보이지 않는다. 재개 잡은 `flags.resume`이
곧 run_id다.

### 재개에는 `--config`를 얹지 않는다

재개는 **그 런이 시작한 설정으로 도는 것**이 파이프라인의 규칙이다
(`state.config_path`). 러너가 `--config`를 덧붙이면 그 규칙을 우회해 다른 세트의
레지스트리·산출물을 오염시킬 수 있다.

### base 오버라이드는 새 런에만

재개 잡에는 오버라이드 플래그를 얹지 않는다. 그 런의 `state.base_override`가
같은 값을 스스로 재적용한다. 두 경로가 있으면 어긋날 수 있고, 어긋남은 산출물이
나온 뒤에야 보인다.

### 클립 결정은 파일로 전달한다

`review.decisions`는 축마다 클립 id 수십 개와 재샘플 수가 담긴다. argv에 실으면
명령줄 길이 제한과 인용 문제에 걸린다. 껍데기가 런 state 폴더에
`clip-decisions.json`으로 떨궈 두고 경로만 넘긴다.

---

## 4. 자식을 띄우기 전에 접는 검사

잘못된 잡은 **자식이 뜨기 전에** 거절한다. 자식이 뜬 뒤 죽으면 그 실패가 Fish 호출을
동반했는지 아닌지 사람이 로그를 봐야 알 수 있다.

| 검사 | 규칙 |
|---|---|
| `validateConfigSet` | 형식(`^[A-Za-z0-9_-]+$`) **그리고** 이 기계에 실제로 그 파일이 있는가 |
| `validateBaseOverrideFlags` | `base_reference_id`는 `^[A-Za-z0-9_-]{1,128}$`. `voice_actor_name`은 비지 않고 100자 이하이며 **`=`를 포함하지 않는다** |
| `loadPipelineConfig` | 설정이 스키마를 통과하는가. 통과하면 `budget`을 화면 진행률의 눈금으로 쓴다 |

- 설정 세트 이름은 **경로가 된다**(`pipeline-config.<세트>.json`). 화면에서 온 문자열이
  경로로 내려가는 유일한 자리라 형식 검사가 `runner-lib`에 산다.
- 형식만 보면 `1ai`처럼 생겼지만 이 기계에 없는 세트가 통과한다. 그래서 형식과 실존을
  한자리에서 본다. 돌릴 수 있는 세트 목록은 매 폴링마다 디렉터리를 다시 읽는다 —
  설정 파일을 추가하고 러너를 재시작하지 않아도 된다.
- `voice_actor_name`의 `=` 금지는 argv `--voice-actor-name=<값>` 파싱이 깨지기 때문이다.

거절은 `status: "failed"` + 사람이 읽을 문장(`note`) + `finished: true`다.

### 원장 실존 제약

잡은 `voice_id`·`baseline_version_id` 로 백오피스 원장(8788)의 성우·baseline 을 가리킨다. 러너는 실행 전에
`GET /voices/:id` 로 둘을 대조하고, 거기서 `base_reference_id`(baseline 의 Fish 참조)와 `voice_actor_name`
(성우 이름)을 **파생**해 파이프라인 argv 로 넘긴다. 파이프라인은 `VOICE_ID` 로 레지스트리를 읽고
(`lib/registry.mjs`, 없는 성우면 `원장에 없는 Voice입니다: <키>`), 게이트를 통과한 모델은 러너가
`POST /voices/:id/emotion-models/bulk` 로 등록한다 — 새 후보 행을 만드는 유일한 경로다.

---

## 5. 보고와 취소

### 진실의 방향

```
디스크 state.json  ──(러너가 읽어 그대로 실음)──▶  8788(백오피스 API) snapshot.state  ──▶  화면
```

**백오피스 API(8788)에 있는 것은 사본이다.** 보고가 실패해도 자식은 계속 돈다 — 네트워크가 끊겼다고
생성을 멈출 이유가 없고, 다음 보고가 최신 상태를 다시 싣는다.

보고 주기는 `state.json`의 mtime을 2초마다 보고 바뀌었을 때다. 상태가 안 바뀌어도
30초마다 keepalive 보고를 한 번 낸다 — 화면이 "멈춘 것"과 "조용한 것"을 구분해야 한다.

`state.json`을 읽다 실패할 수 있다. 쓰는 쪽이 임시 파일 + `rename`이라 그 순간을 만나면
파일이 잠깐 없다. 150ms 간격으로 세 번 다시 보고, 그래도 안 되면 `null`이다
(아직 안 만들어졌을 수도 있다).

### 취소는 응답으로 온다

**상태 보고 응답의 `cancel_requested`가 취소가 러너에 닿는 유일한 경로다.**
백오피스 API(8788)는 러너에게 연결을 걸 수 없고(러너는 NAT 뒤 운영자 기계에 있다)
프로세스를 죽일 수단도 없다. 그래서 취소는 폴링의 반대 방향에 얹어 보낸다.

취소를 받으면 자식을 `kill`한다. win32에서 `kill`은 사실상 강제 종료지만
`state.json`이 임시 파일 + `rename`으로 갈아 끼워지므로 반쪽짜리 파일이 남지 않는다.
**그래서 여기서 접어도 `--resume`이 산다.**

### 종료코드는 거부권이다

```
mapResultToStatus(state, exitCode)
  exitCode ≠ 0                                        → failed
  state.status ∈ {done, awaiting_user, needs_attention} → 그 값
  그 외 (state 없음·모르는 상태)                       → failed
```

**디스크의 `state.json`이 진실이고 종료코드는 거부권이다.** 0으로 끝났어도 state가
없거나 모르는 상태면 실패로 본다 — 파이프라인이 상태를 남기지 못했다는 것 자체가
사람이 봐야 할 일이다.

### 스냅샷 — state는 그대로, 로그만 가공

```jsonc
{ "state": { /* 디스크에서 읽은 그대로 */ },
  "budget_caps": { /* loadPipelineConfig가 읽은 상한 */ },
  "log_tail": "…" }
```

`state`는 **손대지 않는다.** 그 스키마의 주인은 `voice-lab/generation/run-state.mjs`이고
백엔드도 화면도 해석하지 않는다. 필드가 늘어도 이 계약은 안 바뀐다.

로그만 손댄다. 자식의 stdout에 키가 섞여 나올 수 있고 이 스냅샷은 **DB에 남기** 때문이다
(`redactSecrets`). 백오피스 API(8788)로 가는 것은 마지막 200줄뿐이고, 전문은 러너 기계의
`state/<run-id>/runner.log`에만 남는다.

---

## 6. 청취 자산

후보 오디오와 검토 대상 클립은 **러너 기계의 디스크에만** 있고 화면은 백오피스 API(8788)만 본다.
사람이 들어 보고 결정해야 하는 두 멈춤 지점(§[pipeline-design](pipeline-design.md) 5)이
성립하려면 그 오디오가 화면까지 가야 한다. 그래서 러너가 잡 자산으로 올린다.

```
PUT /generation-jobs/:id/assets/:name   → { object_key: "generation-jobs/<job>/<name>" }
화면의 <audio src>                       → GET /objects?key=…&token=…
```

### 이름 규칙

| 대상 | 이름 | 유일성 |
|---|---|---|
| voice-design 후보 | `design-round-<라운드>-cand-<인덱스>.wav` | 라운드를 섞는다 — 재설계로 라운드가 돌면 이전 후보와 충돌한다 |
| 검토 대기 클립 | `clip-<클립id>.mp3` | 클립 id가 축·세대·슬롯·시도를 이미 품고 있어(`emotionClipId`) 전역에서 유일하다 |

### object_key는 스냅샷 사본에만 접목한다

`withCandidateAssets` / `withClipReviewAssets`는 **원본 state를 변형하지 않는다.**
`{...state}` 사본에만 `object_key`를 달아 스냅샷에 싣는다. 디스크에서 읽은 그대로가
진실이고, 러너는 그 파일의 스키마를 소유하지 않는다.

- 후보: `state.design.candidates[].object_key`
- 클립: `state.emotions.<축>.passed_clips[].object_key` (검토 대기 축만)

업로드 기록(`{자산 이름 → object_key}`)은 **잡마다 새로 든다.** 같은 이름을 두 번
올리지 않기 위한 메모리 안의 표일 뿐이라 프로세스 밖으로 나가지 않는다.

### 실패는 비치명이다

업로드가 실패해도 잡은 계속 돈다. 청취는 편의이고, 결정 자체는 클립 id로 할 수 있다
(러너 기계에서 파일을 직접 들어도 된다). 실패는 러너 콘솔에 한 줄 남는다.

### 마지막 업로드 기회

`awaiting_user`로 끝난 자식의 후보·검토 클립은 **잡을 닫기 직전이 마지막 기회**다.
잡이 `finished`로 닫히면 그때 실은 스냅샷이 화면이 보는 전부가 된다. 그래서 루프를
빠져나온 뒤 한 번 더 `uploadListenables`를 돌리고 나서 최종 보고를 낸다.

---

## 7. 시작·정지

### 시작 복구

부팅 시 **이 러너 이름으로 남아 있는 `running` 잡**은 지난 생의 잔해다. 그 자식은
이미 죽었으므로 화면이 계속 도는 것으로 보지 않게 `failed` + `"runner 재시작으로
중단 — resume 가능"`으로 닫는다. `state.json`은 남아 있으니 사람은 그대로 재개할 수 있다.

이 첫 목록 호출은 **백오피스 API(8788)에 닿는지 확인하는 일**도 겸한다. 못 닿으면 폴링을 시작하지
않고 여기서 끝난다 — 닿지 않는 러너가 조용히 도는 것보다 즉시 실패하는 게 낫다.

### 정지

`SIGINT`/`SIGTERM`에 도는 자식이 있으면 `kill`하고, 최대 10초를 기다린 뒤
같은 `resume 가능` 문장으로 잡을 닫고 나간다.

### 부팅 조건

| 변수 | 없으면 |
|---|---|
| `FISH_AUDIO_API_KEY` | **부팅 실패.** 파이프라인을 실제로 돌리는 것은 이 프로세스다 |
| `API_TOKEN` | 경고만. 인증을 끈 로컬 백오피스 API(8788)에만 붙는다 |
| `VOICE_LAB_RUNNER_ID` | 호스트명을 쓴다 |

폴링은 5초 간격이다. 단 **잡을 하나 처리했으면 곧바로 다음을 본다** — 큐가 쌓여 있을 수 있다.
