// 런 카탈로그 HTTP 면. 서버를 띄우지 않고 핸들러를 직접 부르며, 카탈로그는
// 호출을 기록하는 스텁이라 파일도 DB도 쓰지 않는다.
// 고정하는 것은 응답 껍데기, 인증 게이트의 자리, 404가 되는 경로다.
// 계약: backoffice/backend/docs/contract/v1.md

import assert from "node:assert/strict";
import test from "node:test";

import { createAuth } from "../http/auth.mjs";
import { createCors, parseAllowedOrigins } from "../http/cors.mjs";
import { createHttpHandler } from "../http/v1/routes.mjs";

const TOKEN = "test-token-0123456789";
const RUN_ID = "20260809-211209";

/** 카탈로그 스텁 — 무엇이 어떤 인자로 불렸는지만 기록한다. */
function stubCatalog(overrides = {}) {
  const calls = [];
  const record = (name, value) => (...args) => { calls.push([name, ...args]); return value; };
  const catalog = {
    engine: "stub",
    listRuns: record("listRuns", [{ id: RUN_ID }]),
    getRun: record("getRun", { id: RUN_ID }),
    getLines: record("getLines", [{ line_index: 0 }]),
    getCalls: record("getCalls", [{ letter: "A", condition: "routed" }]),
    getOutputs: record("getOutputs", [{ name: "A-01.mp3", object_key: "runs/x/A-01.mp3" }]),
    getBlind: record("getBlind", [{ letter: "A" }]),
    getAnswerKey: record("getAnswerKey", [{ repetition: 1, A: "routed", B: "baseline" }]),
    getScores: record("getScores", { speaker: [{ clip_id: "A-01-001", cosine: 0.72 }], prosody: [] }),
    saveEvaluations: record("saveEvaluations", undefined),
    upsertRun: record("upsertRun", { saved: true }),
    upsertCall: record("upsertCall", { saved: true }),
    saveOutput: record("saveOutput", { object_key: "runs/x/output.mp3", bytes: 3 }),
    saveCallAudio: record("saveCallAudio", { object_key: `runs/${RUN_ID}/calls/1-A-0.mp3`, bytes: 5 }),
    saveBlindMappings: record("saveBlindMappings", { saved: 1 }),
    saveSpeakerScores: record("saveSpeakerScores", { saved: 1 }),
    saveProsodySegments: record("saveProsodySegments", { saved: 1 }),
    saveStudioSession: record("saveStudioSession", { saved: true }),
    streamObject: (key, res) => { calls.push(["streamObject", key]); res.writeHead(200, {}); res.end("AUDIO"); },
    ...overrides,
  };
  return { catalog, calls };
}

