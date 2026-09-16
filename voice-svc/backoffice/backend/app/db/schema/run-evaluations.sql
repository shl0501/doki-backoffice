-- 사람이 입력한 블라인드 평가 점수.

create table if not exists run_evaluations (
  run_id     text references runs(id) on delete cascade,
  repetition int,
  letter     text,
  criterion  text,
  score      int,
  notes      text,
  primary key (run_id, repetition, letter, criterion)
);
