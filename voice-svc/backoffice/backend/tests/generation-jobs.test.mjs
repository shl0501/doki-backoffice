// 생성 잡 메일함의 HTTP 면. 서버를 띄우지 않고 핸들러를 직접 부르며,
// 카탈로그는 호출을 기록하는 스텁이다.
// 고정하는 것은 응답 껍데기, 인증 게이트의 자리, 취소가 러너에 닿는 경로다.
// 계약: backoffice/backend/docs/contract/v1.md

import assert from "node:assert/strict";
import test from "node:test";

import { createAuth } from "../http/auth.mjs";
import { createCors, parseAllowedOrigins } from "../http/cors.mjs";
import { createHttpHandler } from "../http/v1/routes.mjs";

const TOKEN = "test-token-0123456789";
const JOB_ID = "4f0c2b7a-9d31-4a55-8f10-2c6b0a1e77d3";
const VOICE_ID = "aaaaaaaa-1111-4111-8111-111111111111";
const BASELINE_VERSION_ID = "bbbbbbbb-2222-4222-8222-222222222222";

/** 잡 카탈로그 스텁 — 무엇이 어떤 인자로 불렸는지만 기록한다. */
function stubCatalog(overrides = {}) {
  const calls = [];
  const record = (name, value) => (...args) => { calls.push([name, ...args]); return value; };
  const catalog = {
    engine: "stub",
    enqueueGenerationJob: record("enqueueGenerationJob", { job_id: JOB_ID, enqueued: true }),
    listGenerationJobs: record("listGenerationJobs", { jobs: [{ id: JOB_ID, status: "queued" }], runners: [] }),
    getGenerationJob: record("getGenerationJob", { id: JOB_ID, status: "running", snapshot: { log_tail: "…" } }),
    claimGenerationJob: record("claimGenerationJob", { id: JOB_ID, status: "running" }),
    saveGenerationJobState: record("saveGenerationJobState", { cancel_requested: false }),
    saveGenerationJobAsset: record("saveGenerationJobAsset", { object_key: `generation-jobs/${JOB_ID}/cand-0.wav`, bytes: 4 }),
    cancelGenerationJob: record("cancelGenerationJob", { cancelled: true, status: "cancelled" }),
    ...overrides,
  };
  return { catalog, calls };
}

function handlerFor(catalog, { token = TOKEN } = {}) {
  return createHttpHandler({
    auth: createAuth(token),
    cors: createCors(parseAllowedOrigins("http://localhost:5173")),
    catalog,
  });
}

function fakeReq({ method = "GET", url, headers = {}, body = null }) {
  const chunks = body === null ? [] : [Buffer.from(JSON.stringify(body))];
  return { method, url, headers, async *[Symbol.asyncIterator]() { yield* chunks; } };
}

function fakeRes() {
  const res = {
    status: null, headers: {}, payload: null, raw: null,
    setHeader(key, value) { res.headers[key.toLowerCase()] = value; },
    writeHead(status) { res.status = status; return res; },
    end(body) {
      res.raw = body ?? null;
      try { res.payload = body ? JSON.parse(body) : null; } catch { res.payload = null; }
    },
  };
  return res;
}

async function call(handler, options) {
  const res = fakeRes();
  const headers = options.anonymous ? (options.headers ?? {}) : { authorization: `Bearer ${TOKEN}`, ...options.headers };
  await handler(fakeReq({ ...options, headers }), res);
  return res;
}

// ── 인증 게이트 ─────────────────────────────────────────────────────────────

// 잡 면은 전부 인증 게이트 아래에 있다.
test("생성 잡 면은 통째로 토큰 뒤에 있다", async () => {
  const { catalog, calls } = stubCatalog();
  const handler = handlerFor(catalog);
  for (const options of [
    { url: "/api/v1/generation-jobs" },
    { url: `/api/v1/generation-jobs/${JOB_ID}` },
    { method: "PUT", url: `/api/v1/generation-jobs/${JOB_ID}`, body: { config_set: "set-a" } },
    { method: "POST", url: "/api/v1/generation-jobs/claim", body: { runner_id: "runner-1" } },
    { method: "PUT", url: `/api/v1/generation-jobs/${JOB_ID}/state`, body: { status: "running" } },
    { method: "PUT", url: `/api/v1/generation-jobs/${JOB_ID}/assets/cand-0.wav` },
    { method: "POST", url: `/api/v1/generation-jobs/${JOB_ID}/cancel` },
  ]) {
    const res = await call(handler, { ...options, anonymous: true });
    assert.equal(res.status, 401, `${options.method ?? "GET"} ${options.url}은 토큰이 필요하다`);
  }
  assert.deepEqual(calls, [], "카탈로그에 닿지 않는다");
});

