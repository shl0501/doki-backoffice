// 백오피스 원장 seed 적재 — voice → baseline → 감정 정의 → 승인된 감정 모델 → 발행 기록.
// 각 행은 id 로 찾아 "있으면 검증, 없으면 삽입" 한다. 있는데 seed 와 다르면 덮어쓰지 않고 던진다 —
// 전부 한 트랜잭션이라 하나라도 충돌하면 아무것도 남지 않는다.
//
// 이 seed 가 만든 성우는 voice-svc 의 seed v3 가 만든 발행본과 같은 UUID 를 가진다. 그래서 voice-svc 쪽에
// 이미 있는 version 1 을 "이 원장이 발행한 것" 으로 기록하고(voice_publications, status published),
// 화면은 그 성우에 후보를 붙여 v2 를 발행할 수 있다.

import { isDeepStrictEqual } from "node:util";

import { transaction } from "./pg-catalog.mjs";
import { seedPublishPayload } from "../lib/voice-seed.mjs";

function conflict(message) {
  const error = new Error(`voice seed conflict: ${message}`);
  error.code = "voice_seed_conflict";
  return error;
}

function assertFields(row, expected, label) {
  for (const [field, value] of Object.entries(expected)) {
    if (!isDeepStrictEqual(row[field] ?? null, value ?? null)) {
      throw conflict(`${label}.${field}: DB=${JSON.stringify(row[field])}, seed=${JSON.stringify(value)}`);
    }
  }
}

/** id 로 한 행을 찾아 검증하고, 없으면 insert 를 실행한다. 만든 행이면 true. */
async function ensure(tx, { label, select, params, expected, insert }) {
  const { rows } = await tx(select, params);
  if (rows.length) { assertFields(rows[0], expected, label); return false; }
  await tx(insert.sql, insert.params);
  return true;
}

const json = (value) => (value == null ? null : JSON.stringify(value));

async function seedVoice(tx, { file, config }) {
  const label = (part) => `${file}:${part}`;
  const created = await ensure(tx, {
    label: label("voice"),
    select: "select id,name,publication_status,published_version,published_voice_version_id from voices where id=$1 or name=$2 for update",
    params: [config.voice_id, config.name],
    expected: { id: config.voice_id, name: config.name, published_version: config.publication.version, published_voice_version_id: config.publication.voice_version_id },
    insert: {
      sql: `insert into voices (id,name,publication_status,published_version,published_voice_version_id,published_at,provenance,created_by)
            values ($1,$2,'active',$3,$4,now(),$5,'seed')`,
      params: [config.voice_id, config.name, config.publication.version, config.publication.voice_version_id, json({ source: "seed-bundle", file })],
    },
  });

  await ensure(tx, {
    label: label("baseline"),
    select: "select id,voice_id,version,provider,provider_reference_id from voice_baselines where id=$1 or (voice_id=$2 and version=$3) for update",
    params: [config.baseline.id, config.voice_id, config.baseline.version],
    expected: { id: config.baseline.id, voice_id: config.voice_id, version: config.baseline.version, provider: config.baseline.provider ?? "fish", provider_reference_id: config.baseline.provider_reference_id },
    insert: {
      sql: `insert into voice_baselines (id,voice_id,version,provider,provider_reference_id,title,provenance,status,registered_by)
            values ($1,$2,$3,$4,$5,$6,$7,'validated','seed')`,
      params: [config.baseline.id, config.voice_id, config.baseline.version, config.baseline.provider ?? "fish", config.baseline.provider_reference_id, config.baseline.title ?? null, json({ source: "seed-bundle", file })],
    },
  });

  for (const entry of config.emotions) {
    await ensure(tx, {
      label: label(`${entry.emotion}:emotion`),
      select: "select id,voice_id,emotion,display_name,voice_description,labels,best_for,avoid_for,default_cues,prosody from voice_emotions where id=$1 or (voice_id=$2 and emotion=$3) for update",
      params: [entry.id, config.voice_id, entry.emotion],
      expected: {
        id: entry.id, voice_id: config.voice_id, emotion: entry.emotion, display_name: entry.display_name,
        voice_description: entry.voice_description, labels: entry.labels, best_for: entry.best_for,
        avoid_for: entry.avoid_for, default_cues: entry.default_cues, prosody: entry.prosody ?? null,
      },
      insert: {
        sql: `insert into voice_emotions (id,voice_id,emotion,display_name,voice_description,labels,best_for,avoid_for,default_cues,prosody)
              values ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)`,
        params: [entry.id, config.voice_id, entry.emotion, entry.display_name, entry.voice_description, entry.labels, entry.best_for, entry.avoid_for, entry.default_cues, json(entry.prosody ?? null)],
      },
    });
    await ensure(tx, {
      label: label(`${entry.emotion}:model`),
      select: "select id,voice_id,voice_emotion_id,baseline_id,version,provider,provider_reference_id,review_status,active from voice_emotion_models where id=$1 or (voice_emotion_id=$2 and version=$3) for update",
      params: [entry.model.id, entry.id, entry.model.version],
      expected: {
        id: entry.model.id, voice_id: config.voice_id, voice_emotion_id: entry.id, baseline_id: config.baseline.id,
        version: entry.model.version, provider: entry.model.provider ?? "fish", provider_reference_id: entry.model.provider_reference_id,
        review_status: "approved", active: true,
      },
      insert: {
        sql: `insert into voice_emotion_models
                (id,voice_id,voice_emotion_id,baseline_id,version,provider,provider_reference_id,title,review_status,reviewed_by,reviewed_at,active,provenance)
              values ($1,$2,$3,$4,$5,$6,$7,$8,'approved','seed',now(),true,$9)`,
        params: [entry.model.id, config.voice_id, entry.id, config.baseline.id, entry.model.version, entry.model.provider ?? "fish", entry.model.provider_reference_id, entry.model.title ?? null, json({ source: "seed-bundle", file, emotion: entry.emotion })],
      },
    });
  }

  await ensure(tx, {
    label: label("publication"),
    select: "select id,voice_id,baseline_id,status,version,voice_version_id from voice_publications where id=$1 or (voice_id=$2 and version=$3) for update",
    params: [config.publication.id, config.voice_id, config.publication.version],
    expected: {
      id: config.publication.id, voice_id: config.voice_id, baseline_id: config.baseline.id, status: "published",
      version: config.publication.version, voice_version_id: config.publication.voice_version_id,
    },
    insert: {
      sql: `insert into voice_publications (id,voice_id,draft_id,baseline_id,status,version,voice_version_id,payload,response,published_by,published_at)
            values ($1,$2,null,$3,'published',$4,$5,$6,$7,'seed',now())`,
      params: [config.publication.id, config.voice_id, config.baseline.id, config.publication.version, config.publication.voice_version_id,
        json(seedPublishPayload(config)), json({ source: "seed", note: "voice-svc seed v3 가 같은 UUID 로 만든 발행본" })],
    },
  });

  return { id: config.voice_id, name: config.name, version: config.publication.version, emotions: config.emotions.length, created };
}

/** 모든 seed 를 한 트랜잭션에서 적재한다. 하나라도 충돌하면 부분 적재 없이 전부 롤백한다. */
export function seedVoiceBundles(bundles, env = process.env) {
  return transaction(async (tx) => {
    const results = [];
    for (const bundle of bundles) results.push(await seedVoice(tx, bundle));
    return results;
  }, env);
}
