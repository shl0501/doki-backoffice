-- 평가자용 뷰. `condition`과 `profile_id`가 없다.
-- 설계: docs/DB-SCHEMA.md §4

create or replace view runs_blind as
  select run_id, repetition, letter, line_index, object_key, audio_asset_id
  from run_calls
  where status = 'passed';
