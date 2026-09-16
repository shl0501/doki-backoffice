-- 억양 판정 결과. 세그먼트 하나 = 행 하나.

create table if not exists run_prosody_segments (
  run_id    text references runs(id) on delete cascade,
  clip_id   text,
  expect    text,
  contour   text,
  verdict   text,
  delta_st  double precision,
  scored_at timestamptz not null default now(),
  primary key (run_id, clip_id)
);
