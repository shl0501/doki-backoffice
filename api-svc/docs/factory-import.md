# 공장 넣기 서비스 (factory-import)

공장(PersonaFoundry)이 만든 캐릭터를 **사람 승인 없이** dev 에 바로 넣고, 시연이 끝나면 지운다.
dev VPC 안에서 api DB·chat 콘텐츠 DB·미디어 버킷에 쓰는 별도 프로세스다(`app.factory_import_main`).
형식 변환은 공장이 한다. 이 서비스는 받은 행을 검사하고 쓰기만 한다.

기준 판: api-svc `6bfba75`(alembic `194_character_ko_voices_f12_f14`), chat-svc `864e02b6`(alembic `0030`).
두 판의 마이그레이션을 일회용 PostgreSQL 에 올려 `tests/factory_import` 로 확인했다.

## 캐릭터 하나에 필요한 것

api-svc 의 공식 등록 경로(배포 잡 `characters`·`stage-intro-panels`·`call-clips`·`character-media`,
`docs/character-onboarding.md`)가 만드는 행 전부다. "필수"가 빠지면 앱에서 캐릭터가 열리지 않거나
대화·통화가 안 된다.

### api DB

| 표 | 무엇 | 필수 |
|---|---|---|
| `character` | 이름·handle·`character_uid`·프로필 칸·`audience_rating`·`voice_id`·`is_active`/`chat_enabled`/`call_enabled` | 필수 |
| `character_voice`, `character_voice_language` | 음성 묶음과 언어별 voice-svc Voice UUID(`character.voice_id` 가 묶음 id) | 통화에 필수 |
| `character_stage` | 관계 단계 = chat 챕터 슬롯. `stage_uid` = chat `chapterUid`, `mode`(MISSION·FREE_CHAT), `entry_relationship_stage`, `title`·`goal`, `turn_limit`(FREE_CHAT 이면 NULL), 동기화 칸 `chat_content_revision`·`synced_at`·`stage_slug` | 필수(1개 이상) |
| `character_profile_card` | 언어별 프로필 카드(MBTI·취향·TMI) | 권장 |
| `character_category_member` | 홈 칩(male·female·anime·other) | 선택 |
| `character_stage_intro_panel`, `_page` | 만남 전 이야기(웹툰 패널) | 선택 |
| `media`, `file_store` | 미디어 하나 = media 1행 + 파일(변형)별 file_store 행. 키 규칙은 아래 S3 | 필수 |
| `character_media` | 자리: `profile_photo`(이미지·공개), `explore_video`(탐색 대표 영상), 단계별 `stage_preview`·`stage_photo`·`stage_success`·`stage_fail` | `profile_photo` 필수 |
| `character_clip`, `_slot`, `_trigger` | 통화 영상(아래) | 통화에 필수 |
| `character_video`, `_trigger` | 옛 통화 영상 목록(`/call-videos`). 옛 앱용 | 선택 |
| `character_action` | 옛 행동 버튼. 지금은 클립의 `action` 슬롯·특별행동 클립이 대신한다 | 선택 |
| `character_photo`, `gallery`·`gallery_media`, `shorts` | 채팅 사진·갤러리·쇼츠 | 선택 |
| `app_config[content.segments]` | `characters[id] = "pilot"` 면 `pilot_member_ids` 회원(파일럿 테스터)에게만 목록·탐색·검색·피드에 보인다. `preview_member_ids` 는 음지 콘텐츠까지 여는 명단이라 쓰지 않는다 | 이 서비스가 쓴다 |

UID: `character.character_uid` 와 chat Quest 의 `characterUid`, `character_stage.stage_uid` 와 chat
`chapterUid` 가 같아야 한다. 숫자 id 는 chat 콘텐츠에 넣지 않는다.

### 통화 영상

- **클립(`character_clip`)** 은 단계(`character_stage_id`)에 붙는 영상 자산이다. `clip_key`, `generation`(세대),
  `mood`, `title`·`description`, `status`(live 여야 나간다), `access_tier`(free·paid),
  `audience_rating`, 특별행동이면 `pick_role="special"`·`action_category`(aegyo·touch·sexy·private).
