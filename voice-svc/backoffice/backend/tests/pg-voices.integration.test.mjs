import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { after, before, beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";

import { closePool } from "../store/pg-catalog.mjs";
import { createPgVoiceLedger } from "../store/pg-voices.mjs";
import { createVoicePublisher } from "../services/voice-publisher.mjs";

const { default: pg } = await import("pg");

const OPT_IN = "VOICE_LEDGER_TEST_DATABASE_URL";
const DATABASE_NAME = /^voice_ledger_test_[a-z0-9_]+$/;
const OWNER_NAME = /^voice_ledger_test_[a-z0-9_]+$/;

export function parsePgTestUrl(raw) {
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    throw new Error(`${OPT_IN} must be a valid PostgreSQL URL`);
  }
  if (!new Set(["postgres:", "postgresql:"]).has(parsed.protocol)) {
    throw new Error(`${OPT_IN} must use the postgres protocol`);
  }
  if (!new Set(["127.0.0.1", "localhost"]).has(parsed.hostname)) {
    throw new Error(`${OPT_IN} must target localhost`);
  }
  if (!parsed.port) throw new Error(`${OPT_IN} must use an explicit disposable port`);
  const database = decodeURIComponent(parsed.pathname.slice(1));
  const owner = decodeURIComponent(parsed.username);
  if (!DATABASE_NAME.test(database)) throw new Error(`${OPT_IN} database must match ${DATABASE_NAME}`);
  if (!OWNER_NAME.test(owner)) throw new Error(`${OPT_IN} owner must match ${OWNER_NAME}`);
  return { url: parsed.toString(), database, owner };
}

const rawDatabaseUrl = process.env[OPT_IN];
const pgTestConfig = rawDatabaseUrl ? parsePgTestUrl(rawDatabaseUrl) : null;
const pgTest = (name, fn) => test(name, { skip: pgTestConfig ? false : `${OPT_IN} is not set`, concurrency: false }, fn);
const env = pgTestConfig ? { DATABASE_URL: pgTestConfig.url } : null;
const ledger = pgTestConfig ? createPgVoiceLedger(env) : null;
let ownerClient;

const here = path.dirname(fileURLToPath(import.meta.url));
const schemaPath = path.resolve(here, "../database/schema/voice-ledger.sql");

before(async () => {
  if (!pgTestConfig) return;
  ownerClient = new pg.Client({ connectionString: pgTestConfig.url });
  await ownerClient.connect();
  const { rows: [identity] } = await ownerClient.query("select current_database() as database, current_user as owner");
  assert.deepEqual(identity, { database: pgTestConfig.database, owner: pgTestConfig.owner });
  await ownerClient.query(await readFile(schemaPath, "utf8"));
});

beforeEach(async () => {
  if (!ownerClient) return;
  const { rows: [identity] } = await ownerClient.query("select current_database() as database, current_user as owner");
  assert.deepEqual(identity, { database: pgTestConfig.database, owner: pgTestConfig.owner });
  await ownerClient.query("truncate table voices cascade");
});

after(async () => {
  await closePool();
  await ownerClient?.end();
});

test("PostgreSQL opt-in rejects malformed, remote, or non-disposable targets", () => {
  assert.throws(() => parsePgTestUrl("not-a-url"), /valid PostgreSQL URL/);
  assert.throws(() => parsePgTestUrl("postgres://voice_ledger_test_owner:pw@example.com:5432/voice_ledger_test_x"), /localhost/);
  assert.throws(() => parsePgTestUrl("postgres://voice_ledger_test_owner:pw@127.0.0.1:5432/production"), /database must match/);
  assert.throws(() => parsePgTestUrl("postgres://postgres:pw@127.0.0.1:5432/voice_ledger_test_x"), /owner must match/);
  assert.throws(() => parsePgTestUrl("postgres://voice_ledger_test_owner:pw@127.0.0.1/voice_ledger_test_x"), /explicit disposable port/);
});

