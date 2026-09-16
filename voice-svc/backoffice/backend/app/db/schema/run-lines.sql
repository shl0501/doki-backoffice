-- 런의 대본 줄과 분류 결과.

create table if not exists run_lines (
  run_id              text references runs(id) on delete cascade,
  line_index          int,
  text                text not null,
  annotated_text      text,
  selected_profile_id text,
  primary_emotion     text,
  intensity           text,
  cues                text[],
  reason              text,
  overridden_from     text,                    -- 사람이 성우를 바꿨을 때 AI가 원래 고른 값
  text_edited         boolean,                 -- 사람이 대사를 고쳤나
  primary key (run_id, line_index)
);
