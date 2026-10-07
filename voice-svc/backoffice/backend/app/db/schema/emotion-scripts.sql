-- 감정 대본 — 언어별 전역 풀(Voice 별이 아니다). 생성 파이프라인 Stage 3 가 (language, kind, emotion) 로 읽는다.
-- 설계: docs/DB-SCHEMA.md §7
--
-- kind=emotion   감정 축마다의 재료 대사. 옛 "시그니처 문장" 과 "감정별 대사 풀" 을 한 모양으로 합쳤다 —
--                cue 태그는 텍스트 맨 앞에 미리 붙여 두고, 파이프라인은 줄을 그대로 TTS 에 보낸다(cue 를 덧붙이지
--                않는다). 태그 없는 줄은 cue 없이 간다. 하한은 전부 loop.min_clip_seconds. 구분 열은 없다.
-- kind=validation 감정 공통 검증 대본(최종 게이트가 앞 4줄을 읽는다). emotion 은 null.
-- kind=design    목소리 디자인(Fish voice-design)의 참조 대본 프리셋 — 후보가 읽을 문장. emotion 은 null.
--                디자인 화면이 언어를 고르면 켜진 첫 줄을 기본값으로 채우고, 운영자가 그 자리에서 고쳐 쓴다.
--
-- 한 줄의 언어는 그 줄이 속한 언어 하나다. 번역 묶음이 아니라 언어마다 독립 행이라 줄 수·내용이 언어별로 다를 수 있다.
-- 파이프라인은 축이 시작될 때 풀을 state.json 에 스냅샷하므로, 여기를 고쳐도 도는 런은 바뀌지 않는다.
create table if not exists emotion_script_lines (
  id          uuid primary key,                          -- seed 는 uuid5(내용), 화면은 백오피스 API 채번
  language    text not null check (language ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'), -- voices.language 와 같은 문법
  kind        text not null check (kind in ('emotion', 'validation', 'design')),
  emotion     text check (emotion ~ '^[a-z0-9][a-z0-9_-]*$'),   -- emotion_map.EMOTIONS 의 id. kind=validation 이면 null
  text        text not null check (length(btrim(text)) > 0),
  position    int  not null default 0,                   -- 언어×kind×감정 안의 순서(0 = 옛 서명 문장 자리). 유일하지 않다
  enabled     boolean not null default true,             -- 꺼진 줄은 풀에서 빠진다(삭제 대신 보관)
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  check ((kind = 'emotion') = (emotion is not null)),
  -- 완전 동일 문자열만(정규화 중복은 서비스가 막는다). nulls not distinct: validation 행(emotion null)도 같은 문장 하나.
  unique nulls not distinct (language, kind, emotion, text)
);
create index if not exists emotion_script_lines_pool_idx
  on emotion_script_lines (language, kind, emotion, enabled, position, created_at);

-- 이행 절 — 2026-09-26 kind 에 'design'(디자인 참조 대본 프리셋) 추가. 이 파일은 매번 통째로 실행되므로 멱등이어야 한다.
-- 새 DB 는 위 create 가 이미 그 모양이고, 기존 DB 는 CHECK 만 갈아 끼운다.
alter table emotion_script_lines drop constraint if exists emotion_script_lines_kind_check;
alter table emotion_script_lines add constraint emotion_script_lines_kind_check
  check (kind in ('emotion', 'validation', 'design'));

-- 이행 절 — 2026-10-06 감정 축 wistful(아쉬움) 은퇴(emotion_map.EMOTIONS 는 여섯 축). 그 축의 줄은 읽는 축이
-- 없어 풀에 다시 들어오지 않는다 — 슬픔 풀은 자기 줄을 따로 갖고 있으므로 옮기지 않고 지운다. 멱등이다.
delete from emotion_script_lines where emotion = 'wistful';