- **슬롯(`character_clip_slot`)** 이 언제 재생할지 정한다. `idle`(무드별 대기 루프), `speaking`(TTS 와 함께,
  `mood_from`→`clip.mood` 전환), `reaction`(사용자 말에 대한 반응, 말하기 전), `followup`(말한 뒤 연출),
  `action`(통화 화면 버튼, `label` 필수·`icon`·`sort_order`). 한 클립에 슬롯 여러 개를 달 수 있다.
- **트리거(`character_clip_trigger`)** 는 그 영상이 반응하는 상황 낱말이다. 반응·연출 클립은 api-svc
  `clip_picker` 가 LLM 으로 고르는데 제목·설명·트리거를 후보 정보로 쓴다. 비면 고르는 질이 떨어진다.
- 앱은 `/characters/{id}/call-clips`(단계별 클립 묶음)로 받는다. 옛 `/call-videos` 는 `character_video` 를 읽는다.
- 파일은 **원본(`original`) 하나면 된다.** api-svc 는 영상에 `variant_type="original"` 만 읽는다. 기존 세트는
  압축본과 idle 왕복(ping-pong) 루프로 만든다(api-svc `scripts/load_call_clips.py`). 대표 사진만 축소본
  `thumb`(같은 자산 폴더의 `thumb.jpg`)을 쓰고, 없으면 원본으로 떨어진다(느릴 뿐 깨지지 않는다).
- 보호 등급 영상은 CloudFront 서명 주소로만 열린다(`CDN_BASE_URL` + 키). 공개 등급은 서명 없이 열린다.

### S3 키

`api-svc/{public|protected}/characters/{characterId}/{assetId}/{variant}.{ext}` (api-svc ADR-0032).

- 등급은 자산 **종류**로 정한다. 공개는 `profile_photo`·`story_card`·`blur_preview` 뿐, 나머지는 protected.
- `assetId` 는 무작위 32자 hex 다. 한 자산 폴더 = 한 등급 = 원본과 그 변형들.
- `Cache-Control: public, max-age=31536000, immutable` 로 올린다.
- `file_store.key`·`source_ref` 에 같은 키를, `size_byte` 에 바이트 수를 적는다.

### chat 콘텐츠 DB (`content` 스키마)

캐릭터 버전(`character_versions`: 이름·태그라인·페르소나), 챕터 버전(`chapter_versions`: 관계 프로필·챕터
정의·장면 자산·분할 프롬프트 묶음), 생성 프로필(`generation_profile_versions`: 프롬프트 틀·모델 설정 revision),
그리고 발행본 소속(`release_characters`·`release_chapters`). 런타임은 `content_release_head` 가 가리키는
발행본만 읽는다. 버전 행은 불변이고 `payload_hash` 는 sha256 hex 여야 한다.

공장은 chat-svc 저장소(dev 배포판 `864e02b6` 체크아웃)의 `data/` 위에 자기 캐릭터 조각을 얹고 chat-svc
컴파일러(`content_cli.publish._compile`)로 컴파일한 뒤, **그 캐릭터의 항목만** 보낸다. 프롬프트 틀·모델 설정은
그 판의 것을 revision 으로 가리킨다.

### 음성 (voice-svc)

캐릭터 → 목소리는 api DB 가 잇고, 소리는 voice-svc 가 낸다.

- api DB: `character.voice_id` → `character_voice`(묶음) → `character_voice_language`(언어별 **voice-svc Voice UUID**).
  통화를 열 때 api-svc 가 계정 콘텐츠 언어로 UUID 를 고르고(없으면 409 `VOICE_LANGUAGE_NOT_AVAILABLE`), chat-svc 세션
  `voiceId` 로 실어 보내면 chat-svc 가 발화마다 voice-svc 에 그 UUID 를 보낸다.
- voice-svc DB: 발행된 Voice 원장. UUID 하나 아래에 Fish Audio 모델 id(`reference_id`, 32자 hex)를 기본 음색과
  감정별로 묶어 둔다. 원장에 없는 UUID 면 발화가 400 이다. Fish id 를 api DB 에 바로 넣지 않는다.