async function makeVoice(name = "Ledger Test Voice") {
  return ledger.createVoice({
    name: `${name} ${randomUUID()}`.slice(0, 64),
    baseline: { provider: "fish", provider_reference_id: `baseline-${randomUUID()}` },
  });
}

function candidate(overrides = {}) {
  return {
    emotion: "happy",
    candidate_index: 0,
    provider: "fish",
    provider_reference_id: "candidate-audio-1",
    title: "candidate-title",
    gate: { passed: true, metrics: { similarity: 0.97, noise: 0.01 } },
    stress: { cases: ["long", "punctuation"], passed: true },
    acceptance: { score: 0.94, samples: [{ line: "hello", passed: true }] },
    provenance: { run_id: "run-1", final_gate: { passed: true, score: 0.97 } },
    ...overrides,
  };
}

async function registerApproved({ voiceId, baselineId, jobId = `job-${randomUUID()}`, value = candidate() }) {
  await ledger.upsertEmotion(voiceId, value.emotion, {
    display_name: "Happy",
    voice_description: "Bright, warm, and optimistic delivery",
    labels: ["bright"],
    best_for: ["celebration"],
    avoid_for: ["grief"],
    default_cues: ["smile"],
    prosody: { speed: 1.05 },
  });
  const [model] = await ledger.registerCandidates(voiceId, {
    baseline_id: baselineId,
    generation_job_id: jobId,
    candidates: [value],
  });
  return ledger.reviewModel(model.id, { review_status: "approved", reviewed_by: "integration-test" });
}

async function expectStatus(status, work) {
  await assert.rejects(work, (error) => {
    assert.equal(error.status, status);
    return true;
  });
}

async function readyPublication(name) {
  const { voice, baseline } = await makeVoice(name);
  const model = await registerApproved({ voiceId: voice.id, baselineId: baseline.id });
  const draft = await ledger.saveDraft(voice.id, {
    baseline_id: baseline.id,
    emotion_model_ids: [model.id],
    expected_revision: null,
  });
  return { voice, baseline, model, draft };
}

async function assertNoOpenTransaction() {
  const { rows: [row] } = await ownerClient.query(
    `select count(*)::int as count
       from pg_stat_activity
      where datname=current_database() and usename=current_user
        and pid<>pg_backend_pid() and xact_start is not null`,
  );
  assert.equal(row.count, 0, "remote call must not run while a PostgreSQL transaction is open");
}

pgTest("saveDraft enforces compare-and-swap when publication has closed the observed draft", async () => {
  const { voice, baseline } = await makeVoice("Draft CAS");
  const model = await registerApproved({ voiceId: voice.id, baselineId: baseline.id });
  const first = await ledger.saveDraft(voice.id, {
    baseline_id: baseline.id,
    emotion_model_ids: [model.id],
    expected_revision: null,
  });
  const matching = await ledger.saveDraft(voice.id, {
    baseline_id: baseline.id,
    emotion_model_ids: [model.id],
    expected_revision: first.revision,
  });
  assert.equal(matching.revision, first.revision + 1);

  await expectStatus(409, () => ledger.saveDraft(voice.id, {
    baseline_id: baseline.id,
    emotion_model_ids: [],
    expected_revision: first.revision,
  }));
  const stillOpen = await ledger.getVoice(voice.id);
  assert.equal(stillOpen.draft.revision, matching.revision);
  assert.deepEqual(stillOpen.draft.emotions.map((entry) => entry.emotion_model_id), [model.id]);

  const begun = await ledger.beginPublication(voice.id, { expected_revision: matching.revision, published_by: "integration-test" });
  await ledger.completePublication(begun.publication.id, { version: 1, voice_version_id: randomUUID(), publication_status: "active" });
  await expectStatus(409, () => ledger.saveDraft(voice.id, {
    baseline_id: baseline.id,
    emotion_model_ids: [model.id],
    expected_revision: matching.revision,
  }));
  const { rows: [openState] } = await ownerClient.query(
    `select
       (select count(*)::int from voice_drafts where voice_id=$1 and status='open') as drafts,
       (select count(*)::int from voice_draft_emotions de join voice_drafts d on d.id=de.draft_id
          where d.voice_id=$1 and d.status='open') as selections`,
    [voice.id],
  );
  assert.deepEqual(openState, { drafts: 0, selections: 0 });

  const unconditional = await ledger.saveDraft(voice.id, {
    baseline_id: baseline.id,
    emotion_model_ids: [model.id],
    expected_revision: null,
  });
  assert.equal(unconditional.revision, 1);
});

