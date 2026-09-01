create table if not exists voice_events (
  id text primary key,
  topic text not null check (topic in ('voice.status.changed','voice.deleted','voice.version.published')),
  voice_id uuid not null,
  payload jsonb not null,
  received_at timestamptz not null default now()
);

create index if not exists voice_events_voice_idx on voice_events (voice_id, received_at desc);
