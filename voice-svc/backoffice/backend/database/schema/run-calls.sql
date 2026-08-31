-- 생성 호출 한 번의 계약 필드와 실행 증거. `started_at`부터가 증거 쪽이다.
-- 설계: docs/DB-SCHEMA.md §1

create table if not exists run_calls (
  run_id         text references runs(id) on delete cascade,
  repetition     int,
  letter         text,
  line_index     int,
  condition      text,                         -- baseline|routed
  profile_id     text,
  status         text not null,
  take_position  int,                          -- 몇 번째 테이크가 최종본인가 (realtime)
  take_total     int,                          -- 쌓인 테이크 총수 (realtime)
  object_key     text,                         -- S3 객체 키
  audio_asset_id text,                         -- 제품 API(8787)가 소유하는 TTS audio asset ID
  error          jsonb,
  started_at     timestamptz,
  request        jsonb,
  bytes          bigint,
  sha256         text,
  content_type   text,
  headers_ms     double precision,
  first_audio_ms double precision,
  total_ms       double precision,
  chunk_count    int,
  probe          jsonb,
  primary key (run_id, repetition, letter, line_index)
);

alter table run_calls add column if not exists audio_asset_id text;