pgTest("candidate registration treats an equal replay as immutable and rejects changed replay content", async () => {
  const { voice, baseline } = await makeVoice("Candidate Replay");
  const alternate = await ledger.addBaseline(voice.id, { provider_reference_id: "baseline-two" });
  const jobId = `job-${randomUUID()}`;
  const originalInput = candidate();
  const approved = await registerApproved({ voiceId: voice.id, baselineId: baseline.id, jobId, value: originalInput });
  const original = (await ledger.getVoice(voice.id)).emotion_models.find((model) => model.id === approved.id);

  const [equalReplay] = await ledger.registerCandidates(voice.id, {
    baseline_id: baseline.id,
    generation_job_id: jobId,
    candidates: [candidate({
      gate: { metrics: { noise: 0.01, similarity: 0.97 }, passed: true },
      stress: { passed: true, cases: ["long", "punctuation"] },
      acceptance: { samples: [{ passed: true, line: "hello" }], score: 0.94 },
      provenance: { final_gate: { score: 0.97, passed: true }, run_id: "run-1" },
    })],
  });
  assert.equal(equalReplay.id, original.id);
  assert.equal(equalReplay.review_status, "approved");
  assert.equal(equalReplay.reviewed_by, "integration-test");
  assert.deepEqual(equalReplay.created_at, original.created_at);
  assert.deepEqual(equalReplay.reviewed_at, original.reviewed_at);

  const conflictingReplays = [
    ["provider", { provider: "another-provider" }],
    ["audio", { provider_reference_id: "candidate-audio-2" }],
    ["baseline", {}, alternate.id],
    ["title", { title: "changed-title" }],
    ["gate evidence", { gate: { passed: false } }],
    ["stress evidence", { stress: { passed: false } }],
    ["acceptance evidence", { acceptance: { score: 0.1 } }],
    ["provenance evidence", { provenance: { run_id: "another-run" } }],
  ];
  for (const [label, change, replayBaseline = baseline.id] of conflictingReplays) {
    await expectStatus(409, () => ledger.registerCandidates(voice.id, {
      baseline_id: replayBaseline,
      generation_job_id: jobId,
      candidates: [candidate(change)],
    }), label);
  }

  const unchanged = (await ledger.getVoice(voice.id)).emotion_models.find((model) => model.id === approved.id);
  assert.equal(unchanged.id, original.id);
  assert.equal(unchanged.review_status, "approved");
  assert.equal(unchanged.provider_reference_id, original.provider_reference_id);
  assert.deepEqual(unchanged.gate, original.gate);
  assert.deepEqual(unchanged.stress, original.stress);
  assert.deepEqual(unchanged.acceptance, original.acceptance);
  assert.deepEqual(unchanged.provenance, original.provenance);
  assert.deepEqual(unchanged.created_at, original.created_at);
  assert.deepEqual(unchanged.reviewed_at, original.reviewed_at);

  const [newIdentity] = await ledger.registerCandidates(voice.id, {
    baseline_id: baseline.id,
    generation_job_id: jobId,
    candidates: [candidate({ candidate_index: 1, provider_reference_id: "candidate-audio-2" })],
  });
  assert.notEqual(newIdentity.id, original.id);
  assert.equal(newIdentity.version, original.version + 1);
  assert.equal(newIdentity.review_status, "pending");
  assert.equal(newIdentity.reviewed_at, null);
});