- Voice UUID 는 우리가 만든다(원래 backoffice Voice Lab 이 발급해 `PUT /api/v1/backoffice/voices/:id/publish` 로 넘긴다).

넣기 API 는 `voice` 칸으로 둘 중 하나를 받는다. 이때 api 묶음에는 음성 묶음 행과 `character.voice_id` 를 넣지 않는다 —
이 서비스가 만든다.

- `{"voiceId": "<UUID>"}` — 이미 발행된 Voice. voice-svc 에서 active·같은 언어인지 확인하고 잇는다. 지울 때 Voice 는 남긴다.
- `{"fishReferenceId": "<Fish 모델 id>", "displayName"?, "description"?, "language"?: "ko", "emotions"?: [...]}` — 새 Voice.
  UUID 를 만들어 voice-svc 에 발행(감정 `neutral` 하나 + 선택 감정들)하고 잇는다. 지울 때 voice-svc 에서 내리고(retire) 지운다.
  `emotions[]` 는 `{emotion, fishReferenceId, display_name, voice_description, labels, best_for, avoid_for, default_cues, prosody?}`
  — voice-svc 분류기가 읽는 칸이라 비면 거절한다.

## 공장이 지금 만들지 않는 것

공장 `stages/export/doki_app/api_svc.py` 는 `character`·`character_profile_card`·`character_stage`·
`media`·`file_store`·`character_media`(profile_photo·stage_photo·explore_video·stage_preview)·
`character_clip`·`character_clip_slot`(idle·speaking·reaction)·`character_video`·음성 묶음을 만든다.
다음은 아직 없다 — 넣기 API 는 모두 받는다.

- `character_clip_trigger`(반응 낱말), `followup`·`action` 슬롯과 특별행동 클립
- `stage_success`·`stage_fail` 결말 영상
- 대표 사진 `thumb` 변형
- `character_stage` 의 `chat_content_revision`·`synced_at`·`stage_slug`(공식 경로의 catalog sync 가 채우는 칸)
- `character_stage_intro_panel`(만남 전 이야기), `character_category_member`(홈 칩)
- chat 콘텐츠를 행으로 보내기(지금은 저장소 `data/` 전체를 다시 발행한다 — dev 발행본이 저장소와 다르면 멈춘다)

## API

모든 요청에 `X-Factory-Import-Token` 이 필요하다. 오류는 `{"detail": {"code", "message"}}` 이고 message 는
공장 화면에 그대로 보여도 되는 문장이다.

1. `GET /api/v1/factory-import/state?characterUid=&handle=&tables=a,b` — 읽기만. api 스키마 head·열·시퀀스·
   같은 캐릭터 유무·테스터 수, chat 발행본 head·캐릭터·챕터 수.
2. `POST /api/v1/factory-import/reservations` `{"counts": {"character": 1, "media": 40, ...}}` → `{"ids": {표: [id...]}}`.
   공장은 이 id 로 행을 만든다.
3. `POST /api/v1/factory-import/uploads` `{"characterId": 123, "files": [{"ref","asset","kind","variant","ext","contentType"}]}`
   → 파일마다 `{ref, key, url, method: "PUT", headers}`. 공장이 그 주소로 직접 올린다(1시간 유효). 같은 `asset`
   은 같은 폴더(예: 대표 사진 original·thumb).
4. `POST /api/v1/factory-import/characters` — 바로 올린다.

   ```json
   {
     "characterUid": "…", "handle": "cf-…",
     "api": {"tables": {"character": {"columns": [...], "rows": [[...]]}, "...": {}}},
     "chat": {"characterVersions": [], "chapterVersions": [], "generationProfiles": [],
              "releaseCharacters": [], "releaseChapters": []},
     "voice": {"fishReferenceId": "fb7cdd3886ae42c996842b9470693322", "displayName": "…"},
     "enable": {"chat": true, "call": true},
     "expiresAt": "2026-11-12T15:00:00+09:00", "source": "PersonaFoundry cf-…"
   }
   ```

   순서: 묶음 검사 → S3 에 파일이 다 있는지 확인 → (기존 Voice 면 확인) → `content.segments` pilot 지정·기록 → 35초
   대기(api-svc 설정 캐시 30초) → (Fish id 면 voice-svc 에 Voice 발행) → api 행·음성 묶음 넣기(대화·통화 끔) → chat
   발행본에 얹기 → 대화·통화 켜기 → 로그인 없는 목록·검색 확인. 실패하면 그때까지 넣은 것을 되돌린다(새로 발행한
   Voice 포함). 대상 DB 에 없는 열은 빼고 `warnings` 로 알려 준다.
