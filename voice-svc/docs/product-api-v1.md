# Product API v1 — Voice 계약

> 제품 저장소(`sm-doki-labs/voice-svc`)의 `server/docs/contract/product-api-v1.md` 사본이다. 정본은 그쪽이다.

## 요약

- 제품은 성우 이름이나 provider reference가 아니라 영구 UUID인 `voice_id`를 저장한다.
- 제품 요청은 항상 해당 Voice의 현재 published 버전을 사용한다.
- 한 published Voice 버전의 모든 감정 모델은 같은 baseline 버전에서 파생된다. 이 불변식은 백오피스 원장이 draft·publish에서 강제하고, 이 서버는 받은 발행본을 버전으로 쌓는다.
- 제품 API는 현재 published 버전으로만 합성한다. baseline과 특정 candidate/model을 지정한 청취는 백오피스 API가 맡는다(후보는 백오피스 DB에 있다).
- 다음 필드는 `400`이다: `voice_actor_id`, `set`, `voice_set`, `profile_id`, `selected_profile_id`, 그리고 정확 타깃 지목(`baseline_version_id`, `emotion_model_id`, `model_id`).

모든 REST 요청은 `Authorization: Bearer <API_TOKEN>`을 사용한다. 오류는 `{ "error": "..." }`이다.

## Voice 조회

### `GET /api/v1/voices`

현재 사용할 수 있는 active Voice만 반환한다. provider reference는 노출하지 않는다. `emotions[].model.id`는 백오피스 원장의 emotion model UUID다 — 같은 Fish 모델을 다시 발행해도 같은 값이다.

```json
{
  "voices": [
    {
      "id": "11111111-1111-4111-8111-111111111111",
      "name": "narrator-a",
      "current_version": {
        "id": "22222222-2222-4222-8222-222222222222",
        "version": 3
      },
      "emotions": [
        {
          "id": "44444444-4444-4444-8444-444444444444",
          "emotion": "sad",
          "display_name": "슬픔",
          "voice_description": "차분한 슬픔",
          "labels": ["sad"],
          "best_for": [],
          "avoid_for": [],
          "default_cues": ["sad"],
          "model": {
            "id": "55555555-5555-4555-8555-555555555555",
            "version": 4
          }
        }
      ]
    }
  ]
}
```

### `GET /api/v1/voice-capabilities`

TTS 모델, classifier 모델, service tier, 분류 전략, cue allowlist, stream format 등 Voice와 무관한 전역 capability를 반환한다.

### `POST /api/v1/voices/validate`

```json
{ "ids": ["11111111-1111-4111-8111-111111111111"] }
```

각 ID의 존재 여부, 사용 가능 여부, 현재 버전을 반환한다. 1~200개 UUID만 허용한다.

### `GET /api/v1/tones`

감정 축의 표시 정보(한국어 라벨·색·순서)를 반환한다. Voice와 무관한 전역 상수다.

```jsonc
{ "tones": { "neutral": { "label": "평소", "hue": "slate", "order": 0 }, … } }
```

## 분류와 합성

### `POST /api/v1/classify`

```json
{
  "voice_id": "11111111-1111-4111-8111-111111111111",
  "text": "첫째 줄\n둘째 줄",
  "classifier_model": "gpt-5-mini",
  "service_tier": "default",
  "classify_strategy": "full"
}
```

응답에는 `voice_id`, `voice_version_id`, `voice_version`과 줄별 `emotion`이 포함된다. 분류기는 현재 published 버전에 들어 있는 감정 중 하나를 고른다.

### `POST /api/v1/tts/evaluation`

```json
{
  "voice_id": "11111111-1111-4111-8111-111111111111",
  "emotion": "sad",
  "text": "확인할 문장",
  "temperature": 0.3,
  "top_p": 0.4
}
```

현재 published 버전이 선택한 emotion model로 MP3를 합성한다. 정확한 baseline/candidate 지정은 거부한다. 응답 헤더는 다음 provenance를 제공한다.

- `x-voice-id`
- `x-voice-version-id`
- `x-emotion-model-id`
- `x-tts-reference-id`
- 저장이 활성화된 경우 `x-tts-asset-id`

### `GET /api/v1/tts/recipe`

서버가 `POST /api/v1/tts/evaluation`에서 Fish로 보내는 몸통의 상수 정본이다. 자기 키로
Fish를 직접 부르는 호출자(voice-lab 평가 배치)를 위한 창구다 — 기본값을 복사해 들고
있으면 서버가 값을 바꿀 때 그쪽만 조용히 다른 소리를 낸다. 상수 조회이지 Fish 호출이
아니어서 `FISH_AUDIO_API_KEY` 유무와 무관하게 `200`이다.