function handlerFor(catalog, { token = TOKEN, origins = "http://localhost:5173" } = {}) {
  return createHttpHandler({
    auth: createAuth(token),
    cors: createCors(parseAllowedOrigins(origins)),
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

/** 토큰을 실어 한 번 호출한다. */
async function call(handler, options) {
  const res = fakeRes();
  const headers = options.anonymous ? (options.headers ?? {}) : { authorization: `Bearer ${TOKEN}`, ...options.headers };
  await handler(fakeReq({ ...options, headers }), res);
  return res;
}

// ── 목록 · 상세 ─────────────────────────────────────────────────────────────

test("GET /runs는 runs로 감싸고 쿼리를 그대로 넘긴다", async () => {
  const { catalog, calls } = stubCatalog();
  const handler = handlerFor(catalog);

  const bare = await call(handler, { url: "/api/v1/runs" });
  assert.equal(bare.status, 200);
  assert.deepEqual(bare.payload, { runs: [{ id: RUN_ID }] });
  assert.deepEqual(calls[0], ["listRuns", { kind: undefined, limit: 50 }], "limit 기본값 50");

  await call(handler, { url: "/api/v1/runs?kind=batch_ab&limit=5" });
  assert.deepEqual(calls[1], ["listRuns", { kind: "batch_ab", limit: 5 }]);

  await call(handler, { url: "/api/v1/runs?limit=abc" });
  assert.deepEqual(calls[2], ["listRuns", { kind: undefined, limit: 50 }], "숫자가 아니면 기본값으로 떨어진다");
});

test("GET /runs/:id는 run과 lines를 함께 주고 없는 런은 404다", async () => {
  const { catalog, calls } = stubCatalog();
  const found = await call(handlerFor(catalog), { url: `/api/v1/runs/${RUN_ID}` });
  assert.equal(found.status, 200);
  assert.deepEqual(found.payload, { run: { id: RUN_ID }, lines: [{ line_index: 0 }] });
  assert.deepEqual(calls.map(([name]) => name), ["getRun", "getLines"], "런이 있을 때만 줄을 읽는다");

  const missing = stubCatalog({ getRun: async () => null });
  const gone = await call(handlerFor(missing.catalog), { url: "/api/v1/runs/20260101-999999" });
  assert.equal(gone.status, 404);
  assert.deepEqual(gone.payload, { error: "run not found" });
  assert.equal(missing.calls.some(([name]) => name === "getLines"), false, "런이 없으면 줄을 읽지 않는다");
});

test("GET /runs/:id/export는 복원에 필요한 비블라인드 데이터를 묶는다", async () => {
  const { catalog } = stubCatalog();
  const res = await call(handlerFor(catalog), { url: `/api/v1/runs/${RUN_ID}/export` });
  assert.equal(res.status, 200);
  assert.deepEqual(res.payload, {
    run: { id: RUN_ID },
    lines: [{ line_index: 0 }],
    calls: [{ letter: "A", condition: "routed" }],
    outputs: [{ name: "A-01.mp3", object_key: "runs/x/A-01.mp3" }],
  });
});

// 런 ID 자리는 [\w-]만 받는다.
test("ID 자리에 못 오는 글자는 카탈로그를 부르지도 않는다", async () => {
  const { catalog, calls } = stubCatalog();
  const res = await call(handlerFor(catalog), { url: "/api/v1/runs/한글런" });
  assert.equal(res.status, 404);
  assert.deepEqual(res.payload, { error: "not found" }, "run not found가 아니다");
  assert.deepEqual(calls, [], "경로가 매칭되지 않아 카탈로그에 닿지 않는다");
});

// ── 블라인드 · 답안지 ───────────────────────────────────────────────────────

test("GET /runs/:id/blind는 clips로 감싼다", async () => {
  const { catalog } = stubCatalog();
  const res = await call(handlerFor(catalog), { url: `/api/v1/runs/${RUN_ID}/blind` });
  assert.equal(res.status, 200);
  assert.deepEqual(res.payload, { clips: [{ letter: "A" }] });
});

test("GET /runs/:id/answer-key는 경고를 함께 싣고 빈 답안지는 404다", async () => {
  const { catalog } = stubCatalog();
  const res = await call(handlerFor(catalog), { url: `/api/v1/runs/${RUN_ID}/answer-key` });
  assert.equal(res.status, 200);
  assert.deepEqual(res.payload.mappings, [{ repetition: 1, A: "routed", B: "baseline" }]);
  assert.equal(res.payload.warning, "Open only after blind evaluation.");

  const empty = stubCatalog({ getAnswerKey: async () => [] });
  const gone = await call(handlerFor(empty.catalog), { url: `/api/v1/runs/${RUN_ID}/answer-key` });
  assert.equal(gone.status, 404);
  assert.deepEqual(gone.payload, { error: "answer key not found" });
});

// ── 채점 ───────────────────────────────────────────────────────────────────

test("GET /runs/:id/scores는 카탈로그 반환값을 감싸지 않고 그대로 준다", async () => {
  const { catalog } = stubCatalog();
  const res = await call(handlerFor(catalog), { url: `/api/v1/runs/${RUN_ID}/scores` });
  assert.equal(res.status, 200);
  assert.deepEqual(res.payload, { speaker: [{ clip_id: "A-01-001", cosine: 0.72 }], prosody: [] });
  assert.equal("scores" in res.payload, false, "{ scores: … }로 감싸지 않는다");
});

// ── 평가 저장 ──────────────────────────────────────────────────────────────

test("POST /runs/:id/evaluation은 저장한 행 수를 돌려주고 빈 rows를 막는다", async () => {
  const { catalog, calls } = stubCatalog();
  const handler = handlerFor(catalog);
  const rows = [{ repetition: 1, letter: "A", criterion: "동일인", score: 4 }];

  const saved = await call(handler, { method: "POST", url: `/api/v1/runs/${RUN_ID}/evaluation`, body: { rows } });
  assert.equal(saved.status, 200);
  assert.deepEqual(saved.payload, { saved: 1 });
  assert.deepEqual(calls[0], ["saveEvaluations", RUN_ID, rows]);

  for (const body of [{ rows: [] }, { rows: "A" }, {}]) {
    const bad = await call(handler, { method: "POST", url: `/api/v1/runs/${RUN_ID}/evaluation`, body });
    assert.equal(bad.status, 400, `${JSON.stringify(body)}는 막힌다`);
    assert.deepEqual(bad.payload, { error: "rows 배열이 필요합니다." });
  }
});

test("run 쓰기와 Studio 세션 수집은 백오피스 API(8788)의 멱등 PUT 면이다", async () => {
  const { catalog, calls } = stubCatalog();
  const handler = handlerFor(catalog);
  const runBody = { run: { status: "running" }, lines: [] };
  assert.equal((await call(handler, { method: "PUT", url: `/api/v1/runs/${RUN_ID}`, body: runBody })).status, 200);
  const callBody = { call: { status: "passed", audio_asset_id: "asset-1" }, evidence: {} };
  assert.equal((await call(handler, { method: "PUT", url: `/api/v1/runs/${RUN_ID}/calls/1/A/0`, body: callBody })).status, 200);
  const summary = { session_id: RUN_ID, status: "ready" };
  assert.equal((await call(handler, { method: "PUT", url: `/api/v1/runs/${RUN_ID}/studio-session`, body: { summary } })).status, 200);
  assert.deepEqual(calls.filter(([name]) => ["upsertRun", "upsertCall", "saveStudioSession"].includes(name)), [
    ["upsertRun", RUN_ID, runBody],
    ["upsertCall", RUN_ID, { repetition: 1, letter: "A", lineIndex: 0 }, callBody],
    ["saveStudioSession", RUN_ID, summary],
  ]);
});

// ── call 오디오 ─────────────────────────────────────────────────────────────

/** binary PUT 요청 — 오디오 몸통과 Content-Type·Content-Length를 싣는다. */
function binaryReq(url, buffer, contentType = "audio/mpeg") {
  return {
    method: "PUT", url,
    headers: { authorization: `Bearer ${TOKEN}`, "content-type": contentType, "content-length": String(buffer.length) },
    async *[Symbol.asyncIterator]() { yield buffer; },
  };
}

test("PUT /runs/:id/calls/:rep/:letter/:line/audio는 몸통과 키를 그대로 카탈로그에 넘긴다", async () => {
  const { catalog, calls } = stubCatalog();
  const audio = Buffer.from("ID3 ");
  const res = fakeRes();
  await handlerFor(catalog)(binaryReq(`/api/v1/runs/${RUN_ID}/calls/2/B/7/audio`, audio), res);
  assert.equal(res.status, 200);
  assert.deepEqual(res.payload, { object_key: `runs/${RUN_ID}/calls/1-A-0.mp3`, bytes: 5 });
  const [name, runId, key, body, contentType] = calls[0];
  assert.equal(name, "saveCallAudio");
  assert.equal(runId, RUN_ID);
  assert.deepEqual(key, { repetition: 2, letter: "B", lineIndex: 7 }, "경로 조각이 숫자로 파싱된다");
  assert.deepEqual(body, audio, "오디오 몸통은 손대지 않는다");
  assert.equal(contentType, "audio/mpeg");
});

test("call 오디오: 없는 행의 404가 그대로 나가고, JSON 쓰기 경로는 따로 선다", async () => {
  const missing = new Error("call not found");
  missing.status = 404;
  const { catalog } = stubCatalog({ saveCallAudio: async () => { throw missing; } });
  const gone = fakeRes();
  await handlerFor(catalog)(binaryReq(`/api/v1/runs/${RUN_ID}/calls/1/A/0/audio`, Buffer.from("x")), gone);
  assert.equal(gone.status, 404);
  assert.match(gone.payload?.message ?? gone.payload?.error ?? "", /call not found/);

  // `/audio`가 없으면 call JSON 쓰기이고, 오디오 라우트를 부르지 않는다.
  const plain = stubCatalog();
  const res = await call(handlerFor(plain.catalog), {
    method: "PUT", url: `/api/v1/runs/${RUN_ID}/calls/1/A/0`, body: { call: { status: "passed" } },
  });
  assert.equal(res.status, 200);
  assert.deepEqual(plain.calls.map(([name]) => name), ["upsertCall"]);
});

// ── 오디오 · 인증 게이트의 자리 ─────────────────────────────────────────────

// objects만 공통 게이트보다 위에 서고 쿼리 토큰을 받는다.
test("GET /objects는 헤더 토큰과 쿼리 토큰을 모두 받는다", async () => {
  const { catalog, calls } = stubCatalog();
  const handler = handlerFor(catalog);
  const key = `results/${RUN_ID}/segments/A/01/line-001.mp3`;

  const byHeader = await call(handler, { url: `/api/v1/objects?key=${encodeURIComponent(key)}` });
  assert.equal(byHeader.status, 200);
  assert.equal(byHeader.raw, "AUDIO");
  assert.deepEqual(calls[0], ["streamObject", key]);

  const byQuery = await call(handler, {
    anonymous: true, url: `/api/v1/objects?key=${encodeURIComponent(key)}&token=${TOKEN}`,
  });
  assert.equal(byQuery.status, 200, "헤더 없이 쿼리 토큰만으로도 통과한다");

  const denied = await call(handler, { anonymous: true, url: `/api/v1/objects?key=${encodeURIComponent(key)}` });
  assert.equal(denied.status, 401, "둘 다 없으면 막힌다");

  const noKey = await call(handler, { url: "/api/v1/objects" });
  assert.equal(noKey.status, 400);
  assert.deepEqual(noKey.payload, { error: "key가 필요합니다." });
});

test("GET /objects는 스트림 실패를 status 그대로의 JSON 오류로 답한다", async () => {
  const missing = new Error("object not found");
  missing.status = 404;
  const { catalog } = stubCatalog({ streamObject: async () => { throw missing; } });
  const res = await call(handlerFor(catalog), { url: "/api/v1/objects?key=no/such/key.wav" });
  assert.equal(res.status, 404);
  assert.match(res.payload?.message ?? res.payload?.error ?? "", /object not found/);

  // 헤더가 이미 나간 뒤의 실패는 연결을 끊는다.
  let destroyed = false;
  const midStream = stubCatalog({
    streamObject: async (key, streamRes) => {
      streamRes.writeHead(200, {});
      streamRes.headersSent = true;
      throw new Error("S3 connection reset");
    },
  });
  const handler = handlerFor(midStream.catalog);
  const resMid = fakeRes();
  resMid.destroy = () => { destroyed = true; };
  await handler(fakeReq({ url: "/api/v1/objects?key=k.wav", headers: { authorization: `Bearer ${TOKEN}` } }), resMid);
  assert.equal(destroyed, true, "res.destroy()를 부른다");
});

test("objects를 뺀 카탈로그 면은 토큰 없이 못 연다", async () => {
  const { catalog } = stubCatalog();
  const handler = handlerFor(catalog);
  for (const url of [
    "/api/v1/runs", `/api/v1/runs/${RUN_ID}`, `/api/v1/runs/${RUN_ID}/blind`,
    `/api/v1/runs/${RUN_ID}/answer-key`, `/api/v1/runs/${RUN_ID}/scores`,
  ]) {
    const res = await call(handler, { anonymous: true, url });
    assert.equal(res.status, 401, `${url}은 토큰이 필요하다`);
  }
});

test("토큰을 설정하지 않으면 인증 검사를 끈다", async () => {
  const { catalog } = stubCatalog();
  const open = handlerFor(catalog, { token: "" });
  const res = await call(open, { anonymous: true, url: "/api/v1/runs" });
  assert.equal(res.status, 200, "토큰 없는 요청도 통과한다");
});

// ── 헬스 · CORS · 404 ──────────────────────────────────────────────────────

test("GET /health는 토큰 없이 답하고 저장 엔진을 싣는다", async () => {
  const { catalog } = stubCatalog();
  const res = await call(handlerFor(catalog), { anonymous: true, url: "/api/v1/health" });
  assert.equal(res.status, 200);
  assert.equal(res.payload.storage, "stub", "catalog.engine이 그대로 나간다");
  assert.equal(res.payload.auth, true);
});

test("preflight는 204로 끝나고 허용 오리진에만 헤더가 붙는다", async () => {
  const { catalog } = stubCatalog();
  const handler = handlerFor(catalog);

  const allowed = await call(handler, {
    method: "OPTIONS", url: "/api/v1/runs", headers: { origin: "http://localhost:5173" },
  });
  assert.equal(allowed.status, 204);
  assert.equal(allowed.headers["access-control-allow-origin"], "http://localhost:5173");
  assert.equal(allowed.headers["access-control-allow-methods"], "GET, POST, PUT, OPTIONS");

  const stranger = await call(handler, {
    method: "OPTIONS", url: "/api/v1/runs", headers: { origin: "http://evil.example" },
  });
  assert.equal(stranger.status, 204);
  assert.equal("access-control-allow-origin" in stranger.headers, false, "목록 밖에는 아무것도 얹지 않는다");
});

test("모르는 경로와 접두 밖은 404다", async () => {
  const { catalog } = stubCatalog();
  const handler = handlerFor(catalog);

  const outside = await call(handler, { url: "/runs" });
  assert.equal(outside.status, 404);
  assert.match(outside.payload.hint, /API 전용/);

  const unknown = await call(handler, { url: `/api/v1/runs/${RUN_ID}/없는섹션` });
  assert.equal(unknown.status, 404);

  const wrongMethod = await call(handler, { method: "DELETE", url: `/api/v1/runs/${RUN_ID}` });
  assert.equal(wrongMethod.status, 404, "메서드가 안 맞으면 404로 떨어진다");
});

test("GET /runs/:id/calls는 이 면에 없고 404다", async () => {
  const { catalog, calls } = stubCatalog();
  const res = await call(handlerFor(catalog), { url: `/api/v1/runs/${RUN_ID}/calls` });
  assert.equal(res.status, 404);
  assert.deepEqual(res.payload, { error: "not found" });
  assert.equal(calls.some(([name]) => name === "getCalls"), false, "카탈로그에 닿지도 않는다");
});