pgTest("candidate bulk conflicts roll back earlier inserts and preserve approved content", async () => {
  const { voice, baseline } = await makeVoice("Candidate Rollback");
  const jobId = `job-${randomUUID()}`;
  const approved = await registerApproved({ voiceId: voice.id, baselineId: baseline.id, jobId });

  await expectStatus(409, () => ledger.registerCandidates(voice.id, {
    baseline_id: baseline.id,
    generation_job_id: jobId,
    candidates: [
      candidate({ emotion: "calm", candidate_index: 1, provider_reference_id: "calm-audio" }),
      candidate({ provider_reference_id: "conflicting-audio" }),
    ],
  }));

  const detail = await ledger.getVoice(voice.id);
  assert.equal(detail.emotion_models.length, 1);
  assert.equal(detail.emotion_models[0].id, approved.id);
  assert.equal(detail.emotion_models[0].review_status, "approved");
  assert.equal(detail.emotion_models[0].provider_reference_id, "candidate-audio-1");
  assert.equal(detail.emotions.some((emotion) => emotion.emotion === "calm"), false);
});

pgTest("same-voice and same-baseline invariants reject mixing without partial draft changes", async () => {
  const one = await makeVoice("Invariant One");
  const two = await makeVoice("Invariant Two");
  const secondBaseline = await ledger.addBaseline(one.voice.id, { provider_reference_id: "one-baseline-two" });
  const modelOne = await registerApproved({ voiceId: one.voice.id, baselineId: one.baseline.id });
  const modelOtherBaseline = await registerApproved({
    voiceId: one.voice.id,
    baselineId: secondBaseline.id,
    value: candidate({ emotion: "calm", provider_reference_id: "calm-other-baseline" }),
  });

  await expectStatus(400, () => ledger.registerCandidates(one.voice.id, {
    baseline_id: two.baseline.id,
    generation_job_id: `job-${randomUUID()}`,
    candidates: [candidate()],
  }));

  const draft = await ledger.saveDraft(one.voice.id, {
    baseline_id: one.baseline.id,
    emotion_model_ids: [modelOne.id],
    expected_revision: null,
  });
  await expectStatus(400, () => ledger.saveDraft(one.voice.id, {
    baseline_id: one.baseline.id,
    emotion_model_ids: [modelOtherBaseline.id],
    expected_revision: draft.revision,
  }));
  const unchanged = await ledger.getVoice(one.voice.id);
  assert.equal(unchanged.draft.revision, draft.revision);
  assert.deepEqual(unchanged.draft.emotions.map((entry) => entry.emotion_model_id), [modelOne.id]);

  await ownerClient.query("begin");
  try {
    const { rows: [foreignDraft] } = await ownerClient.query(
      "insert into voice_drafts (voice_id,baseline_id) values ($1,$2) returning id",
      [two.voice.id, two.baseline.id],
    );
    await assert.rejects(
      ownerClient.query(
        `insert into voice_draft_emotions
           (voice_id,baseline_id,draft_id,voice_emotion_id,emotion_model_id)
         values ($1,$2,$3,$4,$5)`,
        [two.voice.id, two.baseline.id, foreignDraft.id, modelOne.voice_emotion_id, modelOne.id],
      ),
      (error) => error.code === "23503",
    );
  } finally {
    await ownerClient.query("rollback");
  }
});