// ── enqueue ────────────────────────────────────────────────────────────────

test("PUT /generation-jobs/:id는 config_set이 없으면 막는다", async () => {
  const { catalog, calls } = stubCatalog();
  const handler = handlerFor(catalog);
  for (const body of [{}, { flags: { resume: "20260819-101010" } }, { config_set: "" }]) {
    const res = await call(handler, { method: "PUT", url: `/api/v1/generation-jobs/${JOB_ID}`, body });
    assert.equal(res.status, 400, `${JSON.stringify(body)}는 막힌다`);
    assert.deepEqual(res.payload, { error: "config_set이 필요합니다." });
  }
  assert.deepEqual(calls, [], "본문이 모자라면 카탈로그를 부르지 않는다");
});

// :id는 클라이언트가 만든 UUID다.
test("같은 id로 두 번 넣어도 화면은 같은 200을 받는다", async () => {
  const replies = [{ job_id: JOB_ID, enqueued: true }, { job_id: JOB_ID, enqueued: false }];
  const { catalog, calls } = stubCatalog({
    enqueueGenerationJob: (...args) => { calls.push(["enqueueGenerationJob", ...args]); return replies.shift(); },
  });
  const handler = handlerFor(catalog);
  const body = {
    config_set: "set-a", voice_id: VOICE_ID, baseline_version_id: BASELINE_VERSION_ID,
    flags: { resume: null, auto_select: true },
  };

  const first = await call(handler, { method: "PUT", url: `/api/v1/generation-jobs/${JOB_ID}`, body });
  const second = await call(handler, { method: "PUT", url: `/api/v1/generation-jobs/${JOB_ID}`, body });
  assert.equal(first.status, 200);
  assert.equal(second.status, 200);
  assert.deepEqual(first.payload, { job_id: JOB_ID, enqueued: true });
  assert.deepEqual(second.payload, { job_id: JOB_ID, enqueued: false }, "두 번째는 넣지 않았다고 말한다");
  assert.deepEqual(calls, [
    ["enqueueGenerationJob", JOB_ID, { config_set: "set-a", voice_id: VOICE_ID, baseline_version_id: BASELINE_VERSION_ID, flags: body.flags, review: null }],
    ["enqueueGenerationJob", JOB_ID, { config_set: "set-a", voice_id: VOICE_ID, baseline_version_id: BASELINE_VERSION_ID, flags: body.flags, review: null }],
  ], "flags는 손대지 않고 그대로 넘어간다");
});

// review(클립 검토 결정)도 새 flags 키도 라우터가 해석하지 않는다.
test("review와 새 flags 키는 해석 없이 카탈로그로 지나간다", async () => {
  const { catalog, calls } = stubCatalog();
  const handler = handlerFor(catalog);
  const body = {
    config_set: "anyvoice",
    voice_id: VOICE_ID,
    baseline_version_id: BASELINE_VERSION_ID,
    flags: { resume: "20260820-101010" },
    review: { decisions: { sad: { approved: ["sad-s0-a0"], rejected: ["sad-s1-a0"], resample: 2 } } },
  };
  const res = await call(handler, { method: "PUT", url: `/api/v1/generation-jobs/${JOB_ID}`, body });
  assert.equal(res.status, 200);
  assert.deepEqual(calls, [
    ["enqueueGenerationJob", JOB_ID, { config_set: "anyvoice", voice_id: VOICE_ID, baseline_version_id: BASELINE_VERSION_ID, flags: body.flags, review: body.review }],
  ]);
});

// 카탈로그가 status를 실어 던지면 라우터가 그 코드로 답한다.
test("중복 재개는 409로 떨어진다", async () => {
  const { catalog } = stubCatalog({
    enqueueGenerationJob: () => {
      const conflict = new Error("런 20260819-101010을 재개하는 잡이 이미 대기·실행 중입니다 (other).");
      conflict.status = 409;
      throw conflict;
    },
  });
  const res = await call(handlerFor(catalog), {
    method: "PUT", url: `/api/v1/generation-jobs/${JOB_ID}`,
    body: { config_set: "set-a", voice_id: VOICE_ID, baseline_version_id: BASELINE_VERSION_ID, flags: { resume: "20260819-101010" } },
  });
  assert.equal(res.status, 409);
  assert.match(res.payload.message, /이미 대기·실행 중/);
});

test("status가 없는 오류는 500이다", async () => {
  const { catalog } = stubCatalog({ listGenerationJobs: () => { throw new Error("DB가 없다"); } });
  const res = await call(handlerFor(catalog), { url: "/api/v1/generation-jobs" });
  assert.equal(res.status, 500);
  assert.equal(res.payload.message, "DB가 없다");
});

