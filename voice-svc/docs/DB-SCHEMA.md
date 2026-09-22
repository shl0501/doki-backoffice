# DB 스키마 설계

백오피스 API가 단독 소유하는 PostgreSQL 스키마의 **설계 근거**를 적는다.
컬럼의 정본은 `backoffice/backend/app/db/schema/*.sql`이고, 이 문서는 "왜 이 모양인가"를 맡는다.
**SQL 은 이 스키마 파일에서 옮겨 오기만 했고 내용은 바뀌지 않았다** — Python 전환에 마이그레이션 도구는
들어오지 않았다.
SQL을 실행하는 코드는 저장 계층 셋이다 — 런·채점·생성 잡은 `app/db/runs_repository.py`와
`app/db/generation_jobs_repository.py`, Voice 제작 원장은 `app/db/voice_ledger_repository.py`.
그 밖에는 운영자가 손으로 돌리는 CLI 셋이다 — 스키마 적용기(`app/commands/db_apply.py`),
성우 seed 적재(`app/commands/seed_voices.py`가 `app/db/voice_seeds.py`를 부른다),
이전 도구(`app/commands/migrate_storage.py`).

**이 저장 계층은 API 프로세스만 쓰는 것이 아니다.** 운영자 PC 의 worker·파이프라인·평가 명령도
같은 저장소 객체를 in-process 로 부른다 — 예전의 러너 전용 HTTP 경로가 그것으로 대체됐다.

적용은 `uv run voice-backoffice db-apply`(`backoffice/backend/app/commands/db_apply.py`)로 하고, SQL 은 `backoffice/backend/app/db/schema/` 에 있다.
파일은 FK 순서에 맞춰 `runs.sql` → `run-lines.sql` → `run-blind-mappings.sql` → `run-calls.sql`
→ `run-outputs.sql` 순으로 먼저 돌고, 나머지는 이름 순이다.

테이블을 더하면 이전 도구의 `TABLES`(`app/commands/migrate_storage.py`)에도 넣는다 — 손으로 관리하는 목록이라
빠진 테이블은 오류 없이 이전에서 빠진다.

## 테이블 한눈에

| 테이블 | 무엇 | 키 |
|---|---|---|
| `runs` | 런 한 건 (배치 A/B와 실시간이 한 테이블) | `id` |
| `run_lines` | 런의 대본 줄과 분류 결과 | `(run_id, line_index)` |
| `run_calls` | 생성 호출 한 번의 계약 필드 + 실행 증거 | `(run_id, repetition, letter, line_index)` |
| `run_outputs` | 런이 남긴 오디오 산출물 (합본과 줄별 테이크) | `(run_id, name)` |
| `run_blind_mappings` | 반복 회차별 A/B 답안지 | `(run_id, repetition)` |
| `run_evaluations` | 사람이 입력한 블라인드 점수 | `(run_id, repetition, letter, criterion)` |
| `run_speaker_scores` | 화자 동일성 채점 (클립 1 = 행 1) | `(run_id, clip_id)` |
| `run_prosody_segments` | 억양 판정 (세그먼트 1 = 행 1) | `(run_id, clip_id)` |
| `generation_jobs` | 생성 파이프라인 잡 메일함 | `id` |
| `generation_runners` | 러너 하트비트 | `id` |
| `voices` | Voice 제작 원장의 성우 한 명 — **UUID 를 여기서 채번** | `id` |
| `voice_baselines` | 성우의 원본 모델 버전 | `id` · `(voice_id, version)` |
| `voice_emotions` | 감정 정의(분류 근거 메타데이터) | `id` · `(voice_id, emotion)` |
| `voice_emotion_models` | 생성 잡이 만든 감정 모델 후보와 검수 상태 | `id` · `(voice_emotion_id, version)` |
| `voice_drafts` · `voice_draft_emotions` | 열린 초안(성우당 하나)과 그 감정 선택 | `id` · `(draft_id, voice_emotion_id)` |
| `voice_publications` | publish 이력 — 보낸 payload 와 제품 API 가 준 version | `id` · `(voice_id, version)` |
| `voice_designs` | 목소리 디자인 세션 — 지시문·후보(S3)·선택·클론 결과 | `id` |
| `runs_blind` (뷰) | 평가자용 — 정답 컬럼이 없는 `run_calls` | — |

`run_*` 테이블은 전부 `runs(id)`로 `on delete cascade` FK를 건다. 런을 지우면 딸린 것이 함께 사라진다.

