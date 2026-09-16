-- 런이 남긴 오디오 산출물. 합본(A-NN.mp3 / stream.wav / stream.pcm)과 줄별 테이크가
-- 한 테이블에 선다. PK가 (run_id, name)이라 이름만 다르면 몇 행이든 들어간다.
-- FK를 만족하도록 runs 부모 행을 먼저 저장한다.
-- 설계: docs/DB-SCHEMA.md §3

create table if not exists run_outputs (
  run_id        text references runs(id) on delete cascade,
  name          text,
  object_key    text not null,
  bytes         bigint,
  line_index    int,                          -- 줄별 테이크의 줄 번호. 합본·배치는 null
  take_position int,                          -- 그 줄의 몇 번째 테이크인가 (0부터). 합본·배치는 null
  primary key (run_id, name)
);

-- 줄 하나의 테이크를 순서대로 읽는 질의용.
create index if not exists run_outputs_line_idx on run_outputs (run_id, line_index, take_position);
