-- Voice 제작 원장. 이 백엔드(8788)가 단독 소유한다 — baseline·감정 정의·생성 잡 후보·검수·draft·발행 이력.
-- voice-svc(8787)에는 publish 로 넘긴 published 버전만 있고, Voice UUID 도 여기서 채번한다.
-- 설계: docs/DB-SCHEMA.md §8
--
-- 옛 voice-svc 원장(migrations/0001 의 voices·voice_baseline_versions·voice_emotions·voice_emotion_models·
-- voice_versions)을 이식하되 voice_versions 를 둘로 나눴다 — 가변 draft(voice_drafts)와 publish 이력
-- (voice_publications). 버전 번호는 voice-svc 가 응답으로 준다.

create table if not exists voices (
  id                          uuid primary key,              -- 8788 이 채번(crypto.randomUUID). voice-svc 는 이 id 로 upsert 한다
  name                        text not null unique check (length(trim(name)) between 1 and 64),
  publication_status          text not null default 'created'
                              check (publication_status in ('created', 'active', 'inactive')), -- voice-svc 상태의 로컬 미러
  published_version           int,                           -- voice-svc 가 돌려준 최신 version
  published_voice_version_id  uuid,
  published_at                timestamptz,
  provenance                  jsonb,
  created_by                  text,
  created_at                  timestamptz not null default now(),
  updated_at                  timestamptz not null default now()
);

create table if not exists voice_baselines (
  id                    uuid primary key default gen_random_uuid(),
  voice_id              uuid not null references voices(id) on delete cascade,
  version               int not null check (version > 0),
  provider              text not null default 'fish',
  provider_reference_id text not null,
  title                 text,
  provenance            jsonb not null default '{}'::jsonb,
  status                text not null default 'validated' check (status in ('registered', 'validated', 'retired')),
  registered_by         text,
  created_at            timestamptz not null default now(),
  retired_at            timestamptz,
  unique (voice_id, version),
  unique (voice_id, id)                                       -- 복합 FK 의 대상 (같은 baseline 강제)
);

create table if not exists voice_emotions (
  id                uuid primary key default gen_random_uuid(),
  voice_id          uuid not null references voices(id) on delete cascade,
  emotion           text not null,
  display_name      text not null,
  voice_description text not null,
  labels            text[] not null default '{}',
  best_for          text[] not null default '{}',
  avoid_for         text[] not null default '{}',
  default_cues      text[] not null default '{}',
  prosody           jsonb,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),
  unique (voice_id, emotion),
  unique (voice_id, id)
);

-- 후보. 생성 잡이 만들고 사람이 검수한다. version 은 감정 안의 이력 번호(서버 채번 max+1),
-- candidate_index 는 잡 안의 후보 번호다.
create table if not exists voice_emotion_models (
  id                    uuid primary key default gen_random_uuid(),
  voice_id              uuid not null,
  voice_emotion_id      uuid not null,
  baseline_id           uuid not null,
  version               int not null check (version > 0),
  generation_job_id     text,                                -- generation_jobs.id. FK 아님(잡은 우편함, 후보가 정본)
  candidate_index       int check (candidate_index is null or candidate_index >= 0),
  provider              text not null default 'fish',
  provider_reference_id text not null,
  title                 text,
  review_status         text not null default 'pending' check (review_status in ('pending', 'approved', 'rejected')),
  reviewed_by           text,
  reviewed_at           timestamptz,
  rejection_reason      text,
  active                boolean not null default true,        -- 프루닝(voice-lab registry)의 대상 플래그
  retired_at            timestamptz,
  notes                 text,
  gate                  jsonb,                                -- voice-lab 증거(registry 문서의 같은 이름)
  stress                jsonb,
  battery               jsonb,
  acceptance            jsonb,
  provenance            jsonb not null default '{}'::jsonb,
  created_at            timestamptz not null default now(),
  foreign key (voice_id, voice_emotion_id) references voice_emotions(voice_id, id) on delete cascade,
  foreign key (voice_id, baseline_id)      references voice_baselines(voice_id, id) on delete restrict,
  check ((generation_job_id is null) = (candidate_index is null)),
  unique (voice_emotion_id, version),
  unique (voice_id, baseline_id, voice_emotion_id, id)       -- draft 행이 "같은 baseline" 을 FK 로 강제하는 근거
);

-- 러너 재시도 멱등 키.
create unique index if not exists voice_emotion_models_job_candidate
  on voice_emotion_models (generation_job_id, voice_emotion_id, candidate_index)
  where generation_job_id is not null;
create index if not exists voice_emotion_models_emotion_idx on voice_emotion_models (voice_emotion_id, version desc);

-- 열린 초안은 Voice 당 하나. publish 되면 'published' 로 닫히고 다음 편집이 새 draft 를 연다.
create table if not exists voice_drafts (
  id           uuid primary key default gen_random_uuid(),
  voice_id     uuid not null references voices(id) on delete cascade,
  baseline_id  uuid not null,
  revision     int not null default 1 check (revision > 0),   -- 낙관적 잠금(expected_revision)
  status       text not null default 'open' check (status in ('open', 'published', 'discarded')),
  created_by   text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  foreign key (voice_id, baseline_id) references voice_baselines(voice_id, id) on delete restrict,
  unique (voice_id, baseline_id, id)
);
create unique index if not exists voice_drafts_one_open on voice_drafts (voice_id) where status = 'open';

create table if not exists voice_draft_emotions (
  voice_id         uuid not null,
  baseline_id      uuid not null,
  draft_id         uuid not null,
  voice_emotion_id uuid not null,
  emotion_model_id uuid not null,
  primary key (draft_id, voice_emotion_id),
  foreign key (voice_id, baseline_id, draft_id) references voice_drafts(voice_id, baseline_id, id) on delete cascade,
  foreign key (voice_id, voice_emotion_id)      references voice_emotions(voice_id, id),
  foreign key (voice_id, baseline_id, voice_emotion_id, emotion_model_id)
    references voice_emotion_models(voice_id, baseline_id, voice_emotion_id, id) on delete restrict
);

-- publish 이력. 행 하나 = voice-svc 로 보낸(보낼) 발행본 하나. payload 는 보낸 몸통 그대로라
-- 재시도가 같은 바이트를 보내고, 화면의 "발행본" 은 이 스냅샷에서 파생된다.
-- version·voice_version_id 는 voice-svc 응답이다.
create table if not exists voice_publications (
  id               uuid primary key,                          -- 8788 채번. voice-svc 멱등 키(source.publication_id)
  voice_id         uuid not null references voices(id) on delete cascade,
  draft_id         uuid references voice_drafts(id) on delete set null,
  baseline_id      uuid not null,
  status           text not null default 'pending' check (status in ('pending', 'published', 'failed', 'retired')),
  version          int,
  voice_version_id uuid,
  payload          jsonb not null,
  response         jsonb,
  attempts         int not null default 0,
  last_error       text,
  published_by     text,
  requested_at     timestamptz not null default now(),
  published_at     timestamptz,
  retired_at       timestamptz,
  foreign key (voice_id, baseline_id) references voice_baselines(voice_id, id) on delete restrict,
  unique (voice_id, version)
);
-- 동시 발행은 하나. pending 이 있으면 publish 는 409 이고 재시도(/publications/:id/retry)만 된다.
create unique index if not exists voice_publications_one_pending on voice_publications (voice_id) where status = 'pending';
create index if not exists voice_publications_voice_idx on voice_publications (voice_id, requested_at desc);