채점 결과(`run_speaker_scores`·`run_prosody_segments`)도 여기 산다. 채점 도구가 백오피스 API로 올리고,
둘 다 `(run_id, clip_id)` PK의 upsert라 채점을 다시 돌려도 같은 칸이 덮어써질 뿐 행이 늘지 않는다.

## 1. 계약 필드 vs 증거 jsonb

런 기록은 두 성질이 섞인다. **채점기가 읽는 좁고 안정적인 계약면**과, 나중에 따져보기 위한
**넓고 버리면 안 되는 증거**다. 한 덩어리로 두면 계측이 늘 때마다 채점 계약면이 함께 넓어진다.

파일 산출물에서는 이 구분이 `manifest.json`(계약) ↔ `calls.jsonl`(증거)의 파일 분리로 나타나고,
DB에서는 같은 구분이 **인덱스 컬럼 ↔ jsonb**로 나타난다. 조회·조인에 쓰는 것만 컬럼이고,
상세는 jsonb 한 칸에 담는다.

계약 필드의 정의처는 생산자 옆이다 — `backoffice/backend/app/domain/voice/run_record.py`의 `MANIFEST_CALL_FIELDS`.
`split_call_record()`가 이 목록에 있는 키만 매니페스트 항목으로 보내고 나머지는 전부 증거로 흘린다.

**계약 필드는 9개다:**

```
repetition · letter · condition · line_index · profile_id · status · output · audio_asset_id · error
```

`run_calls`에서 이 아홉이 컬럼이고 `started_at`부터가 증거다. 다만 이름이 하나 어긋난다:

> **매니페스트의 `output`은 DB에서 `object_key` 컬럼이다.** 매니페스트는 "산출물"이라는 뜻으로
> `output`을 썼고 DB는 S3 객체 키라는 실체 이름을 골랐다. `run_calls`에 `output`이라는 컬럼은 없다.

`object_key`를 채우는 것은 매니페스트가 아니라 **오디오 저장 단계**(`save_call_audio`)다.
몸통을 전용 S3에 올리고 그 행의 `object_key`·`bytes`·`sha256`·`content_type`을 채운다 —
키는 저장 계층이 짓는다. `upsert_call`(JSON 쓰기)은 `call.object_key`가 실려 오면 받지만,
직접 호출 런은 여기에 아무것도 싣지 않고 오디오 저장에 맡긴다. 그래서 **JSON 쓰기가 오디오
저장보다 먼저** 와야 한다(없는 행이면 거절한다 — 고아 객체를 만들지 않는 순서다).
평가 배치의 `app/services/run_recorder.py` 가 이 순서를 지킨 계획대로 저장소를 부른다.
이 둘의 HTTP 경로(`PUT /runs/:id` · `PUT …/audio`)는 없어졌다 —
[`backoffice/MIGRATION.md`](../backoffice/MIGRATION.md) §제거한 HTTP 엔드포인트 12개.

`audio_asset_id`는 제품 API가 소유하는 TTS asset의 ID이고, 제품 API를 거친 런에만
있다. 제품 API가 만든 오디오는 이 저장소가 복제하지 않고 ID로만 기록한다
(`docs/ARCHITECTURE.md` §실행 경계). `object_key`는 반대로 이 저장소가 직접 만들어 전용 S3에
올린 것의 키다. 한 행에 둘 다 실릴 수도, 한쪽만 실릴 수도 있다.

증거 쪽(`started_at`·`request`·`bytes`·`sha256`·`headers_ms`·`first_audio_ms`·`total_ms`·
`chunk_count`·`probe`)은 계측이 늘어도 채점기가 읽는 목록을 건드리지 않는다. 늘어난 계측은
`probe` jsonb로 들어가고 컬럼을 새로 파지 않아도 된다.

`upsert_call`의 `on conflict … do update`는 `object_key`·`audio_asset_id`·`bytes`·`content_type`을
`coalesce(excluded.…, run_calls.…)`로 합친다 — 뒤에 오는 부분 보고가 앞서 기록된 값을
null로 밀어내지 않게 하려는 것이다.

## 2. `character_id`는 이 저장소에서 두 뜻으로 산다

