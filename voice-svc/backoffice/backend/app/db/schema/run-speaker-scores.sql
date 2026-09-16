-- 화자 동일성 채점 결과. 클립 하나 = 행 하나.

create table if not exists run_speaker_scores (
  run_id      text references runs(id) on delete cascade,
  clip_id     text,
  cosine      double precision not null,
  profile_ref text not null,
  scored_at   timestamptz not null default now(),
  primary key (run_id, clip_id)
);