```jsonc
{ "recipe_version": "2026-08-21.1",      // 조립 규칙이 바뀔 때마다 올린다
  "endpoint": "https://api.fish.audio/v1/tts",
  "model": "s2.1-pro-free",
  "request": {
    "prosody": { "speed": 1, "volume": 0, "normalize_loudness": true },
    "chunk_length": 300, "normalize": true, "sample_rate": 44100, "mp3_bitrate": 128,
    "latency": "normal", "max_new_tokens": 1024, "repetition_penalty": 1.2,
    "min_chunk_length": 50, "condition_on_previous_chunks": true,
    "early_stop_threshold": 1, "format": "mp3" },
  "evaluation_defaults": { "temperature": 0.3, "top_p": 0.4 } }
```

- `request`는 평가에서 Fish로 보내는 몸통에서 **요청마다 갈리는 네 필드
  (`text`·`reference_id`·`temperature`·`top_p`)를 뺀 전부**다. 두 곳을 따로 관리하지
  않고 같은 조립기에서 만든다.
- `request.prosody`는 병합의 **기반**이다. 최종 prosody는
  `{ ...recipe.request.prosody, ...감정.prosody }`로, `GET /api/v1/voices`가 내주는
  감정별 `prosody`가 키 단위로 위에 병합된다.
- `model`은 몸통이 아니라 Fish HTTP 헤더로 보내는 값이다.
- `recipe_version`은 `request`·`model`·`endpoint`·`evaluation_defaults` 중 하나라도
  바뀌면 올린다. 호출자는 문자열 비교로 같고 다름만 판단한다. 배포 시점이 아니라
  **조립 규칙이 바뀐 시점**을 가리키므로 빌드 해시로 대체하지 않는다.

직접 호출자가 지키는 것 — 서버 구현 범위는 아니지만 두 경로가 같은 소리를 내야 한다는
전제를 공유하기 위해 적는다:

- 요청 몸통 = `recipe.request` + `{ text, reference_id, temperature, top_p }` + 위의
  prosody 병합. `model`은 헤더.
- `reference_id`는 제품 API의 backoffice 면에서 가져온다 — 제품 면은 provider reference를 노출하지 않는다.
- 런 기록에 `recipe_version`·`voice_id`·`voice_version_id`·`emotion_model_id`를 남긴다.
- 레시피를 받지 못하면 평가를 중단한다. 기본값을 지어내지 않는다.

### `POST /api/v1/tts/delivery/stream`

단일 발화는 `{ voice_id, emotion, text, ...ttsConfig }`를 받는다. 분류 완료본(version 2)은 다음 형태다.

```json
{
  "version": 2,
  "delivery_id": "u_...",
  "voice_id": "11111111-1111-4111-8111-111111111111",
  "voice_version_id": "22222222-2222-4222-8222-222222222222",
  "voice_version": 3,
  "config": { "sample_rate": 24000 },
  "lines": [
    { "index": 0, "text": "첫째 줄", "annotated_text": "[calm] 첫째 줄", "emotion": "sad", "cues": ["calm"] }
  ]
}
```

큐에 넣을 때 기록한 `voice_version_id`가 pull 시점의 current 버전과 다르면 `409`로 중단한다. 다른 버전으로 조용히 재라우팅하지 않는다.

**저장본 재생**(발행된 오프닝)은 합성이 아니다. 발행 창구가 (voice_id, 문장) 으로 발행본을 찾았으면 cue 몸통이
줄 계획 대신 자산 id 를 싣고, 이 창구는 그 WAV 자산의 PCM(헤더 제외)을 그대로 흘린다 — 분류 복원도 Fish 도
없고 과금 0 이다. 자산이 없거나 아직 `stored` 가 아니거나 WAV 가 아니면 헤더 전에 `404`/`409`/`400`.

```json
{ "version": 2, "delivery_id": "u_...", "stored_asset_id": "asset_...", "config": { "model": "s2.1-pro-free", "sample_rate": 44100 } }
```

### delivery client 발행

- `POST /api/v1/tts/delivery/clients/:client_id/utterances`
- `POST /api/v1/tts/delivery/clients/:client_id/scripts`

둘 다 `{ voice_id, text, ... }`를 받고 서버가 줄별 emotion을 자동 선택한다. `emotion` 직접 지정은 허용하지 않는다. 접수 성공은 `202`이며 응답에 Voice 버전 provenance가 포함된다.

