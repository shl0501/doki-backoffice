# Backoffice API 계약 v1

> `fish-audio-tools`(8787 제품 서버)의 `server/docs/contract/backoffice-api-v1.md`에서 복사한 소비자용 스냅샷이다(2026-08-20 신설). 실제 배포 동작과 충돌하면 제품 서버(8787)의 최신 계약이 우선한다.
>
> **이 저장소가 할 일**: 성우 제작·운영 호출을 `/api/v1/backoffice/…` + `BACKOFFICE_TOKEN`으로 교체한다. 서버가 폴백 상태(BACKOFFICE_TOKEN 미설정)로 먼저 배포되므로 구 토큰으로도 새 경로가 동작하고, 교체가 끝나면 서버에 BACKOFFICE_TOKEN을 설정해 분리를 발효한다. 구 무접두 경로는 `404`다.

이 문서는 제품 서버(8787)의 **backoffice 면** — 성우를 만들고 검수하고 운영하는 창구 —
전부를 정의한다. 호출자(backoffice web/api·voice-lab)는 코드를 보지 않고 이 문서만으로
연동한다. 제품 면(진열·분류·합성·발화 발행)은 [product-api-v1.md](./product-api-v1.md)가 정본이다.

## 1. 공통 규칙

- 베이스 URL: `http(s)://<host>/api/v1/backoffice`
- 인증: 모든 요청에 `Authorization: Bearer <BACKOFFICE_TOKEN>` 헤더 필수
  - **superset**: `BACKOFFICE_TOKEN`은 제품 면도 통과한다. voice-lab이 asset 다운로드·
    `GET /voices` 조회를 같은 토큰으로 하기 위해서다. 반대는 막힌다 — `API_TOKEN`은
    브라우저에 배포되는 토큰이라 이 면(성우 삭제 등 파괴 작업)을 열지 못한다
  - **폴백**: 서버에 `BACKOFFICE_TOKEN`이 없으면 이 면이 `API_TOKEN`으로 열린다(이행기용,
    부팅 시 경고 출력). prod는 반드시 두 토큰을 다른 값으로 채운다
