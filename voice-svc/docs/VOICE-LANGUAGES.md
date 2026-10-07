# Voice 다국어 — 제작 원장은 Voice 마다 언어 하나

**상태: 결정 · 2026-09-23 · 원장·API ② 완료(2026-09-25: `voices.language` + 이행 절, `POST /voices`·클론 `voice.language`,
발행 몸통 `language`, seed) — 남은 것은 화면 ③(§4).** 2026-09-22 의 설계안("Voice 하나 안에 언어별 baseline·
`voice_languages`·언어별 draft/publication")은 사용자 결정으로 **폐기**했고 이 문서가 그 자리를 잇는다. 제품 쪽은 제품
저장소의 `voice-svc/docs/VOICE-LANGUAGES.md` 가, 플랫폼 매핑은 api-svc `llmwiki/decisions/ADR-0025-character-voice-language.md` 가
같은 결정을 각자의 경계에서 적는다. 이 문서는 **제작 원장**(Voice·baseline·후보·draft·발행 이력)이 언어를 어떻게 갖는가만 다룬다.

## 1. 결정 요약 (제작 원장 관점)

| 결정 | 값 |
|---|---|
| **Voice = 언어 하나** | 한 Voice(UUID)는 언어 특화 모델 하나다. 같은 캐릭터의 ko·en 은 **서로 다른 Voice** 로 만든다. 음색을 맞추는 일(같은 원본 참조에서 두 언어 클론을 만드는 것)은 제작 절차의 문제이지 원장 구조의 문제가 아니다 |
| 언어는 Voice 의 속성 | `voices.language` 하나. 생성 때 정하고 바꾸지 않는다(다른 언어면 새 Voice) |
| baseline·draft·publication 에 언어 없음 | 전부 `voice_id` 를 경유해 언어가 정해진다. "열린 draft 는 Voice 당 하나"·"pending 발행은 Voice 당 하나" 부분 유니크는 지금 그대로다 |
| 캐릭터↔언어↔Voice | 플랫폼 api-svc `character_voice`(묶음) + `character_voice_language`(묶음 × 언어 → Voice UUID). 이 원장은 캐릭터 연결을 갖지 않는다(변경 없음) |
| 발행 몸통 | `PUT /api/v1/backoffice/voices/:voice_id/publish` 에 `language` 를 싣는다. 제품이 Voice 의 언어를 알아야 `GET /api/v1/voices`·`validate` 로 운영자에게 보여 줄 수 있다 |
| 감정 정의 | Voice 마다 따로(지금 그대로). "언어 공통 감정" 강제는 폐기 |

**디자인 언어와 다르다.** `app/services/voice_design.py` 의 `language`(Fish voice-design 프롬프트 언어, `ko/ja/en/zh/hi`)는
"어떤 언어로 디자인을 시켰나"이고, `voices.language` 는 "이 Voice 가 어느 언어 대본을 자연스럽게 읽는 모델인가"다.
`design_base.py` 가 JA 디자인 → KO 대본 클립으로 클론하는 흐름에서 전자는 `ja`, 후자는 `ko` 다. 디자인 언어는 지금처럼
`provenance` 에 남긴다. Fish 클론 생성에는 언어 파라미터가 없다 — 언어는 우리가 준 대본 클립이 정한다.
클론 몸통이 `voice.language` 를 안 보내면 디자인 언어를 Voice 언어로 쓴다(ko 로 떨어뜨리지 않는다 — 2026-09-26 en 디자인이
ko Voice 로 만들어져 ko 대본으로 돈 사고). 화면(③)은 새 Voice 등록·Fish 모델 등록 폼에 언어 선택을 두고 늘 보낸다.

폐기된 것: `voice_baselines.language`·`derived_from_baseline_id`, `voice_drafts.language`·`voice_publications.language`
비정규화와 복합 FK, `voice_languages` 발행 미러 표, `voices.default_language`, seed v2 의 언어별 baseline 트리.

## 2. `app/db/schema/voice-ledger.sql` 변경 (구현 순서 ②, 미구현)

(1) `create table if not exists voices` 블록에 컬럼을 더해 새 DB 가 바로 그 모양이 되게 하고, (2) 파일 끝의 이행 절에
`add column if not exists` 로 기존 DB 를 올린다. 새 DB 에서 (2) 는 no-op 이다.

```sql
-- (1) create 블록
create table if not exists voices (
  id                 uuid primary key,
  name               text not null unique check (length(trim(name)) between 1 and 64),
  publication_status text not null default 'created'
                     check (publication_status in ('created', 'active', 'inactive')),
  language           text not null check (language ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'),  -- 이 Voice 가 읽는 대본 언어. 생성 때 정한다
  provenance         jsonb,
  created_by         text,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

-- (2) 이행 절 — 지금까지의 Voice 는 전부 한국어 대본으로 만들었다
alter table voices add column if not exists language text not null default 'ko';
alter table voices alter column language drop default;
do $$ begin
  if not exists (select 1 from pg_constraint where conname = 'voices_language_check') then
    alter table voices add constraint voices_language_check
      check (language ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$');
  end if;
end $$;
```

다른 표는 손대지 않는다.

## 3. 코드·계약·seed (구현 순서 ②)

- `create_voice`(Voice 생성 API·화면 폼)가 `language` 를 받는다(필수, 기본 `ko`). `voice_design.py` 의 디자인 언어와 별개 필드다.
- `voice_publisher.py` 의 publish 몸통에 `voices.language` 를 싣는다. 제품이 409 `language_mismatch` 를 돌려주면
  publish 실패로 기록한다(제품 쪽 언어는 첫 발행이 정하고 바뀌지 않는다).
- `voice_snapshot.py` 등 제품 미러 읽기에 `language` 를 더한다.
- seed `resources/voice/seed-data/voices/*.json` 에 `language: "ko"` 한 줄. 없으면 `ko` 로 읽되 경고.
- 언어 상수 `app/domain/voice/languages.py`: `LANGUAGE_TAG` 정규식 하나만. 허용 목록(`ko`·`en`·`ja`·`hi`)은 화면의 셀렉트가
  갖고 원장은 문법만 검사한다.
- 테스트: Voice 생성 언어 필수·문법, publish 몸통 `language`, seed 하위호환.

## 4. 화면 (구현 순서 ③)

- Voice Lab(`backoffice/voice-svc/backoffice/frontend/src/views/voices/`): Voice 생성 폼에 언어 셀렉트, Voice 목록·상세에
  언어 배지. baseline·draft·발행 이력에는 언어 열을 두지 않는다(Voice 의 언어가 곧 그것이다).
- 캐릭터 화면(백오피스 프론트 `frontend/screens/` 09 캐릭터 › 목소리 탭): 캐릭터의 음성 묶음(api-svc admin
  `/api/v1/admin/character-voices`)을 편집한다. 언어마다 Voice 를 고르는 셀렉트는 제품 `GET /api/v1/voices` 를 그 언어로
  필터한 목록이다. 지금 정적 프로토타입 `character-voice.html`(V4 "Voice 교체 모달")은 "언어별 Voice 편집"으로 바뀐다.

## 5. 구현 순서

1. api-svc 093 + backoffice api-svc(완료, 2026-09-23).
2. 이 문서 §2·§3 + 제품 voice-svc 0013(제품 문서 §3).
3. 이 문서 §4.

②③이 끝나면 이 내용은 [DB-SCHEMA](DB-SCHEMA.md) §6 과 [ARCHITECTURE](ARCHITECTURE.md) 로 흡수하고 이 파일은 지운다.

## 보정(Stage 1) 언어

임계값 보정은 인기 성우 카탈로그에서 same/diff 분포를 재는데, 어느 언어의 카탈로그인가는 Voice 언어별로
`config.calibration.language_by_voice_language` 가 명시한다. 배포 세트는 `ko→ja · ja→ja · en→en · hi→hi`를 사용한다.
한국어 Voice 는 일본어 인기 성우(카탈로그가 가장 크고 임계는 화자 무관), 일본어는 일본어, 영어는 영어 인기 성우로 잰다.
힌디어 Voice는 힌디어 인기 성우로 잰다. 보정 대본도 그 언어 파일(`assets/calibration-script-ja.json`·`-en.json`·`-hi.json`)이다. 매핑에 없는 Voice 언어는 기본값 없이
실패하므로 새 언어를 열면 매핑과 대본을 함께 추가한다.

힌디어의 디자인·중심 음색·인수·억양 검사 대본도 Voice 언어로 선택한다. 배포 세트의
`voice_design.language_by_voice_language`, `base.script_file_by_voice_language`,
`emotion_loop.evidence_language_by_voice_language`에 힌디어 경로를 명시하며, 매핑에 없는 언어는
각 단계의 기존 기본값을 유지한다. 지정된 힌디어 파일이 없으면 다른 언어 대본으로 대체하지 않고
실패한다. 감정 정의의 표시 이름과 설명은 힌디어로 제공하지만 Fish cue identifier는 기존 영어
태그를 유지한다. 실제 Voice 준비와 발행 절차는 [힌디어 운영 절차](../../docs/runbooks/hindi-locale.md)에 있다.

standalone `accept-model`·`stress-test`도 모델과 같은 원장 snapshot의 Voice 언어를 사용한다.
acceptance dry-run은 실제 실행과 같은 대본·캐시 selector를 사용하며, 원장 언어가 없거나
잘못되면 실행을 거절한다. 다른 언어의 evidence 캐시는 `<work root>/evidence/<language>/runs/`에
분리해 기존 한국어 캐시를 재사용하지 않는다. 검증 결과와 남은 Voice 운영 작업은
[힌디어 Voice 준비 상태](HINDI-READINESS.md)에 정리했다.