pgTest("publication begin, retry, fail, and complete transitions preserve retry payloads", async () => {
  const { voice, baseline } = await makeVoice("Publication State");
  const model = await registerApproved({ voiceId: voice.id, baselineId: baseline.id });
  const draft = await ledger.saveDraft(voice.id, {
    baseline_id: baseline.id,
    emotion_model_ids: [model.id],
    expected_revision: null,
  });

  const first = await ledger.beginPublication(voice.id, { expected_revision: draft.revision, published_by: "publisher" });
  assert.equal(first.publication.status, "pending");
  assert.equal(first.publication.attempts, 0);
  const immutablePayload = structuredClone(first.payload);

  const retry = await ledger.retryablePublication(first.publication.id, { error: "temporary upstream outage" });
  assert.equal(retry.status, "pending");
  assert.equal(retry.attempts, 1);
  assert.equal(retry.last_error, "temporary upstream outage");
  assert.deepEqual(retry.payload, immutablePayload);
  assert.deepEqual((await ledger.getPublication(voice.id, first.publication.id)).payload, immutablePayload);

  const failed = await ledger.failPublication(first.publication.id, { error: "upstream rejected payload", response: { status: 422 } });
  assert.equal(failed.status, "failed");
  assert.equal(failed.attempts, 2);
  assert.deepEqual(failed.payload, immutablePayload);
  assert.equal((await ledger.getVoice(voice.id)).draft.status, "open");

  const second = await ledger.beginPublication(voice.id, { expected_revision: draft.revision, published_by: "publisher" });
  assert.notEqual(second.publication.id, first.publication.id);
  const completed = await ledger.completePublication(second.publication.id, { version: 7, voice_version_id: randomUUID(), publication_status: "active" });
  assert.equal(completed.publication.status, "published");
  assert.equal(completed.voice.publication_status, "active");
  assert.equal(completed.voice.published_version, 7);
  assert.equal((await ledger.getVoice(voice.id)).draft, null);
});

pgTest("a pending publication freezes its draft until completion", async () => {
  const { voice, baseline } = await makeVoice("Pending Draft Freeze");
  const model = await registerApproved({ voiceId: voice.id, baselineId: baseline.id });
  const draft = await ledger.saveDraft(voice.id, {
    baseline_id: baseline.id,
    emotion_model_ids: [model.id],
    expected_revision: null,
  });
  const begun = await ledger.beginPublication(voice.id, { expected_revision: draft.revision });
  const payload = structuredClone(begun.payload);

  await expectStatus(409, () => ledger.saveDraft(voice.id, {
    baseline_id: baseline.id,
    emotion_model_ids: [],
    expected_revision: draft.revision,
  }));
  const whilePending = await ledger.getVoice(voice.id);
  assert.equal(whilePending.draft.revision, draft.revision);
  assert.deepEqual(whilePending.draft.emotions.map((entry) => entry.emotion_model_id), [model.id]);
  assert.deepEqual((await ledger.getPublication(voice.id, begun.publication.id)).payload, payload);

  const completed = await ledger.completePublication(begun.publication.id, { version: 1, voice_version_id: randomUUID(), publication_status: "active" });
  assert.equal(completed.publication.status, "published");
});

pgTest("delayed failure updates cannot mutate published, failed, or retired publications", async () => {
  const publishedVoice = await makeVoice("Terminal Published");
  const publishedModel = await registerApproved({ voiceId: publishedVoice.voice.id, baselineId: publishedVoice.baseline.id });
  const publishedDraft = await ledger.saveDraft(publishedVoice.voice.id, {
    baseline_id: publishedVoice.baseline.id,
    emotion_model_ids: [publishedModel.id],
    expected_revision: null,
  });
  const publishedBegin = await ledger.beginPublication(publishedVoice.voice.id, { expected_revision: publishedDraft.revision });
  await ledger.completePublication(publishedBegin.publication.id, { version: 1, voice_version_id: randomUUID(), publication_status: "active" });
  await expectStatus(409, () => ledger.failPublication(publishedBegin.publication.id, { error: "delayed 4xx" }));
  await expectStatus(409, () => ledger.retryablePublication(publishedBegin.publication.id, { error: "delayed timeout" }));
  let terminal = await ledger.getPublication(publishedVoice.voice.id, publishedBegin.publication.id);
  assert.equal(terminal.status, "published");
  assert.equal(terminal.attempts, 0);
  assert.equal(terminal.last_error, null);

  await ledger.markRetired(publishedVoice.voice.id);
  await expectStatus(409, () => ledger.failPublication(publishedBegin.publication.id, { error: "delayed after retire" }));
  await expectStatus(409, () => ledger.retryablePublication(publishedBegin.publication.id, { error: "delayed after retire" }));
  terminal = await ledger.getPublication(publishedVoice.voice.id, publishedBegin.publication.id);
  assert.equal(terminal.status, "retired");
  assert.equal(terminal.attempts, 0);
  assert.equal(terminal.last_error, null);

  const failedVoice = await makeVoice("Terminal Failed");
  const failedModel = await registerApproved({ voiceId: failedVoice.voice.id, baselineId: failedVoice.baseline.id });
  const failedDraft = await ledger.saveDraft(failedVoice.voice.id, {
    baseline_id: failedVoice.baseline.id,
    emotion_model_ids: [failedModel.id],
    expected_revision: null,
  });
  const failedBegin = await ledger.beginPublication(failedVoice.voice.id, { expected_revision: failedDraft.revision });
  await ledger.failPublication(failedBegin.publication.id, { error: "initial rejection" });
  await expectStatus(409, () => ledger.failPublication(failedBegin.publication.id, { error: "delayed rejection" }));
  await expectStatus(409, () => ledger.retryablePublication(failedBegin.publication.id, { error: "delayed retry" }));
  terminal = await ledger.getPublication(failedVoice.voice.id, failedBegin.publication.id);
  assert.equal(terminal.status, "failed");
  assert.equal(terminal.attempts, 1);
  assert.equal(terminal.last_error, "initial rejection");
});