- 오류 응답: 제품 계약과 같은 한 모양 `{ "error": "…" }`다
  ([product-api-v1.md §1](./product-api-v1.md#1-공통-규칙))
- 성우 원장의 소유·생명주기 이벤트·외부 노드와의 관계는
  [product-api-v1.md §4](./product-api-v1.md#4-성우-원장)가 정본이다

## 2. 엔드포인트 목록

REST 11경로(메서드까지 세면 14). 과금이 발생하는 것은 Fish 원격 모델 삭제뿐이다.

| 엔드포인트                                          | 무엇                                                         | 과금       |
| --------------------------------------------------- | ------------------------------------------------------------ | ---------- |
| `GET /voice-actors?include_inactive=&stage=`        | 성우 원장의 넓힌 목록(검수 중·내린 성우 포함)                | 0          |
| `POST /voice-actors`                                | 성우 생성                                                    | 0          |
| `GET /voice-actors/:id`                             | 성우 상세: 감정별 현역 모델 + 이력 개수 + `allowed_stages`   | 0          |
| `DELETE /voice-actors/:id`                          | 성우 통째 삭제, 딸린 버전 기록 포함 (outbox 이벤트로 나간다) | 0          |
| `GET`·`PUT /voice-actors/:id/model-versions`        | 제작 이력 조회 · registry 멱등 저장                          | 0          |
| `PUT /voice-actors/:id/emotions/:emotion/serving`   | 현역 지정: `{ model_id }`                                    | 0          |
| `PATCH /voice-actors/:id/stage`                     | 제작 단계: `{ stage }`                                       | 0          |
| `PATCH /voice-actors/:id/status`                    | 서비스 가용성: `{ status }` (변화는 outbox 이벤트로 나간다)  | 0          |
| `DELETE /voice-model-versions/:id`(·`/remote`·`/audio`) | 삭제 셋: DB 기록 / Fish 원격 / 오디오 요청(`202`)        | `/remote`만 **Fish 1** |
| `GET /operations/asset-deletions`                   | 대기 중인 오디오 삭제 작업                                   | 0          |
| `POST /operations/asset-deletions/:id/complete`     | 삭제 작업 완료 기록                                          | 0          |
| `GET /tts/delivery/clients`                         | 접속 중인 게이트웨이 회선 목록(운영·디버깅)                  | 0          |

> 2026-08-20 이전에는 이 면이 `/api/v1` 무접두 경로에 제품 면과 섞여 있었다.
> 구 경로는 별칭 없이 `404`다.

## 3. 성우 원장 (넓힌 조회와 쓰기)

### `GET /voice-actors?include_inactive=false&stage=`

제품 면의 `GET /api/v1/voice-actors`(active 고정)와 같은 목록의 넓힌 판이다.
같은 원장 서비스에서 나오므로 두 면의 목록이 갈릴 수 없다. 응답 모양은
[product-api-v1.md §4](./product-api-v1.md#get-voice-actors)와 같다.

- `include_inactive=true`: `active`가 아닌 성우(검수 중 `created`, 내린 `inactive`)까지
- `stage=reviewing` 등: 제작 단계로 좁힘

기본(쿼리 없음)은 제품 면과 같은 `active`만이다. 검수 중인 성우가 실수로 화면에
서지 않게 하려면 넓힘을 명시해야 한다.

### `POST /voice-actors`

```jsonc
// 요청                       // 응답
{ "name": "5-ai" }            201 { "id": "0b2f0e4c-…", "name": "5-ai",
                                    "status": "created", "stage": "draft", "registered_at": null }
```

새 성우는 서비스에 노출되지 않은 채로 생성된다(`stage: "draft"`, `status: "created"`).
승인(stage)과 노출(status)은 다른 축이라 만들자마자 진열대에 서지 않는다.
공개할 때 `PATCH /status`를 따로 호출한다.

이름은 1~64자이고 중복은 거절된다(멱등이 아니다).

### `GET /voice-actors/:id`

감정별 현역 모델과 이력 개수, 지금 갈 수 있는 제작 단계(`allowed_stages`)를 준다.

```jsonc
{ "id": "0b2f0e4c-…", "name": "1-ai", "status": "active", "stage": "approved",
  "allowed_stages": [],
  "emotions": [
    { "emotion": "sad", "is_baseline": false,
      "serving": { "model_id": "9f3c…", "version": 6, "reference_id": "cb758ab6…", "title": "…" },
      "history_count": 6 }
  ] }
```

### `GET`·`PUT /voice-actors/:id/model-versions?emotion=`

제작 이력의 조회와 registry 문서의 멱등 저장이다. `GET`은 반려된 버전까지 전부
준다 — 왜 내려갔는지가 검수의 재료다. `PUT`은 문서에 없는 행을 지우지 않는다.

## 4. 제작 단계와 현역 지정

### 제작 단계 (`PATCH /voice-actors/:id/stage`)

`draft` → `review_pending` → `reviewing` → `verified` → `approved` \| `rejected`.
건너뛰는 전이는 `400`이다. `GET /voice-actors/:id`가 `allowed_stages`로 지금 갈 수 있는
곳을 알려준다. 전이표를 복사하지 말고 이 값을 쓴다. 복사하면 규칙이 두 벌이 되어
한쪽만 고쳐졌을 때 버튼은 있는데 눌리지 않는 상태가 생긴다.
반려는 `draft`·`review_pending`으로 되돌릴 수 있고, `approved` 뒤에는 단계가 움직이지 않는다.

### 가용성 (`PATCH /voice-actors/:id/status`)

`created` \| `active` \| `inactive`. 소비 규칙은 이분법이다 — `active`가 아니면
제품 면의 목록·합성에서 빠진다. 변화는 integration outbox를 거쳐
`voice_actor.status.changed` 이벤트로 외부 노드(백오피스 API 8788)에 전달된다.

### `PUT /voice-actors/:id/emotions/:emotion/serving` (현역 지정)

```jsonc
// 요청                                    // 응답
{ "model_id": "9f3c…" }                    { "emotion": "sad",
                                             "serving": { "model_id": "9f3c…", "version": 6,
                                                          "reference_id": "cb758ab6…" } }
```

`model_id`는 제작 이력의 uuid이지 Fish의 `reference_id`가 아니다. 서버는 세 가지를
확인한다: 같은 성우인가, 같은 감정인가, 내려가지 않은(`active`) 모델인가.

지목은 다음 생성부터 즉시 반영된다. `POST /tts/evaluation`·WS 생성·게이트웨이 발화가
이 감정으로 쓰는 목소리가 그 모델로 바뀌고, `GET /voices`의 `reference_id`도 함께
바뀐다. 재배포도 시드 재실행도 필요 없다(그 수동 이관을 없애려고 둔 창구다). 아직 한
번도 지목되지 않은 감정은 등록 시점 값으로 나온다.

승격 전에 후보 버전을 들어보는 경로는
[`POST /tts/evaluation`의 `model_id`](./product-api-v1.md#post-ttsevaluation)다.
현역을 건드리지 않고 그 버전으로 한 번 합성한다.

## 5. 삭제 (셋을 따로)

기록, Fish 원격 모델, 오디오는 독립으로 고른다. "Fish 계정만 비우고 기록·음원은
남긴다"가 가능하다. soft delete가 아니라 실제 삭제이고, Fish 원격은 되돌릴 수 없다
(Fish에 seed가 없어 같은 음성을 다시 만들 수 없다).

현역 모델은 어느 것도 지울 수 없다. 먼저 현역을 다른 버전으로 바꿔야 한다.
DB의 `serving_version_id` FK(`on delete restrict`)가 최종 방어선이다.

성우를 통째로 지우면 감정·버전 이력이 함께 삭제된다. 외부 노드가 이 성우를 가리키는
매핑을 갖고 있을 수 있으나 그 정본은 그쪽에 있으므로 여기서 막지 않고,
`voice_actor.deleted` 이벤트로 알려 그쪽이 자기 매핑을 정리하게 한다.

`…/audio`는 지우지 않고 요청만 남긴다(`202`). 이 노드는 음원이 놓인 저장소에 닿지
못하므로 집행은 별도 도구가 나중에 한다(아래 [운영 작업 큐](#6-운영-작업-큐)).
`DELETE /voice-actors/:id`도 같은 요청을 남기며, 요청이 삭제보다 먼저 기록된다.
성우 행을 먼저 지우면 이름을 잃어 무엇을 지울지 알 수 없기 때문이다.

요청은 의미로 기록된다(누구의, 어느 감정, 몇 번째 버전). 파일 경로가 아니다.
수집 클립은 지우지 않는다. 런의 소유물이고 같은 클립에서 여러 버전이 나왔다.

## 6. 운영 작업 큐

오디오 삭제 요청의 집행 창구다. server는 요청을 남길 뿐 음원 저장소에 닿지 못하므로,
voice-lab이 이 큐를 읽어 실제 파일을 지우고 완료를 되돌려 적는다.

### `GET /operations/asset-deletions`

대기 중(미완료) 삭제 요청 전부를 준다.

```jsonc
{ "requests": [
    { "id": 7, "voice_actor_name": "1-ai", "scope": "model",
      "emotion": "sad", "version": 3, "reference_id": "cb758ab6…",
      "requested_at": "2026-08-17T00:00:00.000Z",
      "done_at": null, "removed": null, "note": null }
  ] }
```

`scope`는 `model`(한 버전) 또는 `actor`(성우 전체)다. 요청은 성우 행을 참조하지
않으므로 성우가 지워진 뒤에도 남는다 — 그래서 `voice_actor_name`이 스냅샷으로 실린다.

### `POST /operations/asset-deletions/:id/complete`

```jsonc
// 요청 — removed는 실제로 지운 경로 목록(빈 배열 허용)
{ "removed": ["voices/1-ai/sad/v3/…"] }

// 응답
200 { "id": 7, "done_at": "2026-08-17T00:01:00.000Z" }
```

| 상태  | 언제                                        |
| ----- | ------------------------------------------- |
| `400` | `removed`가 문자열 배열이 아님 · id가 양의 정수가 아님 |
| `404` | 그 id의 삭제 요청이 없음                    |
| `501` | 삭제 요청 저장이 이 배포에 배선되지 않음    |

## 7. 회선 목록

### `GET /tts/delivery/clients`

지금 접속 중인 게이트웨이 회선을 그대로 보여준다(운영·디버깅용).
발화·대본 **발행**(`POST /api/v1/tts/delivery/clients/:client_id/…`)은 제품 면이다 —
여기는 들여다보는 창구만 있다.

```jsonc
{ "clients": [{ "client_id": "user-1234", "session_id": "s_gw1_ab12cd34ef56", "instance_id": "gw1",
                 "capabilities": ["script-delivery-v1"] }] }
```

## 8. 오류 의미론

| 상태  | 언제                                                                                                                                                                 |
| ----- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `400` | uuid가 아닌 id · 이름 형태 위반(1~64자) · 이미 있는 이름 · 허용되지 않은 단계 전이 · 다른 성우·감정·내려간 모델을 현역으로 지정 · 모르는 `stage`/`status` 값 |
| `401` | 토큰 없음·불일치. 제품 `API_TOKEN`으로 이 면을 부른 경우 포함                                                                                                        |
| `404` | 경로가 가리키는 성우·모델·삭제 요청이 없음 · 구 무접두 경로                                                                                                          |
| `409` | 현역 모델을 지우려 함                                                                                                                                                |
| `202` | 오디오 삭제 요청 접수. 실제 삭제는 이 노드가 하지 않는다                                                                                                             |
| `501` | 삭제 요청 저장이 배선되지 않음. 기능 자체가 없다                                                                                                                     |
| `503` | `FISH_AUDIO_API_KEY` 없이 원격 삭제. 설정이 덜 된 것이므로 키를 넣으면 된다                                                                                          |

`501`과 `503`을 가르는 기준은 "고치면 되는 일인가"다. 키 부재는 `503`이고
(`POST /tts/evaluation`도 같다), `501`은 그 기능이 이 배포에 아예 없을 때만 쓴다.
