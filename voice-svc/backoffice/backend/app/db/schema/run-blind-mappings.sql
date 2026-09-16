-- 반복 회차마다 달라지는 블라인드 A/B 답안지.

create table if not exists run_blind_mappings (
  run_id     text references runs(id) on delete cascade,
  repetition int,
  letter_a   text not null,
  letter_b   text not null,
  primary key (run_id, repetition)
);
