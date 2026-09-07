import assert from "node:assert/strict";
import test from "node:test";

import { createProductApi } from "../lib/product-api.mjs";
import { createRunCatalogApi } from "../lib/run-catalog-api.mjs";

const jsonResponse = (body, status = 200) => new Response(JSON.stringify(body), {
  status,
  headers: { "content-type": "application/json" },
});

test("product client는 run 쓰기를 노출하지 않고 제품 명령만 제품 API(8787)로 보낸다", async () => {
  const seen = [];
  const api = createProductApi({
    base: "http://product:8787/",
    token: "secret",
    fetchImpl: async (url, init) => { seen.push({ url, init }); return jsonResponse({ saved: true }); },
  });
  await api.completeAssetDeletion(7, ["a.mp3"]);
  assert.deepEqual(seen.map((item) => [item.init.method, item.url]), [
    ["POST", "http://product:8787/api/v1/backoffice/operations/asset-deletions/7/complete"],
  ]);
  assert.equal(seen[0].init.headers.Authorization, "Bearer secret");
  assert.equal(api.saveRun, undefined);
});

test("product client 는 제품 조회와 운영 작업 큐만 안다 — Voice 제작 원장은 8788 의 일이다", async () => {
  const seen = [];
  const api = createProductApi({
    base: "http://product:8787",
    token: "secret",
    fetchImpl: async (url, init = {}) => { seen.push([init.method ?? "GET", url]); return jsonResponse({}); },
  });

  await api.voices();
  await api.voiceCapabilities();
  await api.pendingAssetDeletions();

  assert.deepEqual(seen, [
    ["GET", "http://product:8787/api/v1/voices"],
    ["GET", "http://product:8787/api/v1/voice-capabilities"],
    ["GET", "http://product:8787/api/v1/backoffice/operations/asset-deletions"],
  ]);
  for (const gone of ["adminVoices", "voice", "registerEmotionCandidates"]) assert.equal(api[gone], undefined, gone);
});

test("catalog client 가 Voice 제작 원장의 네 경로를 백오피스 API(8788)로 보낸다", async () => {
  const seen = [];
  const api = createRunCatalogApi({
    base: "http://catalog:8788",
    token: "secret",
    fetchImpl: async (url, init = {}) => {
      seen.push([init.method ?? "GET", url, init.body]);
      if (url.endsWith("/voices")) return jsonResponse({ voices: [] });
      if (url.endsWith("/bulk")) return jsonResponse({ models: [{ id: "m-1" }] });
      return jsonResponse({ id: "x" });
    },
  });
  await api.listVoices();
  await api.voice("v-1");
  await api.registerEmotionCandidates("v-1", { baseline_id: "b-1", generation_job_id: "j-1", candidates: [] });
  await api.updateEmotionModel("m-1", { active: false, reason: "상한 초과" });
  assert.deepEqual(seen.map(([method, url]) => [method, url]), [
    ["GET", "http://catalog:8788/api/v1/voices"],
    ["GET", "http://catalog:8788/api/v1/voices/v-1"],
    ["POST", "http://catalog:8788/api/v1/voices/v-1/emotion-models/bulk"],
    ["PATCH", "http://catalog:8788/api/v1/voice-emotion-models/m-1"],
  ]);
  assert.deepEqual(JSON.parse(seen[3][2]), { active: false, reason: "상한 초과" });
  assert.equal(api.saveGenerationJobModelResults, undefined, "후보 행이 잡 id 를 직접 가지므로 model-results 는 없다");
});

test("catalog client가 run 바이너리와 메타데이터를 백오피스 API(8788)에 쓴다", async () => {
  let request;
  const api = createRunCatalogApi({
    base: "http://catalog:8788",
    token: "secret",
    fetchImpl: async (url, init) => { request = { url, init }; return jsonResponse({ object_key: "x", bytes: 3 }); },
  });
  await api.uploadRunOutput("r1", "A-01.mp3", Buffer.from([1, 2, 3]), "audio/mpeg");
  assert.equal(request.url, "http://catalog:8788/api/v1/runs/r1/outputs/A-01.mp3");
  assert.equal(request.init.headers["content-length"], "3");
  assert.equal(request.init.headers["content-type"], "audio/mpeg");
  assert.equal(request.init.headers.Authorization, "Bearer secret");
});

