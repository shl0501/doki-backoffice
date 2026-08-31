# 앞으로 할 일 (ROADMAP)

이 문서는 backoffice 저장소의 작업 항목을 적는다.

## 0. 확인된 사실 (2026-08-20)

- 백오피스는 **전용** PostgreSQL·S3를 쓰고 제품 API(8787)와는 HTTP로만 만난다
  (`PUT /runs/:id/studio-session` 수신, `audio_asset_id` 조회 송신). 이전 도구
  (`storage:migrate`)는 `generation_*` 테이블과 `generation-jobs/*` 객체를 포함한다.

## 1. 알려진 어긋남

### 1.1 자동 프루닝 문서-코드 불일치

- 문서에는 자동 프루닝이 폐지됐다고 적혀 있으나 코드는 그대로임
- `voice-lab/lib/registry.mjs`의 `MAX_ACTIVE_PER_EMOTION = 5`가 살아 있고,
  `voice-lab/generation/stages/30-emotion-loop.mjs`가 여전히 자동 비활성을 집행함
- **2026-08-20 — 코드의 현재 동작을 정책으로 기록했다**:
  [`voice-lab/docs/generation/pipeline-design.md`](../voice-lab/docs/generation/pipeline-design.md) §9.
  자동으로 일어나는 것은 원장의 `active` 플래그뿐이고, 방금 등록한 모델과 제품이 serving 중인
  reference_id는 후보에서 빠진다. Fish 계정의 실제 모델 삭제는 `tools/prune-registry.mjs`
  후보 목록을 사람이 확인한 뒤 별도로 한다
- 남은 것: "폐지" 서술이 어디에서 왔는지 확인하고 그 문서를 고칠 것. 정책 자체를 되돌릴
  거라면 상한 값과 `compositeScore` 기준을 함께 다시 정할 것

### 1.2 스키마 확장의 살아 있는 DB 적용 — 완료 (2026-08-20)

- `run_outputs.line_index`·`take_position`, `generation_jobs.review`를 `npm run db:apply`로
  살아 있는 DB에 적용했고, `GET /api/v1/generation-jobs/<id>` 응답에 `review` 키가 실리는 것으로 확인함
- run·생성 테이블은 이 저장소 소유이므로 앞으로의 alter도 이 저장소의 일임. 스키마 파일은
  `add column if not exists`로 쓰고 `db:apply`를 재실행한다(절차: `docs/DB-SCHEMA.md` §6)
- 로컬 환경은 볼륨 삭제 후 스키마 재적용이 더 빠름

## 2. 할 일

### 2.1 성우 생명주기 이벤트 수신면

- 제품 서버(8787)는 `voice_actor.status.changed`·`voice_actor.deleted` 이벤트를
  integration outbox로 내보내고 `POST /voice-actors/validate` 대조 창구를 열어 둠
- 이 저장소가 만들 것: `POST /api/v1/voice-actor-events` 수신면과 매핑 재조정 잡
- 수신면이 생기기 전까지 해당 이벤트는 제품 서버 outbox에서 재시도 대기함

### 2.2 배치 CLI 프로필 지정 개선 — **닫음 (2026-08-20)**

- `--profiles` 파일 지정은 이미 없어졌다. `voice-lab/evaluation/ab/cli.mjs`의 옵션
  허용 목록에 `profiles`가 없고, 쓰면 `세트는 이제 --set=<이름>으로 고른다` 힌트와 함께 거절한다
- 현행은 `--set=<이름>`이고 세트 어휘의 정본은 제품 API의 `GET /voices`다

### 2.3 라벨 이름 정리(정의처 확정)

- `emotion-map.label_ko` / `display_name` 등이 같은 감정 축을 다른 이름으로 부름(중립·평소, 걱정·불안·조심)
- 확정된 방향: 기준 이름은 화면 표기(중립·걱정·불안·애정), 정의처는
  `voice-lab/lib/emotion-map.mjs`(생성 입력의 발원지), 화면 이름은 프로필 `display_name`에서 인출
- `display_name` 값 자체는 불변으로 유지할 것(분류 프롬프트에 들어가 라우팅 분포를 바꿈)

### 2.4 보정 기준 아티팩트 제안 검토

