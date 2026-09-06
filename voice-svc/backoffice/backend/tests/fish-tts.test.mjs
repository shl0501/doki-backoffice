// 후보 청취의 Fish 요청 조립과 호출. 레시피가 정본이고 기본값을 지어내지 않는다.

import assert from "node:assert/strict";
import test from "node:test";

import { buildAuditionRequest, requestSpeech } from "../adapters/fish-tts.mjs";
import { createVoiceAudition } from "../services/voice-audition.mjs";

const RECIPE = {
  recipe_version: "2026-08-21.1", endpoint: "https://api.fish.audio/v1/tts", model: "s2.1-pro-free",
  request: { format: "mp3", normalize: true, prosody: { volume: 0 } },
  evaluation_defaults: { temperature: 0.3, top_p: 0.4 },
};

test("buildAuditionRequest: 레시피 몸통 위에 text·reference_id 를 얹고 온도는 evaluation_defaults 로 채운다", () => {
  const request = buildAuditionRequest({ recipe: RECIPE, text: "안녕", referenceId: "ref-1", prosody: { speed: 0.9 } });
  assert.deepEqual(request, {
    format: "mp3", normalize: true, text: "안녕", reference_id: "ref-1", temperature: 0.3, top_p: 0.4,
    prosody: { volume: 0, speed: 0.9 },
  });
  const explicit = buildAuditionRequest({ recipe: RECIPE, text: "x", referenceId: "r", temperature: 0.7, topP: 0.9 });
  assert.equal(explicit.temperature, 0.7);
  assert.equal(explicit.top_p, 0.9);
  assert.throws(() => buildAuditionRequest({ recipe: { model: "m" }, text: "x", referenceId: "r" }), /레시피/);
  assert.throws(() => buildAuditionRequest({ recipe: RECIPE, text: "  ", referenceId: "r" }), /text/);
});

test("requestSpeech: Bearer·model 헤더로 POST 하고 스트림을 돌려준다; 키 없음 503, Fish 오류 502", async () => {
  const seen = [];
  const fetchImpl = async (url, init) => {
    seen.push([url, init.headers, JSON.parse(init.body)]);
    return new Response(new Uint8Array([9]), { status: 200, headers: { "content-type": "audio/mpeg" } });
  };
  const speech = await requestSpeech({ apiKey: "k", endpoint: RECIPE.endpoint, model: RECIPE.model, request: { text: "x" }, fetchImpl });
  assert.equal(speech.contentType, "audio/mpeg");
  assert.ok(speech.body);
  assert.equal(seen[0][1].Authorization, "Bearer k");
  assert.equal(seen[0][1].model, "s2.1-pro-free");

  await assert.rejects(requestSpeech({ apiKey: null, endpoint: "e", model: "m", request: {}, fetchImpl }), (error) => error.status === 503);
  const failing = async () => new Response("quota", { status: 429, statusText: "Too Many" });
  await assert.rejects(requestSpeech({ apiKey: "k", endpoint: "e", model: "m", request: {}, fetchImpl: failing }), (error) => error.status === 502 && error.upstream_status === 429);
});

test("audition 서비스: 대상 조회 → 레시피 → 합성, 귀속 헤더; 키 없음은 대상 조회 전에 503", async () => {
  const calls = [];
  const ledger = { auditionTarget: async (id, body) => { calls.push(["target", id, body]); return { voice_id: id, kind: "emotion_model", emotion_model_id: "m-1", provider_reference_id: "ref-m", prosody: { speed: 0.95 } }; } };
  const voiceSvc = { recipe: async () => RECIPE };
  const synthesize = async ({ apiKey, endpoint, model, request }) => { calls.push(["synth", apiKey, endpoint, model, request]); return { contentType: "audio/mpeg", body: "stream" }; };

  const speech = await createVoiceAudition({ ledger, voiceSvc, apiKey: "k", synthesize }).speak("v-1", { text: "안녕", emotion_model_id: "m-1" });
  assert.equal(speech.headers["x-emotion-model-id"], "m-1");
  assert.equal(speech.headers["x-tts-reference-id"], "ref-m");
  assert.equal(speech.headers["x-recipe-version"], "2026-08-21.1");
  assert.deepEqual(calls[1][4].prosody, { volume: 0, speed: 0.95 });

  const noKey = createVoiceAudition({ ledger, voiceSvc, apiKey: null, synthesize });
  await assert.rejects(noKey.speak("v-1", { text: "x", baseline_id: "b" }), (error) => error.status === 503);
  const missing = createVoiceAudition({ ledger: { auditionTarget: async () => null }, voiceSvc, apiKey: "k", synthesize });
  await assert.rejects(missing.speak("v-1", { text: "x", baseline_id: "b" }), (error) => error.status === 404);
  await assert.rejects(noKey.speak("v-1", { emotion_model_id: "m" }), (error) => error.status === 503);
});