5. `GET /api/v1/factory-import/characters` — 이 서비스가 넣은 캐릭터 기록(`app_config[factory_import.registry]`).
6. `DELETE /api/v1/factory-import/characters/{id}` — 기록에 있는 캐릭터만. chat 발행본에서 빼고, api 행
   (단계를 가리키는 클립·이야기·단계 미디어 → 캐릭터 → 음성 묶음 → 미디어)·노출 지정·기록·S3 파일, 그리고 넣을 때
   새로 발행한 Voice 를 지운다.
   테스터의 대화·통화 기록도 캐릭터와 함께 지워진다(CASCADE).

검사 규칙: 허용한 표만(`api_rows.INSERT_ORDER`), 모든 행은 이번 캐릭터·단계·미디어·클립을 가리켜야 하고,
아무도 쓰지 않는 media 는 받지 않는다. `character` 는 정확히 한 행이며 `chat_enabled`·`call_enabled` 는 끈 채로
넣었다가 chat 발행 뒤 켠다. chat 항목은 모두 이 `characterUid` 의 것이어야 하고, 다른 캐릭터의
`chapterUid` 는 받지 않는다. 다른 캐릭터의 발행본 소속이 바뀌면 head 를 옮기지 않는다.

## 배포에 필요한 것

- 실행: `uvicorn app.factory_import_main:app --host 0.0.0.0 --port 8000`, 점검 `python -m app.factory_import_check`.
- 설정: `FACTORY_IMPORT_TOKEN`(32자 이상), `POSTGRES_*`(api DB 쓰기 역할), `CHAT_DB_HOST/PORT/NAME`·`CHAT_DB_CONTENT_USER/PASSWORD`(provisioning chat-svc 미러),
  `AWS_S3_BUCKET`·`AWS_S3_REGION`, `ALLOWED_HOSTS`, `DEBUG=false`, `JWT_SECRET`(설정 검사용),
  `VOICE_SERVICE_URL`(배포가 `${infra.endpoints.voice}`)·`VOICE_SVC_BACKOFFICE_TOKEN`(voice-svc `BACKOFFICE_TOKEN` 과 같은 값),
  선택 `FACTORY_IMPORT_PUBLIC_API_BASE_URL`·`FACTORY_IMPORT_SEGMENTS_WAIT_SECONDS`.
- api DB 역할: `INSERT`·`SELECT`·`DELETE` on `INSERT_ORDER` 표, `UPDATE (chat_enabled, call_enabled)` on `character`,
  `SELECT`·`INSERT`·`UPDATE` on `app_config`, 해당 표 id 시퀀스 `USAGE`·`UPDATE`(setval), 지우기에서 캐릭터를
  가리키는 회원 쪽 표의 CASCADE 삭제가 돌 수 있어야 한다(소유자 권한이 아니어도 FK CASCADE 는 돈다).
- chat DB 역할: `content` 스키마 `USAGE`, `characters`·`chapters`·버전 3표·`content_releases`·소속 2표 `SELECT`·`INSERT`,
  `content_release_head` `SELECT`·`UPDATE`, 버전 id identity 시퀀스 `USAGE`. chat-svc `chat_content` 역할과 같은 범위다.
- 작업 역할(IAM): `s3:PutObject`·`s3:GetObject`·`s3:DeleteObject` on `<media bucket>/api-svc/public/characters/*`,
  `api-svc/protected/characters/*`. (`head_object` 는 GetObject 권한으로 돈다.)
- 네트워크: 사설 서브넷, RDS 보안 그룹 인바운드(api·chat 이 같은 인스턴스면 규칙 하나), voice-svc 태스크 보안 그룹
  인바운드(8787), 공개 ALB 호스트 규칙 `/api/v1/factory-import/*`.