// ── 목록 · 상세 ─────────────────────────────────────────────────────────────

// 카탈로그가 이미 {jobs, runners}를 내므로 감싸지 않는다.
test("GET /generation-jobs는 jobs와 runners를 함께 준다", async () => {
  const { catalog, calls } = stubCatalog();
  const handler = handlerFor(catalog);

  const bare = await call(handler, { url: "/api/v1/generation-jobs" });
  assert.equal(bare.status, 200);
  assert.deepEqual(bare.payload, { jobs: [{ id: JOB_ID, status: "queued" }], runners: [] });
  assert.deepEqual(calls[0], ["listGenerationJobs", { limit: 50 }], "limit 기본값 50");

  await call(handler, { url: "/api/v1/generation-jobs?limit=5" });
  assert.deepEqual(calls[1], ["listGenerationJobs", { limit: 5 }]);

  await call(handler, { url: "/api/v1/generation-jobs?limit=abc" });
  assert.deepEqual(calls[2], ["listGenerationJobs", { limit: 50 }], "숫자가 아니면 기본값으로 떨어진다");
});

test("GET /generation-jobs/:id는 job으로 감싸고 없는 잡은 404다", async () => {
  const { catalog } = stubCatalog();
  const found = await call(handlerFor(catalog), { url: `/api/v1/generation-jobs/${JOB_ID}` });
  assert.equal(found.status, 200);
  assert.deepEqual(found.payload, { job: { id: JOB_ID, status: "running", snapshot: { log_tail: "…" } } },
    "상세에는 log_tail이 그대로 실린다");

  const missing = stubCatalog({ getGenerationJob: async () => null });
  const gone = await call(handlerFor(missing.catalog), { url: "/api/v1/generation-jobs/no-such-job" });
  assert.equal(gone.status, 404);
  assert.deepEqual(gone.payload, { error: "generation job not found" });
});

// ── claim ──────────────────────────────────────────────────────────────────

test("POST /generation-jobs/claim은 잡이 없으면 job: null을 준다", async () => {
  const { catalog, calls } = stubCatalog();
  const claimed = await call(handlerFor(catalog), {
    method: "POST", url: "/api/v1/generation-jobs/claim",
    body: { runner_id: "runner-1", config_sets: ["set-a", "set-b"] },
  });
  assert.equal(claimed.status, 200);
  assert.deepEqual(claimed.payload, { job: { id: JOB_ID, status: "running" } });
  assert.deepEqual(calls[0], ["claimGenerationJob", { runner_id: "runner-1", config_sets: ["set-a", "set-b"] }]);

  const seen = [];
  const idle = stubCatalog({ claimGenerationJob: async (args) => { seen.push(args); return null; } });
  const empty = await call(handlerFor(idle.catalog), {
    method: "POST", url: "/api/v1/generation-jobs/claim", body: { runner_id: "runner-1" },
  });
  assert.equal(empty.status, 200, "빈 큐는 오류가 아니다");
  assert.deepEqual(empty.payload, { job: null });
  assert.deepEqual(seen, [{ runner_id: "runner-1", config_sets: null }], "config_sets를 빼면 null로 넘어간다");
});

test("claim은 runner_id 없이는 하트비트도 남기지 않는다", async () => {
  const { catalog, calls } = stubCatalog();
  const res = await call(handlerFor(catalog), { method: "POST", url: "/api/v1/generation-jobs/claim", body: {} });
  assert.equal(res.status, 400);
  assert.deepEqual(res.payload, { error: "runner_id가 필요합니다." });
  assert.deepEqual(calls, []);
});

// ── 상태 보고 · 취소 ────────────────────────────────────────────────────────

// 취소 요청은 이 응답에 실려 러너에 닿는다.
test("PUT /generation-jobs/:id/state는 cancel_requested를 되돌려 준다", async () => {
  const { catalog, calls } = stubCatalog();
  const body = {
    status: "awaiting_user", run_id: "20260819-101010",
    snapshot: { state: { stage: "design-base" }, budget_caps: { tts_calls: 200 }, log_tail: "…" },
    note: "후보를 고르세요", finished: false,
  };
  const saved = await call(handlerFor(catalog), { method: "PUT", url: `/api/v1/generation-jobs/${JOB_ID}/state`, body });
  assert.equal(saved.status, 200);
  assert.deepEqual(saved.payload, { saved: true, cancel_requested: false });
  assert.deepEqual(calls[0], ["saveGenerationJobState", JOB_ID, body], "본문을 손대지 않고 그대로 넘긴다");

  const cancelling = stubCatalog({ saveGenerationJobState: async () => ({ cancel_requested: true }) });
  const told = await call(handlerFor(cancelling.catalog), {
    method: "PUT", url: `/api/v1/generation-jobs/${JOB_ID}/state`, body: { status: "running" },
  });
  assert.deepEqual(told.payload, { saved: true, cancel_requested: true });
});