- `runs.character_id` — 실체는 **목소리 식별자**다. A/B 배치 런은 보이스 라벨(`1-ai`, `3-ai`)을 넣고,
  옛 실시간(`realtime`) 행은 제품 API 가 보내던 `routing.voice_id`(Voice UUID)를 담고 있다
  (`runs_repository.py`의 `upsert_run` 은 `character_id` 가 없으면 `voice_set` 을 쓴다). 즉 이 컬럼은
  **voice 컬럼**이지 등장인물 컬럼이 아니다. 실시간 행은 2026-09-22 이후 새로 생기지 않는다 — 제작실(Studio)
  세션은 브라우저에만 남는다(`BACKOFFICE-UI.md` §4).
- `runs.voice_matching`(jsonb) — 값이 있는 행은 옛 Studio 런이다. 등장인물 ↔ Voice 매핑의 정의처는
  플랫폼 api-svc(캐릭터의 `voice_id` 컬럼)다.

한 런에 둘이 나란히 실릴 수 있으므로 질의할 때 `runs.character_id`와
`runs.voice_matching->>'character_id'`를 헷갈리지 않는다.

**이름을 바꾸지 않는 이유.** 이름이 디스크 산출물(런 폴더·매니페스트·리포트)과 DB 양쪽에 박혀 있어서,
컬럼만 바꾸면 옛 산출물을 읽는 경로가 전부 갈린다. 바꾸려면 산출물 이행과 한 묶음이어야 하므로
뜻을 이 문서에 적어 두는 쪽을 택한다.

## 3. 테이크는 왜 `run_outputs`에 쌓이나

제작자가 같은 줄을 여러 번 뽑으면 테이크가 쌓인다. **Fish에는 seed가 없다** — 같은 요청을
다시 보내도 같은 연기가 나오지 않으므로, 한 번 버린 테이크는 영영 다시 만들 수 없다.
그래서 뽑힌 것을 전부 남긴다.

그런데 최종본이 사는 `run_calls`는 PK가 `(run_id, repetition, letter, line_index)`라 한 줄에
한 행뿐이다. 그 표는 배치 A/B와 공유하는 **계약면**이라 PK를 넓힐 수 없다 — 넓히면 채점기·
블라인드 뷰·답안지 조인이 전부 영향을 받는다.

`run_outputs`는 PK가 `(run_id, name)`이라 **이름만 다르면 몇 행이든 들어간다.** 테이크는 이쪽에
쌓는다.

**`line_index`·`take_position`을 이름 말고 컬럼으로도 두는 이유는 질의다.** 이름
(`line-003.take-1`)만 있으면 "줄 3의 테이크 전부"가 LIKE 패턴이 된다. 되돌리기 화면이 읽을
질의(`run_outputs_line_idx` 인덱스: `(run_id, line_index, take_position)`)를 위해 컬럼을 판다.

**둘 다 nullable이다** — 합본(`A-01.mp3`·`stream.wav`·`stream.pcm`)이나 배치 산출물에는 뜻이
없기 때문이다. 배치 경로는 이 컬럼이 생겨도 영향을 받지 않는다.

## 4. 블라인드 봉인이 코드가 아니라 스키마에 있는 이유

```sql
create or replace view runs_blind as
  select run_id, repetition, letter, line_index, object_key, audio_asset_id
  from run_calls
  where status = 'passed';
```

`condition`과 `profile_id`가 **뷰에 없다**. 평가자용 경로(`GET /runs/:id/blind`)는
`runs_repository.py`의 `get_blind`만 거치고, 그 함수는 `runs_blind`만 SELECT 한다.

봉인을 코드 규율로 두면 "실수로 한 컬럼 더 실어 보내기"가 언제든 가능하다. 스키마에 두면
**화면에 정답을 실을 코드를 쓰려야 쓸 수 없다** — 뷰에 컬럼이 없으므로 SELECT가 그냥 실패한다.
이것이 이 뷰의 존재 이유 전부다.

정답지는 별도 표(`run_blind_mappings`)에 있고 별도 엔드포인트(`GET /runs/:id/answer-key`)로만
나간다. 비블라인드 전체 묶음이 필요한 것은 채점 명령의 런 복원뿐이고, 그것은 HTTP 가 아니라
저장소를 직접 읽는다(`app/evaluation/run_restore.py`) — 옛 `GET /runs/:id/export`는 없어졌다.

## 5. `generation_jobs`는 큐일 뿐 실행이 아니다