pgTest("same-voice retire fails before its remote side effect while publish completion is in flight", async () => {
  const prepared = await readyPublication("Publish Retire Race");
  const first = await ledger.beginPublication(prepared.voice.id, { expected_revision: prepared.draft.revision });
  const firstVersionId = randomUUID();
  await ledger.completePublication(first.publication.id, {
    version: 1,
    voice_version_id: firstVersionId,
    publication_status: "active",
  });
  const nextDraft = await ledger.saveDraft(prepared.voice.id, {
    baseline_id: prepared.baseline.id,
    emotion_model_ids: [prepared.model.id],
    expected_revision: null,
  });

  let releasePublish;
  let remotePublished;
  const publishReachedRemote = new Promise((resolve) => { remotePublished = resolve; });
  const publishMayComplete = new Promise((resolve) => { releasePublish = resolve; });
  const remote = {
    publication_status: "active",
    versions: [{ id: firstVersionId, version: 1, source: { publication_id: first.publication.id } }],
    retireCalls: 0,
  };
  const voiceSvc = {
    async publish(_voiceId, payload) {
      await assertNoOpenTransaction();
      const version = { id: randomUUID(), version: 2, source: payload.source };
      remote.versions.unshift(version);
      remote.publication_status = "active";
      remotePublished();
      await publishMayComplete;
      return { voice_version_id: version.id, version: version.version, publication_status: "active" };
    },
    async retire() {
      await assertNoOpenTransaction();
      remote.retireCalls += 1;
      remote.publication_status = "inactive";
      return { publication_status: "inactive" };
    },
  };
  const publishing = createVoicePublisher({ ledger: createPgVoiceLedger(env), voiceSvc })
    .publish(prepared.voice.id, { expected_revision: nextDraft.revision });
  await publishReachedRemote;
  try {
    await expectStatus(409, () => createVoicePublisher({ ledger: createPgVoiceLedger(env), voiceSvc }).retire(prepared.voice.id));
    assert.equal(remote.retireCalls, 0, "contending retire must not reach the remote service");
  } finally {
    releasePublish();
    await publishing;
  }
  assert.equal(remote.publication_status, "active");
  assert.equal((await ledger.getVoice(prepared.voice.id)).publication_status, "active");

  await createVoicePublisher({ ledger: createPgVoiceLedger(env), voiceSvc }).retire(prepared.voice.id);
  assert.equal(remote.retireCalls, 1);
  assert.equal(remote.publication_status, "inactive");
  assert.equal((await ledger.getVoice(prepared.voice.id)).publication_status, "inactive");
});