test("POST /generation-jobs/:id/cancel은 상태를 함께 주고 없는 잡은 404다", async () => {
  const { catalog, calls } = stubCatalog();
  const cancelled = await call(handlerFor(catalog), { method: "POST", url: `/api/v1/generation-jobs/${JOB_ID}/cancel` });
  assert.equal(cancelled.status, 200);
  assert.deepEqual(cancelled.payload, { cancelled: true, status: "cancelled" });
  assert.deepEqual(calls[0], ["cancelGenerationJob", JOB_ID]);

  // 이미 도는 잡은 상태가 running 그대로다.
  const running = stubCatalog({ cancelGenerationJob: async () => ({ cancelled: true, status: "running" }) });
  const asked = await call(handlerFor(running.catalog), { method: "POST", url: `/api/v1/generation-jobs/${JOB_ID}/cancel` });
  assert.deepEqual(asked.payload, { cancelled: true, status: "running" });

  const missing = stubCatalog({ cancelGenerationJob: async () => ({ cancelled: false, status: null }) });
  const gone = await call(handlerFor(missing.catalog), { method: "POST", url: "/api/v1/generation-jobs/no-such-job/cancel" });
  assert.equal(gone.status, 404);
  assert.deepEqual(gone.payload, { error: "generation job not found" });
});

// ── 잡 자산 (후보 오디오) ───────────────────────────────────────────────────

/** binary PUT 요청 — 오디오 몸통과 Content-Type·Content-Length를 싣는다. */
function binaryReq(url, buffer, contentType = "audio/wav") {
  return {
    method: "PUT", url,
    headers: { authorization: `Bearer ${TOKEN}`, "content-type": contentType, "content-length": String(buffer.length) },
    async *[Symbol.asyncIterator]() { yield buffer; },
  };
}

test("PUT /generation-jobs/:id/assets/:name은 몸통과 이름을 그대로 카탈로그에 넘긴다", async () => {
  const { catalog, calls } = stubCatalog();
  const handler = handlerFor(catalog);
  const audio = Buffer.from("RIFF");
  const res = fakeRes();
  await handler(binaryReq(`/api/v1/generation-jobs/${JOB_ID}/assets/design-round-1-cand-0.wav`, audio), res);
  assert.equal(res.status, 200);
  assert.deepEqual(res.payload, { object_key: `generation-jobs/${JOB_ID}/cand-0.wav`, bytes: 4 });
  const [name, jobId, assetName, body, contentType] = calls[0];
  assert.equal(name, "saveGenerationJobAsset");
  assert.equal(jobId, JOB_ID);
  assert.equal(assetName, "design-round-1-cand-0.wav");
  assert.deepEqual(body, audio, "오디오 몸통은 손대지 않는다");
  assert.equal(contentType, "audio/wav");
});

test("잡 자산: 카탈로그의 status 있는 오류(없는 잡 404)가 그대로 나간다", async () => {
  const missing = new Error("generation job not found");
  missing.status = 404;
  const { catalog } = stubCatalog({ saveGenerationJobAsset: async () => { throw missing; } });
  const res = fakeRes();
  await handlerFor(catalog)(binaryReq(`/api/v1/generation-jobs/no-such-job/assets/cand-0.wav`, Buffer.from("x")), res);
  assert.equal(res.status, 404, "카탈로그의 404가 그대로 나간다");
});

// ── 경로의 경계 ─────────────────────────────────────────────────────────────

test("모르는 메서드·섹션은 카탈로그에 닿지 않고 404다", async () => {
  const { catalog, calls } = stubCatalog();
  const handler = handlerFor(catalog);
  for (const options of [
    { method: "DELETE", url: `/api/v1/generation-jobs/${JOB_ID}` },
    { url: `/api/v1/generation-jobs/${JOB_ID}/logs` },
    { method: "POST", url: `/api/v1/generation-jobs/${JOB_ID}/state` },
    { url: "/api/v1/generation-jobs/한글잡" },
  ]) {
    const res = await call(handler, options);
    assert.equal(res.status, 404, `${options.method ?? "GET"} ${options.url}은 404다`);
    assert.deepEqual(res.payload, { error: "not found" });
  }
  assert.deepEqual(calls, []);
});