> **`snapshot.state` 는 런 기록의 기준이다(2026-09-23).** worker 가 몇 초마다 `state.json` 전체를 싣고, 재개 잡은
> 디스크에 state 가 없으면 그 런의 가장 최근 snapshot 으로 복원한다. 파일(클립·centroid)은 S3 `generation-work/*` 에
> 있다(`backoffice/backend/docs/runner-protocol.md` §5). 아래에서 "디스크가 진실" 이라 한 대목은 실행 중 자식이 쓰는
> 파일을 말한다 — 디스크는 캐시다.

백오피스 API는 잡을 **저장·중계만** 하고 잡 경로에서 Fish를 부르지 않는다(`docs/ARCHITECTURE.md` §생성 잡).
그래서:

- `queued`는 "실행 중"이 아니라 **"아직 아무도 집어 가지 않았다"**는 뜻이다. worker 가 꺼져 있으면
  영원히 그대로 있다. 큐가 줄지 않으면 잡이 아니라 `generation_runners.last_seen_at`부터 본다.
- **`runs`로 가는 FK가 없다.** 생성 런 ID(`run_id`)는 생성 파이프라인이 운영자 기계의
  디스크에 만드는 것이라 `runs` 테이블에 존재하지 않는다. 파이프라인이 끝나고 나서야 산출물이
  런으로 올라온다. FK를 걸면 잡 등록 자체가 불가능해진다.
- DB의 잡 행은 **UI가 읽을 거울**이고, 진실은 러너 기계 디스크의 `state.json`이다. 둘이 어긋나면
  파일이 이긴다.

**`id`는 클라이언트가 만든 UUID다.** 화면이 `crypto.randomUUID()`로 만들어 PUT 하고, 백엔드는
`on conflict (id) do nothing`으로 받는다. 네트워크가 끊겨 화면이 같은 PUT을 다시 보내도 잡이
두 번 서지 않는다 — 서버가 id를 발급하면 재시도 한 번이 잡 두 건이 된다.

**중복 재개 차단.** 같은 런을 재개(`flags.resume`)하는 잡이 이미 `queued`·`running`이면
`enqueueGenerationJob`이 `409`를 던진다. 두 러너가 같은 `state.json`을 밀면 파이프라인이
예산(Fish 호출 수)을 두 번 쓰기 때문이다.

**`for update skip locked`.** `claimGenerationJob`은 하트비트 갱신과 dequeue를 한 번의 폴링으로
겸한다. 꺼내기 쿼리가

```sql
where id = (select id from generation_jobs where status='queued'
            order by created_at limit 1 for update skip locked)
```

라서 러너가 여럿이어도 같은 잡을 두 번 집지 않는다. 잠긴 행은 건너뛰므로 러너들이 서로를
기다리지도 않는다.

`generation_jobs_status_idx (status, created_at)`는 이 꺼내기와 목록 화면이 함께 쓴다.

**`flags`와 `review`는 이 백엔드가 해석하지 않는다.** 저장했다가 claim 응답에 그대로 실어 준다.
해석하는 쪽은 러너(형식 검사)와 파이프라인(적용)이다.

- `flags`: `resume`, `select_candidate`, `auto_select`, `rebuild_axis`, `rebuild_mode`,
  `base_reference_id`, `voice_actor_name`
- `voice_id`·`baseline_version_id`: 이 DB 의 `voices.id`·`voice_baselines.id` 다. **FK 는 아니다** — 우편함 행이
  원장 삭제를 막으면 안 되기 때문이고, 없는 id 로 잡을 넣는 실수는 `PUT /generation-jobs/:id` 가 원장을
  대조해 400 으로 잡는다. 잡이 만든 후보는 `voice_emotion_models.generation_job_id` 로 잡을 가리킨다
- `review`: `{ decisions: { <축>: { approved, rejected, resample } } }` — 클립 검토 결정.
  화면이 넣고 worker 가 claim에서 받아 파일로 파이프라인에 전달한다.

`snapshot`은 `{ state, budget_caps, log_tail }`이고 `state`는 디스크의 `state.json` 그대로다
(그 스키마의 주인은 `backoffice/backend/app/generation/run_state.py`). 백엔드는 jsonb 한 칸에 담아 두었다가
화면에 돌려줄 뿐이라, state에 필드가 늘어도 이 스키마는 안 바뀐다.