pgTest("fresh instances block retire on crash-left pending, recover it, then retire coherently", async () => {
  const prepared = await readyPublication("Crash Retry Retire");
  const pending = await ledger.beginPublication(prepared.voice.id, { expected_revision: prepared.draft.revision });
  const remoteVersion = { id: randomUUID(), version: 1, source: pending.payload.source };
  const remote = { publication_status: "active", versions: [remoteVersion], publishCalls: 0, retireCalls: 0 };
  const voiceSvc = {
    async published() {
      await assertNoOpenTransaction();
      return remote;
    },
    async publish() {
      await assertNoOpenTransaction();
      remote.publishCalls += 1;
      throw new Error("matching remote version should be recovered without republish");
    },
    async retire() {
      await assertNoOpenTransaction();
      remote.retireCalls += 1;
      remote.publication_status = "inactive";
      return { publication_status: "inactive" };
    },
  };

  await expectStatus(409, () => createVoicePublisher({ ledger: createPgVoiceLedger(env), voiceSvc }).retire(prepared.voice.id));
  assert.equal(remote.retireCalls, 0, "unresolved durable pending state must block remote retire");

  const recovered = await createVoicePublisher({ ledger: createPgVoiceLedger(env), voiceSvc })
    .retry(prepared.voice.id, pending.publication.id);
  assert.equal(recovered.voice.publication_status, "active");
  assert.equal(remote.publishCalls, 0);

  await createVoicePublisher({ ledger: createPgVoiceLedger(env), voiceSvc }).retire(prepared.voice.id);
  const finalLocal = await ledger.getVoice(prepared.voice.id);
  assert.equal(remote.publication_status, "inactive");
  assert.equal(finalLocal.publication_status, "inactive");
  assert.equal(finalLocal.publications[0].status, "retired");
});

pgTest("retry reconciles a matching remotely inactive publication without reactivating it", async () => {
  const prepared = await readyPublication("Inactive Recovery");
  const pending = await ledger.beginPublication(prepared.voice.id, { expected_revision: prepared.draft.revision });
  const version = { id: randomUUID(), version: 1, source: pending.payload.source };
  let publishCalls = 0;
  const recovered = await createVoicePublisher({
    ledger: createPgVoiceLedger(env),
    voiceSvc: {
      published: async () => ({ publication_status: "inactive", versions: [version] }),
      publish: async () => { publishCalls += 1; throw new Error("must not republish"); },
    },
  }).retry(prepared.voice.id, pending.publication.id);

  assert.equal(publishCalls, 0);
  assert.equal(recovered.voice.publication_status, "inactive");
  const local = await ledger.getVoice(prepared.voice.id);
  assert.equal(local.publication_status, "inactive");
  assert.equal(local.publications[0].status, "retired");
  assert.equal(local.draft, null);
});

pgTest("retry fails closed on an unknown remote publication status", async () => {
  const prepared = await readyPublication("Unknown Recovery");
  const pending = await ledger.beginPublication(prepared.voice.id, { expected_revision: prepared.draft.revision });
  let publishCalls = 0;
  await expectStatus(502, () => createVoicePublisher({
    ledger: createPgVoiceLedger(env),
    voiceSvc: {
      published: async () => ({ publication_status: "paused", versions: [] }),
      publish: async () => {
        publishCalls += 1;
        return { voice_version_id: randomUUID(), version: 1, publication_status: "active" };
      },
    },
  }).retry(prepared.voice.id, pending.publication.id));

  assert.equal(publishCalls, 0);
  const local = await ledger.getVoice(prepared.voice.id);
  assert.equal(local.publication_status, "created");
  assert.equal(local.publications[0].status, "pending");
  assert.equal(local.draft.revision, prepared.draft.revision);
});