test("레시피는 GET /tts/recipe에서 오고 404를 포함한 모든 오류는 던진다", async () => {
  const seen = [];
  const recipe = { recipe_version: "2026-08-21.1", endpoint: "https://api.fish.audio/v1/tts", model: "s2.1-pro-free" };
  const api = createProductApi({
    base: "http://product:8787",
    fetchImpl: async (url) => {
      seen.push(url);
      if (seen.length === 1) return jsonResponse(recipe);
      if (seen.length === 2) return jsonResponse({ error: "not found" }, 404);
      return jsonResponse({ error: "boom" }, 500);
    },
  });

  assert.deepEqual(await api.recipe(), recipe);
  // 레시피를 안 주는 8787에서는 평가를 돌리지 않는다 — 기본값을 지어내지 않는다.
  await assert.rejects(api.recipe(), /404/);
  await assert.rejects(api.recipe(), /500/);
  assert.deepEqual(new Set(seen), new Set(["http://product:8787/api/v1/tts/recipe"]));
});

test("catalog client가 직접 모드 call 오디오를 백오피스 API(8788)에 올린다", async () => {
  let request;
  const api = createRunCatalogApi({
    base: "http://catalog:8788",
    token: "secret",
    fetchImpl: async (url, init) => { request = { url, init }; return jsonResponse({ object_key: "runs/r1/calls/01-A-0.mp3", bytes: 4 }); },
  });
  const saved = await api.uploadCallAudio(
    "r1", { repetition: 1, letter: "A", lineIndex: 0 }, Buffer.from([1, 2, 3, 4]), "audio/mpeg",
  );
  assert.equal(request.url, "http://catalog:8788/api/v1/runs/r1/calls/1/A/0/audio");
  assert.equal(request.init.method, "PUT");
  assert.equal(request.init.headers["content-length"], "4");
  assert.equal(request.init.headers["content-type"], "audio/mpeg");
  assert.equal(request.init.headers.Authorization, "Bearer secret");
  assert.deepEqual(saved, { object_key: "runs/r1/calls/01-A-0.mp3", bytes: 4 });
});

test("catalog client는 백오피스 API(8788) 읽기 경로를 사용한다", async () => {
  const seen = [];
  const api = createRunCatalogApi({
    base: "http://catalog:8788",
    fetchImpl: async (url) => {
      seen.push(url);
      if (url.includes("/objects?")) return new Response(Uint8Array.from([4, 5]));
      return jsonResponse({ run: {}, lines: [], calls: [], outputs: [] });
    },
  });
  await api.exportRun("run-1");
  assert.deepEqual([...(await api.object("runs/run-1/A.mp3"))], [4, 5]);
  assert.deepEqual(seen, [
    "http://catalog:8788/api/v1/runs/run-1/export",
    "http://catalog:8788/api/v1/objects?key=runs%2Frun-1%2FA.mp3",
  ]);
});

test("catalog client가 생성 잡 우편함의 세 경로를 백오피스 API(8788)로 보낸다", async () => {
  const seen = [];
  const api = createRunCatalogApi({
    base: "http://catalog:8788",
    token: "secret",
    fetchImpl: async (url, init = {}) => {
      seen.push({ url, method: init.method ?? "GET", headers: init.headers ?? {}, body: init.body });
      if (url.includes("/claim")) return jsonResponse({ job: null });
      if (url.endsWith("/state")) return jsonResponse({ saved: true, cancel_requested: true });
      return jsonResponse({ jobs: [], runners: [] });
    },
  });

  assert.deepEqual(await api.listGenerationJobs({ limit: 200 }), { jobs: [], runners: [] });
  // 빈 큐는 오류가 아니다 — 하트비트만 남고 job은 null이다.
  assert.deepEqual(await api.claimGenerationJob({ runner_id: "workstation-1", config_sets: ["1ai", "3ai"] }), { job: null });
  // 취소는 보고의 응답으로만 러너에 닿는다.
  assert.deepEqual(
    await api.saveGenerationJobState("job/1", { status: "running", run_id: "20260819-101010", note: null }),
    { saved: true, cancel_requested: true },
  );

  assert.deepEqual(seen.map((item) => [item.method, item.url]), [
    ["GET", "http://catalog:8788/api/v1/generation-jobs?limit=200"],
    ["POST", "http://catalog:8788/api/v1/generation-jobs/claim"],
    ["PUT", "http://catalog:8788/api/v1/generation-jobs/job%2F1/state"],
  ]);
  for (const item of seen) assert.equal(item.headers.Authorization, "Bearer secret");
  assert.deepEqual(JSON.parse(seen[1].body), { runner_id: "workstation-1", config_sets: ["1ai", "3ai"] });
  assert.deepEqual(JSON.parse(seen[2].body), { status: "running", run_id: "20260819-101010", note: null });
});
