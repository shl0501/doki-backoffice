# 제품 API backoffice 면 계약 v1 — 소비자용 스냅샷

> 제품 저장소(`sm-doki-labs/voice-svc`)의 `server/docs/contract/backoffice-api-v1.md`를 요약한 스냅샷이다.
> 실제 배포 동작과 충돌하면 제품 저장소의 최신 계약이 우선한다.

**이 면의 호출자는 경로마다 다르다** — Voice publish·retire·발행 이력 조회는 백오피스 API
(`backoffice/backend/app/clients/voice_svc.py`)가, 오프닝 발행은 제품 저장소 운영 CLI
(`ops:openings:reissue`)가 부른다. 브라우저는 이 면을 부르지 않는다. 인증은 `Authorization: Bearer <BACKOFFICE_TOKEN>` 이다.
백오피스 API 는 `VOICE_SVC_BACKOFFICE_TOKEN` 으로 보낸다(비어 있으면 `API_TOKEN` 폴백 + 부팅 경고, 배포에서는 `API_TOKEN` 과
다른 값으로 둔다).

**오디오 삭제 대기열(`/operations/asset-deletions`)은 이 저장소에서 폐기했다** — 부르던 도구
(`voice-lab/tools/apply-asset-deletions.mjs`)를 이식하지 않았고 대체 명령도 만들지 않았다.
제품 저장소 쪽 경로 제거는 그쪽 일이다. 대신 Voice 하나를 통째로 지우는 `DELETE /voices/:voice_id` 가
있다 — 발행본과 버전 이력은 사라지고 음원(`tts_audio_assets`·S3)은 감사 기록으로 남는다.

Voice **제작**(UUID 발급·baseline·감정 정의·후보·검수·draft·후보 청취)은 이 면에 없다 — 이 저장소의 원장이고
계약은 [`backoffice/backend/docs/contract/v1.md`](../backoffice/backend/docs/contract/v1.md) §Voice 제작 원장이다.
제품 API 에는 publish 로 넘긴 **발행본만** 있다. 캐릭터↔Voice 연결도 이 면에 없다 — 플랫폼 api-svc 의
`character.voice_id` 가 다룬다.

## 엔드포인트 (`/api/v1/backoffice`)

| Method | Path | 설명 | 호출자 |
|---|---|---|---|
| `PUT` | `/voices/:voice_id/publish` | 발행본 전체를 받아 불변 버전 생성, 번호 부여. 멱등 | 백오피스 API `app/services/voice_publisher.py` |
| `POST` | `/voices/:voice_id/retire` | 서비스 중지(`inactive`). 멱등 | 백오피스 API `app/services/voice_publisher.py` |
| `DELETE` | `/voices/:voice_id` | 하드 삭제 — 행과 버전 이력 제거. `inactive` 만(active 는 409). 두 번째는 404 | 백오피스 API `app/services/voice_publisher.py`(delete) |
| `GET` | `/voices/:voice_id` | 발행 이력 — 각 버전의 `source.publication_id` 로 재시도가 대조한다 | 백오피스 API `app/services/voice_publisher.py`(retry) |
| `GET` | `/voices` | 발행된 Voice 목록(inactive 포함) | (운영 확인용) |
| `PUT` | `/tts/assets/:asset_id/publish` | 오프닝 합성 자산(`source=opening`)을 그 `(voice_id, 문장)` 의 발행본으로 낸다 — 발행 상태는 자산 행에 있고 같은 문장의 이전 발행은 은퇴한다. 몸통 없음. 멱등 | 제품 저장소 운영 CLI(`ops:openings:reissue`) |
| `POST` | `/tts/assets/:asset_id/retire` | 오프닝 발행 거둠. 멱등 | (두 저장소에 부르는 코드 없음) |
| `GET` | `/tts/delivery/clients` | 붙어 있는 delivery 회선 | (운영 확인용) |

## `PUT /voices/:voice_id/publish`

`:voice_id` 는 백오피스 API 가 채번한 UUID. 몸통은 백오피스 API 의 `voice_publications.payload` 그대로다.
멱등 판정은 몸통의 `source.publication_id` 로 한다 — 헤더 `Idempotency-Key` 는 선택이고 백오피스 API 는 같은 값을 싣는다.
몸통에 감정 id 는 없다 — 감정 사본 id 는 제품 API 가 버전마다 새로 발급한다.

```json
{
  "name": "narrator-a",
  "language": "ko",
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
| `409` | 다른 Voice 가 같은 `name` 을 씀 · 또는 `language_mismatch` — 그 Voice 의 언어는 첫 발행이 정했다(`{ error: "language_mismatch", message, voice_id, language: "<기존 언어>" }`). 백오피스는 4xx 로 보고 발행을 `failed` 로 닫는다 — 다른 언어면 새 Voice 를 만든다 |

백오피스 API 는 4xx 를 `failed`(새 publication 으로 재발행), 5xx·연결 실패를 `pending`(같은 payload·`source.publication_id` 로 재시도)으로 다룬다.
제품 API 는 어떤 outbox 이벤트도 내지 않는다 — 발행을 시작한 백오피스 API 가 응답으로 결과를 안다.

## `POST /voices/:voice_id/retire`

`200 { voice_id, publication_status: "inactive", current_version_id }`, 없으면 `404`(백오피스 API 는 이를 "발행된 적 없음" 409 로 옮긴다).
제품 면 `GET /voices` 에서 사라지고 `POST /voices/validate` 는 `usable: false`. 다시 올리려면 publish(N+1).
retire 는 api-svc 의 캐릭터 연결(`character.voice_id`)을 확인하거나 바꾸지 않는다.

## `DELETE /voices/:voice_id`

`200 { voice_id, name, deleted: true, version_count, published_openings }`. 없으면 `404`(백오피스 API 는 이를
"이미 없다"로 읽고 자기 원장을 마저 지운다 — 재실행 멱등성의 전부), 아직 `active` 면 `409`(백오피스 API 는
그 문장을 502 로 실어 나른다). publish 와 같은 advisory lock 을 쓴다.

`voices` 행과 `voice_versions`·`voice_version_emotions` 가 사라지고 이름은 다시 쓸 수 있다.
`tts_audio_assets` 는 `voice_id`·`voice_version_id` 만 `null` 이 되고 행·S3 객체는 남는다. 이 Voice 로 발행된
오프닝은 `(voice_id, 문장)` 조회에서 영원히 빠진다 — `published_openings` 가 그 수다. api-svc 캐릭터 가드는
백오피스 API 가 삭제 전에 한다(retire 와 같다). 정본: 제품 저장소 `server/docs/contract/backoffice-api-v1.md` §Delete.

## `GET /voices/:voice_id`

`{ id, name, publication_status, current_version_id, versions: [ { id, version, baseline_provider_reference_id, published_by,
published_at, source: { publication_id, draft_id, draft_revision, baseline_id }, emotions: [ … ] } ] }` — 최신 버전이 먼저.
seed 로 올라간 버전은 `source` 가 전부 `null` 이다 — 제품 seed 는 publish 를 거치지 않고 발행본을 직접 넣는다(설계 예외).