`generation_runners`는 러너 하트비트다. 잡을 집어 갈 때마다 `last_seen_at`이 갱신되므로
"러너가 살아 있나"를 화면이 물어볼 자리가 된다. `config_sets`는 그 러너가 돌릴 수 있는 config
세트 목록이며, 화면의 세트 드롭다운은 이 값만 보여준다 — 목록을 지어내지 않는다.

## 6. Voice 제작 원장 — 제작은 여기, 발행본은 제품

스키마 파일은 `backoffice/backend/app/db/schema/voice-ledger.sql`. 성우 한 명의 제작 전 과정(UUID·baseline·
감정 정의·감정 모델 후보와 검수·초안·발행 이력)이 여기 있고, 제품 API 에는 publish 로 넘긴 발행본
(`voices`·`voice_versions`·`voice_version_emotions`)만 있다.

**Voice UUID 는 이 백엔드가 채번한다.** `POST /voices` 가 `crypto.randomUUID()` 로 만들고, 제품 API 는
publish 몸통의 id 로 upsert 한다. 정본이 둘이 되지 않는 이유는 제품 쪽 행이 publish 의 **결과**이지 독립된
원장이 아니기 때문이다 — 제품 API 는 이 id 를 만들지도 고치지도 않는다.

**초안과 발행 이력은 다른 표다.** 가변인 것(`voice_drafts` — 성우당 열린 초안 하나, 낙관 잠금 `revision`)과
불변 이력(`voice_publications` — 보낸 payload 와 응답 version)을 한 표의 `status` 로 가르지 않는다.
버전 번호를 제품 API 가 매기므로 이 표의 `version` 은 응답이 오기 전엔 null 이다.

**`payload` 는 보낸 몸통 그대로다.** 재시도가 같은 바이트를 보내야 제품 API 의 멱등 키
(`source.publication_id`)가 뜻을 갖고, 화면의 "발행본"(`published`)도 이 스냅샷에서 파생된다 —
후보·감정 정의를 나중에 고쳐도 무엇이 나갔는지 남는다.

**pending 은 하나.** `voice_publications_one_pending` 부분 유니크가 성우당 동시 발행을 한 건으로
묶는다. 발행 흐름(2단계)은 `docs/ARCHITECTURE.md` §발행은 2단계다.

**같은 baseline 강제는 FK 다.** `voice_draft_emotions` 가 `(voice_id, baseline_id, voice_emotion_id, emotion_model_id)`
복합 FK 로 `voice_emotion_models` 를 가리키므로 다른 baseline 의 모델을 초안에 넣을 수 없다.
초안의 baseline 을 바꾸면 감정 선택은 비워진다(FK 가 먼저 막는다).

**후보 등록은 감정 정의를 만든다.** 러너의 bulk 등록에 없는 감정이 오면 이름만으로 `voice_emotions` 행을
만든다. 분류 근거(설명·라벨·적합·부적합·cue)는 화면에서 채우고, 비어 있으면 제품 API 가 publish 를
400 으로 거절한다 — 발행 뒤 분류가 터지는 것보다 낫다.

**seed 가 제품 API 의 seed 와 같은 UUID 로 두 성우를 만든다.** `backoffice/backend/database/seed-data/voices/*.json` 을
`uv run voice-backoffice seed-voices` 가 적재한다 — 성우·baseline·감정 정의·승인된 감정 모델·발행 기록(version 1). 제품 저장소의 seed 가
발행본 원장에 만드는 1-ai·3-ai 와 voice_id·감정 id·모델 id·voice_version_id 가 같아서, 이 원장에서 후보를 붙여 v2 를
발행할 수 있다. voice_id·감정 모델 id 는 publish 뒤에도 늘 같지만 감정 id 는 seed 로 만든 v1 에서만 같다 — publish 몸통에는
감정 id 가 없고 제품 API 가 감정 사본 id 를 새로 발급한다. voice_version_id 는 publish 때 제품 API 가 발급해 응답으로 돌려주고
`voice_publications.voice_version_id` 에 남는다. 제품 seed 는 publish 를 거치지 않고 발행본을 직접 넣는다 — 제품 쪽 행이
publish 의 결과라는 위 규칙의 설계 예외다. 두 seed 는 서로를 부르지 않고 각자 자기 DB 만 쓴다(`migrate → seed` 를 양쪽에서 각각).
기존 행이 seed 와 다르면 덮어쓰지 않고 전체 롤백한다.

