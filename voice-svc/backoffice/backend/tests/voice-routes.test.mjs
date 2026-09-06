// Voice 제작 원장의 HTTP 면. 서버를 띄우지 않고 핸들러를 직접 부르며, 원장·발행·청취는 호출을
// 기록하는 스텁이다. 고정하는 것은 인증 게이트의 자리, 응답 껍데기, 상태코드, 청취 스트림.
// 계약: backoffice/backend/docs/contract/v1.md §Voice 제작 원장

import assert from "node:assert/strict";
import { Writable } from "node:stream";
import test from "node:test";

import { createAuth } from "../http/auth.mjs";
import { createCors, parseAllowedOrigins } from "../http/cors.mjs";
import { createHttpHandler } from "../http/v1/routes.mjs";

const TOKEN = "test-token-0123456789";
const VOICE_ID = "aaaaaaaa-1111-4111-8111-111111111111";
const BASELINE_ID = "bbbbbbbb-2222-4222-8222-222222222222";
const MODEL_ID = "cccccccc-3333-4333-8333-333333333333";
const PUBLICATION_ID = "dddddddd-4444-4444-8444-444444444444";

function stubs(overrides = {}) {
  const calls = [];
  const record = (name, value) => async (...args) => { calls.push([name, ...args]); return value; };
  const ledger = {
    createVoice: record("createVoice", { voice: { id: VOICE_ID, name: "v" }, baseline: { id: BASELINE_ID, version: 1 } }),
    listVoices: record("listVoices", [{ id: VOICE_ID }]),
    getVoice: record("getVoice", { id: VOICE_ID, baselines: [], emotions: [], emotion_models: [], draft: null, published: null, publications: [] }),
    getBaseline: record("getBaseline", { id: BASELINE_ID }),
    addBaseline: record("addBaseline", { id: BASELINE_ID, version: 2 }),
    upsertEmotion: record("upsertEmotion", { id: "e", emotion: "sad" }),
    registerCandidates: record("registerCandidates", [{ id: MODEL_ID, candidate_index: 0 }]),
    reviewModel: record("reviewModel", { id: MODEL_ID, review_status: "approved" }),
    updateModel: record("updateModel", { id: MODEL_ID, active: false }),
    saveDraft: record("saveDraft", { id: "draft", revision: 2 }),
    ...overrides.ledger,
  };
  const publisher = {
    publish: record("publish", { publication: { id: PUBLICATION_ID, version: 1 }, voice: { id: VOICE_ID } }),
    retry: record("retry", { publication: { id: PUBLICATION_ID, version: 1 }, voice: { id: VOICE_ID } }),
    retire: record("retire", { voice: { id: VOICE_ID, publication_status: "inactive" } }),
    ...overrides.publisher,
  };
  const audition = {
    enabled: true,
    speak: record("speak", {
      contentType: "audio/mpeg", headers: { "x-voice-id": VOICE_ID, "x-emotion-model-id": MODEL_ID },
      body: new ReadableStream({ start(controller) { controller.enqueue(new Uint8Array([1, 2, 3])); controller.close(); } }),
    }),
    ...overrides.audition,
  };
  const catalog = { engine: "stub", enqueueGenerationJob: record("enqueueGenerationJob", { job_id: "j", enqueued: true }) };
  return { calls, ledger, publisher, audition, catalog };
}

function handlerFor({ ledger, publisher, audition, catalog }, { token = TOKEN } = {}) {
  return createHttpHandler({
    auth: createAuth(token), cors: createCors(parseAllowedOrigins("http://localhost:5173")), catalog, ledger, publisher, audition,
  });
}

function fakeReq({ method = "GET", url, headers = {}, body = null }) {
  const chunks = body === null ? [] : [Buffer.from(JSON.stringify(body))];
  return { method, url, headers, async *[Symbol.asyncIterator]() { yield* chunks; } };
}

