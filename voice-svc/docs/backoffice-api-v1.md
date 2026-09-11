# 제품 API backoffice 면 계약 v1 — 소비자용 스냅샷

> 제품 저장소(`sm-doki-labs/voice-svc`)의 `server/docs/contract/backoffice-api-v1.md`를 요약한 스냅샷이다.
> 실제 배포 동작과 충돌하면 제품 저장소의 최신 계약이 우선한다.

**이 면의 호출자는 경로마다 다르다** — Voice publish·retire·발행 이력 조회는 백오피스 API(`backoffice/backend/adapters/voice-svc.mjs`)가,
운영 큐(asset-deletions)는 Voice Lab `voice-lab/tools/apply-asset-deletions.mjs`가, 오프닝 발행은 제품 저장소 운영 CLI
(`ops:openings:reissue`)가 부른다. 브라우저는 이 면을 부르지 않는다. 인증은 `Authorization: Bearer <BACKOFFICE_TOKEN>` 이다.
백오피스 API 는 `VOICE_SVC_BACKOFFICE_TOKEN` 으로 보내고(비어 있으면 `API_TOKEN` 폴백 + 부팅 경고, 배포에서는 `API_TOKEN` 과
다른 값으로 둔다), Voice Lab 의 운영 큐 도구는 `API_TOKEN` 으로 보낸다.

Voice **제작**(UUID 발급·baseline·감정 정의·후보·검수·draft·후보 청취)은 이 면에 없다 — 이 저장소의 원장이고
계약은 [`backoffice/backend/docs/contract/v1.md`](../backoffice/backend/docs/contract/v1.md) §Voice 제작 원장이다.
제품 API 에는 publish 로 넘긴 **발행본만** 있다. 캐릭터↔Voice 연결도 이 면에 없다 — 플랫폼 api-svc 의
`character.voice_id` 가 다룬다.

## 엔드포인트 (`/api/v1/backoffice`)

| Method | Path | 설명 | 호출자 |
|---|---|---|---|
| `PUT` | `/voices/:voice_id/publish` | 발행본 전체를 받아 불변 버전 생성, 번호 부여. 멱등 | 백오피스 API `services/voice-publisher.mjs` |
| `POST` | `/voices/:voice_id/retire` | 서비스 중지(`inactive`). 멱등 | 백오피스 API `services/voice-publisher.mjs` |
| `GET` | `/voices/:voice_id` | 발행 이력 — 각 버전의 `source.publication_id` 로 재시도가 대조한다 | 백오피스 API `services/voice-publisher.mjs`(retry) |
| `GET` | `/voices` | 발행된 Voice 목록(inactive 포함) | (운영 확인용) |
| `PUT` | `/openings/:opening_id/publish` | 오프닝 합성 자산을 CDN 공개 접두사로 복사해 자리(`character_ref`·`label`)에 낸다. 같은 자리의 이전 발행은 `retired` 로. 멱등 | 제품 저장소 운영 CLI(`ops:openings:reissue`) |
| `POST` | `/openings/:opening_id/retire` | 오프닝 발행 거둠(`status = retired`). 멱등 | (두 저장소에 부르는 코드 없음) |
| `GET`·`POST` | `/operations/asset-deletions[/:id/complete]` | 오디오 삭제 요청 큐 | `voice-lab/tools/apply-asset-deletions.mjs` |
| `GET` | `/tts/delivery/clients` | 붙어 있는 delivery 회선 | (운영 확인용) |

## `PUT /voices/:voice_id/publish`

`:voice_id` 는 백오피스 API 가 채번한 UUID. 몸통은 백오피스 API 의 `voice_publications.payload` 그대로다.
멱등 판정은 몸통의 `source.publication_id` 로 한다 — 헤더 `Idempotency-Key` 는 선택이고 백오피스 API 는 같은 값을 싣는다.
몸통에 감정 id 는 없다 — 감정 사본 id 는 제품 API 가 버전마다 새로 발급한다.

```json
{
  "name": "narrator-a",
  "baseline": { "id": "<백오피스 voice_baselines.id>", "version": 2, "provider": "fish", "provider_reference_id": "…" },
  "emotions": [
    { "emotion": "sad", "display_name": "슬픔", "voice_description": "…", "labels": ["sad"], "best_for": ["후회"],
      "avoid_for": ["환호"], "default_cues": ["sad"], "prosody": { "speed": 0.95 },
      "model": { "id": "<백오피스 voice_emotion_models.id>", "version": 3, "provider": "fish", "provider_reference_id": "…" } }
  ],
  "source": { "publication_id": "<백오피스 voice_publications.id>", "draft_id": "…", "draft_revision": 4 },
  "published_by": "admin@example.com"
}
```

| 상태 | 뜻 |
|---|---|
| `201` | 새 버전 — `{ voice_id, voice_version_id, version, publication_status: "active", replayed: false }` |
| `200` | 같은 `(voice_id, source.publication_id)` 가 이미 발행됨 — 같은 모양, `replayed: true`. `publication_status` 는 그 Voice 의 현재 상태(`active`\|`inactive`)다 |
| `400` | 검증 실패 — `emotions` 비어 있음, 분류 근거 필드 비어 있음, `model.id` 가 없거나 UUID 가 아님, 참조 형식(`baseline.provider_reference_id` 는 1~128자 문자열, 감정 `model.provider_reference_id` 만 `[A-Za-z0-9_-]{1,128}`), prosody 범위 |
| `409` | 다른 Voice 가 같은 `name` 을 씀 |

백오피스 API 는 4xx 를 `failed`(새 publication 으로 재발행), 5xx·연결 실패를 `pending`(같은 payload·`source.publication_id` 로 재시도)으로 다룬다.
제품 API 는 어떤 outbox 이벤트도 내지 않는다 — 발행을 시작한 백오피스 API 가 응답으로 결과를 안다.

## `POST /voices/:voice_id/retire`

`200 { voice_id, publication_status: "inactive", current_version_id }`, 없으면 `404`(백오피스 API 는 이를 "발행된 적 없음" 409 로 옮긴다).
제품 면 `GET /voices` 에서 사라지고 `POST /voices/validate` 는 `usable: false`. 다시 올리려면 publish(N+1).
retire 는 api-svc 의 캐릭터 연결(`character.voice_id`)을 확인하거나 바꾸지 않는다.

## `GET /voices/:voice_id`

`{ id, name, publication_status, current_version_id, versions: [ { id, version, baseline_provider_reference_id, published_by,
published_at, source: { publication_id, draft_id, draft_revision, baseline_id }, emotions: [ … ] } ] }` — 최신 버전이 먼저.
seed 로 올라간 버전은 `source` 가 전부 `null` 이다 — 제품 seed 는 publish 를 거치지 않고 발행본을 직접 넣는다(설계 예외).
