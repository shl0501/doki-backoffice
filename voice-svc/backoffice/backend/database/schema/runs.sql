-- 런 한 건. 배치 A/B(`batch_ab`)와 실시간(`realtime`)이 한 테이블에 함께 선다.
-- 조회·조인에 쓰는 값은 컬럼, 상세는 jsonb다.
-- 설계: docs/DB-SCHEMA.md §1·§2

create table if not exists runs (
  id                  text primary key,        -- 20260809-211209 (사람이 읽는 ID 유지)
  kind                text not null,           -- batch_ab | realtime
  schema_version      int  not null default 1,
  started_at          timestamptz not null,
  finished_at         timestamptz,
  status              text not null,           -- running|passed|failed|classified_only|aborted
  character_id        text,                    -- 성우(프로필) 세트 이름 (1-ai / 3-ai)
  profile_file        text,
  voice_snapshot      jsonb,
  model               text not null,
  temperature         double precision,
  top_p               double precision,
  repetitions         int,
  baseline_profile_id text,
  planned_fish_calls  int,
  generated_script    boolean,
  script_brief        text,
  generator           jsonb,
  classifier          jsonb,
  metrics             jsonb,                   -- realtime 런의 계측
  timeline            jsonb,                   -- realtime 런의 이벤트 타임라인

  voice_matching      jsonb                    -- 이 런의 성우가 어느 매핑으로 정해졌나 (등장인물 ID 포함)
);

alter table runs add column if not exists voice_snapshot jsonb;
