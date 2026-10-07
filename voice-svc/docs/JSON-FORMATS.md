# JSON 형식 레퍼런스 (주석 달린 예시)

이 저장소가 읽고 쓰는 주요 JSON 형식의 주석 달린 예시 모음이다.
실제 파일은 순수 JSON(주석 불가)이므로, 여기의 `jsonc` 예시가 각 필드의 의미를 설명하는 기준 문서다.
예시의 배열은 지면상 1~2개 항목으로 줄였고 `…`는 생략 표시다.

목차
- [보이스 프로필 스냅샷](#보이스-프로필)
- [분류 결과: classification.json](#분류-결과)
- [런 매니페스트: manifest.json](#런-매니페스트)
- [호출 증거: calls.jsonl](#호출-증거)
- [블라인드 답안지: answer-key.json](#블라인드-답안지)
- [파이프라인 설정: pipeline-config*.json](#파이프라인-설정)
- [파이프라인 상태: state/<run-id>/state.json](#파이프라인-상태)
- [세트 산출물: emotion-voices*.json](#세트-산출물)
- [화자 보정 아티팩트: speaker-calibration.<lang>.json](#화자-보정-아티팩트)
- [자산: 서명/대본 파일들](#자산)
- [리포트: 배터리/스트레스/억양/화자](#리포트)
- [Python CLI 입출력(JSONL)](#python-cli-입출력)

---

## 보이스 프로필

`backoffice/backend/app/evaluation/voice_snapshot.py`가 만드는 보이스 프로필 스냅샷의 `payload`다.
**출처가 바뀌었다** — 예전에는 제품 API `GET /voices` 응답의 `sets[]`에서 세트 하나를 골랐는데, 제품이
UUID Voice 원장으로 옮겨 가며 `sets`가 사라졌다. 지금은 **백오피스 원장의 발행본**(voice·emotions·
emotion models)에서 같은 모양을 조립하고, 고르는 키도 세트 이름이 아니라 `--voice-id=<uuid>`다.
필드 대응은 `character_id`=발행본 이름, `baseline_profile_id`=baseline 과 같은 감정(없으면 `neutral`),
`profiles[].id`=감정, `reference_id`=모델의 `provider_reference_id`, `model_version_id`=원장 모델 UUID다.
`{ captured_at, sha256, source: "backoffice-ledger", voice_id, published_version, voice_version_id, payload }`
로 감싸 돌려주고 — A/B 런은 이것을 `runs.voice_snapshot`에 남긴다. sha256 계산 규칙(프로필 문서의
canonical JSON)은 그대로다.
검증: `app/domain/voice/voice_profiles.py`의 `validate_voice_profiles` (`character_id`·baseline 존재, id 유일·형식, 다섯 설명 칸이 문자열/문자열 배열). **`labels`에 어휘 제한은 없고 프로필 개수도 고정하지 않는다.**
설명 필드는 **통제 슬롯**(`labels`·`default_cues` — enum 값만)과 **자유 슬롯**(`best_for`·`avoid_for`·`voice_description` — 한국어 서술)으로 갈린다. 감정 어휘와 성우가 왜 일대일이 아닌지까지 [routing-vocabulary.md](product-reference/routing-vocabulary.md)에 있다.

```jsonc
{
  "version": 1,                       // 스키마 버전 (1 고정)
  "character_id": "3-ai",             // 세트 이름(GET /voices의 set). 런의 runs.character_id가 되어 런 기록의 세트 표기와 채점 기준선(T_OP) 선택에 쓰인다
  "baseline_profile_id": "neutral",   // A/B의 baseline 조건에 쓰일 프로필 id
  "profiles": [
    {
      "id": "sad",                    // 프로필 id — 분류기의 selected_profile_id 값이 됨
      "reference_id": "a470dd3d86a74cfeb44e7d7702a17d6f",  // Fish 모델 ID (TTS reference_id)
      "display_name": "슬픔 (3-ai-슬픔-5)",   // 사람용 표기 (모델명·버전 포함 관례)
      "labels": ["sad", "lonely"],    // 분류기 힌트: 이 프로필이 담당하는 감정 (자연어)
      "voice_description": "슬픔, 외로움, … 동일 성우 프로필이다.",  // 분류기가 읽는 설명문
      "best_for": ["슬픔", "외로움"], // 분류기 힌트: 적합 상황
      "avoid_for": ["환호", "장난"],  // 분류기 힌트: 부적합 상황
      "default_cues": ["sad"],        // 분류기가 참고하는 기본 cue 후보
      "prosody": { "speed": 0.9 }     // (선택) routed 조건에만 실린다. 현행 두 세트는 이 필드를 아예 두지 않음
    }
    // … 감정 수만큼 반복 (현행 6축)
  ]
}
```

## 분류 결과

OpenAI 분류기의 출력(런당 1회 호출). **디스크에 저장되지 않는다** — 런 행의 증거 컬럼에 남는다.
`--classification-file=<경로>`로 사람이 검토·수정한 이 모양의 파일을 고정 입력으로 재사용할 수 있다
(cue 어휘는 제품 API `GET /voices` → 없으면 `GET /voice-capabilities` 에서 받는다).

```jsonc
{
  "model": "gpt-5.6-luna",           // 사용한 분류기 모델
  "usage": { /* OpenAI 토큰 사용량 */ },
  "lines": [
    {
      "index": 0,                     // 대본 줄 번호 (0부터)
      "text": "괜찮은 척했는데, 결국 눈물이 나더라.",   // 원문 — 분류기가 절대 바꾸면 안 됨(검증됨)
      "annotated_text": "[sad][lonely] 괜찮은 척했는데, 결국 눈물이 나더라.",
                                      // Fish에 전달되는 최종 텍스트 = cue 태그 + 원문
      "selected_profile_id": "sad",   // 라우팅 결정: 이 줄을 발화할 프로필
      "primary_emotion": "sad",       // 분류기가 본 주 감정 (EMOTION_ALLOWLIST 어휘)
      "intensity": "medium",          // low | medium | high
      "cues": ["sad", "lonely"],      // 부착한 태그 1~2개 (DB cue_vocabulary = Fish 공식 태그 어휘)
      "reason": "…"                   // 분류 근거 한 줄 (사람 검토용)
    }
    // … 줄 수만큼
  ]
}
```

## 런 매니페스트

> **런의 정본은 DB·S3다.** 런은 백오피스 전용 **Postgres 행 + S3 객체**로 남는다 — 스키마는
> `backoffice/backend/app/db/schema/`이며 테이블마다 파일 하나다(`runs.sql`·`run-*.sql`·`generation-jobs.sql`).
> 제품 자산(audio asset)의 계약은 [product-api-v1.md](product-api-v1.md)에 있고 HTTP로만 참조한다.
> 파일과 표는 1:1로 대응한다: manifest.results[] ↔ `run_calls`의 계약 컬럼, calls.jsonl ↔ 증거 컬럼,
> answer-key ↔ `run_blind_mappings`, 평가지 ↔ `run_evaluations`(화면의 Blind 뷰가 채운다 —
> `evaluation.csv` 는 만들어진 적이 없다).
> 지금 코드가 디스크에 쓰는 것은 `manifest.json`뿐이고, 그것도 **복원기**가 쓴다 — A/B 배치는
> 기록을 전부 DB·S3 에 남긴다. `calls.jsonl`·`answer-key.json`은 쓰는 코드가 없고,
> 그 파일이 있는 옛 런 폴더를 읽을 때를 위해 형식을 남긴다.

`<VOICE_WORK_ROOT>/results/<런ID>/manifest.json`. 채점 명령 3종(`score-speaker`, `score-prosody`, `battery`)이 `--run-id`로 DB 런을 열 때
`app/evaluation/run_restore.py`가 저장소에서 런·줄·호출·산출물을 읽고 오디오를 객체 저장소에서 꺼내 만드는 로컬 **목차**다
(`restored_from: "run-catalog-repository"` 표식). 이미 있으면 다시 만들지 않는다.
제품 API 시대에 기록된 런의 `audio_asset_id` 클립만 지금도 제품 API 에서 내려받는다.
런 설정·대본과 "어느 오디오가 어느 조건·프로필인가"의 대응표를 담고, 채점 명령 3종이 이 파일을 읽는다.

`version: 2`부터의 구조다.

```jsonc
{
  "version": 2,                       // runs.schema_version (없으면 2)
  "restored_from": "run-catalog-api", // 복원 표식 — 이 파일이 DB 런의 복원 캐시라는 뜻
  "started_at": "2026-08-08T01:19:34.212Z",
  "status": "passed",                 // passed | failed | classified_only
  "profile_file": "…fish-voice-profiles.3ai.json",
  "voice_snapshot": { /* runs.voice_snapshot — 위 '보이스 프로필 스냅샷' */ },
  "model": "s2.1-pro-free",           // Fish TTS 모델 (헤더로 전달)
  "temperature": 0.3, "top_p": 0.4,
  "repetitions": 1,
  "planned_fish_calls": 32,           // 줄 수 × 2(A/B)
  "baseline_profile_id": "neutral",
  "lines": [ /* classification.json의 lines와 동일 구조 */ ],
  "results": [                        // 세그먼트(오디오 파일)별 대응표
    {
      "repetition": 1,                // 반복 회차 (합본 번호)
      "letter": "A",                  // 블라인드 조건 라벨 (A 또는 B)
      "condition": "routed",          // baseline | routed — answer-key 없이는 letter만으로 알 수 없음
      "line_index": 0,
      "profile_id": "sad",            // 실제 생성에 쓴 프로필. baseline이면 항상 baseline_profile_id
      "status": "passed",             // passed | failed
      "output": "…\\segments\\A\\01\\line-001.mp3"   // 세그먼트 파일 경로
      // 실패 시에만: "error": { "name", "message", "status" }
    }
    // … 32개
  ]
}
```

위 계약 필드는 코드의 `backoffice/backend/app/domain/voice/run_record.py`에 고정되어 있다. **계측이 늘어도 매니페스트는 얇게 유지된다.** `run_calls` 컬럼의 정본은 `backoffice/backend/app/db/schema/run-calls.sql`이며 제품 API 경유 호출은 `audio_asset_id`로 그쪽 원본을 참조한다.

Fish를 직접 부른 호출은 `audio_asset_id`가 없다. 줄별 오디오는 `app/services/run_recorder.py`가
객체 저장소에 넣고 `run_calls.object_key`·`bytes`·`sha256`·`content_type`을 채운다(행을 먼저 쓰고
오디오를 올린다 — 고아 객체를 만들지 않는 순서다). 매니페스트의 `output`은 복원한 로컬 파일 경로다.

### v1과의 차이

| 필드 | v2에서 | 이유 |
| --- | --- | --- |
| `request` `bytes` `sha256` `content_type` `headers_ms` `first_audio_ms` `total_ms` `chunk_count` `probe` `started_at` | `calls.jsonl`로 이동 | 항목마다 반복되는 실측. 채점기는 안 읽는다 |
| `classified_profile_id` | 삭제 | `lines[].selected_profile_id`와 항상 같다 |
| `cues_applied` | 삭제 | `condition === "routed"`와 항상 같다 |
| `prosody` | 삭제 | `calls.jsonl`의 `request.prosody`에 이미 있다 |
| 실험 플래그 6종 · `cue_style` | 삭제 | 철회된 실험의 잔재 (`23aa94e`) |

중복 판정은 79개 런 2,442개 항목을 실측해 확인했다 — 어긋나는 것은 2026-08-06의 7개 런뿐이고, 그중 5개는 지금은 없는 라우팅 오버라이드 플래그가 켜져 있던 런, 2개는 두 필드가 생기기 전의 런이다.

**기존 런은 변환하지 않는다.** v1 매니페스트는 실측 원본이므로 그대로 두고, 채점 도구는 v1·v2 양쪽에서 위 8개 필드를 똑같이 찾아 읽는다.

## 호출 증거

옛 런 폴더(`results/<런ID>/calls.jsonl`)의 형식이다 — 쓰는 코드가 없고 같은 내용이 `run_calls`의 증거 컬럼에 있다.
Fish 호출 **1건 = 1줄**. 성공·실패 모두 남고, 호출 직후 한 줄씩 덧붙이는(append) 형식이라 도중에 죽은 런도 그때까지의 실측이 온전하다.

읽는 코드는 없다 — **나중에 따져보기 위한 기록**이다. "같은 요청인데 왜 결과가 달랐나"를 물을 수 있는 유일한 자리이고, 저장소에서 하중이 가장 큰 실측("Fish에 seed가 없다")이 바로 이 종류의 데이터였다.

```jsonc
{ "repetition": 1, "letter": "A", "line_index": 0,   // ← manifest.results[]와 잇는 열쇠
  "started_at": "2026-08-08T01:19:34.430Z",
  "request": { /* 보낸 전체 페이로드 (text, reference_id, temperature …) */
               /* + 경로 기록: tts_via("direct"), recipe_version, reference_id, model_version_id */ },
  "bytes": 38033,
  "sha256": "…",                  // 인코딩 바이트 해시
  "content_type": "audio/mpeg",
  "headers_ms": 3755.18, "first_audio_ms": 3866.29, "total_ms": 4109.58,
  "chunk_count": 42,
  "probe": {                      // ffprobe 계측
    "duration_seconds": 6.47,
    "pcm_sha256": "…",            // 디코딩 PCM 해시 (결정성 비교용)
    "mean_volume_db": -22.5
  } }
```

실패한 호출은 `request`만 남고 계측이 없다. 오류 자체는 매니페스트의 `results[].error`에 있다.

`condition`·`profile_id`는 매니페스트에만 둔다. `request.text`에 cue 태그가 보이므로 블라인드 평가 중에는 열지 않는다 — 봉인 범위는 [ARCHITECTURE의 블라인드 평가](ARCHITECTURE.md#블라인드-평가) 참조.

## 블라인드 답안지

옛 런 폴더(`results/<런ID>/answer-key.json`)의 형식이다 — 지금은 `run_blind_mappings` 행이 정본이고 `GET /runs/:id/answer-key`로 읽는다. A/B 라벨이 어느 조건이었는지. **평가를 마치기 전에 열지 않는다.**
옛 런 폴더의 형식이다 — 읽는 코드도 쓰는 코드도 없고, 지금 답안지는 `run_blind_mappings`(`GET /runs/:id/answer-key`)에 있다.

```jsonc
{
  "version": 2,
  "mappings": [                        // 반복(--repeat) 회차마다 한 항목
    { "repetition": 1, "A": "baseline", "B": "routed"   },
    { "repetition": 2, "A": "routed",   "B": "baseline" }   // ← 회차마다 새로 뽑는다
  ],
  "warning": "Open only after blind evaluation."
}
```

**배정은 회차마다 독립이다.** 하나를 모든 회차가 공유하면 1회차에서 알아챈 답이 나머지에 그대로 통해, 반복이 주는 검정력을 봉인이 따라가지 못한다. `chooseBlindMappings`가 루프 앞에서 N개를 한꺼번에 뽑으므로 중간에 멈춰도 답안지는 완전하다.

v1은 `{ "mapping": { "A": …, "B": … } }` 하나뿐이었다. 기존 79개 런이 전부 `--repeat=1`이라 의미상 v2의 1항목과 같다. 읽는 코드가 없어 변환하지 않는다.

## 파이프라인 설정

`backoffice/backend/resources/voice/config/pipeline-config.1ai.json`(1-ai) / `pipeline-config.3ai.json`(3-ai) / `pipeline-config.smoke.json`(축소 E2E) / `pipeline-config.anyvoice.json`(임의 base 잡 전용).
CLI 는 **세트 이름만** 받는다(`--config=3ai`) — 임의 경로는 받지 않는다.
검증: `app/domain/voice/pipeline_config.py`의 `validate_pipeline_config`. 설계 근거는 [pipeline-design.md](../backoffice/backend/docs/pipeline-design.md).

```jsonc
{
  "set_name": "3ai",                            // **필수** 세트 이름. 검증 캐시 폴더(stress-3ai-…·acceptance-3ai)가 이 값으로 갈린다.
                                                //   파일명에서 유추하지 않는다 — 없으면 멈춘다. 폴더명이 되므로 점·공백 불가
  "voice_actor_name": "3-ai",                   // **필수** 제작 이력이 달릴 원장(pg)의 성우 이름. 세트 이름과 다르다("3ai" ≠ "3-ai")
                                                //   ("registry_file"은 제작 이력이 DB로 가면서 사라졌다)
  "output_file": "generation/artifacts/emotion-voices.3ai.json", // (선택) finalize 산출물 경로. 설정마다 명시한다
  "fish": {
    "tts_endpoint": "https://api.fish.audio/v1/tts",
    "voice_design_endpoint": "https://api.fish.audio/v1/voice-design",
    "model": "s2.1-pro-free",
    "tts_defaults": { /* 모든 생성에 공통 적용되는 TTS 파라미터 (라우터 config와 동일하게 유지) */ }
  },
  "calibration": {                    // Stage 1: 인기 성우 기반 임계값 보정
    "language_by_voice_language": { "ko": "ja", "ja": "ja", "en": "en" },
                                      // Voice 언어 → 인기 성우 검색 언어(= 보정 대본 언어). 명시된 언어만 돈다.
                                      //   옛 키 `language`(단일 언어)는 거절한다(2026-09-26)
    "sort_by": "task_count",
    "voice_count": 8,                 // 수집할 성우 수 (author 단위 중복 제거)
    "lines_per_emotion": 2,           // 성우×감정당 생성 줄 수
    "diff_pair_count": 400,           // 타 화자 쌍 샘플 수 (시드 고정)
    "seed": 20260807,
    "margin": 0.05,                   // T_op = max(EER임계+margin, μ_diff + sigma_mult·σ)
    "sigma_mult": 3,
    "artifact": "data/calibration/speaker-calibration.ja.json"
                                      // (선택) 사전 생성 보정 세트 경로. resources/voice/ 기준
                                      //   상대 또는 절대. 있으면 Stage 1이 런타임 보정 대신 로드한다 —
                                      //   **TTS 0회**. meta가 현재 config와 다르면 차단한다.
                                      //   형식은 아래 '화자 보정 아티팩트' 절. 커밋된 네 세트 중
                                      //   이 필드를 쓰는 것은 아직 없다
  },
  "voice_design": {                   // Stage 2 (base.reference_id 있으면 전부 건너뜀)
    "instruction": "",                // 원하는 목소리의 텍스트 설명 (voice-design 사용 시 필수)
    "language": "ko",                 // voice-design 요청의 언어. 네 세트 모두 "ko".
                                      //   **검증기 없음** — 값은 그대로 Fish로 전달된다
    "n": 4, "rounds_cap": 3, "seed": 20260807
  },
  "base": {
    "reference_id": "43910d602c1d464fa501fccddd3da386",
                                      // (선택) 기존 보이스를 base로 사용 → voice-design 건너뜀.
                                      //   잡의 flags.base_reference_id가 이 값을 덮으면 set_name·
                                      //   output_file에 -b<앞 8자> 접미사가 붙는다 (아래 '세트 산출물')
    "script_file": "assets/emotion-coverage-script.txt",  // base 클립·centroid용 대본
    "clip_count": 10, "lines_per_clip": 2,
    "centroid_line_count": 6,         // base 임베딩 프로필(centroid) 생성 줄 수
    "reanchor_margin": 0.02,          // JA→KO 재앵커링 판정 여유
    "promotion": "direct"             // (선택) direct | neutral_clone. 누락은 direct.
                                      //   neutral_clone: neutral 축 클론이 최종 게이트까지 통과하면
                                      //   그 클론을 base로 승격하고 centroid·재앵커링을 다시 확정한 뒤
                                      //   나머지 축을 수집한다. 승격 완료 전에는 다른 축을 수집하지 않는다
  },
  "emotion_loop": {                   // Stage 3 — 감정 줄·검증 줄은 파일이 아니라 DB(emotion_script_lines, 언어별)
    "title_template": "3-ai-{title_ko}-{version}",  // 클론 제목 ({id}/{label_ko}/{title_ko}/{version})
    "visibility": "public",           // public | unlist | private (public은 커버 이미지 자동 생성)
    "target_clips": 16,               // 감정당 목표 통과 클립 수
    "target_seconds": 80,             // 목표 누적 초
    "min_clip_seconds": 2,            // 클립 최소 길이 (전 줄 공통, 허용 범위 2~30)
    "per_emotion_tts_cap": 64,        // 감정당 TTS 상한. 감정 게이트를 켜면 문장마다 중립 기준본
                                      //   Fish 1회가 더 들어가므로 32 → 64로 올린다
    "final_gate_min_delta": 0.03,     // 게이트: min ≥ T_op − delta
    "clone_max_seconds": 120,         // 클론에 넣을 상위 클립 누적 상한
    "reclone_retries": 1,             // 게이트 실패 시 재클론 횟수
    "human_review": false,            // (선택) 켜면 감정 루프가 클론 전 awaiting_user로 멈추고
                                      //   사람이 클립을 승인/제외/추가샘플링한다. 누락은 false
    "emotion_gate": {                 // (선택) 감정 판정. 누락이면 꺼짐. 아래 네 키 외에는 검증기가 거부한다
      "enabled": true,
      "kind": "literature",           //   literature | arousal(누락 시). literature: 다섯 축(angry·happy·anxious·sad·
                                      //   affectionate)을 문헌 방향 + 성우별 중립 풀에서 잡은 합격선으로 판정한다
                                      //   (pipeline-design.md §3). 기준 짓기에 런당 TTS 약 150회.
                                      //   arousal: 문장마다 중립 기준본을 만들어 f0·음량·속도 차이를 본다(전 축 observe).
                                      //   literature 에서 neutral 은 판정하지 않는다(감정 축 다섯은 전부 문헌 게이트)
      "extractor": "praat",           //   praat(누락 시) | opensmile(`uv pip install opensmile` 필요, 출고 이미지에 없음)
      "mode": "enforce",              //   enforce(누락 시): 미달 클립 탈락·재시도 | observe: 기록만. literature 축에만 적용
      "transcript": { "enabled": true },  // (선택) 전사 게이트 — ASR 전사를 대본과 대어 누락·삽입 비율을 본다. 누락이면 꺼짐
      "mos": { "enabled": true }      //   (선택) 자연스러움 게이트 — UTMOS 점수. 둘 다 kind=literature 의 중립 풀에서 문턱을 잡는다
    },
    "acceptance_evidence": true,      // (선택) Stage 4 인수 증거 수집. 누락·true면 켬, false만 끈다.
                                      //   축당 Fish 36회 (중립 대본 12 + 감정 대본 6, 전담·중립 양쪽),
                                      //   neutral 축은 비교 원점이라 제외 → 6축 × 36
    "auto_stress_reps": 10            // (선택) Stage 4 억양 스트레스 반복 수. 0~50, 누락은 0.
                                      //   축당 줄 ≤12 × reps
  },
  "embedding": { "min_clip_seconds_embed": 1.5 },  // 임베딩 최소 길이 (이하 제외)
  "budget": {                         // 초과 시 안전 중단 (--resume 재개 가능)
    "tts_calls": 3000, "voice_design_requests": 3, "model_creates": 40
  }
}
```

### `pipeline-config.anyvoice.json` — 임의 base 잡 전용 세트

설정 파일이 base를 **모르는** 세트다. `base.reference_id`가 비어 있고, 백오피스 잡의
`flags.base_reference_id`/`flags.voice_actor_name`이 실행 시점에 주입한다
(`applyBaseOverride`). base ID 없이 직접 돌리면 `voice_design.instruction`이 빈 문자열이라
Stage 2에서 멈춘다 — voice-design 크레딧을 실수로 쓰지 않기 위한 안전장치다.

다른 세트와 갈리는 값은 셋뿐이다.

| 필드 | anyvoice | 뜻 |
|---|---|---|
| `base.reference_id` | 없음 | 잡이 주입 |
| `base.promotion` | `"neutral_clone"` | neutral 클론을 검증 후 base로 승격해 나머지 축의 앵커로 쓴다 |
| `emotion_loop.human_review` | `true` | 클론 전 클립을 사람이 승인한다 |

`visibility`도 `private`다(운영 세트 `3ai`는 `public`). 임의 base로 만든 세트는
공개 카탈로그에 올릴 대상이 아니다.

## 파이프라인 상태

`<VOICE_WORK_ROOT>/state/<run-id>/state.json` (기본 `voice-svc/.voice-work/`, gitignore). 중단/재개의 단일 진실이며 임시 파일을 쓴 뒤 원자적으로 교체한다. 분석 도구도 이 파일의 `emotions`를 먼저 읽고, 예전 런에만 남은 `runs/<run-id>/emotions/<축>/summary.json`은 호환 폴백으로만 읽는다.
재생성 가능한 WAV·임베딩·운율 측정 파일은 `<VOICE_WORK_ROOT>/runs/<run-id>/.work/`에 두며 성공한 단계가 정리한다. 오류가 나면 진단할 수 있도록 남는다.

**이 파일 안의 경로는 전부 작업 루트 기준 상대경로다**(`runs/<run-id>/…`). 옛 state 파일에 적힌
절대경로는 그대로 존중한다.
감정 재구축은 "해당 감정 키를 null로 + stage='emotion-loop'"로 리셋한 뒤 `--resume`.

```jsonc
{
  "version": 1,
  "run_id": "20260807-161230",
  "config_path": "config/pipeline-config.3ai.json",
                                      // **resources/voice/ 기준 상대경로.** 재개(--resume)는 여기서
                                      //   세트 이름을 뽑아 allowlist로 다시 풀어 같은 설정으로 돈다 —
                                      //   다른 세트의 레지스트리·산출물을 오염시키지 않기 위해서다.
                                      //   명시적 --config=<세트>는 이 값보다 우선한다.
                                      //   옛 절대경로가 적혀 있어도 세트 이름만 읽는다
  "created_at": "2026-08-07T16:12:30.001Z",
  "updated_at": "2026-08-07T18:02:11.884Z",   // 저장(saveState)마다 갱신. 러너가 mtime과 함께 보는 눈금
  "stage": "done",                    // calibration | design-base | emotion-loop | finalize | done
  "status": "done",                   // running | awaiting_user | failed | needs_attention | done
                                      // needs_attention = 일부 축이 "접힌" 채 끝남 — 런은 유효,
                                      // 접힌 축만 손본 뒤 --resume (아래 emotions.<축>.abandoned)
  "note": null,                       // 지금 상황 한 줄 (멈춤 안내 등). 재개하면 지워진다
  "base_override": {                  // (선택) 잡·CLI가 준 base 오버라이드. **새 런에만 세워진다** —
    "reference_id": "abcd1234ef567890",   //   재개는 이 값을 다시 읽어 같은 config 사본을 만든다.
    "voice_actor_name": "새-성우"          //   그래서 --base-reference-id는 --resume과 함께 못 쓴다
  },
  "review": {                         // (선택) 사람 결정 대기 표식. 있으면 status는 awaiting_user다.
    "stage": "clips",                 //   현재 값은 "clips" 하나 (후보 선택 멈춤은 이 필드를 안 쓴다)
    "pending": ["sad", "angry"],      //   결정이 필요한 축들
    "requested_at": "2026-08-07T17:40:02.117Z"
  },                                  //   applyClipDecisions가 결정을 적용하면 이 키를 통째로 지운다
  "budget": { "tts_calls": 1204, "voice_design_requests": 0, "model_creates": 21 },  // 누적 사용량
  "emotion_gate": {                   // 문헌 감정 게이트의 성우별 기준 (Stage 3 가 승격 뒤에 짓는다)
    "kind": "literature", "extractor": "praat", "language": "ko",
    "base_reference_id": "…",         //   이 기준을 지은 base. 현재 base 와 다르면 다시 짓는다
    "n_pool": 150, "thresholds_from": "pool", "neutral_pass_rate": 0.1,   //   합격선 = 풀 자신의 0.9 분위
    "stats": { "f0_mean": { "median": 37.4, "mad": 0.51, "n": 150 } },          //   중립 풀 특성별 통계
    "thresholds": { "sad": { "projection": 0.73, "contrast": 0.20, "n_pool": 150 } },  //   풀 0.9 분위
    "quality_wants": ["transcript", "mos"],                  //   설정이 켠 품질 게이트
    "quality": {                      //   같은 풀에서 잡은 전사·자연스러움 문턱(측정이 부족한 게이트는 빠진다)
      "transcript": { "miss_max": 0.07, "ins_max": 0.0, "n_pool": 150 },
      "mos": { "min": 3.28, "pool_median": 3.76, "n_pool": 150 }
    },
    "reference_dir": "runs/<run>/emotion-gate/reference/<base 해시>",
    "built_at": "…"
    // 지을 수 없었으면 stats·thresholds 대신 "disabled": "<사유>" — 그 런은 각성 게이트(observe)로 돈다
  },
  "calibration": {                    // Stage 1 결과 (--seed-calibration-from으로 복사 가능)
    "language": "ja",                 // 인기 성우를 검색한 언어(config 매핑이 Voice 언어로 고른 것); 재개·seed 대조에 쓴다
    "voices": [ { "reference_id": "…", "title": "初音ミク", "task_count": 191293 } ],
    "eer": 0.0632, "auc": 0.9829,
    "threshold_eer": 0.4633,          // EER 지점 코사인 임계값
    "same": { "mean": 0.718, "std": 0.134, "p10": 0.588 },  // 같은 성우·다른 감정 쌍 분포
    "diff": { "mean": 0.217, "std": 0.133 },                 // 타 화자 쌍 분포
    "t_op": 0.6149,                   // 운용 임계값 (margin/sigma 규칙 적용 후)
    "artifact": {                     // (선택) 아티팩트에서 로드했을 때만. 런타임 보정이면 없다
      "path": "data/calibration/speaker-calibration.ja.json",  // config에 적힌 그대로
      "version": 1,
      "generated_at": "2026-08-20T04:11:09.220Z"
    }
  },
  "design": {
    "rounds": 1,                      // voice-design 호출 횟수 (라운드 번호. 자산 이름에도 들어간다)
    "candidates": [                   // 이 라운드의 후보들. 선택 전까지 로컬 상태로 관리한다
      { "index": 0, "id": "0", "path": "…/design/candidates/round-1/cand-0.wav",
        "text": "…", "duration_ms": 4120,
        "object_key": "generation-jobs/4f0c…/design-round-1-cand-0.wav" }
                                      // ↑ **러너가 스냅샷 사본에만 접목한다.** 디스크의 state.json에는
                                      //   없다 — 화면의 <audio>가 GET /objects로 재생하기 위한 키다
    ],
    "selected": 0,                    // 고른 후보 index. null이면 사람 선택 대기(awaiting_user)
    "base_reference_id": "43910d…",   // base 보이스 (기존 보이스 경로면 config 값 복사)
    "skipped_design": true,           // voice-design 건너뜀 여부
    "centroid_path": "…/base-centroid.json",   // 화자 판정 기준 프로필
    "ko_within": { "mean": 0.79, "p10": 0.756 },
    "reanchor": { "ok": true, "adjusted": false, "t_op": 0.6149, "reason": "…" },
    "t_op_final": 0.6149,             // 이 런의 최종 화자 임계값
    "promotion": {                    // (선택) neutral → base 승격. promotion="neutral_clone"에서만
      "done": true,                   //   **2단계다.** false = 마킹만 됨(승격된 base로 centroid·
                                      //   재앵커링을 다시 돌려야 한다). 재개가 이 값을 보고 재시도한다
      "source": "43910d…",            //   승격 전 base
      "promoted_to": "9c11a2…",       //   승격된 중립 클론
      "at": "2026-08-07T17:05:44.010Z"
    },
    "pre_promotion": {                // 승격 마킹 시점의 스냅샷 — 되돌리거나 대조할 때 읽는다
      "base_reference_id": "43910d…", "centroid_path": "…/centroid/base-centroid.json",
      "t_op_final": 0.6149, "reanchor": { }, "ko_within": { }
    }
  },
  "emotions": {                       // 감정별 진행 기록 (EMOTIONS 순서로 처리)
    "sad": {
      "generation": 1,                // 재생성 세대. 2 이상이면 산출물은 emotions/<축>/g<N>/에 쌓이고
                                      //   클립 id에도 -g<N>-이 들어간다 (측정 캐시가 id로 갈리므로)
      "pending_version": 5,           // 레지스트리 기준 예약된 버전 번호
      "passed_clips": [               // 게이트 통과 클립 (클론 재료 후보)
        {
          "id": "sad-s0-a0",          // s{슬롯}-a{시도}
          "path": "…/clips/sad-s0-a0.mp3",
          "text": "[sobbing]오빠, 안돼!! …",   // 실제 생성에 쓴 텍스트 (태그 포함)
          "plain_text": "오빠, 안돼!! …",       // 태그 제거 원문 (전사·판정용)
          "cosine": 0.854,            // base centroid 대비 화자 유사도
          "duration_s": 6.9,
          "object_key": "generation-jobs/4f0c…/clip-sad-s0-a0.mp3"
                                      // ↑ 후보와 같다 — **러너가 스냅샷 사본에만** 단다.
                                      //   클립 검토 멈춤(review.stage="clips")의 대기 축에만 붙는다
        }
      ],
      "attempts": [                   // 모든 시도 기록 (통과/탈락 사유 추적)
        { "clip": "sad-s0-a0", "slot": 0, "attempt": 0, "cues": ["sad"],
          "cosine": 0.854, "duration_s": 6.9, "prosody": "ok",
          "emotion": "flat",          // 감정 게이트 판정: ok | flat | unmeasured | no-rule | skipped(앞 게이트 탈락)
          "emotion_delta": 0.41,      // 문헌 게이트의 투영값(각성 게이트는 null)
          "emotion_cues": [ { "metric": "f0_mean", "delta": -0.8, "agreed": false } ],  // 특성별 부호 z
          "emotion_gate": {           // 문헌 게이트만. 각성 게이트·미측정은 null
            "kind": "literature", "reason": "weak",          // weak(투영 미달) | null(통과). 옛 런은 confused(이웃 대비 미달)도 탈락이었다
            "clean": false,                                  // 이웃 대비 문턱을 넘었는가 — 기록만, 탈락 사유가 아니다
            "projection": 0.41, "t_projection": 0.82,        // 세기와 그 문턱(중립 풀 대비 z)
            "contrast": 0.05, "t_contrast": 0.19, "nearest": "affectionate"  // 가장 가까운 다른 축과의 구분
          },
          "transcript": { "passed": true, "verdict": "ok", "miss": 0.0, "ins": 0.0,   // 전사 게이트(없으면 null)
                          "miss_max": 0.07, "ins_max": 0.0, "transcript": "…" },      //   verdict: ok | garbled | unmeasured
          "mos": { "passed": true, "verdict": "ok", "mos": 3.71, "min": 3.28 },         // 자연스러움(없으면 null): ok | unnatural
          "passed": false }           // enforce 면 flat·garbled·unnatural 은 탈락
      ],
      "tts_used": 18,
      "reclone_left": 1,              // 남은 재클론 예산 — state에 살아야 --resume이 리셋 못 한다
      "excluded": ["sad-s3-a1"],      // 재클론에서 제외한 클립 id (누적)
      "abandoned": null,              // 접힌 축이면 { reason, at } — 재진입 시 지워지고 재시도된다
      "review": {                     // (선택) human_review 모드의 사람 결정. 축마다 누적 병합된다
        "approved": ["sad-s0-a0"],    //   클론 재료가 되는 클립
        "rejected": ["sad-s1-a0"],    //   수집 목표에서 빠진다 → 부족분이 자동 재수집된다.
                                      //   같은 id가 양쪽에 오면 **거절이 이긴다**
        "extra_requested": 2,         //   추가 샘플링 누적 — 목표 클립 수가 이만큼 올라간다
        "decided_at": "2026-08-07T17:52:00.000Z"
      },
      "reference_id": "a470dd3d…",    // 게이트 통과한 클론 모델
      "clone_clips": ["sad-s0-a0", "…"],   // 클론에 실제 들어간 클립 id
      "final_gate": { "passed": true, "mean": 0.916, "min": 0.903, "prosody_violations": 0 },
      "centroid_path": "…", "centroid": [ /* 192차원 */ ]   // finalize 유사도 행렬용
    }
    // … 감정별
  },
  "emotions_history": {               // (선택) --rebuild-axis=recollect가 아카이브한 이전 세대
    "sad": [ { /* 위 감정 기록 그대로 + */ "archived_at": "…", "archive_reason": "…" } ]
  }
}
```

> **이 파일의 스키마 주인은 `backoffice/backend/app/generation/run_state.py`다.** worker 도 백오피스 백엔드도
> 화면도 해석하거나 편집하지 않는다. 러너가 다는 `object_key` 둘은 **백오피스 API로
> 보내는 스냅샷 사본**에만 있고 디스크의 파일에는 없다. 규약은
> [runner-protocol.md](../backoffice/backend/docs/runner-protocol.md), 흐름 설계는
> [pipeline-design.md](../backoffice/backend/docs/pipeline-design.md).

## 세트 산출물

`backoffice/backend/resources/voice/artifacts/emotion-voices.1ai.json`(1-ai) / `emotion-voices.3ai.json`(3-ai) / `emotion-voices.anyvoice.json`(임의 base). finalize가 생성하는 커밋 대상 요약.
경로는 `config.output_file`이 정하고, 없으면 `generation/artifacts/emotion-voices.1ai.json`이다.
주의: **"현재 라우터가 쓰는 세트"의 진실은 프로필 파일**이다 — 이 파일은 "마지막 finalize 시점" 기준이라 사용자가 프로필에서 다른 버전을 선택하면 어긋날 수 있다(예: 기쁨2 선택 유지).

### `-b<8자>` 접미 규칙

잡이 base를 오버라이드하면(`flags.base_reference_id`) `applyBaseOverride`가 `set_name`과
`output_file`에 **base reference_id 앞 8자**를 접미사로 붙인다.

```
set_name    3ai   +  base abcd1234ef567890  →  3ai-babcd1234
output_file emotion-voices.3ai.json         →  emotion-voices.3ai-babcd1234.json
```

`set_name`은 검증 캐시(`stress-<세트>-…`·`acceptance-<세트>`)와 레지스트리 폴더를 가르는
열쇠다. 접미사가 없으면 같은 세트 이름으로 base만 바꿔 돌린 두 런이 같은 캐시와 같은
산출물 파일을 쓴다. `voice_actor_name`은 **파생하지 않는다** — 원장에 실존해야 하는
이름이라 잡이 명시한다. 규칙의 시험은 `backoffice/backend/tests/test_domain_pipeline_config.py`에 있다.

```jsonc
{
  "version": 1,
  "run_id": "20260807-161230",
  "tts_model": "s2.1-pro-free",
  "threshold": {
    "t_op": 0.6149,                   // 이 세트 검증에 쓴 화자 임계값
    "calibration_eer": 0.0632,
    "reanchor": { "ok": true, "adjusted": false, "reason": "…" }
  },
  "base": { "reference_id": "43910d…", "centroid_within": { "mean": 0.79, "p10": 0.756 } },
  "profiles": [
    {
      "emotion": "sad", "label_ko": "슬픔",
      "reference_id": "a470dd3d…",    // 이 감정의 클론 모델
      "primary_cues": ["sad"],        // 게이트·스트레스에 쓴 기본 태그
      "gate": { "mean": 0.916, "min": 0.903 },
      "clone_clip_count": 14
    }
    // … 6축
  ],
  "similarity_matrix": {              // base+감정 centroid 간 코사인 (화자 응집도 확인용)
    "base": { "base": 1.0, "sad": 0.92, /* … */ }
  }
}
```

## 화자 보정 아티팩트

`speaker-calibration.<lang>.json`(커밋된 것은 아직 없다).
소비 `backoffice/backend/app/domain/voice/speaker_calibration.py` + Stage 1(`app/generation/stages/calibration.py`).
**생성 도구는 이식하지 않고 보관했다** — [`../archive/voice-lab-research-20260916/voice-lab/tools/build-speaker-calibration.mjs`](../archive/voice-lab-research-20260916/voice-lab/tools/build-speaker-calibration.mjs).
`config.calibration.artifact`에 경로를 넣으면 그 런의 Stage 1은 **TTS 0회**로 끝난다.

런마다 도는 소표본 보정(성우 3~8명)은 EER이 흔들리고 측정 품질을 올려 주지 않는다.
성우 수십 명으로 한 번 크게 재서 저장하고 런은 로드만 한다. **재앵커링은 캐시하지 않는다** —
KO centroid는 그 런의 base에 종속이라 Stage 2가 런마다 새로 잰다.

```jsonc
{
  "version": 1,                       // CALIBRATION_ARTIFACT_VERSION. 다르면 로드 거절
  "generated_at": "2026-08-20T04:11:09.220Z",
  "t_op": 0.6149,                     // 운용 임계값 (margin/sigma_mult 적용 후)
  "eer": 0.0632, "auc": 0.9829,
  "threshold_eer": 0.4633,
  "same": { "mean": 0.718, "std": 0.134, "p10": 0.588, "n": 1120 },  // n = 쌍 수
  "diff": { "mean": 0.217, "std": 0.133, "n": 3000 },
                                      // ↑ same.mean/std·diff.mean/std·threshold_eer가 **최소 계약**이다.
                                      //   reanchorThreshold가 직접 참조한다. 없거나 숫자가 아니면 거절
  "meta": {                           // 생성 조건 — 로드 시 현재 config와 대조한다
    "embedding": "speechbrain/spkrec-ecapa-voxceleb",   // 필수. 다르면 차단
    "script": "assets/calibration-script-ja.json",
    "search": { "language": "ja", "sort_by": "task_count" },   // config.calibration과 대조
    "voices": [ { "reference_id": "…", "title": "…", "task_count": 191293 } ],
                                      //   그때 그 보이스 목록 — 재현의 일부. state.calibration.voices가 된다
    "params": { "margin": 0.05, "sigma_mult": 3, "seed": 20260807, "diff_pair_count": 3000 }
                                      //   margin·sigma_mult를 config와 대조한다
  },
  "limits": ["…"]                     // 사람이 읽을 한계 서술. 코드는 읽지 않는다
}
```

### 대조는 차단이다

`validateCalibrationArtifact`는 아래가 하나라도 어긋나면 **던진다**. 다른 조건으로 만든
임계를 조용히 쓰는 것이 가장 나쁜 실패이기 때문이다.

| 대조 항목 | 아티팩트 | config |
|---|---|---|
| 임베딩 모델 | `meta.embedding` | 코드 상수 `CALIBRATION_EMBEDDING_MODEL` |
| 언어 | `meta.search.language` | `calibration.language` |
| 검색 정렬 | `meta.search.sort_by` | `calibration.sort_by` |
| 임계 여유 | `meta.params.margin` | `calibration.margin` |
| 시그마 배수 | `meta.params.sigma_mult` | `calibration.sigma_mult` |

**`meta.voices`는 대조하지 않는다.** 보이스 인기 순위의 자연 변동은 재생성 트리거가
아니다 — 세트는 "그때 그 보이스들"로 고정된 스냅샷이고, 판정에 영향을 주는 조건만 본다.
재생성 트리거는 임베딩 모델 교체와 문장 세트 교체뿐이다.

로드 결과는 `state.calibration`에 그대로 흡수되고, 어디서 왔는지는
`state.calibration.artifact{path, version, generated_at}`에 남는다.

## 자산

### 감정 대본 seed: `seed-data/emotion-scripts/<언어>.json`
감정 줄과 검증 줄은 **DB 표 `emotion_script_lines`**(언어별)에 있고 어드민(Voice › 감정 대본)이 관리한다.
이 파일은 그 표의 seed 다 — `uv run voice-backoffice seed-emotion-scripts` 가 있으면 검증, 없으면 삽입한다
(position·enabled 는 어드민 소유라 비교하지 않는다). 옛 "서명 텍스트"·"감정 대본" 파일 둘을 한 모양으로 합쳤다.

```jsonc
{
  "version": 1,
  "language": "ko",                   // voices.language 와 같은 문법. 언어마다 파일 하나
  "note": "…",
  "validation": ["…", "…"],          // 감정 공통 검증 줄(평문만). 최종 게이트가 앞 4줄을 읽는다
  "emotions": {                     // 축마다 배열. 배열 순서 = position (0 = 옛 서명 문장 자리)
    "sad": [
      "[sobbing]오빠, 안돼!! 왜 벌써 간거야. …",   // cue 는 텍스트 맨 앞에 미리. 줄은 그대로 TTS 로 간다
      "[lonely]빈 방에 들어서니까 그 사람 …"        // 태그 없는 줄도 허용(cue 없이 간다). 하한은 전부 2초(17자)
    ]
  }
}
```
### 스트레스 대본: `assets/prosody-stress-script-ko.json` — 감정별 12줄(평서 10+감탄 2), 전부 판정 가능 어미
### 보정 대본: `assets/calibration-script-ja.json` — `lines: [{emotion, cues, text}]`, 감정별 4줄 (JA)

## 생성 잡

백오피스 API의 `generation_jobs` 행 (계약: `backoffice/backend/docs/contract/v1.md`의 생성 잡 절). 화면이 등록하고 worker(`uv run voice-backoffice worker`)가 실행·보고한다. DB 행은 화면용 미러이고 디스크의 `state.json`이 진실이다.

```jsonc
{
  "id": "3f2b6c7e-…",                    // 화면이 만든 UUID — PUT 재시도가 행을 늘리지 않는다
  "status": "awaiting_user",             // queued|running|awaiting_user|needs_attention|failed|cancelled|done
  "config_set": "1ai",                   // 세트 이름만 오간다. 러너가 자기 디스크의
                                         // generation/config/pipeline-config.<set>.json allowlist에 매핑
  "flags": {                             // 잡 1건 = 파이프라인 프로세스 1회 실행
    "resume": "20260819-113045",         // 재개 대상 run id (신규 실행이면 없음)
    "select_candidate": 2,               // --select-candidate=N
    "auto_select": false,                // --auto-select
    "rebuild_axis": "sad",               // --rebuild-axis=<csv>
    "rebuild_mode": "recollect",         // recollect|reclone
    "base_reference_id": "abcd1234ef567890",  // 새 런 한정 base 오버라이드. ^[A-Za-z0-9_-]{1,128}$
                                         //   러너가 --base-reference-id로 옮긴다. **재개 잡에는 얹지
                                         //   않는다** — 그 런의 state.base_override가 재적용한다
    "voice_actor_name": "새-성우"         //   base_reference_id와 짝으로만 쓴다. 원장에 실존해야 하고
                                         //   "="를 포함할 수 없다(argv 파싱)
  },
  "review": {                            // 클립 검토 결정 — human_review 멈춤의 재개 잡에만 실린다.
    "decisions": {                       //   러너가 clip-decisions.json으로 떨궈 --clip-decisions로 전달
      "sad": { "approved": ["sad-s0-a0"], "rejected": [], "resample": 0 }
    }
  },
  "run_id": "20260819-113045",           // 러너가 실행 시작 시 채움 (신규 실행은 러너가 미리 발급)
  "runner_id": "DESKTOP-…#1234",
  "cancel_requested": false,             // 화면의 취소 요청. 러너가 state PUT 응답에서 회수한다
  "snapshot": {                          // 러너가 밀어넣는 진행 스냅샷
    "state": { /* 디스크의 state.json 그대로 — 스키마는 위 '파이프라인 상태' 절,
                 소유는 backoffice/backend/app/generation/run_state.py */ },
    "budget_caps": { /* loadPipelineConfig가 읽은 호출 상한 */ },
    "log_tail": ["…"]                    // stdout/stderr 마지막 ~200줄, 시크릿 레닥션 적용.
                                         // 목록 응답에서는 제거되고 단건 조회에만 실린다
  },
  "note": "후보 2개 중 선택 대기",        // 지금 상황 한 줄 — 매 보고마다 덮어쓴다
  "created_at": "…", "claimed_at": "…", "updated_at": "…", "finished_at": null
}
```

**목록과 단건은 같은 행이 아니다.** `GET /generation-jobs`는 `snapshot.log_tail`을 빼고
`review`도 싣지 않는다 — 요약만 보는 화면에 로그와 결정 본문을 실어 보내지 않는다.
둘 다 필요하면 `GET /generation-jobs/:id`를 부른다. 정확한 규칙은
[contract v1](../backoffice/backend/docs/contract/v1.md)의 생성 잡 절.

`flags`와 `review`의 **내용은 백엔드가 해석하지 않는다** — jsonb에 담았다가 claim 응답에
그대로 실어 준다. 형식을 보는 것은 러너이고, 적용하는 것은 파이프라인이다.

`generation_runners`는 heartbeat 행이다: `{ id, last_seen_at, config_sets: ["1ai", …] }`. 화면은 `last_seen_at`이 오래되면 "러너 오프라인 — 작업은 대기열에 남습니다"를 표시한다.

## 리포트

### 배터리: `runs/battery-<라벨>/battery-report.json`
```jsonc
{
  "battery_id": "battery-7ax-3ai",
  "briefs": ["…시나리오 문장…"],
  "runs": ["20260808-011934"],        // 생성된 라우터 런 id들
  "summary": {
    "sad": {                          // 프로필별 집계 ("baseline" 키는 baseline 조건)
      "segments": 1, "speaker_mean": 0.9183, "speaker_min": 0.9183,
      "prosody_judged": 1,            // 억양 판정 대상 수
      "prosody_violations": 0,        // hard 위반 (평서/감탄 +4st 급상승)
      "paired_defects": 0,            // baseline은 정상인데 routed만 위반 = 프로필 결함 증거
      "violation_samples": []
    }
  }
}
```

### 스트레스: `runs/stress-<세트>-<감정>-v<버전>/stress-report.json`
```jsonc
{
  "emotion": "sad", "version": 5, "reference_id": "…",
  "total": 120, "measured": 120,      // 생성 수 / F0 측정 성공 수
  "violations": 0, "soft": 1,
  "success_rate": 1.0, "passed": true,   // 통과: rate ≥ 0.99 && measured ≥ 총량의 90%
  "violation_list": [ { "id": "l03-r07", "text": "…", "delta_st": 5.6 } ]
}
```

### 억양: `…/prosody/prosody-report.json` — `rule_based`(그룹별 위반율) + `paired`(짝위반) + `segments[]`(세그먼트별 expect/contour/verdict/final_delta_st)
### 화자: `…/speaker-scores/speaker-score-report.json` — `scores{세그id: 코사인}` + `summary{그룹: {mean,min}}`

## Python CLI 입출력

`py/speaker_embed.py` (화자 임베딩)와 `py/prosody_check.py` (F0 컨투어) — Node가 execFile로 호출, 파일로만 통신.

```jsonc
// 입력 wavs.jsonl (한 줄 = 한 클립)
{ "id": "sad-s0-a0", "wav": "C:/…/sad-s0-a0.wav" }   // 16kHz mono wav (변환은 Node 책임)

// embed 출력 emb.jsonl
{ "id": "sad-s0-a0", "emb": [0.012, -0.034 /* … 192차원 단위벡터 */], "duration_s": 6.9 }

// prosody_check 출력 contours.jsonl
{
  "id": "sad-s0-a0", "ok": true,
  "f0_median_hz": 236.9,
  "final_delta_st": -3.0,            // 문미 0.18s vs 직전 0.30s 피치 차 (세미톤; +면 상승)
  "final_slope_st_s": -6.4,          // 최후 0.4s 선형 기울기
  "voiced_ratio": 0.67,
  "contour": "fall"                  // rise(≥+1st) | fall(≤−1st) | flat
}

// calibrate 출력 calibration.json — state.calibration에 그대로 흡수되는 구조
```
