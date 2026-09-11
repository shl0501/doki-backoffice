// 제품 API 클라이언트(adapters/voice-svc.mjs) — URL·메서드·헤더·오류 모양. fetch 는 스텁이다.

import assert from "node:assert/strict";
import test from "node:test";

import { createVoiceSvcClient } from "../adapters/voice-svc.mjs";

const jsonResponse = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

test("publish 는 PUT + Bearer + Idempotency-Key, retire 는 POST, published 는 GET, recipe 는 제품 면", async () => {
  const seen = [];
  const client = createVoiceSvcClient({
    base: "http://voice:8787/", token: "bo-token",
    fetchImpl: async (url, init = {}) => { seen.push([init.method ?? "GET", url, init.headers, init.body]); return jsonResponse({ ok: true, recipe_version: "x" }); },
  });
  await client.publish("v-1", { name: "n" }, { idempotencyKey: "pub-1" });
  await client.retire("v-1");
  await client.published("v-1");
  await client.recipe();
  await client.recipe(); // 캐시 — 두 번째는 fetch 하지 않는다
  assert.deepEqual(seen.map(([method, url]) => [method, url]), [
    ["PUT", "http://voice:8787/api/v1/backoffice/voices/v-1/publish"],
    ["POST", "http://voice:8787/api/v1/backoffice/voices/v-1/retire"],
    ["GET", "http://voice:8787/api/v1/backoffice/voices/v-1"],
    ["GET", "http://voice:8787/api/v1/tts/recipe"],
  ]);
  assert.equal(seen[0][2].authorization, "Bearer bo-token");
  assert.equal(seen[0][2]["idempotency-key"], "pub-1");
  assert.equal(seen[0][3], JSON.stringify({ name: "n" }));
});

test("비-2xx 는 status 502 와 upstream_status·upstream_body 를 실어 던진다; 연결 실패는 upstream_status 없음", async () => {
  const client = createVoiceSvcClient({ base: "http://voice:8787", fetchImpl: async () => jsonResponse({ error: "duplicate name" }, 409) });
  await assert.rejects(client.publish("v", {}), (error) => {
    assert.equal(error.status, 502);
    assert.equal(error.upstream_status, 409);
    assert.equal(error.upstream_body, "duplicate name");
    return true;
  });
  const down = createVoiceSvcClient({ base: "http://voice:8787", fetchImpl: async () => { throw new Error("ECONNREFUSED"); } });
  await assert.rejects(down.retire("v"), (error) => error.status === 502 && error.upstream_status === undefined);
});

test("기본 주소·토큰은 env 에서 온다 — VOICE_SVC_BASE 없으면 EMOTION_VOICE_SERVER", () => {
  const saved = { ...process.env };
  try {
    delete process.env.VOICE_SVC_BASE;
    process.env.EMOTION_VOICE_SERVER = "http://fallback:8787";
    assert.equal(createVoiceSvcClient().base, "http://fallback:8787");
    process.env.VOICE_SVC_BASE = "http://primary:8787/";
    assert.equal(createVoiceSvcClient().base, "http://primary:8787");
  } finally {
    process.env = saved;
  }
});
