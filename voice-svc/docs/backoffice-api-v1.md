# 제품 API(8787) backoffice 면 계약 v1 — 소비자용 스냅샷

> voice-svc(8787 제품 서버)의 `server/docs/contract/backoffice-api-v1.md`에서 요약한 스냅샷이다(2026-09 이관 반영).
> 실제 배포 동작과 충돌하면 제품 서버(8787)의 최신 계약이 우선한다.

**이 면을 부르는 것은 백오피스 API(8788)뿐이다** — `backoffice/backend/adapters/voice-svc.mjs`.
브라우저와 Voice Lab 은 이 면을 모른다. 인증은 `Authorization: Bearer <BACKOFFICE_TOKEN>` 이고 8788 은
`VOICE_SVC_BACKOFFICE_TOKEN` 으로 보낸다(비어 있으면 `API_TOKEN` 폴백 + 부팅 경고).

Voice **제작**(UUID 발급·baseline·감정 정의·후보·검수·draft·후보 청취)은 이 면에 없다 — 이 저장소의 원장이고
계약은 [`backoffice/backend/docs/contract/v1.md`](../backoffice/backend/docs/contract/v1.md) §Voice 제작 원장이다.
제품 API 에는 publish 로 넘긴 **발행본만** 있다.

## 엔드포인트 (`/api/v1/backoffice`)

| Method | Path | 설명 | 8788 의 호출자 |
|---|---|---|---|
| `PUT` | `/voices/:voice_id/publish` | 발행본 전체를 받아 불변 버전 생성, 번호 부여. 멱등 | `services/voice-publisher.mjs` |
| `POST` | `/voices/:voice_id/retire` | 서비스 중지(`inactive`). 멱등 | `services/voice-publisher.mjs` |
| `GET` | `/voices/:voice_id` | 발행 이력 — 각 버전의 `source.publication_id` 로 재시도가 대조한다 | `services/voice-publisher.mjs`(retry) |
| `GET` | `/voices` | 발행된 Voice 목록(inactive 포함) | (운영 확인용) |
| `GET`·`POST` | `/operations/asset-deletions[/:id/complete]` | 오디오 삭제 요청 큐 | `voice-lab/tools/apply-asset-deletions.mjs` |
| `GET` | `/tts/delivery/clients` | 붙어 있는 delivery 회선 | (운영 확인용) |

## `PUT /voices/:voice_id/publish`

`:voice_id` 는 8788 이 채번한 UUID. 몸통은 8788 의 `voice_publications.payload` 그대로다.

```json
{
  "name": "narrator-a",
  "baseline": { "id": "<8788 voice_baselines.id>", "version": 2, "provider": "fish", "provider_reference_id": "…" },
  "emotions": [
    { "emotion": "sad", "display_name": "슬픔", "voice_description": "…", "labels": ["sad"], "best_for": ["후회"],
      "avoid_for": ["환호"], "default_cues": ["sad"], "prosody": { "speed": 0.95 },
      "model": { "id": "<8788 voice_emotion_models.id>", "version": 3, "provider": "fish", "provider_reference_id": "…" } }
  ],
  "source": { "publication_id": "<8788 voice_publications.id>", "draft_id": "…", "draft_revision": 4 },
  "published_by": "admin@example.com"
}
```

| 상태 | 뜻 |
|---|---|
| `201` | 새 버전 — `{ voice_id, voice_version_id, version, publication_status: "active", replayed: false }` |
| `200` | 같은 `(voice_id, source.publication_id)` 가 이미 발행됨 — 같은 모양, `replayed: true` |
| `400` | 검증 실패 — `emotions` 비어 있음, 분류 근거 필드 비어 있음, `model.id` 없음, Fish 참조 형식, prosody 범위 |
| `409` | 다른 Voice 가 같은 `name` 을 씀 |

8788 은 4xx 를 `failed`(새 publication 으로 재발행), 5xx·연결 실패를 `pending`(같은 키로 재시도)으로 다룬다.
제품 API 는 어떤 outbox 이벤트도 내지 않는다 — 발행을 시작한 8788 이 응답으로 결과를 안다.

## `POST /voices/:voice_id/retire`

`200 { voice_id, publication_status: "inactive", current_version_id }`, 없으면 `404`(8788 은 이를 "발행된 적 없음" 409 로 옮긴다).
제품 면 `GET /voices` 에서 사라지고 `POST /voices/validate` 는 `usable: false`. 다시 올리려면 publish(N+1).

## `GET /voices/:voice_id`

`{ id, name, publication_status, current_version_id, versions: [ { id, version, baseline_provider_reference_id, published_by,
published_at, source: { publication_id, draft_id, draft_revision, baseline_id }, emotions: [ … ] } ] }` — 최신 버전이 먼저.
seed 로 올라간 버전은 `source` 가 전부 `null` 이다.

## Breaking cutover (제품 API 쪽)

- 2026-09-02: `/voice-actors`·`/voice-model-versions` 계열 `404`.
- 2026-09(원장 이관): `POST /voices`, `/baselines`, `PUT /emotions/:e`, `/emotion-models/bulk`,
  `PATCH /voice-emotion-models/:id/review`, `PUT /draft`, `POST /publish`(PUT 으로 바뀜), `POST /evaluation` 이 `404`.
  8788 outbound `POST /voice-events` 와 `voice.*` 토픽도 사라졌다.
