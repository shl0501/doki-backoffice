-- Voice 제작 원장. 백오피스 API 가 단독 소유한다 — baseline·감정 정의·생성 잡 후보·검수·draft·발행 이력.
-- 제품 API 에는 publish 로 넘긴 published 버전만 있고, Voice UUID 도 여기서 채번한다.
-- 설계: docs/DB-SCHEMA.md §6
--
-- 가변 draft(voice_drafts)와 불변 publish 이력(voice_publications)은 다른 표다.
-- 버전 번호는 제품 API 가 응답으로 준다.

create table if not exists voices (
  id                          uuid primary key,              -- 백오피스 API 가 채번(crypto.randomUUID). 제품 API 는 이 id 로 upsert 한다
  name                        text not null unique check (length(trim(name)) between 1 and 64),
  publication_status          text not null default 'created'
                              check (publication_status in ('created', 'active', 'inactive')), -- 제품 API 상태의 로컬 미러
  published_version           int,                           -- 제품 API 가 돌려준 최신 version
  published_voice_version_id  uuid,
  published_at                timestamptz,
  language                    text not null check (language ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'), -- 이 Voice 가 읽는 대본 언어. 한 Voice 는 언어 하나 — 생성 때 정하고 바꾸지 않는다(docs/VOICE-LANGUAGES.md)
  display_name                text check (display_name is null or length(trim(display_name)) between 1 and 64), -- 우리 서비스가 부르는 이름(겹쳐도 됨). name 은 고유한 운영용 이름
  description                 text check (description is null or length(description) <= 1000),                  -- 우리 서비스의 묘사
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
  provider_title        text check (provider_title is null or length(provider_title) <= 200),             -- Fish 모델의 이름(등록 때 Fish 에서 읽은 값)
  provider_description  text check (provider_description is null or length(provider_description) <= 2000), -- Fish 모델의 묘사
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

-- publish 이력. 행 하나 = 제품 API 로 보낸(보낼) 발행본 하나. payload 는 보낸 몸통 그대로라
-- 재시도가 같은 바이트를 보내고, 화면의 "발행본" 은 이 스냅샷에서 파생된다.
-- version·voice_version_id 는 제품 API 응답이다.
create table if not exists voice_publications (
  id               uuid primary key,                          -- 백오피스 API 채번. 제품 API 멱등 키(source.publication_id)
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

-- 목소리 디자인 세션. 지시문으로 Fish voice-design 을 불러 후보를 듣고, 고른 후보 오디오를 바로 클론해
-- baseline 으로 등록한다(app/services/voice_design.py). 후보 오디오는 S3 `voice-designs/<id>/…` 에 둔다.
-- 클론은 2단계로 기록한다 — Fish 모델을 만든 직후 provider_reference_id 를 먼저 적고, 원장 등록(baseline_id)은
-- 그다음이다. 원장 등록이 실패해도 재시도가 Fish 모델을 두 번 만들지 않는다.
-- 파이프라인 Stage 2 의 voice-design(런 state.json)과는 별개다.
create table if not exists voice_designs (
  id                    uuid primary key,                     -- 백오피스 API 채번
  voice_id              uuid references voices(id) on delete set null, -- 기존 Voice 의 새 baseline 용. 새 Voice 면 null
  instruction           text not null,
  language              text not null default 'ko',
  reference_text        text,                                 -- 후보가 읽는 문장이자 클론 전사(texts). 없으면 Fish 가 고른다
  seed                  int not null,
  status                text not null default 'open' check (status in ('open', 'cloned', 'discarded')),
  rounds                int not null default 0,               -- voice-design 호출 횟수(상한은 서비스가 강제)
  candidates            jsonb not null default '[]'::jsonb,   -- [{round,index,object_key,content_type,bytes,text,duration_ms}]
  selected              jsonb,                                -- {round,index} — 클론한 후보
  provider_reference_id text,                                 -- 클론 결과(1단계 기록)
  baseline_id           uuid,                                 -- 원장 등록 결과(2단계 기록)
  created_by            text,
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now()
);
create index if not exists voice_designs_voice_idx on voice_designs (voice_id, created_at desc);
create index if not exists voice_designs_status_idx on voice_designs (status, created_at desc);

-- 이행 절 — 2026-09-25 voices.language. 이 파일은 매번 통째로 실행되므로(db_apply) 여기 문장도 멱등이어야 한다.
-- 새 DB 는 위 create 가 이미 그 모양이라 아래는 no-op 이고, 기존 DB 는 컬럼을 얻는다.
-- 백필: 지금까지의 Voice 는 전부 한국어 대본으로 만들었다. 디자인 언어(voice_designs.language)와는 별개 필드다.
alter table voices add column if not exists language text not null default 'ko';
alter table voices alter column language drop default;
do $$ begin
  if not exists (select 1 from pg_constraint where conname = 'voices_language_check') then
    alter table voices add constraint voices_language_check
      check (language ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$');
  end if;
end $$;

-- 이행 절 — 2026-10-06 감정 축 wistful(아쉬움) 은퇴. 축은 여섯이고 아쉬움은 sad(슬픔)가 맡는다
-- (emotion_map.EMOTIONS, 제품은 voice-svc 마이그레이션 0015). 매번 실행되므로 멱등이다 — wistful 행이
-- 없으면 아래는 전부 no-op 이다.
-- 제품과 같은 규칙으로 합친다: wistful 정의의 labels·best_for 를 같은 Voice 의 sad 정의 뒤에 붙이고
-- (겹치는 것은 빼고 순서 유지), wistful 정의와 그 후보(voice_emotion_models, cascade)·draft 선택을 지운다.
-- 발행 이력(voice_publications.payload)은 보낸 몸통 그대로인 기록이라 건드리지 않는다.
update voice_emotions sad
   set labels = sad.labels || coalesce((
         select array_agg(item order by position)
           from unnest(wistful.labels) with ordinality as moved(item, position)
          where item <> all (sad.labels)
       ), '{}'),
       best_for = sad.best_for || coalesce((
         select array_agg(item order by position)
           from unnest(wistful.best_for) with ordinality as moved(item, position)
          where item <> all (sad.best_for)
       ), '{}'),
       updated_at = now()
  from voice_emotions wistful
 where wistful.voice_id = sad.voice_id
   and wistful.emotion = 'wistful'
   and sad.emotion = 'sad';
delete from voice_draft_emotions
 where voice_emotion_id in (select id from voice_emotions where emotion = 'wistful');
delete from voice_emotions where emotion = 'wistful';

-- 이행 절 — 2026-10-22 사람이 알아보는 말(제품 voice-svc 0017 과 짝). 매번 실행되므로 멱등이다.
-- voices.display_name·description: 우리 서비스가 부르는 이름·묘사(Voice 단위, 발행이 싣고 PATCH 가 제품에 바로 반영).
-- voice_baselines.provider_title·provider_description: 그 baseline Fish 모델이 Fish 에서 갖는 이름·묘사. 백필 없음 —
-- 비어 있는 행은 화면의 "Fish 에서 다시 읽기" 가 채운다.
alter table voices add column if not exists display_name text
  check (display_name is null or length(trim(display_name)) between 1 and 64);
alter table voices add column if not exists description text
  check (description is null or length(description) <= 1000);
alter table voice_baselines add column if not exists provider_title text
  check (provider_title is null or length(provider_title) <= 200);
alter table voice_baselines add column if not exists provider_description text
  check (provider_description is null or length(provider_description) <= 2000);
