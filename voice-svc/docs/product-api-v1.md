# 제품 API 계약 v1

> `fish-audio-tools`(8787 제품 서버)의 `server/docs/contract/product-api-v1.md`에서 복사한 소비자용 스냅샷이다(2026-08-21 갱신 — `GET /tts/recipe`와 `GET /voices`의 `profiles[].model_version_id`가 정식 계약이 됐다). 실제 배포 동작과 충돌하면 제품 서버(8787)의 최신 계약이 우선한다.

이 문서는 제품 서버(8787)의 **제품 면** — 실사용자 모듈·제품 프론트·외부 노드가 부르는 창구 —
전부를 정의한다. 호출자는 코드를 보지 않고 이 문서만으로 연동한다.
성우를 만들고 검수하고 운영하는 **backoffice 면**(`/api/v1/backoffice/…`)은
[backoffice-api-v1.md](./backoffice-api-v1.md)가 정본이다.

## 1. 공통 규칙

- 베이스 URL: `http(s)://<host>/api/v1`
- 인증: 모든 요청에 `Authorization: Bearer <API_TOKEN>` 헤더 필수. 서버에 `API_TOKEN`이 없으면 검사를 생략하고 부팅 시 경고 출력(로컬 전용).
  `BACKOFFICE_TOKEN`도 이 면을 통과한다(superset — voice-lab이 토큰 하나로 양면을 쓴다)
