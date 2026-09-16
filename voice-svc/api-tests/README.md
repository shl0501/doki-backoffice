# Fish TTS API 테스트

Fish Audio TTS API를 파라미터를 바꿔가며 호출해보는 탐침이다. 알고 싶은 축을 플래그로 넘긴다.

## 1. Fish TTS의 세 가지 호출 경로

Fish는 같은 음성을 세 가지 방식으로 제공한다. 응답의 형태가 서로 달라서 무엇을 알고
싶은지에 따라 골라야 한다.

|                        | 엔드포인트                           | 응답                                                   | 이 저장소에서 쓰는 곳                 |
| ---------------------- | ------------------------------------ | ------------------------------------------------------ | ------------------------------------- |
| 일반 (REST)            | `POST /v1/tts`                       | 오디오 바이트 하나                                     | `api-tests single` · 제품 저장소      |
| SSE 스트리밍           | `POST /v1/tts/stream/with-timestamp` | 오디오 조각 + 단어 타임스탬프                          | `api-tests stream-sse`                |
| 실시간 (WebSocket)     | `wss://api.fish.audio/v1/tts/live`   | 오디오 조각만. 대신 텍스트를 나눠 밀어넣을 수 있음     | `api-tests stream-ws` · 제품 저장소(실시간 경로) |

### 1.1 일반 (REST)

요청 하나에 응답 하나. 본문은 청크로 흘러오지만 결국 파일 하나이고, 다 받아야 쓸 수
있다. 대본이 확정돼 있고 파일을 만드는 것이 목적이면 이 경로를 쓴다.

### 1.2 SSE: 단어 타임스탬프가 필요할 때

`Accept: text/event-stream`으로 접속하면 이벤트마다 JSON이 오는데 두 종류가 섞여 있다.

```jsonc
{ "audio_base64": "…" }                      // 오디오 조각
{ "chunk_seq": 0,
  "content": "진짜 싫어.\n보고 시퍼서…",      // 그 조각에 해당하는 텍스트
  "chunk_audio_offset_sec": 0,
  "alignment": { "segments": [
    { "text": "진짜", "start": 0,   "end": 0.4  },
    { "text": "싫어", "start": 0.4, "end": 1.12 }
  ]}}
```

`alignment`가 이 엔드포인트의 존재 이유다. 단어별 시작·끝 초를 주며 자막, 립싱크, 구간
편집이 여기서 나온다. 일반 REST는 이 정보를 주지 않는다.

`start`/`end`는 그 청크 안에서의 상대 시간이므로 `chunk_audio_offset_sec`를 더해야 전역
시간이 된다. `buildTimeline()`이 그 변환과 검증(시간 역행·잘못된 구간)을 맡고, 결과가
`timeline.json`으로 저장된다.

### 1.3 WebSocket: 텍스트가 아직 정해지지 않았을 때

msgpack 프레임으로 `start` → `text`… → `stop`을 보내면 서버가 `audio_chunk`로 답한다.
타임스탬프는 없다. 대신 텍스트를 나눠 밀어넣을 수 있어서 LLM이 토큰을 뱉는 대로 말을
시작할 수 있다. 제품 저장소(`sm-doki-labs/voice-svc`)의 실시간 경로(`server/adapters/outbound/fish/live.mjs`)가 이 경로를 쓴다.

한 연결에 성우 하나다(`start`에 `reference_id`가 고정됨). 줄마다 성우가 바뀌면 연결도
갈아야 한다.

### 1.4 실측 (2026-08-03, 런 1회)

|               | SSE                | WebSocket        |
| ------------- | ------------------ | ---------------- |
| 포맷          | opus 48kHz         | mp3 44.1kHz 128k |
| 첫 오디오까지 | 299ms              | 761ms            |
| 총            | 1,982ms            | 2,723ms          |
| 오디오 청크   | 6                  | 9                |
| 타임스탬프    | 12세그먼트, 경고 0 | 없음             |

런 하나짜리 관측이고 opus/mp3 인코딩 차이가 섞여 있으므로 결론이 아니라 참고값이다.

## 2. 구성

- `fish-tts-probe.mjs`: 탐침 CLI (테스트가 아님. 자동 테스트는 `tests/fish-tts.test.mjs`)
- `fish-tts-tests.json`: 기본 요청값과 스트리밍 설정
- `tts-input.txt`: 기본 대본
- `tests/`: 자동 테스트
- `outputs/`: 단일 생성 MP3
- `results/`: 종합 테스트 보고서와 스트리밍 결과

API 키는 상위 저장소 루트(`voice-svc/.env`)에서 읽는다.

## 3. 실행

`voice-svc` 루트에서 실행한다.