**`active` 와 `review_status` 는 다른 축이다.** 검수는 사람이(승인/반려), 활성은 프루닝
(`voice-backoffice prune-registry --apply` · 화면의 `PATCH /voice-emotion-models/:id`)이 만진다.
발행에는 둘 다 필요하다(approved · active · retired 아님).

**디자인 세션은 baseline 의 출처다.** `voice_designs` 는 화면의 목소리 디자인(지시문 → Fish voice-design →
후보 → 고른 후보 오디오를 바로 클론 → baseline) 한 번을 기록한다. 후보 오디오는 행에 두지 않고 S3
`voice-designs/<id>/r<round>-c<i>.<ext>` 에 두며 `candidates` jsonb 가 키·형식·문장을 든다. 클론은 두 컬럼으로 두 단계를
남긴다 — `provider_reference_id`(Fish 모델이 생김)가 먼저, `baseline_id`(원장에 등록됨)가 나중이다. 앞만 차 있으면
"모델은 있는데 등록이 안 된" 상태이고 재시도가 클론을 건너뛴다. 세션 → baseline 방향의 FK 는 없고, baseline 쪽은
`provenance.design_id` 로 세션을 가리킨다(수동 등록 baseline 의 provenance 는 `{source:"fish_reference"}`).
`voice_id` 는 기존 Voice 의 새 baseline 용일 때만 처음부터 차고, 새 Voice 용 세션은 클론 때 채워진다.
상한(세션당 3라운드·라운드당 후보 4·클론 1회)은 서비스(`app/services/voice_design.py`)가 강제한다.

**언어 축은 설계안이다(미구현).** baseline 이 언어(`ko`·`en`·`ja`)를 갖고 draft·발행이 `(voice_id, language)` 별로
나뉘는 구조는 [VOICE-LANGUAGES](VOICE-LANGUAGES.md) 에 있다. 구현되면 그 내용이 이 절로 들어온다.

## 7. 지금 아무 코드도 쓰지 않는 컬럼

스키마에는 있으나 이 저장소의 어떤 코드도 값을 넣지 않는 칸이 있다. 읽는 코드도 없다.
스키마를 읽는 사람이 "이건 늘 null인데 버그인가"를 묻지 않도록 목록으로 둔다.
(확인 방법: `take_total`·`overridden_from`·`text_edited`는 이름으로 코드를 grep 하면 `.sql` 밖에서
걸리지 않는다. 이름이 흔한 나머지는 아래 쓰기 목록으로 확인한다.)

| 컬럼 | 스키마 | 뜻 | 상태 |
|---|---|---|---|
| `run_calls.take_position` | `run-calls.sql` | 몇 번째 테이크가 최종본인가 (realtime) | 쓰는 코드 없음 |
| `run_calls.take_total` | `run-calls.sql` | 쌓인 테이크 총수 (realtime) | 쓰는 코드 없음 |
| `run_lines.overridden_from` | `run-lines.sql` | 사람이 성우를 바꿨을 때 AI가 원래 고른 값 | 쓰는 코드 없음 |
| `run_lines.text_edited` | `run-lines.sql` | 사람이 대사를 고쳤나 | 쓰는 코드 없음 |
| `run_outputs.line_index` | `run-outputs.sql` | 줄별 테이크의 줄 번호 | 쓰는 코드 없음 |
| `run_outputs.take_position` | `run-outputs.sql` | 그 줄의 몇 번째 테이크인가 (0부터) | 쓰는 코드 없음 |

구체적으로:

- `runs_repository.py`의 `upsert_call`은 `run_calls`의 20개 컬럼을 쓰는데 `take_position`·`take_total`이
  그 목록에 없다.
- `upsert_run`의 `run_lines` INSERT는 `text`·`annotated_text`·`selected_profile_id`·
  `primary_emotion`·`intensity`·`cues`·`reason`까지만 쓴다.
- `saveOutput`은 `(run_id, name, object_key, bytes)` 넷만 쓴다. 따라서
  **`run_outputs_line_idx` 인덱스도 지금은 늘 빈 값 위에 서 있다.**

이 칸들은 Studio 저장 경로가 줄별 테이크·사람 개입 기록을 백오피스 API로 올리면 채워질 자리다 —
**스키마가 먼저 서 있고 생산자가 없다.** 컬럼을 남겨 두는 이유는 nullable이라 지금 경로에 부담이 없고,
나중에 살아 있는 DB에 ALTER를 다시 치는 비용이 더 크기 때문이다.