- CORS: 서버의 `ALLOWED_ORIGINS`에 등록된 오리진만 허용. `*`는 기본값이 아님
- 오류 응답: `{ "error": "…" }` 몸통과 상태코드. 실패 몸통은 상태코드와 무관하게 이 한 가지 형태이며 `error` 필드에 사유가 담긴다. 키 문자열은 응답에 담기지 않는다(`serializeError`가 마스킹). 유일한 추가 필드는 `502`의 `upstream_status`다([`POST /tts/evaluation`](#post-ttsevaluation) 참조)
- run 관련 API는 이 노드에 없다. run 카탈로그 읽기·쓰기와 run 산출물은 백오피스 API(8788)의 별도 계약이다([`backoffice/backend/docs/contract/v1.md`](../backoffice/backend/docs/contract/v1.md))

## 2. 엔드포인트 목록

REST 12경로(메서드까지 세면 12), WebSocket 2. 경로 수는 URL 패턴 하나를 1로 센다
(`/tts/assets/:id`와 `…/content`는 별개).

과금이 발생하는 것은 분류·생성(REST 평가, WS 스튜디오 세션, 게이트웨이 발화·대본)뿐이고
나머지는 전부 0이다. 호출 하나가 곧 비용인 API이므로 표의 과금 칸을
먼저 확인한다. 아래 본문이 각 항목의 형태와 규칙을 정하고, 이 표는 색인이다.
실측 기준은 문서가 아니라 `server/adapters/inbound/http/v1/product.mjs`의 라우팅 분기다.

| 엔드포인트                                                          | 무엇                                    | 조건            | 과금                                    |
| ------------------------------------------------------------------- | --------------------------------------- | --------------- | --------------------------------------- |
| `GET /health`                                                       | 생존 확인 + asset 업로드 대기 상태         | 토큰 불필요 | 0                                       |
| `GET /tones`                                                        | 감정 축의 표시 정보(라벨·색·순서)       |                 | 0                                       |
| `GET /voices`                                                       | 보이스 세트·성우·허용 목록              |                 | 0                                       |
| [`POST /classify`](#post-classify)                                  | 대본 → 줄별 성우·cue                    |                 | **OpenAI 1** (`accum-last`는 줄 수만큼) |
| [`GET /tts/recipe`](#get-ttsrecipe)                                 | Fish 직접 호출용 조립 상수 정본         |                 | 0                                       |
| [`POST /tts/evaluation`](#post-ttsevaluation)                       | 평가 조건 한 건 → MP3 한 벌             | 엄격한 평가 계약 | **Fish 1**                              |
| `GET /tts/assets/:id`·`/content`                                    | TTS asset 상태·오디오                    | content는 쿼리 토큰 허용 | 0                              |
| [`POST /tts/delivery/clients/:client_id/utterances`](#post-ttsdeliveryclientsclient_idutterances) | 접속 중인 게이트웨이로 한 문장 발행 | `202` 접수만 | **Fish 1** |
| [`POST /tts/delivery/clients/:client_id/scripts`](#post-ttsdeliveryclientsclient_idscripts) | 원문 대본 분류 후 GW로 줄별 발행 | 분류 후 `202` | **분류 1 + Fish 줄 수** |
| `GET /voice-actors`                                                 | 성우 원장 목록(외부가 보관할 `id`), active 고정 |         | 0                                       |
| `POST /voice-actors/validate`                                       | 보관한 성우 `id`의 벌크 존재·가용성 점검 |                 | 0                                       |
| [`WS /api/v1/tts/studio`](#6-websocket-apiv1ttsstudio-스튜디오)      | 실시간 분류·생성 세션(스튜디오)         |                 | 메시지별([6.2절](#62-클라이언트--서버)) |
| [`WS /api/v1/tts/delivery/gateway`](#7-websocket-apiv1ttsdeliverygateway-게이트웨이) | 게이트웨이가 접속하는 회선 | 게이트웨이가 접속 | 0 (발화가 과금된다) |

성우 생성·상세·삭제, 제작 이력, 현역 지정, 단계·가용성, 삭제 셋, 운영 작업 큐,
접속 회선 목록은 backoffice 면으로 갔다 —
[backoffice-api-v1.md](./backoffice-api-v1.md). 구 무접두 경로는 별칭 없이 `404`다.

## 3. REST

### `GET /health`

토큰 없이 호출할 수 있다. 배포 확인과 헬스체크가 자격증명을 들고 다니지 않도록 열어 둔다.

```jsonc
{ "status": "ok", "api": "v1", "auth": true, "storage": "pg+s3",
  "audio_assets": { "pending": 0, "oldest_pending": null, "last_error": null,
                    "compositions": { "pending": 0, "oldest_pending": null, "last_error": null } } }
```

### `GET /tones`

감정 축의 표시 정보(한국어 라벨·색·순서)를 반환한다.

```jsonc
{ "tones": { "neutral": { "label": "평소", "hue": "slate", "order": 0 }, … } }
```

### `GET /voices`

선택 가능한 보이스 세트와 소속 성우, 허용 목록, 키 유무를 반환한다.
`classifier_model`·`service_tier`·`classify_strategy`·`model`은 이 응답에 실린 목록
안의 값만 유효하므로, 값을 고르기 전에 이 창구를 먼저 조회한다.

```jsonc
{
  "model": "s2.1-pro-free",
  "models": ["s2.1-pro-free", "s2-pro", "s1"],
  "classifier_model": "gpt-5.6-luna", // 서버 기본값
  "classifier_models": ["gpt-5.6-luna"], // 허용 목록 (env OPENAI_CLASSIFIER_MODELS)
  "service_tier": "default", // OpenAI 처리 큐 기본값 (env OPENAI_SERVICE_TIER)
  "service_tiers": ["default", "fast"], // 허용값. fast는 토큰 프리미엄
  "classify_strategy": "full", // 분류 입력 전략 기본값 (env OPENAI_CLASSIFY_STRATEGY)
  "classify_strategies": ["full", "accum-last"], // 허용값. accum-last는 호출이 줄 수만큼
  "emotion_allowlist": ["neutral", "calm", "…"], // 23개. 줄별 primary_emotion의 후보
  "cue_allowlist": ["happy", "sad", "…"], // Fish 연기 태그. 켜진 것만 실린다
  "cue_descriptions": { "happy": "Cheerful, upbeat tone" }, // 같은 태그들의 공식 설명
  "has_key": true, // FISH_AUDIO_API_KEY
  "has_openai_key": true, // OPENAI_API_KEY
  "stream": {
    // 게이트웨이로 전송하는 pcm의 형식. 연결이 열릴 때 `attached` 프레임으로 나가는
    // 값과 같으며, 접속 전에 미리 확인하려는 쪽을 위해 여기에도 둔다
    "encoding": "s16le",
    "channels": 1,
    "sample_rate": 44100, // 발화에서 생략했을 때
    "sample_rates": [16000, 24000, 44100],
  },
  "sets": [
    {
      "set": "1-ai",
      "label": "1-ai · 성우 7명",
      "file": null,
      "baseline_profile_id": "neutral", // 이 세트의 중립 성우. 배치가 baseline 조건을 구성할 때 사용
      "profiles": [
        {
          "id": "sad",
          "display_name": "슬픔 (1-ai-슬픔-3)",
          "short_label": "슬픔",
          "reference_id": "…",
          "model_version_id": "9f3c…", // 현역 제작 버전 uuid. 미지목이면 null
          "default_cues": ["sad"],
        },
      ],
    },
  ],
}
```

어휘 셋(감정·cue)은 이 창구가 정의처를 대신 말하는 자리다. `primary_emotion`·`cues`의
허용값이 서버 안에서 어떻게 정해지는지(감정 어휘는 코드 상수, cue 어휘는 DB 표)와
무관하게 소비자는 이 응답만 본다. 분류 벤치가 서버와 같은 어휘로 측정해야 측정값이
제품의 값이 되며, 어휘를 두 벌로 들면 오진이 반복된 전례가 있다([routing-vocabulary](product-reference/routing-vocabulary.md)).

cue 어휘의 정의처는 `cue_vocabulary` 표다(2026-08-16 이관, 그전에는 코드 상수).
`cue_descriptions`의 키는 `cue_allowlist`와 1:1이 보장된다. 태그와 설명이 표의 같은
행이므로 어긋날 수 없다.

배포는 태그를 끌 수 있다(`enabled = false`). 꺼진 태그는 이 응답에서 빠지고 분류
스키마의 enum에서도 빠지므로 호출자는 이 응답에 실린 것만 보면 된다. 단, 태그를
지우지는 않는다. 과거 런의 `cues`에 그 태그가 남아 있어 지우면 옛 런을 해석할 수
없기 때문이다. 따라서 개수는 고정이 아니다(현재 66, 전부 켜짐).

`emotion_allowlist`는 코드 상수다. `primary_emotion`의 enum 하나로만 쓰이고 배포별로
바꿀 값이 아니다.

`profiles`는 `voice_description`·`labels`·`best_for`·`avoid_for`·`default_cues`와 선택적
`prosody`를 포함하는 snapshot이다. 외부 도구가 server 설정 파일을 직접 읽지 않고도 같은
분류 계약을 사용할 수 있도록 자연어 근거를 보존한다.

`profiles[].model_version_id`는 그 `reference_id`가 나온 제작 버전의 uuid다.
backoffice 면 현역 지정 응답의 `serving.model_id`, 평가 응답의 `X-TTS-Model-Version-Id`
헤더와 같은 정본이며, 현역이 바뀌면 `reference_id`와 함께 즉시 바뀐다. 현역 미지목
(등록값 폴백)이면 `null`이다. 평가 창구를 거치지 않고 Fish를 직접 부르는 호출자는
그 응답 헤더를 받을 수 없으므로, 요청을 만들 때 본 이 스냅샷으로 런 귀속을
남긴다([`GET /tts/recipe`](#get-ttsrecipe) 참조).

`sets[].set`은 성우의 이름이다(`voice_actors.name`). 외부 노드가 매핑에 보관하는 것은
이름이 아니라 `GET /voice-actors`의 `id`(uuid)다([4절](#4-성우-원장) 참조).

### `POST /classify`

`{ text, set, classifier_model?, service_tier?, classify_strategy? }` → `{ model, strategy, usage, voice_set, matching, lines: [{ index, text, annotated_text, selected_profile_id, primary_emotion, intensity, cues, reason }] }`

성우는 `set` 직접 지정으로만 정한다. 사용자×캐릭터×성우 매핑의 정본은 외부 노드에
있고 해석은 요청 전에 그쪽에서 끝난다. `set`이 없거나 목록에 없으면 `400`이다.

`matching`은 어떤 경위로 이 성우가 정해졌는지를 남기는 감사 기록이다.
형태는 `{ source, voice_actor_id, voice_actor_name }`이고 `source`는 `direct_set`
하나다(런 기록 호환을 위해 필드가 남는다).

`classifier_model`은 `GET /voices`의 `classifier_models` 안에서만, `service_tier`는
`service_tiers` 안에서만, `classify_strategy`는 `classify_strategies` 안에서만 유효하며
밖이면 `400`이다. 임의 모델·큐·전략을 받으면 비용 통제가 클라이언트 손에 넘어가기
때문이다.

`classify_strategy`는 과금 배수를 바꾼다.

| 값            | 뜻                                               | OpenAI 호출 |
| ------------- | ------------------------------------------------ | ----------- |
| `full` (기본) | 대본 전체를 한 번에 놓고 감정을 배분             | 1           |
| `accum-last`  | 줄마다 앞줄을 문맥으로 넣고 그 줄만 태깅         | **줄 수**   |

`accum-last`의 `usage`에는 `calls`(실제 호출 수)가 함께 실린다.
전략에 따라 소리도 달라진다. 실측 기록은 [분류 지연 실측 기록](../voice-lab/docs/classification/latency-bench.md)에 있다.

### `GET /tts/recipe`

서버가 [`POST /tts/evaluation`](#post-ttsevaluation)에서 Fish로 보내는 몸통의 상수 정본이다.
자기 키로 Fish를 직접 부르는 호출자(voice-lab 평가 배치)를 위한 창구다 — 기본값을
복사해 들고 있으면 서버가 값을 바꿀 때 그쪽만 조용히 다른 소리를 내므로, 조회로 연다.
상수 조회이지 Fish 호출이 아니어서 `FISH_AUDIO_API_KEY` 유무와 무관하게 `200`이다.

```jsonc
{ "recipe_version": "2026-08-21.1",      // 조립 규칙이 바뀔 때마다 올린다
  "endpoint": "https://api.fish.audio/v1/tts",
  "model": "s2.1-pro-free",              // GET /voices의 model과 같은 정본
  "request": {
    "prosody": { "speed": 1, "volume": 0, "normalize_loudness": true },
    "chunk_length": 300, "normalize": true, "sample_rate": 44100, "mp3_bitrate": 128,
    "latency": "normal", "max_new_tokens": 1024, "repetition_penalty": 1.2,
    "min_chunk_length": 50, "condition_on_previous_chunks": true,
    "early_stop_threshold": 1, "format": "mp3" },
  "evaluation_defaults": { "temperature": 0.3, "top_p": 0.4 } }
```

- `request`는 서버가 평가에서 Fish로 보내는 몸통에서 **요청마다 갈리는 네 필드
  (`text`·`reference_id`·`temperature`·`top_p`)를 뺀 전부**다. 서버가 새 필드를 Fish에
  보내기 시작하면 `request`에도 같이 실린다 — 두 곳을 따로 관리하지 않고 같은
  조립기에서 만든다.
- `request.prosody`는 병합의 **기반**이다. 최종 몸통의 prosody는
  `{ ...recipe.request.prosody, ...프로필.prosody }` — `GET /voices`의 `profiles[].prosody`가
  키 단위로 위에 병합되고, 프로필에 prosody가 없으면 이 값 그대로다.
- `model`은 몸통이 아니라 Fish HTTP 헤더로 보내는 값이다(`GET /voices`의 `model`과 같은 정본).
- `evaluation_defaults`는 평가가 `temperature`·`top_p` 생략 시 쓰는 값과 같은 출처다.
- `recipe_version`은 `request`·`model`·`endpoint`·`evaluation_defaults` 중 하나라도 바뀌면
  올린다. 형식은 자유이고 호출자는 문자열 비교로 같고 다름만 판단한다. 배포 시점이
  아니라 **조립 규칙이 바뀐 시점**을 가리키므로 빌드 해시로 대체하지 않는다.

직접 호출자가 지키는 것 — 서버 구현 범위는 아니지만, 두 경로가 같은 소리를 내야
한다는 전제를 공유하기 위해 적는다:

- 요청 몸통 = `recipe.request` + `{ text, reference_id, temperature, top_p }` + 위의
  prosody 병합. `model`은 헤더.
- `reference_id`·`prosody`·`model_version_id`는 `GET /voices`의 `sets[].profiles[]`에서 가져온다.
- 런 기록에 `recipe_version`·`reference_id`·`model_version_id`를 남긴다.
- 레시피가 `404`면 [`POST /tts/evaluation`](#post-ttsevaluation) 경유로 폴백한다.
  기본값을 지어내지 않는다.

### `POST /tts/evaluation`

블라인드 평가에 넣을 조건 한 건을 MP3 한 벌로 만든다. 평가 재현성을 위해 요청 필드와
범위를 엄격하게 고정한 창구다.

```jsonc
// 요청 — set·profile_id·text는 필수다.
{ "set": "1-ai", "profile_id": "sad",
  "text": "[sad] 그런 말은 하지 말지 그래...",
  "temperature": 0.3, "top_p": 0.4,            // 생략하면 0.3 / 0.4
  "model": "s2.1-pro-free",                    // GET /voices의 models 안에서만
  "model_id": "9f3c…" }                        // 선택 — 특정 제작 버전 지목 (아래)

// 응답 — JSON이 아니다
200 audio/mpeg
X-TTS-Asset-Id: asset_…
X-TTS-Reference-Id: cb758ab6…                  // 합성에 실제 쓰인 Fish 모델 ID
X-TTS-Model-Version-Id: 9f3c…                  // 그 제작 버전의 uuid — 현역 미지목이면 없다
```

- 허용 필드는 정확히 `set`, `profile_id`, `text`, `model`, `temperature`, `top_p`, `model_id`다.
  `format`·`user_id`·`character_id`·`reference_id`·`prosody`를 비롯한 다른 필드는 `400`이다.
- `set`·`profile_id`·`text`는 비어 있지 않은 문자열이어야 한다. `model`을 보내면 비어 있지
  않은 문자열이고 `GET /voices`의 `models` 안에 있어야 한다.
- `temperature`는 실제 JSON 숫자 `0..1`, `top_p`는 실제 JSON 숫자 `0 초과..1`만 받는다.
  문자열 숫자, `null`, 범위 밖 값은 보정하지 않고 `400`으로 거절한다.
- `reference_id`와 프로필 `prosody`는 서버가 원장에서 해석해 싣는다. 호출자는 Fish
  내부 ID를 몰라도 되고, 성우 모델을 바꿔도 호출자 쪽이 바뀌지 않는다.
- `model_id`는 특정 제작 버전의 지목이다. [backoffice 면의 `GET /voice-actors/:id/model-versions`](./backoffice-api-v1.md)의
  uuid를 보내면 현역 대신 그 버전으로 합성한다. 승격 없이 후보를 들어보는 경로이며,
  평가로 현역을 정하는 순서가 성립한다. 검증 규칙은 현역 지정과 같다: 같은 성우(`set`의),
  같은 감정(`profile_id`의), 내려가지 않은(`active`) 버전만 유효하고, 아니면 `400`이다.
  생략하면 현역(미지목이면 등록값)으로 합성한다.
- 합성 귀속이 응답과 asset에 남는다. 현역 지정이 바뀌면 같은 요청이 다른 소리를
  내므로, 실제 쓰인 `reference_id`와 제작 버전을 `X-TTS-Reference-Id`·`X-TTS-Model-Version-Id`
  헤더로 반환하고 asset 조회(`GET /tts/assets/:id`)의 `reference_id`·`model_version_id`·
  `model_version` 필드에 기록한다. 평가뿐 아니라 studio·delivery의 줄 asset도 같은
  필드를 남긴다(대본 합본은 여러 줄이므로 null).
- 프로필의 `prosody`(발화 속도 등)는 서버가 싣는다. 프로필에 딸린 성질이므로
  호출자가 실어 보내지 않는다. 보내는 쪽마다 값이 갈리면 같은 성우가 두 소리를 낸다.
- `text`는 cue를 포함한 최종 문자열을 그대로 받는다. cue를 붙이는 판단은
  `POST /classify`가 하고 이 면은 판단하지 않는다. 사람 손으로 고친 결과가
  그대로 통해야 하기 때문이다.
- 응답 바이트를 영속 spool에 함께 기록한다. 응답 종료는 spool·DB outbox 확정 뒤이며 S3 업로드는 비동기다.
- asset 상태와 바이트는 `GET /tts/assets/:id`, 저장 완료본은 `/content`에서 읽는다. pending content는 `409`다.
- 런으로 기록되지 않는다. 여러 요청을 묶어 런으로 만드는 것은 호출자의 일이다.
- 바이트를 모으지 않고 스트리밍한다. 따라서 "헤더가 나간 뒤의 실패"라는 상태가 있고,
  그때는 `{ error }`를 덧붙이지 않고 연결을 끊는다. 뒤에 붙인 JSON을 호출자가
  오디오로 읽기 때문이다. 상태코드로 알릴 수 있는 실패는 첫 바이트 이전의 것뿐이다.

| 상태  | 언제                                                                                |
| ----- | ----------------------------------------------------------------------------------- |
| `400` | 필수값 누락·잘못된 타입·범위 밖 숫자·알 수 없는 필드·세트/프로필 없음·허용 밖 모델·`model_id` 위반(uuid 아님·원장에 없음·다른 성우·다른 감정·내려간 버전) |
| `502` | Fish 호출 실패. 사유는 `error`에, Fish가 준 상태는 `upstream_status`에 따로 실린다 |
| `503` | `FISH_AUDIO_API_KEY` 없음                                                           |

`upstream_status`를 따로 두는 이유: 우리 쪽 `502`만으로는 재시도할 값인지(429·5xx)
아닌지(4xx)를 가릴 수 없다. Fish의 429를 그대로 되돌리면 호출자가 이 서버에 속도
제한이 걸린 것으로 읽는다.

```jsonc
{ "error": "Fish Audio API 오류 (429 Too Many Requests)\n…", "upstream_status": 429 }
```

### `POST /tts/delivery/clients/:client_id/utterances`

접속 중인 게이트웨이 회선으로 한 문장을 전송 큐에 넣는다. 이 노드의 실시간 경로이고
[`WS /api/v1/tts/delivery/gateway`](#7-websocket-apiv1ttsdeliverygateway-게이트웨이)와 짝이다.

```jsonc
// 요청 — 성우를 정하는 규칙은 /classify와 같다 (set 직접 지정)
{ "text": "[happy] 안녕하세요",              // cue 포함 최종 문자열. 이 면은 판단하지 않는다
  "set": "1-ai", "profile_id": "neutral",    // profile_id를 생략하면 그 세트의 중립 성우
  "idempotency_key": "utterance-42",
  "callback_url": "https://api.internal/cue-played",
  "sample_rate": 44100,                      // GET /voices의 stream.sample_rates 안에서만
  "speed": 1.0,                              // 0.7~1.4. 생략하면 1
  "interrupt": false }                       // true면 말하던 것을 끊고 이것을 말한다

// 응답 — 오디오가 아니라 접수 확인이다
202 { "utterance_id": "u_1a2b3c4d_7",
      "client_id": "user-1234",
      "session_id": "s_gw1_ab12cd34ef56",
      "voice_set": "1-ai",
      "matching": { "source": "direct_set", … },
      "asset_id": "asset_…" }
```

- 오디오는 이 응답에 실리지 않는다. 접수만 응답하고 생성·전송은 게이트웨이 소켓으로 흐른다.
- 재생 완료 통지도 이 노드를 거치지 않는다. `idempotency_key`와 `callback_url`을 발화
  프레임에 그대로 실어 내려보내고, 게이트웨이가 실제 재생 시점에 그 주소로 직접 POST한다.
  사유: 홉을 늘리면 유실 확률만 올라가고, 이 노드가 무상태로 남아야 여러 대로 확장할 수 있다.
- 한 이벤트 = 한 발화다. 대본 전체를 한 요청으로 보내지 않는다. 발화 경계가 있어야
  그 단위로 재전송·순서 보장·취소가 성립한다. 줄 사이 무음도 넣지 않는다(스튜디오
  경로의 120ms와 다르다). 발화 간격은 게이트웨이와 호출자의 몫이다.
- 포맷은 협상 대상이 아니다. 언제나 `s16le` mono pcm이고 `format` 필드를 받지 않는다.
  사유: 받는 쪽에 디코더가 없어 잘못 고른 포맷이 `400`이 아니라 잡음으로 나타난다.
  선택지를 없애면 그 실패가 구조적으로 사라진다.

| 상태  | 언제                                                      | 발행한 쪽이 할 일          |
| ----- | --------------------------------------------------------- | -------------------------- |
| `202` | 접수. 합성·전송은 비동기로 진행                           | ack 대기                   |
| `400` | `text`가 비었음 · 성우를 못 찾음 · 허용 밖 값             | 수정 필요. 재시도 무의미   |
| `404` | 그 `client_id`로 접속한 게이트웨이가 없음                 | outbox에 두고 재전송       |
| `409` | 그 회선의 발화 큐가 찼음(8)                               | 백오프 후 재전송           |
| `501` | 이 배포에 발화 발행이 배선되지 않음                       | —                          |
| `503` | `FISH_AUDIO_API_KEY` 없음                                 | —                          |

`400`과 `404`의 구분이 이 면의 핵심이다. 앞은 고쳐야 할 일이고 뒤는 기다렸다 다시
보내면 될 일이다. `client_id`를 몸통이 아니라 경로에 두는 이유가 이것이다. 이 저장소는
"몸통 속 참조가 틀림"과 "경로가 가리키는 대상 없음"을 그 둘로 갈라 쓴다.

접속 중인 회선 목록은 backoffice 면의
[`GET /tts/delivery/clients`](./backoffice-api-v1.md#7-회선-목록)로 갔다(운영·디버깅용).

### `POST /tts/delivery/clients/:client_id/scripts`

원문 대본을 서버가 분류하고, 접속 중인 GW 회선으로 줄별 PCM을 연속 전송한다. 빈 줄을
제외한 줄바꿈 하나가 스니펫 하나이며 요청당 최대 32줄이다. 대본 전체가 큐 작업 하나이므로
줄 사이에 다른 발화가 끼지 않는다.

```jsonc
// 요청 — 분류와 TTS 설정을 한 번에 받는다
{ "text": "첫째 줄\n둘째 줄",
  "set": "1-ai",
  "classifier_model": "gpt-5.6-luna",
  "service_tier": "default", "classify_strategy": "full",
  "model": "s2.1-pro-free", "sample_rate": 44100,
  "speed": 1, "temperature": 0.3, "top_p": 0.4,
  "idempotency_key": "script-42",
  "callback_url": "https://api.internal/line-played",
  "interrupt": false }

// 분류·검증·큐 등록이 끝난 뒤 응답한다
202 { "script_id": "script_…", "client_id": "user-1234", "session_id": "s_…",
      "line_count": 2, "voice_set": "1-ai", "matching": { … },
      "combined_asset_id": "asset_…", "inter_line_gap_ms": 120,
      "classifier": { "model": "…", "tier": "default", "strategy": "full", "usage": { … } },
      "config": { "model": "s2.1-pro-free", "sample_rate": 44100, "speed": 1, … },
      "lines": [
        { "line_id": "line_…", "index": 0, "text": "첫째 줄",
          "annotated_text": "[calm] 첫째 줄", "selected_profile_id": "neutral",
          "primary_emotion": "neutral", "intensity": "medium", "cues": ["calm"], "reason": "…" }
      ] }
```

- `202` 전에 회선·capability·큐 용량·입력·분류·TTS 설정을 모두 검사한다.
- GW가 `attach.capabilities`에 `script-delivery-v1`을 선언하지 않았으면 `409`다.
- 분류가 끝나면 모든 줄의 Fish TTS 연결을 병렬로 연다. 생성 완료 순서와 관계없이 GW 출력은
  항상 대본 줄 순서로 직렬화한다. 서버는 무음 PCM을 보내지 않고 GW가 실제 재생 사이에
  `inter_line_gap_ms`(현재 120ms)를 적용한다.
- 성공한 최종 시도는 줄별 raw PCM asset으로 저장한다. 줄 로컬 저장은 다음 줄 스트리밍을
  막지 않지만 `script-end` 전에는 spool·DB upload 등록까지 끝낸다. S3 업로드는 비동기다.
- 대본이 모두 성공하고 줄 asset이 로컬 확정되면 별도 worker가 S3의 줄 PCM을 순서대로 읽어
  줄 사이 120ms 무음을 넣은 WAV 합본을 만든다. 합본은 `combined_asset_id`로 추적한다.
- 줄 저장 실패는 재생을 중단하지 않는다. `script-end.status`는 재생 결과를 유지하고
  `script-end.storage`에 저장 실패를 별도로 표시한다.
- GW 전달 바이트가 0이고 Fish 오류가 상태 없음·429·5xx일 때만 250ms 뒤 한 번 재시도한다.
  일부 PCM이 이미 전달됐거나 4xx·취소·전송 실패이면 재시도하지 않고 대본을 중단한다.
- `interrupt: true`는 분류가 성공한 뒤 기존 현재 작업과 대기열을 취소하고 이 대본을 넣는다.
- `idempotency_key`는 전달 메타데이터이며 서버가 중복 요청을 제거하지는 않는다.
- 작업은 메모리 큐에만 있고 프로세스 재시작·GW 재연결 후 자동 재개하지 않는다.

상태코드는 단일 발화와 같고, 여기에 32줄 초과가 `400`, capability 미지원이 `409`,
분류기 위쪽 실패가 `502`, 분류기/Fish 키 부재가 `503`으로 더해진다.

## 4. 성우 원장

> **2026-09 이관.** 제품 API 에는 이제 **publish 로 받은 발행본만** 있다. 성우 UUID 발급·baseline·후보·검수·draft 는
> 백오피스 API(8788)의 Voice 제작 원장([`backoffice/backend/docs/contract/v1.md`](../backoffice/backend/docs/contract/v1.md)
> §Voice 제작 원장)이고, 제품 API 의 backoffice 면(publish·retire·조회)은 [backoffice-api-v1.md](backoffice-api-v1.md)다.
> 아래 `/voice-actors` 서술은 2026-09-02 이전 스냅샷이다 — 현행 경로는 `GET /voices`·`POST /voices/validate` 이고
> 생명주기 이벤트(`voice_actor.*`·`voice.*`)는 없다.

이 노드는 성우 원장을 소유하고 TTS를 제공한다. 사용자×캐릭터×성우 매핑의 정본은
외부 노드에 있다. 외부 노드가 이 원장의 `id`(uuid)를 보관하고, 합성·분류 요청에는
해석을 끝낸 `set`(성우 이름)을 실어 보낸다. 이 노드는 성우 선택을 대신 판단하지 않는다.

외부가 보관한 uuid가 조용히 부패하지 않도록 이 노드는 두 가지를 보장한다.

1. 생명주기 이벤트: 성우의 가용성이 바뀌거나(backoffice 면의 `PATCH /status`) 성우가 삭제되면
   integration outbox로 `voice_actor.status.changed` · `voice_actor.deleted` 이벤트가
   외부 노드(백오피스 API 8788)에 전달된다. payload는
   `{ voice_actor_id, name, status, occurred_at }`
2. 벌크 점검: 이벤트 유실에 대비한 전량 대조는 아래 `POST /voice-actors/validate`로 한다

감지한 다음의 파손 정책(대체 성우 지정·매핑 해제 등)은 캐릭터와 사용자를 아는
외부 노드의 몫이다. 이 노드는 사용할 수 없는 성우로 온 요청을 명시 에러로 거절할 뿐
폴백하지 않는다.

> 2026-08-19 이전에는 매핑 테이블과 `(user_id, character_id)` 2단 해석이 이 노드에
> 있었다. 정본이 외부와 이중이 되어 제거했다. `/characters/*/voice`·`/users/*/voice`
> 6경로는 별칭 없이 `404`다.

### `GET /voice-actors`

캐릭터에 붙일 성우를 고르는 목록이다. 외부가 보관하는 것은 `id`(uuid)이고 `name`은
사람용 표시다. 따라서 성우 이름을 바꿔도 외부 참조가 깨지지 않는다.

```jsonc
{
  "voice_actors": [
    {
      "id": "0b2f0e4c-…",
      "name": "1-ai",
      "status": "active",
      "stage": "approved",
      "emotions": [{ "emotion": "neutral", "short_label": "중립" }],
    },
  ],
}
```

`status`(가용성)와 `stage`(제작 단계)는 서로 다른 축이다.

| `status`   | 뜻                                            |
| ---------- | --------------------------------------------- |
| `created`  | 미공개. 새로 만든 성우의 시작 상태            |
| `active`   | 서비스 중                                     |
| `inactive` | 내림                                          |

소비 규칙은 이분법이다. `active`가 아니면 목록·합성에서 빠진다.
이 창구는 **`active` 고정이다** — `include_inactive`·`stage` 쿼리를 보내도 무시한다.
검수 중인 성우가 서비스에 노출되지 않게 하기 위해서이며, 넓힌 조회는 backoffice 면의
[`GET /voice-actors`](./backoffice-api-v1.md#3-성우-원장-넓힌-조회와-쓰기)에만 있다.

### `POST /voice-actors/validate`

외부 노드가 자기 매핑에 보관한 성우 uuid를 전량 대조하는 창구다.
질의한 id마다 답하고, 없는 id도 에러가 아니라 `exists: false`로 답한다.
"없다"가 이 창구의 정보이기 때문이다.

```jsonc
// 요청 — 한 번에 200개까지
{ "ids": ["0b2f0e4c-…", "11111111-…"] }

// 응답
{ "results": [
    { "id": "0b2f0e4c-…", "exists": true,  "status": "active", "name": "1-ai" },
    { "id": "11111111-…", "exists": false, "status": null,     "name": null }
  ] }
```

| 상태  | 언제                                                                     |
| ----- | ------------------------------------------------------------------------ |
| `400` | `ids`가 배열이 아니거나 비었음 · 200개 초과 · uuid가 아닌 값(이름 포함) |

### 오류 의미론 (원장 공통)

| 상태  | 언제                                                                     |
| ----- | ------------------------------------------------------------------------ |
| `400` | `voice_actor_id`가 uuid가 아님(성우 이름을 보낸 경우 포함)              |
| `404` | 경로가 가리키는 성우가 없음                                              |

외부 매핑이 `active`가 아닌 성우를 가리키는 경우 합성·분류 요청은 `400`으로 멈춘다.
다른 성우로 대체하지 않으며, 대체는 이벤트를 받은 외부 노드가 결정한다.

## 5. 성우 제작 상태와 이력

제품 API 에는 없다. 성우 생성·baseline·감정 정의·후보 검수·draft·후보 청취는 **백오피스 API(8788)**
([`backoffice/backend/docs/contract/v1.md`](../backoffice/backend/docs/contract/v1.md) §Voice 제작 원장)이고,
제품 API 의 backoffice 면에는 `PUT /voices/:id/publish`·`POST /voices/:id/retire`·조회만 남았다
([backoffice-api-v1.md](./backoffice-api-v1.md)). 구 무접두 경로와 옛 제작 경로는 별칭 없이 `404`다.

## 6. WebSocket /api/v1/tts/studio (스튜디오)

소켓 하나가 세션 하나다. 소켓이 닫히면 Fish 연결도 정리된다.

클라이언트 쪽도 WebSocket인 이유는 순서 보장이다. 오디오 프레임에는 줄 번호가 없고
`line-start` → 바이너리… → `line-end` 괄호로만 소속이 정해지므로, 순서가 어긋나면
청크가 옆줄에 붙는다.

### 6.1 인증 (첫 프레임)

WebSocket에는 헤더를 붙일 수 없으므로 토큰을 첫 메시지로 보낸다.
`authed`를 받기 전에는 어떤 작업도 받아들이지 않는다. 과금되는 작업이 전부 그 아래 있다.

```jsonc
→ { "type": "auth", "token": "…" }
← { "type": "authed" }
```

### 6.2 클라이언트 → 서버

| 메시지                                                                                                         | 뜻                                                                                                                                    | 과금                                      |
| -------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------- |
| `auth {token}`                                                                                                 | 인증                                                                                                                                  | 없음                                      |
| `classify {text, set, config, classifier_model?, service_tier?, classify_strategy?}` | 대본 분류. 셋 다 voices의 허용 목록 안에서만. 성우는 `set` 직접 지정만, 없으면 거부 | OpenAI 1회 · `accum-last`면 줄 수만큼 |
| `synthesize {lines, only, force, config}`                                                                      | 생성. `only`로 대상 한정, `force`로 캐시 무시                                                                                         | Fish = 대상 줄 수                         |
| `select-take {index, take}`                                                                                    | 테이크 전환                                                                                                                           | 없음                                      |
| `abort`                                                                                                        | 진행 중인 연결 정리                                                                                                                   | 없음                                      |

`force`는 `only`가 비어 있으면 거부된다. 대상 없는 전체 강제 생성은 실수로 큰 비용이
나가기 때문이다.

`synthesize.lines[]`에는 `{index, text, selected_profile_id, cues}`만 담는다.
판정(`primary_emotion`·`intensity`·`reason`)은 보내지 않는다. 서버 보관본이 진실이고,
재구성해 되돌려 보내면 조용히 덮이기 때문이다.

### 6.3 서버 → 클라이언트

| 프레임                                                                                                        | 뜻                                                                                                                                                                                        |
| ------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 바이너리                                                                                                      | 오디오 청크(직전 `line-start`의 줄에 속한다)                                                                                                                                              |
| `authed`                                                                                                      | 인증 통과                                                                                                                                                                                 |
| `classifying {lines, model, tier, strategy, calls}`                                                           | 분류 시작. `calls`가 이번 분석의 OpenAI 호출 수                                                                                                                                           |
| `classified-line {count, total, line}`                                                                        | 미리보기. 줄 하나가 분류되는 즉시 전송. 서버가 재시도하면 같은 줄이 다시 올 수 있다. `accum-last`에서는 도착 순서가 줄 순서와 다를 수 있으므로 `line.index`로 자리를 잡는다               |
| `classified {lines, profiles, classify_ms, first_line_ms, model, tier, strategy, usage, voice_set, matching}` | 최종 확정본. 전체 2차 검증 통과본이므로 미리보기로 채웠다면 반드시 이것으로 덮는다. `voice_set`·`matching`은 어느 성우가 어떤 경위로 정해졌는지(`matching`은 `POST /classify`와 같은 모양) |
| `plan {session_id, config, total, targets, reused, forced}`                                                   | 무엇을 만들고 무엇을 재사용하는지. `session_id`는 8787의 Studio 세션 식별자이며 8788이 이를 run으로 투영한다                                                                               |
| `line-start {index, profile_id}`                                                                              | 줄 시작                                                                                                                                                                                   |
| `line-end {index, stats, take}`                                                                               | 줄 끝. `stats.asset_id`·`seconds`·`first_audio_ms`·`bytes`                                                                                                                                |
| `line-all-cached`                                                                                             | 만들 것이 없어 즉시 종료. 재사용 줄의 소리는 이 앞에서 `line-start`→바이너리→`line-end`로 재전송된다(Fish 0회). 새로 만든 소리와 똑같이 다루면 된다                                       |
| `take-selected {index, take, stats}`                                                                          | 테이크 전환 완료                                                                                                                                                                          |
| `timeline {entry}`                                                                                            | 이벤트 하나(진단용)                                                                                                                                                                       |
| `done {summary}`                                                                                              | 종료 + 세션 요약. 같은 내용이 outbox를 거쳐 8788의 run 기록으로 반영된다                                                                                                                   |
| `failed {message}`                                                                                            | 실패                                                                                                                                                                                      |

`plan.config`는 서버가 정규화한 실제 적용값이다. 요청에 실어 보낸 값이 아니라 이 값이
이번 생성에 적용된다.

### 6.4 오디오 형식

`pcm 16bit LE mono`. 샘플레이트는 `plan.config.sample_rate`.
줄 사이 무음은 120ms로 고정이다. 이 노드의 다른 생성 경로도 같은 값을 쓰므로,
산출물을 나란히 놓고 들으려면 이 값을 유지한다.

압축 포맷은 지원하지 않는다. 서버가 길이를 재지 못하면 `audio_seconds`·
`realtime_factor`가 통째로 null이 되는데, 그 둘이 이 면의 핵심 계측이다.

## 7. WebSocket /api/v1/tts/delivery/gateway (게이트웨이)

소켓 하나가 클라이언트 회선 하나다. 실시간 중계 경로의 절반이고, 나머지 절반은
[`POST /tts/delivery/clients/:client_id/utterances`](#post-ttsdeliveryclientsclient_idutterances)다.

연결은 게이트웨이가 연다. 이 노드가 게이트웨이로 접속하지 않는다. 세션을 소유한
인스턴스가 스스로 접속하면 이 노드가 어느 인스턴스에 그 회선이 있는지 알 필요가 없다.

### 7.1 인증 (업그레이드 요청 헤더)

스튜디오 소켓이 첫 프레임으로 토큰을 받는 것은 브라우저가 헤더를 붙일 수 없기
때문이고, 게이트웨이는 서버이므로 그 제약이 없다. 따라서 여기서는 핸드셰이크에서 끝낸다.

```
GET /api/v1/tts/delivery/gateway HTTP/1.1
Authorization: Bearer <API_TOKEN>       →  101 Switching Protocols
                                        →  401 (토큰이 틀리면 프레임까지 가지 않는다)
```

### 7.2 접속 (`attach`)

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
  리샘플러를 세울 수 있다. 값은 `GET /voices`의 `stream`과 같다
- `client_id`는 세션보다 오래 사는 키다. 발화 발행이 지목하는 것이 이 값이고, 서버는
  `session_id`·`instance_id`를 해석하지 않는다(로그 대조용 참고값)
- 같은 `client_id`로 새 연결이 오면 나중 것이 이긴다. 앞의 것은 진행 중 발화를
  취소하고 닫힘 코드 `4001`(superseded)로 닫힌다. 게이트웨이가 이것을 망 오류와
  구분해야 재연결 폭풍에 빠지지 않는다
- 서버는 아는 capability만 `attached.capabilities`로 되돌린다. 기존 GW는 빈 배열로
  접속해 단일 발화만 받고, 대본 API는 `script-delivery-v1` 회선만 받는다

### 7.3 발화 (서버 → 게이트웨이)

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
갈린다. 이 값이 없으면 "느리다"는 사실만 남는다. 중단·실패로 아무것도 만들지 못했으면
둘 다 `null`이다(잴 것이 없다).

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

### 7.4 대본 (서버 → 게이트웨이)

대본은 `script-start`와 `script-end`가 기존 발화 괄호 여러 개를 감싼다. `line_id`는
재시도에도 유지되고 `utterance_id`·`asset_id`·`attempt`는 시도마다 달라진다.

```jsonc
← { "type": "script-start", "script_id": "script_…", "line_count": 2,
    "idempotency_key": "script-42", "callback_url": "https://api.internal/line-played",
    "combined_asset_id": "asset_…", "inter_line_gap_ms": 120,
    "voice_set": "1-ai", "matching": { … }, "config": { … },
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
`line_count`, `utterance_id`, `asset_id`, `idempotency_key`, `attempt`, `played_at`을 직접 POST한다.
`retrying: true`인 중간 실패는 callback하지 않는다. 최종 실패는 `status: "aborted"`로 알린다.
GW는 callback을 보낸 뒤 마지막 줄이 아니라면 120ms를 기다리고 다음 줄을 재생한다. 다음 줄
PCM을 이미 수신했더라도 이 재생 간격을 지켜야 한다.

합본 asset은 `capturing → pending_composition → pending_upload → stored` 순서로 진행한다.
대본 실패·취소 또는 줄 로컬 저장 실패면 `failed`·`cancelled`로 끝나고 합본을 만들지 않는다.
성공한 줄별 asset은 그대로 유지된다. 줄별 asset과 합본 asset은 관계만 기록하며 어느 한쪽의
생명주기가 다른 쪽을 연쇄 삭제하지 않는다.

### 7.5 게이트웨이 → 서버

```jsonc
→ { "type": "cancel", "utterance_id": "u_1a2b3c4d_7" }   // 생략하면 지금 말하는 것
→ { "type": "cancel", "script_id": "script_1a2b3c" }     // 대본 전체 취소
→ pong                                                    // 서버가 25초마다 ping한다
```

pong은 선택이 아니다. 반쯤 죽은 소켓이 `client_id`를 붙들고 있으면 이후 모든 발행이
허공으로 나간다(발행한 쪽은 `202`를 받고 아무 소리도 나지 않는다). 응답이 없으면 끊는다.

올려보낸 바이너리는 버린다. 오디오는 한 방향으로만 흐른다.

### 7.6 닫힘 코드

| 코드   | 뜻                                                  |
| ------ | --------------------------------------------------- |
| `4001` | 같은 `client_id`로 새 연결이 와서 대체됨             |
| `4002` | `attach`가 5초 안에 오지 않음                        |
| `4003` | 신원을 얻기 전에 잘못된 프레임을 보냄                |

### 7.7 역압

현재 줄의 조각이 실제로 소진될 때까지 그 줄의 다음 조각을 소비하지 않는다. 받는 쪽이
20ms 실시간 페이싱이라 앞서 보내면 큐만 쌓이기 때문이다. 대본 경로는 모든 줄의 Fish
생성을 병렬로 시작하지만, 각 결과는 자기 순서가 올 때까지 GW로 내보내지 않는다. GW 출력은
끝까지 직렬이며 약 512KB가 밀리면 현재 줄 소비가 멈춘다.