```powershell
# 현재 tts-input.txt로 3회 생성
node .\api-tests\fish-tts-probe.mjs single --reference-id=MODEL_ID --temperature=0.3 --top-p=0.4

# 호출 없이 예정 호출 수만 확인
node .\api-tests\fish-tts-probe.mjs single --reference-id=MODEL_ID --dry-run

# 파라미터를 바꿔가며 — 알고 싶은 축을 넘긴다
node .\api-tests\fish-tts-probe.mjs single --reference-id=MODEL_ID --temperature=0 --top-p=0.01 --repeat=3
node .\api-tests\fish-tts-probe.mjs single --reference-id=MODEL_ID --speed=0.8 --volume=-5
node .\api-tests\fish-tts-probe.mjs single --reference-id=MODEL_ID --format=pcm --latency=balanced
node .\api-tests\fish-tts-probe.mjs single --reference-id=MODEL_ID --text="[whispers softly] 조용히 말해볼게."

# 스트리밍 (파라미터로는 도달 불가한 별도 엔드포인트)
node .\api-tests\fish-tts-probe.mjs stream-sse --reference-id=MODEL_ID
node .\api-tests\fish-tts-probe.mjs stream-ws --reference-id=MODEL_ID
```

`single`은 기본 명령이라 생략할 수 있다 —
`node .\api-tests\fish-tts-probe.mjs --reference-id=MODEL_ID`도 같은 뜻이다.

### 3.1 환경 변수 폴백

플래그를 주지 않으면 루트 `.env`의 값을 쓴다.

| 플래그 | 폴백 | 둘 다 없으면 |
|---|---|---|
| `--reference-id` | `FISH_AUDIO_REFERENCE_ID` | 실행 거부 |
| `--model` | `FISH_AUDIO_MODEL` → 설정 파일의 `model` | 설정 파일 값 |
| `--api-key` | `FISH_AUDIO_API_KEY` | 실행 거부 |

우선순위는 **플래그 > 환경 변수 > 설정 파일**이다. 자주 쓰는 음성 모델을
`FISH_AUDIO_REFERENCE_ID`에 박아 두면 명령이 짧아진다.

`--dry-run`은 키·reference-id 검사보다 먼저 끝나므로 아무것도 설정하지 않아도 예정 호출 수를
볼 수 있다.

### 3.2 `APP_ENV` 오버레이

`lib/fish-tts-lib.mjs`의 `loadRepoEnv`가 저장소 루트에서 환경 파일을 읽는다. `APP_ENV`가
없으면 `.env`만, 있으면 `.env.<APP_ENV>` → `.env` 순으로 읽는다.

`loadEnvFile`은 **이미 있는 값을 덮지 않는다.** 그래서 먼저 읽은 파일이 이기고 `.env`는
부족분만 채우는 바닥이 된다 — 키(Fish·OpenAI)는 `.env`에 한 번만 두고 `local`/`prod`
파일에는 갈리는 것(DB·S3·토큰)만 적으면 된다. 셸에서 직접 export한 변수는 무엇보다
우선한다(같은 이유). `APP_ENV`를 지정했는데 그 파일이 없으면 조용히 `.env`로 도는 대신
경고가 나온다.

같은 규칙을 백오피스 백엔드가 Python 로더로 다시 구현해 쓴다
(`backoffice/backend/app/config.py` 의 `load_repo_env`) — 표는 `voice-svc/README.md` §환경 변수에 있다.

### 3.3 서브커맨드

탐침 CLI는 `single` · `stream-sse` · `stream-ws`만 받고, 다른 이름은 알 수 없는 명령 오류로
거절한다(`tests/fish-tts.test.mjs`). 파라미터 조합은 플래그로 넘기고(§3의 예시), 예정 호출 수는
`--dry-run`으로 먼저 확인한다.

## 4. 응답 확인 방법

새 단일 생성 파일은 `outputs/fish-tts-output-NNN.mp3`, 스트리밍 결과는
`results/<실행시각>/<수트>/`에 저장된다.

| 파일                         | 무엇                                                                                |
| ---------------------------- | ----------------------------------------------------------------------------------- |
| `stream.opus` / `stream.mp3` | 받은 오디오                                                                         |
| `timeline.json`              | SSE만. `chunks`(원본 alignment) + `segments`(전역 시간으로 편 것) + `warnings`      |
| `summary.json`               | 요청 전문과 계측                                                                    |

`summary.json`에는 `requestAudio`/`requestTimestampStream`이 재는 값이 그대로 들어간다.
`bytes` · `sha256` · `first_audio_ms`(TTFB) · `total_ms` · `chunk_count`, SSE는
`event_count` · `alignment_segment_count` · `timeline_warnings`, WS는
`open_ms` · `text_chunk_count`. 여기에 `probeAudio`가 붙인
`duration_seconds` · `mean_volume_db` · `pcm_sha256`(인코딩이 달라도 디코드 결과가
같은지 판별하는 값)까지 함께 남는다.

```powershell
# 호출 없이 과거 런 열어보기
cat .\api-tests\results\<실행시각>\stream-sse\timeline.json
cat .\api-tests\results\<실행시각>\stream-sse\summary.json
```

`outputs/`와 `results/`는 gitignore 대상이다. 남길 만한 관측은 문서에 옮겨 적는다.