**첫 마디(turn 0)도 같은 창구다.** 접수마다 이 서버가 먼저 `(voice_id, 문장)` 으로 발행된 오프닝 자산(아래 "저작
오프닝 자산")을 찾는다. 있으면 분류·합성 없이 그 저장본을 회선에 흘리고(과금 0), 없으면 평소처럼 분류(과금)하고
합성한다. 호출자는 힌트를 싣지 않는다 — 판별은 여기 한 곳이고 몸통은 같다. 문장 비교는 앞뒤 공백을 잘라내고
연속 공백·줄바꿈을 한 칸으로 접은 **정확 일치**다(한 글자라도 다르면 합성 — 안전한 miss).

요청 본문:

```json
{
  "voice_id": "11111111-1111-4111-8111-111111111111",
  "text": "첫째 줄\n둘째 줄",
  "idempotency_key": "rqc:run_01:3:0:9c1e4b7a2d0f",
  "callback_url": "https://…",
  "interrupt": false,
  "trace": { "client_id": "…", "run_id": "run_01", "turn_ref": "3", "seq": 0, "character_uid": "char_7", "user_id": "usr_9" }
}
```

- `idempotency_key`: 호출자 키. 게이트웨이 cue 중복 방지에 쓰이고 **전달 원장에도 남는다**(아래 조회). unique 가 아니다 — 같은 키로 다시 보내면 새 원장 행이다.
- `trace`: 관측용. `run_id`·`turn_ref`(문자열)·`seq`(0 이상 정수)·`character_uid`·`user_id`(1~256자 문자열) 다섯만 원장에 저장한다. **`client_id` 는 라우팅(경로) 전용이고 저장·로그하지 않는다.** 미지 키는 버린다. 타입이 틀리면 분류(과금) 전에 `400` 이다.
- 접수 시 원장 기록에 실패하면 `503`(`unavailable`) 이다 — 아무것도 접수되지 않았으니 재시도하면 된다.

`202` 본문(모드 공통 필드):

```json
{
  "utterance_id": "u_…",
  "client_id": "…",
  "session_id": "…",
  "idempotency_key": "rqc:run_01:3:0:9c1e4b7a2d0f",
  "line_count": 2,
  "voice_id": "…", "voice_version_id": "…", "voice_version": 3,
  "classifier": { "model": "…", "tier": "…", "strategy": "…", "usage": {} },
  "config": { "model": "…", "sample_rate": 24000, "speed": 1 },
  "lines": [ { "index": 0, "text": "첫째 줄", "annotated_text": "[calm] 첫째 줄", "emotion": "neutral", "cues": ["calm"] } ]
}
```

`utterance_id`(scripts 는 `script_id`) 가 **이 서버가 발급한 전달 id** 다. 호출자는 이 값을 저장해 두고 아래 조회로 오디오를 찾는다. 응답을 잃었으면 `idempotency_key` 로 찾는다. pull 모드는 `cue_id`, ws-push 모드는 `asset_id`/`combined_asset_id` 가 추가로 실린다.

발행된 오프닝을 흘린 접수는 `stored_asset_id`·`opening_id` 가 더 실리고 `classifier` 는 `null`, `lines` 는 자산의
문장 하나(줄별 감정 없음)다. ws-push(휴면 모드)는 저장본 재생을 모른다 — 언제나 합성한다.

### 전달 원장 조회

접수한 발화/대본마다 원장 행 하나가 남는다(`tts_deliveries`). 상태는 `accepted → rendering → completed | failed | cancelled` 다. 텍스트 원문·분류 줄·trace·귀속과, 그 전달로 만들어진 asset 목록을 함께 낸다.

- `GET /api/v1/tts/deliveries/:delivery_id` — `200` 또는 `404`
- `GET /api/v1/tts/deliveries?idempotency_key=…[&limit=20]` — `200 { "deliveries": [...] }`, 최신 우선
- `GET /api/v1/tts/deliveries?run_id=…&turn_ref=…[&seq=…][&limit=20]` — 같은 모양

필터는 `idempotency_key` 또는 `(run_id, turn_ref)` 중 **정확히 하나**다. 둘 다 없거나 둘 다 있으면 `400`. `seq`·`limit` 은 정수, `limit` 은 1~100 으로 잘린다. 원장이 배선되지 않은 배포는 `501`.

```json
{
  "delivery_id": "u_…", "kind": "utterance", "delivery_mode": "pull", "status": "completed",
  "idempotency_key": "rqc:run_01:3:0:9c1e4b7a2d0f",
  "trace": { "run_id": "run_01", "turn_ref": "3", "seq": 0, "character_uid": "char_7", "user_id": "usr_9" },
  "voice_id": "…", "voice_version_id": "…", "voice_version": 3,
  "text": "첫째 줄\n둘째 줄", "line_count": 2,
  "lines": [ { "index": 0, "text": "첫째 줄", "annotated_text": "[calm] 첫째 줄", "emotion": "neutral", "primary_emotion": "neutral", "intensity": "low", "cues": ["calm"], "reason": "…" } ],
  "classifier": { "model": "…" }, "config": { "sample_rate": 24000 }, "classified_at": "…",
  "combined_asset_id": "asset_…", "error": null,
  "accepted_at": "…", "started_at": "…", "finished_at": "…", "updated_at": "…",
  "assets": [
    { "asset_id": "asset_…", "source": "delivery", "status": "stored", "line_index": 0,
      "text": "첫째 줄", "annotated_text": "[calm] 첫째 줄", "emotion": "neutral",
      "format": "pcm", "content_type": "application/octet-stream", "encoding": "pcm_s16le",
      "sample_rate": 24000, "channels": 1, "bits_per_sample": 16, "bytes": 48000,
      "voice_id": "…", "voice_version_id": "…", "emotion_model_id": "…", "emotion_model_version": 4,
      "error": null, "created_at": "…", "completed_at": "…", "stored_at": "…",
      "content_path": "/api/v1/tts/assets/asset_…/content" }
  ]
}
```

- `assets` 는 `line_index`, 예약 순으로 정렬된다. 게이트웨이가 같은 전달을 다시 당기면 같은 `line_index` 에 asset 이 둘 이상일 수 있다 — 소비자는 index 별 최신 `stored` 를 취한다. `source: "delivery_script"` 는 줄 합본(WAV) 이고 `line_index`·`text` 가 null 이다.
- 저장본 재생 행은 접수 때부터 `combined_asset_id` 가 그 오프닝 자산(`source: "opening"`, WAV)이고 `assets[]` 에 그 자산 하나가 실린다 — 줄 asset 은 없다(합성하지 않았다). 다시 듣기는 이 행을 다른 행과 똑같이 읽는다.
- `content_path` 는 경로다. 호출자가 base URL 과(`<audio>` 태그처럼 헤더를 못 붙이면) `?token=` 을 붙인다.
- 보존·삭제 정책은 아직 없다. `text` 는 사용자에게 읽어 준 대사 원문이다.

### asset 조회

- `GET /api/v1/tts/assets/:asset_id` — 위 `assets[]` 원소와 같은 모양에 `delivery_id`·`sha256`·`model` 이 더해진다. `404` 는 없는 asset.
- `GET /api/v1/tts/assets/:asset_id/content` — `status` 가 `stored` 일 때만 `200` 으로 원본 바이트(`content_type` 그대로) 를 스트리밍한다. 아직 저장 중이면 `409`. 인증은 `Authorization: Bearer` 또는 `?token=` 쿼리(둘 다 `API_TOKEN`·`BACKOFFICE_TOKEN` 허용).

제품 면은 provider reference(`reference_id`)·S3 키를 내지 않는다. 자산의 목소리 귀속은 `voice_id`·`voice_version_id` 하나다.

## 저작 오프닝 자산

캐릭터가 세션을 여는 첫 마디(turn 0). 사용자에 종속되지 않은 **캐릭터 단위 합성 요청 하나**이고, 소리는
**일반 발화와 똑같은 과정**으로 만든다 — `POST /tts/openings` 가 줄바꿈으로 줄을 나눠 분류기를 한 번 돌리고,
줄마다 그 감정으로 합성해 120ms 무음으로 이어 붙여 **다른 배달 저장본과 같은 WAV** 로 `source: "opening"` 자산
(`tts_audio_assets`)을 남긴다. 발행은 backoffice 면(`PUT /api/v1/backoffice/openings/:opening_id/publish`, backoffice
계약 문서)이 한다: "어느 자산을 어느 자리(`character_ref`, `label`)에 냈나"를 기록(`opening_assets`)할 뿐 객체를
옮기지 않는다.

발행본이 쓰이는 자리는 **발화 발행 창구 하나**다. chat-svc 는 첫 마디도 다른 턴처럼 문장과 `voice_id` 를 보내고,
이 서버가 `(voice_id, 문장)` 으로 published 오프닝 자산을 찾아 있으면 합성 대신 그 저장본을 회선에 흘린다(위
"delivery client 발행"). 그래서 chat-svc 는 오프닝 id 를 들고 다니지 않고, 플랫폼이 CDN 주소를 조립하지도
않는다. 다시 듣기는 전달 원장 경로 그대로다. (2026-09-17 이전에는 mp3 를 CDN 공개 접두사로 복사하고 플랫폼이
`audioUrl` 을 냈다 — 그 사슬은 폐지됐다. 옛 mp3 자산·자산 없는 seed 행은 발행본 조회에 잡히지 않으므로
`ops:openings:reissue` 로 다시 합성·발행한다.)

### `POST /api/v1/tts/openings`

```json
{ "voice_id": "61a12029-…", "text": "기다리는 동안 바람 소리가 꽤 좋았어요.
오래 기다렸어요?" }
```

몸통은 **발화 발행(`POST /tts/delivery/clients/:id/utterances`)과 같은 규칙**을 따른다. 받는 필드는
`voice_id`, `text`, 그리고 선택으로 `model`·`sample_rate`·`speed`·`temperature`·`top_p`·`classifier_model`·
`service_tier`·`classify_strategy` 다. **`emotion` 은 `400`** — 감정은 줄마다 분류기가 고른다. 첫 마디만
호출자가 감정 하나를 정하면 그 소리가 이어지는 발화와 갈린다. `set`·`profile_id`·`voice_actor_id`와
정확 타깃 지목, 그 밖의 모르는 필드도 `400` 이다.

과정과 과금: **분류기(Gemini) 1회 + Fish 줄 수만큼**. 줄 나누기·줄 상한(32)·분류·생성 계획은 발화 경로와
같은 코드(`application/delivery/script.mjs` 의 `prepare`)를 탄다. 합본은 스트리밍 저장본과 같은 120ms 무음을
끼우고 44바이트 WAV 헤더를 붙여 저장한다 — 인코더가 없다.

산출물은 오디오가 아니라 자산 하나다 — 오디오를 응답에 흘리지 않는다.

```json
{
  "asset_id": "asset_2dcb40ce-52cd-487e-ab25-ee3421d48dee",
  "status": "pending_upload", "source": "opening",
  "text": "기다리는 동안 바람 소리가 꽤 좋았어요.
오래 기다렸어요?",
  "annotated_text": "(부드럽게) 기다리는 동안 바람 소리가 꽤 좋았어요.
(장난스럽게) 오래 기다렸어요?",
  "lines": [
    { "index": 0, "text": "기다리는 동안 바람 소리가 꽤 좋았어요.", "annotated_text": "…",
      "emotion": "calm", "primary_emotion": "calm", "intensity": 2, "cues": ["부드럽게"] },
    { "index": 1, "text": "오래 기다렸어요?", "annotated_text": "…",
      "emotion": "playful", "primary_emotion": "joy", "intensity": 3, "cues": ["장난스럽게"] }
  ],
  "classifier": { "model": "gemini-2.5-flash", "tier": "default", "strategy": "full", "usage": { "total_tokens": 412 } },
  "model": "s2.1-pro-free", "sample_rate": 44100, "inter_line_gap_ms": 120,
  "voice_id": "…", "voice_version_id": "…", "voice_version": 3,
  "emotion": null, "emotion_model_id": null, "emotion_model_version": null,
  "content_path": "/api/v1/tts/assets/asset_2dcb40ce-52cd-487e-ab25-ee3421d48dee/content"
}
```

- `201`. 업로드 워커가 S3 에 올리면 `GET /tts/assets/:asset_id` 의 `status` 가 `stored` 가 된다 — 발행은 그 뒤에만
  된다(`409`). 청취는 `content_path`(+ `?token=`).
- `text` 는 실제 합성에 들어간 문장이다(줄바꿈 포함). 발행 뒤 발화 발행이 이 문장(공백을 접어)과 `voice_id` 로
  이 자산을 찾으므로, chat-svc 챕터의 `opening.text` 와 **글자가 같아야** 저장본이 쓰인다.
- 줄별 감정은 `lines[]` 가 답한다. 최상위 `emotion`·`emotion_model_*` 은 **줄 감정이 전부 같을 때만** 값이 있다 —
  자산 표의 감정 컬럼이 하나뿐이라, 섞인 경우 첫 줄을 적으면 거짓 귀속이 된다.
- 줄 하나라도 합성이 실패하면 자산은 `failed` 로 닫히고 `502` 다. 반쪽 오디오를 발행 후보로 남기지 않는다.
- `501` 은 자산 저장소 미배선(스트리밍 폴백이 없다). Fish 거절은 `502`(`upstream_status` 동봉).

### `GET /api/v1/openings/:opening_id`

```json
{
  "opening_id": "3da9908e-7876-4fca-a515-dafd50a459af",
  "asset_id": "asset_2dcb40ce-52cd-487e-ab25-ee3421d48dee",
  "character_ref": "2", "label": "stage-1",
  "status": "published", "published_at": "…", "retired_at": null
}
```

- `404` 는 없는 오프닝. id 가 UUID 모양이 아니어도 `404` 다.
- 객체 키는 내지 않는다 — 소리는 발화 발행이 회선으로 흘리고 다시 듣기는 원장이 중계한다. 문장·목소리·bytes 는
  `asset_id` 로 `GET /tts/assets/:asset_id` 에서 본다.
- `status` 가 `retired` 면 발행본 조회에 잡히지 않는다(그 문장은 다시 합성된다). 재발행은 새 `opening_id` 다.
- `character_ref`·`label` 은 사람용 정보다. 조회 키는 `opening_id` 뿐이다. `asset_id` 는 옛 seed 행이면 `null`
  (재발행 대상).

## Studio WebSocket

경로는 `WS /api/v1/tts/studio`이다. 소켓 하나가 세션 하나다. 호출자는 **백오피스 API 의 Studio 중계**다 —
이 서버는 내부 전용이라 브라우저가 직접 붙지 않고, 중계가 프레임을 그대로 양방향으로 넘긴다
(백오피스 계약 `backoffice/backend/docs/contract/v1.md` §Studio 중계).

**인증은 첫 프레임이다** — `{ "type": "auth", "token": "<API_TOKEN 또는 BACKOFFICE_TOKEN>" }` → `{ "type": "authed" }`.
토큰이 틀리거나 인증 전에 다른 프레임이 오면 `{ "type": "failed", "message": … }` 이고, 세션이 시작 전이면 소켓을 닫는다.
토큰 검사가 꺼져 있으면(두 토큰 모두 미설정) 처음부터 통과 상태이고 auth 프레임에도 `authed` 로 답한다.
업그레이드 요청에는 헤더·쿼리 토큰·Origin 검사가 없다.

호출자 → 서버 (텍스트 JSON 만, 바이너리는 무시):

- `auth`: `{ type, token }`
- `classify`: `{ type, voice_id, text, config, classifier_model?, service_tier?, classify_strategy? }`
- `synthesize`: `{ type, lines: [{ index, text, emotion, cues }], only?, force?, config }` — `force` 는 비지 않은 `only` 와만
- `select-take`: `{ type, index, take }`
- `abort`: `{ type }`

서버 → 호출자:

- `classifying` · `classified-line`(줄별 `emotion`) · `classified` · `plan` · `timeline` · `take-selected` · `line-all-cached`
- 줄마다 `line-start: { index, emotion }` → **바이너리 프레임(헤더 없는 PCM s16le mono)** 여러 개 → `line-end: { index, stats, take }`.
  바이너리는 앞선 `line-start` 의 줄에 속하므로 **순서를 바꾸면 안 된다**(중계 포함)
- `failed: { message }` · `done: { summary }` — 요약은 서버가 보관하지 않는다

## Gateway WebSocket

경로는 `WS /api/v1/tts/delivery/gateway`이다. 소켓 하나가 클라이언트 회선 하나다.
실시간 중계 경로의 절반이고, 나머지 절반은 위의 delivery client 발행이다.

연결은 게이트웨이가 연다. 이 노드가 게이트웨이로 접속하지 않는다. 세션을 소유한
인스턴스가 스스로 접속하면 이 노드가 어느 인스턴스에 그 회선이 있는지 알 필요가 없다.

### 인증 (업그레이드 요청 헤더)

스튜디오 소켓이 첫 프레임으로 토큰을 받는 것은 원래 브라우저가 헤더를 붙일 수 없었기
때문이다(지금은 백오피스 API 가 중계하지만 프로토콜은 그대로 둔다). 게이트웨이는 서버이므로
그 제약이 없다. 따라서 핸드셰이크에서 끝낸다.

```
GET /api/v1/tts/delivery/gateway HTTP/1.1
Authorization: Bearer <API_TOKEN>       →  101 Switching Protocols
                                        →  401 (토큰이 틀리면 프레임까지 가지 않는다)
```

### 접속 (`attach`)

```jsonc
→ { "type": "attach", "client_id": "user-1234",
                      "session_id": "s_gw1_ab12cd34ef56",   // 선택 (로그 상관용)
                      "instance_id": "gw1",                 // 선택
                      "capabilities": ["script-delivery-v1"] }
← { "type": "attached",
    "format": { "encoding": "s16le", "sample_rate": 44100, "channels": 1 },
    "capabilities": ["script-delivery-v1"] }
```

- `attach` 전에는 소켓에 신원이 없다. 5초 안에 오지 않으면 닫는다(`4002`)
- `attached`가 포맷을 먼저 준다. 받는 쪽은 첫 바이트를 소비하기 전에 포맷이 확정돼야
  리샘플러를 세울 수 있다. 값은 `GET /api/v1/voice-capabilities`의 `stream`과 같다
- `client_id`는 세션보다 오래 사는 키다. 발화 발행이 지목하는 것이 이 값이고, 서버는
  `session_id`·`instance_id`를 해석하지 않는다(로그 대조용 참고값)
- 같은 `client_id`로 새 연결이 오면 나중 것이 이긴다. 앞의 것은 진행 중 발화를
  취소하고 닫힘 코드 `4001`(superseded)로 닫힌다. 게이트웨이가 이것을 망 오류와
  구분해야 재연결 폭풍에 빠지지 않는다
- 서버는 아는 capability만 `attached.capabilities`로 되돌린다. 빈 배열로 접속한 GW는
  단일 발화만 받고, 대본 API는 `script-delivery-v1` 회선만 받는다

### 발화 (서버 → 게이트웨이)

제어 프레임이 바이너리를 감싼다. 스튜디오 소켓의 `line-start`→바이너리→`line-end`와
같은 규약이고 이유도 같다. 바이너리에는 소속을 적을 자리가 없어 괄호와 순서로만 정해진다.

```jsonc
← { "type": "utterance-start", "utterance_id": "u_1a2b3c4d_7", "asset_id": "asset_…",
    "idempotency_key": "utterance-42",
    "callback_url": "https://api.internal/cue-played",
    "sample_rate": 44100 }
← <binary> <binary> …                       // raw s16le mono pcm. 접두사도 헤더도 없다
← { "type": "utterance-end", "utterance_id": "u_1a2b3c4d_7", "asset_id": "asset_…",
    "bytes": 123456, "seconds": 2.57,
    "open_ms": 412.3, "first_audio_ms": 980.1,   // 지연의 출처 구분(아래)
    "aborted": false }
```

`open_ms`는 위쪽(Fish) 연결이 열리기까지, `first_audio_ms`는 그 뒤 첫 청크까지다.
받는 쪽이 자기 파이프의 TTFB와 나란히 놓으면 "위쪽이 늦은 것"과 "중계가 늦은 것"이
갈린다. 중단·실패로 아무것도 만들지 못했으면 둘 다 `null`이다.

- 한 소켓에서 발화는 직렬이다. 동시 진행 상한은 1이다. 받는 쪽 FIFO에 프로듀서가
  둘이면 두 발화가 섞인다
- 오디오는 바이너리 프레임, 나머지는 텍스트 프레임이다. 판별이 그 하나로 되어야
  하므로 pcm을 base64나 JSON으로 감싸지 않는다
- 청크를 합치거나 쪼개지 않는다. 받은 그대로 전달한다
- `aborted: true`는 끝까지 만들지 못하고 종료됐다는 뜻이다(Fish 실패·취소·회선 끊김).
  예외가 아니라 EOS로 다룬다. 회선은 살아 있어야 하고 다음 발화가 온다
- 괄호는 반드시 닫힌다. 실패해도 `utterance-end`가 나간다. 나가지 않는 경우는 소켓이
  이미 죽었을 때뿐이다
- `idempotency_key`·`callback_url`은 발행한 쪽이 준 값을 그대로 되돌려 준다.
  재생 완료 통지는 게이트웨이가 그 주소로 직접 POST하며 이 노드는 중계하지 않는다
- 무음 PCM을 전송하지 않는다. 단일 발화 사이 간격은 받는 쪽이 정하고, 대본은
  `script-start.inter_line_gap_ms`를 GW가 실제 재생 시 적용한다

### 대본 (서버 → 게이트웨이)

대본은 `script-start`와 `script-end`가 발화 괄호 여러 개를 감싼다. `line_id`는
재시도에도 유지되고 `utterance_id`·`asset_id`·`attempt`는 시도마다 달라진다.

```jsonc
← { "type": "script-start", "script_id": "script_…", "line_count": 2,
    "idempotency_key": "script-42", "callback_url": "https://api.internal/line-played",
    "combined_asset_id": "asset_…", "inter_line_gap_ms": 120,
    "voice_id": "11111111-1111-4111-8111-111111111111",
    "voice_version_id": "22222222-2222-4222-8222-222222222222", "voice_version": 3,
    "config": { … },
    "classified_at": "2026-08-17T00:00:00.000Z", "started_at": "2026-08-17T00:00:01.000Z" }
← { "type": "utterance-start", "utterance_id": "u_…", "asset_id": "asset_…",
    "script_id": "script_…", "line_id": "line_…", "line_index": 0, "line_count": 2,
    "attempt": 1, "synthesis_started_at": "2026-08-17T00:00:01.000Z", … }
← <binary> …
← { "type": "utterance-end", "utterance_id": "u_…", "script_id": "script_…",
    "line_id": "line_…", "line_index": 0, "attempt": 1,
    "first_audio_at": "…", "transport_finished_at": "…",
    "aborted": false, "retrying": false, "storage_status": "capturing", … }
← …다음 줄…
← { "type": "script-end", "script_id": "script_…", "status": "completed",
    "completed_lines": 2, "failed_line_index": null, "line_count": 2,
    "started_at": "…", "finished_at": "…", "aborted": false,
    "inter_line_gap_ms": 120,
    "storage": {
      "combined_asset_id": "asset_…", "combined_status": "pending_composition",
      "line_assets": [
        { "line_id": "line_…", "line_index": 0, "asset_id": "asset_…",
          "bytes": 123456, "status": "pending_upload" }
      ] } }
```

`transport_finished_at`은 서버가 WS 전송을 마친 시각이지 재생 완료 시각이 아니다. GW는
최종 시도 재생이 끝날 때 `callback_url`로 `status`, `script_id`, `line_id`, `line_index`,
`line_count`, `utterance_id`, `asset_id`, `idempotency_key`, `attempt`, `played_at`을 직접
POST한다. `retrying: true`인 중간 실패는 callback하지 않는다. 최종 실패는
`status: "aborted"`로 알린다. GW는 callback을 보낸 뒤 마지막 줄이 아니라면 120ms를
기다리고 다음 줄을 재생한다. 다음 줄 PCM을 이미 수신했더라도 이 재생 간격을 지켜야 한다.

합본 asset은 `capturing → pending_composition → pending_upload → stored` 순서로 진행한다.
대본 실패·취소 또는 줄 로컬 저장 실패면 `failed`·`cancelled`로 끝나고 합본을 만들지 않는다.
성공한 줄별 asset은 그대로 유지된다. 줄별 asset과 합본 asset은 관계만 기록하며 어느 한쪽의
생명주기가 다른 쪽을 연쇄 삭제하지 않는다.

### 게이트웨이 → 서버

```jsonc
→ { "type": "cancel", "utterance_id": "u_1a2b3c4d_7" }   // 생략하면 지금 말하는 것
→ { "type": "cancel", "script_id": "script_1a2b3c" }     // 대본 전체 취소
→ pong                                                    // 서버가 25초마다 ping한다
```

pong은 선택이 아니다. 반쯤 죽은 소켓이 `client_id`를 붙들고 있으면 이후 모든 발행이
허공으로 나간다(발행한 쪽은 `202`를 받고 아무 소리도 나지 않는다). 응답이 없으면 끊는다.

올려보낸 바이너리는 버린다. 오디오는 한 방향으로만 흐른다.

### 닫힘 코드

| 코드   | 뜻                                       |
| ------ | ---------------------------------------- |
| `4001` | 같은 `client_id`로 새 연결이 와서 대체됨 |
| `4002` | `attach`가 5초 안에 오지 않음            |
| `4003` | 신원을 얻기 전에 잘못된 프레임을 보냄    |

### 역압

현재 줄의 조각이 실제로 소진될 때까지 그 줄의 다음 조각을 소비하지 않는다. 받는 쪽이
20ms 실시간 페이싱이라 앞서 보내면 큐만 쌓이기 때문이다. 대본 경로는 모든 줄의 Fish
생성을 병렬로 시작하지만, 각 결과는 자기 순서가 올 때까지 GW로 내보내지 않는다. GW 출력은
끝까지 직렬이며 약 512KB가 밀리면 현재 줄 소비가 멈춘다.
