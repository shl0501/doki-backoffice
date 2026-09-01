-- 생성 파이프라인 잡 메일함. 화면이 잡을 넣고 운영자 기계의 러너가 집어 간다.
-- `runs`로 가는 FK는 없다.
-- 설계: docs/DB-SCHEMA.md §5

create table if not exists generation_jobs (
  id               text primary key,        -- 클라이언트 생성 UUID (멱등 enqueue)
  status           text not null default 'queued',
                                            -- queued|running|awaiting_user|needs_attention|failed|cancelled|done
  config_set       text not null,           -- 어느 생성 config 세트로 돌릴까
  voice_id         uuid,                    -- 8787 voices.id (cross-database opaque ID)
  baseline_version_id uuid,                 -- 8787 voice_baseline_versions.id
  flags            jsonb,                   -- resume, select_candidate, auto_select, rebuild_axis, rebuild_mode,
                                           -- base_reference_id, voice_actor_name (러너·파이프라인만 해석)
  run_id           text,                    -- 러너가 만든 파이프라인 런 ID (runs FK 아님)
  runner_id        text,                    -- 이 잡을 집어 간 러너
  cancel_requested boolean not null default false,
                                            -- 협조적 취소 요청 — 러너가 상태 보고 응답으로 받아 간다
  snapshot         jsonb,                   -- {state: state.json 그대로, budget_caps, log_tail}
  note             text,                    -- 사람이 읽을 최근 상태 한 줄
  created_at       timestamptz not null default now(),
  claimed_at       timestamptz,
  updated_at       timestamptz not null default now(),
  finished_at      timestamptz
);

-- 대기열 꺼내기(status='queued' order by created_at)와 목록 화면이 함께 쓰는 인덱스.
create index if not exists generation_jobs_status_idx on generation_jobs (status, created_at);

alter table generation_jobs add column if not exists voice_id uuid;
alter table generation_jobs add column if not exists baseline_version_id uuid;

create table if not exists generation_job_model_results (
  job_id            text not null references generation_jobs(id) on delete cascade,
  emotion           text not null,
  candidate_index   int not null check (candidate_index >= 0),
  emotion_model_id  uuid not null,
  registered_at     timestamptz not null default now(),
  primary key (job_id, emotion, candidate_index),
  unique (emotion_model_id)
);

-- 클립 검토 결정 {decisions: {<축>: {approved, rejected, resample}}} — 러너·파이프라인만 해석한다.
alter table generation_jobs add column if not exists review jsonb;

-- 러너 하트비트. 잡을 집어 갈 때마다 last_seen_at이 갱신된다.
create table if not exists generation_runners (
  id           text primary key,
  last_seen_at timestamptz,
  config_sets  jsonb                        -- 이 러너가 돌릴 수 있는 config 세트 목록
);