pgTest("different voices can publish concurrently with a two-connection pool", async () => {
  const one = await readyPublication("Concurrent Voice One");
  const two = await readyPublication("Concurrent Voice Two");
  let remoteCount = 0;
  let releaseBoth;
  const bothReachedRemote = new Promise((resolve) => { releaseBoth = resolve; });
  const voiceSvc = {
    async publish() {
      await assertNoOpenTransaction();
      remoteCount += 1;
      if (remoteCount === 2) releaseBoth();
      await bothReachedRemote;
      return { voice_version_id: randomUUID(), version: 1, publication_status: "active" };
    },
  };
  let timeout;
  try {
    await Promise.race([
      Promise.all([
        createVoicePublisher({ ledger: createPgVoiceLedger(env), voiceSvc })
          .publish(one.voice.id, { expected_revision: one.draft.revision }),
        createVoicePublisher({ ledger: createPgVoiceLedger(env), voiceSvc })
          .publish(two.voice.id, { expected_revision: two.draft.revision }),
      ]),
      new Promise((_, reject) => { timeout = setTimeout(() => reject(new Error("pool starvation")), 2_000); }),
    ]);
  } finally {
    clearTimeout(timeout);
  }
  assert.equal(remoteCount, 2);
  assert.equal((await ledger.getVoice(one.voice.id)).publication_status, "active");
  assert.equal((await ledger.getVoice(two.voice.id)).publication_status, "active");
});

pgTest("a failed remote send releases same-voice coordination for a fresh retry", async () => {
  const prepared = await readyPublication("Release After Error");
  const unavailable = Object.assign(new Error("temporarily unavailable"), { upstream_status: 503 });
  await expectStatus(502, () => createVoicePublisher({
    ledger: createPgVoiceLedger(env),
    voiceSvc: {
      async publish() {
        await assertNoOpenTransaction();
        throw unavailable;
      },
    },
  }).publish(prepared.voice.id, { expected_revision: prepared.draft.revision }));
  const pending = (await ledger.getVoice(prepared.voice.id)).publications[0];
  assert.equal(pending.status, "pending");

  const recovered = await createVoicePublisher({
    ledger: createPgVoiceLedger(env),
    voiceSvc: {
      published: async () => { throw Object.assign(new Error("not found"), { upstream_status: 404 }); },
      async publish() {
        await assertNoOpenTransaction();
        return { voice_version_id: randomUUID(), version: 1, publication_status: "active" };
      },
    },
  }).retry(prepared.voice.id, pending.id);
  assert.equal(recovered.voice.publication_status, "active");
});

pgTest("losing the advisory-lock session after remote success leaves pending for fresh recovery", async () => {
  const prepared = await readyPublication("Lost Lock Recovery");
  let remoteStarted;
  let releaseRemote;
  const reachedRemote = new Promise((resolve) => { remoteStarted = resolve; });
  const mayReturn = new Promise((resolve) => { releaseRemote = resolve; });
  const remote = { publication_status: "active", versions: [] };
  const voiceSvc = {
    async publish(_voiceId, payload) {
      await assertNoOpenTransaction();
      const version = { id: randomUUID(), version: 1, source: payload.source };
      remote.versions.push(version);
      remoteStarted();
      await mayReturn;
      return { voice_version_id: version.id, version: 1, publication_status: "active" };
    },
    published: async () => remote,
  };
  const publishing = createVoicePublisher({ ledger: createPgVoiceLedger(env), voiceSvc })
    .publish(prepared.voice.id, { expected_revision: prepared.draft.revision });
  await reachedRemote;
  const { rows: locks } = await ownerClient.query(
    `select l.pid
       from pg_locks l
       join pg_stat_activity a on a.pid=l.pid
      where l.locktype='advisory' and l.granted and a.datname=current_database()
        and l.pid<>pg_backend_pid()`,
  );
  assert.equal(locks.length, 1, "one publication advisory lock must be held during the remote call");
  const { rows: [terminated] } = await ownerClient.query("select pg_terminate_backend($1) as terminated", [locks[0].pid]);
  assert.equal(terminated.terminated, true);
  releaseRemote();
  await assert.rejects(publishing, /terminating connection|Connection terminated|not queryable/i);

  const pending = (await ledger.getVoice(prepared.voice.id)).publications[0];
  assert.equal(pending.status, "pending");
  const recovered = await createVoicePublisher({ ledger: createPgVoiceLedger(env), voiceSvc })
    .retry(prepared.voice.id, pending.id);
  assert.equal(recovered.voice.publication_status, "active");
});