/** 진짜 Writable — audition 이 stream.pipeline 으로 흘리므로 흉내가 아니라 스트림이어야 끝난다. */
function fakeRes() {
  const chunks = [];
  const res = new Writable({ write(chunk, _encoding, done) { chunks.push(Buffer.from(chunk)); done(); } });
  res.status = null;
  res.headers = {};
  res.headersSent = false;
  res.setHeader = (key, value) => { res.headers[key.toLowerCase()] = value; };
  res.writeHead = (status, headers = {}) => { res.status = status; res.headersSent = true; Object.assign(res.headers, headers); return res; };
  Object.defineProperty(res, "raw", { get: () => Buffer.concat(chunks) });
  Object.defineProperty(res, "payload", { get: () => { try { return JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch { return null; } } });
  return res;
}

async function call(handler, options) {
  const res = fakeRes();
  const headers = options.anonymous ? (options.headers ?? {}) : { authorization: `Bearer ${TOKEN}`, ...options.headers };
  await handler(fakeReq({ ...options, headers }), res);
  return res;
}

test("Voice 원장 면은 통째로 토큰 뒤에 있다", async () => {
  const stub = stubs();
  const handler = handlerFor(stub);
  for (const options of [
    { url: "/api/v1/voices" },
    { method: "POST", url: "/api/v1/voices", body: { name: "v" } },
    { url: `/api/v1/voices/${VOICE_ID}` },
    { method: "POST", url: `/api/v1/voices/${VOICE_ID}/publish`, body: {} },
    { method: "POST", url: `/api/v1/voices/${VOICE_ID}/audition`, body: { text: "안녕" } },
    { method: "PATCH", url: `/api/v1/voice-emotion-models/${MODEL_ID}/review`, body: { review_status: "approved" } },
  ]) {
    const res = await call(handler, { ...options, anonymous: true });
    assert.equal(res.status, 401, `${options.method ?? "GET"} ${options.url}`);
  }
  assert.deepEqual(stub.calls, []);
});

test("POST /voices 는 201 로 voice+baseline 을 돌려주고 몸통을 그대로 원장에 넘긴다", async () => {
  const stub = stubs();
  const res = await call(handlerFor(stub), { method: "POST", url: "/api/v1/voices", body: { name: "narrator", baseline: { provider_reference_id: "ref" } } });
  assert.equal(res.status, 201);
  assert.equal(res.payload.voice.id, VOICE_ID);
  assert.deepEqual(stub.calls, [["createVoice", { name: "narrator", baseline: { provider_reference_id: "ref" } }]]);
});

test("목록·상세 — 없는 Voice 는 404", async () => {
  const stub = stubs({ ledger: { getVoice: async () => null } });
  const handler = handlerFor(stub);
  const listed = await call(handler, { url: "/api/v1/voices" });
  assert.equal(listed.status, 200);
  assert.deepEqual(listed.payload, { voices: [{ id: VOICE_ID }] });
  const missing = await call(handler, { url: `/api/v1/voices/${VOICE_ID}` });
  assert.equal(missing.status, 404);
});

test("제작 쓰기 셋 — baseline 201, 감정 upsert 200, 후보 bulk 200 { models }", async () => {
  const stub = stubs();
  const handler = handlerFor(stub);
  const baseline = await call(handler, { method: "POST", url: `/api/v1/voices/${VOICE_ID}/baselines`, body: { provider_reference_id: "ref2" } });
  assert.equal(baseline.status, 201);
  const emotion = await call(handler, { method: "PUT", url: `/api/v1/voices/${VOICE_ID}/emotions/sad`, body: { display_name: "슬픔" } });
  assert.equal(emotion.status, 200);
  const bulk = await call(handler, { method: "POST", url: `/api/v1/voices/${VOICE_ID}/emotion-models/bulk`, body: { baseline_id: BASELINE_ID, generation_job_id: "job-1", candidates: [] } });
  assert.equal(bulk.status, 200);
  assert.deepEqual(bulk.payload, { models: [{ id: MODEL_ID, candidate_index: 0 }] });
  assert.deepEqual(stub.calls.map((entry) => entry[0]), ["addBaseline", "upsertEmotion", "registerCandidates"]);
  assert.deepEqual(stub.calls[1].slice(1), [VOICE_ID, "sad", { display_name: "슬픔" }]);
});

test("검수·프루닝 PATCH 는 모델을 돌려주고 없는 모델은 404", async () => {
  const stub = stubs();
  const handler = handlerFor(stub);
  const review = await call(handler, { method: "PATCH", url: `/api/v1/voice-emotion-models/${MODEL_ID}/review`, body: { review_status: "approved" } });
  assert.equal(review.status, 200);
  assert.equal(review.payload.review_status, "approved");
  const prune = await call(handler, { method: "PATCH", url: `/api/v1/voice-emotion-models/${MODEL_ID}`, body: { active: false, reason: "상한 초과" } });
  assert.equal(prune.status, 200);
  assert.deepEqual(stub.calls[1], ["updateModel", MODEL_ID, { active: false, reason: "상한 초과" }]);
  const gone = await call(handlerFor(stubs({ ledger: { updateModel: async () => null } })), { method: "PATCH", url: `/api/v1/voice-emotion-models/${MODEL_ID}`, body: { active: true } });
  assert.equal(gone.status, 404);
});

test("원장이 status 를 실어 던지면 그 코드로 답한다 — draft 409, 검증 400", async () => {
  const conflict = new Error("draft revision conflict"); conflict.status = 409;
  const invalid = new Error("baseline_id must be a UUID"); invalid.status = 400;
  const handler = handlerFor(stubs({ ledger: { saveDraft: async () => { throw conflict; }, addBaseline: async () => { throw invalid; } } }));
  const draft = await call(handler, { method: "PUT", url: `/api/v1/voices/${VOICE_ID}/draft`, body: { baseline_id: BASELINE_ID, emotion_model_ids: [] } });
  assert.equal(draft.status, 409);
  const baseline = await call(handler, { method: "POST", url: `/api/v1/voices/${VOICE_ID}/baselines`, body: {} });
  assert.equal(baseline.status, 400);
});

test("publish·retry·retire 는 publisher 로 가고, 502 는 upstream_status·publication_id 를 싣는다", async () => {
  const stub = stubs();
  const handler = handlerFor(stub);
  const published = await call(handler, { method: "POST", url: `/api/v1/voices/${VOICE_ID}/publish`, body: { expected_revision: 2 } });
  assert.equal(published.status, 200);
  assert.equal(published.payload.publication.id, PUBLICATION_ID);
  const retried = await call(handler, { method: "POST", url: `/api/v1/voices/${VOICE_ID}/publications/${PUBLICATION_ID}/retry` });
  assert.equal(retried.status, 200);
  const retired = await call(handler, { method: "POST", url: `/api/v1/voices/${VOICE_ID}/retire` });
  assert.equal(retired.status, 200);
  assert.deepEqual(stub.calls.map((entry) => entry.slice(0, 2)), [["publish", VOICE_ID], ["retry", VOICE_ID], ["retire", VOICE_ID]]);

  const upstream = new Error("voice-svc 가 발행을 거절했습니다 (400)");
  Object.assign(upstream, { status: 502, upstream_status: 400, publication_id: PUBLICATION_ID, outcome: "failed" });
  const failed = await call(handlerFor(stubs({ publisher: { publish: async () => { throw upstream; } } })), { method: "POST", url: `/api/v1/voices/${VOICE_ID}/publish`, body: {} });
  assert.equal(failed.status, 502);
  assert.equal(failed.payload.message, upstream.message);
});

test("audition 은 오디오를 스트림으로 흘리고 귀속 헤더를 싣는다; 키가 없으면 503", async () => {
  const stub = stubs();
  const res = await call(handlerFor(stub), { method: "POST", url: `/api/v1/voices/${VOICE_ID}/audition`, body: { text: "안녕하세요", emotion_model_id: MODEL_ID } });
  assert.equal(res.status, 200);
  assert.equal(res.headers["content-type"], "audio/mpeg");
  assert.equal(res.headers["x-emotion-model-id"], MODEL_ID);
  assert.deepEqual([...res.raw], [1, 2, 3]);
  assert.deepEqual(stub.calls[0], ["speak", VOICE_ID, { text: "안녕하세요", emotion_model_id: MODEL_ID }]);

  const noKey = new Error("FISH_AUDIO_API_KEY 가 없어 후보를 들을 수 없습니다."); noKey.status = 503;
  const denied = await call(handlerFor(stubs({ audition: { speak: async () => { throw noKey; } } })), { method: "POST", url: `/api/v1/voices/${VOICE_ID}/audition`, body: { text: "x", baseline_id: BASELINE_ID } });
  assert.equal(denied.status, 503);
});

test("원장이 배선되지 않은 배포에서는 Voice 면이 501 이다 — 런 면은 그대로 산다", async () => {
  const stub = stubs();
  const handler = createHttpHandler({ auth: createAuth(TOKEN), cors: createCors(parseAllowedOrigins("http://localhost:5173")), catalog: stub.catalog });
  const res = await call(handler, { url: "/api/v1/voices" });
  assert.equal(res.status, 501);
});

test("잡 등록은 원장에 없는 voice_id/baseline_version_id 를 400 으로 막는다", async () => {
  const stub = stubs({ ledger: { getBaseline: async () => null } });
  const res = await call(handlerFor(stub), {
    method: "PUT", url: "/api/v1/generation-jobs/4f0c2b7a-9d31-4a55-8f10-2c6b0a1e77d3",
    body: { config_set: "set-a", voice_id: VOICE_ID, baseline_version_id: BASELINE_ID },
  });
  assert.equal(res.status, 400);
  assert.match(res.payload.error, /원장에 없습니다/);
  assert.equal(stub.calls.some((entry) => entry[0] === "enqueueGenerationJob"), false, "원장 대조에 실패하면 잡을 넣지 않는다");
});

test("preflight 는 PATCH 를 허용한다 — 검수·프루닝이 브라우저에서 온다", async () => {
  const res = await call(handlerFor(stubs()), { method: "OPTIONS", url: "/api/v1/voices", headers: { origin: "http://localhost:5173" }, anonymous: true });
  assert.equal(res.status, 204);
  assert.match(res.headers["access-control-allow-methods"], /PATCH/);
});