- 화자 T_op와 감정 게이트 min_delta를 "한 번 대규모 생성 → 아티팩트 저장 → 런은 로드만"으로
  재편하는 제안이 `docs/calibration-artifact-proposal.md`에 있음
- **단계 ①(화자 세트)은 구현됨(2026-08-20)** — `tools/build-speaker-calibration.mjs` +
  `config.calibration.artifact` 로더(폴백 유지). meta 불일치 정책은 차단으로 결정.
  남은 것: 아티팩트 실생성 + 런타임 보정 런과의 실측 비교
- 미결: 감정 표본 생성 방식(인기 보이스+cue vs 감정특화 클론 vs 혼합) 등 —
  제안서 §7 참조. 단계 ②③(감정 잡음·효과 분포)은 방식 확정 후 착수

### 2.5 임의 base 흐름(anyvoice·승격·클립 검토)의 후속

임의 base ID로 7축 감정 세트를 만드는 흐름이 들어왔다 — `pipeline-config.anyvoice.json`,
neutral→base 승격(`generation/promotion.mjs`), 사람 클립 검토(`generation/clip-review.mjs`),
러너의 청취 자산 업로드. 설계와 근거는
[`voice-lab/docs/generation/pipeline-design.md`](../voice-lab/docs/generation/pipeline-design.md) ·
[`runner-protocol.md`](../voice-lab/docs/generation/runner-protocol.md)에 있다.

남은 것:

- **`per_emotion_tts_cap`을 넘는 추가 샘플링이 실제로는 수집되지 않는다.**
  검토에서 `resample`을 요청해도 그 축의 `tts_used`가 이미 캡에 닿았으면 수집 루프가
  돌지 않는다(`generation/clip-review.mjs`가 경고만 낸다). 지금은 config의
  `per_emotion_tts_cap`을 올리고 재개해야 한다. 캡은 과금 방어선이라 자동으로 올리지
  않기로 했지만, 화면이 "캡을 n만큼 올려서 재개" 를 한 번에 제안하는 편이 낫다
- 임의 base 세트로 실런을 한 번 완주하고 승격 전후의 `t_op_final` 차이를 기록할 것

### 2.6 backoffice 면 토큰 분리

- 경로는 옮겼다(2026-08-20) — 성우 제작·운영 호출이 `/api/v1/backoffice/…`로 나간다
  (`backoffice/frontend/src/api/emotionVoice.js`, `voice-lab/lib/product-api.mjs`).
  구 무접두 경로는 `404`다
- 남은 것: 이 면의 인증을 `BACKOFFICE_TOKEN`으로 바꾼다. 지금은 제품 서버(8787)의
  폴백(BACKOFFICE_TOKEN 미설정 시 `API_TOKEN` 허용)에 얹혀 있다.
  계약: [`backoffice-api-v1.md`](backoffice-api-v1.md) §1
- 미결: 화면은 토큰 하나(`VITE_API_TOKEN`)를 번들에 박아 두 백엔드에 쓴다. 계약은
  `BACKOFFICE_TOKEN`을 브라우저에 배포하지 않는 것을 전제하므로, 성우 관리 화면이
  이 면을 계속 직접 부를지 아니면 백오피스 API(8788)를 경유할지를 먼저 정해야 한다
  (`docs/ARCHITECTURE.md` §`API_TOKEN`을 제품 API(8787)와 공유하는 이유)

### 2.7 평가 TTS 레시피 계약 — 완료 (2026-08-21)

- 제품 API(8787)가 `GET /tts/recipe`와 `GET /voices`의 `profiles[].model_version_id`를 정식
  계약으로 실었다(제안 초안 대비 `request`는 12키·`chunk_length` 300, prosody 기반값은 서버 소유).
  스냅샷: [`product-api-v1.md`](product-api-v1.md) §`GET /tts/recipe`
- 평가 배치는 직접 모드 하나로 고정했다 — `POST /tts/evaluation` 폴백과 `--tts-via` 플래그를
  제거했고, `temperature`·`top_p` 기본값은 레시피의 `evaluation_defaults`에서 온다. 런 `request`의
  `recipe_version`·`reference_id`·`model_version_id` 기록은 필수다
