// 평가 TTS의 요청 조립 — 레시피 계약(docs/product-api-v1.md §GET /tts/recipe)대로인지. Fish에는 붙지 않는다(requestAudio를 주입한다).

import assert from "node:assert/strict";
import test from "node:test";

import { createTtsCaller } from "../evaluation/ab/tts.mjs";

const RECIPE = {
  recipe_version: "2026-08-21.1",
  endpoint: "https://api.fish.audio/v1/tts",
  model: "s2.1-pro-free",
  // 서버 계약의 예시 그대로 — 요청마다 갈리는 넷(text·reference_id·temperature·top_p)을 뺀 전부.
  request: {
    prosody: { speed: 1, volume: 0, normalize_loudness: true },
    chunk_length: 300, normalize: true, sample_rate: 44100, mp3_bitrate: 128,
    latency: "normal", max_new_tokens: 1024, repetition_penalty: 1.2,
    min_chunk_length: 50, condition_on_previous_chunks: true,
    early_stop_threshold: 1, format: "mp3",
  },
  evaluation_defaults: { temperature: 0.3, top_p: 0.4 },
};

const VOICE_SET = {
  set: "1-ai",
  baseline_profile_id: "neutral",
  profiles: [
    { id: "neutral", reference_id: "ref-neutral", model_version_id: "mv-neutral" },
    { id: "sad", reference_id: "ref-sad", prosody: { speed: 0.95 } },
    { id: "ghost", reference_id: null },
  ],
};

// requestAudio가 성공했을 때의 반환 모양(#shared 계약)만 흉내 낸다.
function fakeRequestAudio(seen) {
  return async (args) => {
    seen.push(args);
    return {
      status: "passed",
      started_at: "2026-08-21T00:00:00.000Z",
      output: args.outputPath,
      request: args.request,
      bytes: 100,
      sha256: "deadbeef",
      content_type: "audio/mpeg",
      headers_ms: 10,
      first_audio_ms: 20,
      total_ms: 30,
      chunk_count: 2,
      probe: { available: true },
    };
  };
}

const direct = (extra = {}) => createTtsCaller({
  recipe: RECIPE, voiceSet: VOICE_SET, apiKey: "fish-key", ...extra,
});

// ── 전제 ────────────────────────────────────────────────────────────────────

test("레시피 없이는 기본값을 지어내지 않고 던진다", () => {
  assert.throws(() => createTtsCaller({ recipe: null, voiceSet: VOICE_SET, apiKey: "fish-key" }), /레시피/);
  assert.throws(
    () => createTtsCaller({ recipe: { ...RECIPE, request: undefined }, voiceSet: VOICE_SET, apiKey: "fish-key" }),
    /request/,
  );
});

test("이 저장소 .env의 키를 요구한다", () => {
  assert.throws(() => createTtsCaller({ recipe: RECIPE, voiceSet: VOICE_SET, apiKey: undefined }), /FISH_AUDIO_API_KEY/);
});

// ── 직접 요청 조립 ──────────────────────────────────────────────────────────

test("요청 몸통은 recipe.request에 줄·성우·샘플링과 prosody 병합만 얹는다", async () => {
  const seen = [];
  const caller = direct({ requestAudioImpl: fakeRequestAudio(seen) });
  const { payload, record } = caller.prepare({ profileId: "sad", text: "[sad] 줄.", temperature: 0.3, topP: 0.4 });

  assert.deepEqual(payload, {
    ...RECIPE.request,
    text: "[sad] 줄.", reference_id: "ref-sad",
    // 계약: { ...recipe.request.prosody, ...프로필.prosody } — 프로필은 키 단위로만 덮는다.
    prosody: { speed: 0.95, volume: 0, normalize_loudness: true },
    temperature: 0.3, top_p: 0.4,
  });
  assert.deepEqual(RECIPE.request.prosody, { speed: 1, volume: 0, normalize_loudness: true }, "레시피 원본을 물들이지 않는다");
  // 제품 API 전용 필드는 Fish로 나가지 않는다.
  for (const forbidden of ["set", "profile_id", "model", "model_id", "tts_via", "recipe_version"]) {
    assert.ok(!(forbidden in payload), `${forbidden}는 Fish 페이로드에 실리지 않는다`);
  }

  const outcome = await caller.send({ payload, record, outputPath: "out.mp3" });
  assert.deepEqual(seen, [{
    endpoint: "https://api.fish.audio/v1/tts",
    apiKey: "fish-key",
    model: "s2.1-pro-free",
    request: payload,
    outputPath: "out.mp3",
  }], "endpoint·model 헤더는 레시피에서 온다");
  assert.equal(outcome.status, "passed");
  assert.equal(outcome.audio_asset_id, null, "직접 런은 제품 asset이 없다");
  assert.equal(outcome.request, record, "런 기록에는 record가 남는다");
});

test("prosody 없는 성우는 레시피의 prosody 기반값 그대로 간다", () => {
  const { payload } = direct().prepare({ profileId: "neutral", text: "줄.", temperature: 0.3, topP: 0.4 });
  assert.deepEqual(payload.prosody, { speed: 1, volume: 0, normalize_loudness: true });
  assert.equal(payload.reference_id, "ref-neutral");
});

test("런 기록에는 경로·레시피 버전·귀속 필드가 남는다", () => {
  const neutral = direct().prepare({ profileId: "neutral", text: "줄.", temperature: 0.3, topP: 0.4 }).record;
  assert.equal(neutral.tts_via, "direct");
  assert.equal(neutral.recipe_version, "2026-08-21.1");
  assert.equal(neutral.reference_id, "ref-neutral");
  assert.equal(neutral.model_version_id, "mv-neutral");
  // 원장에 제작 버전이 없으면 null이다.
  assert.equal(direct().prepare({ profileId: "sad", text: "줄.", temperature: 0.3, topP: 0.4 }).record.model_version_id, null);
});

test("--model은 레시피의 model을 덮어 헤더로 나간다", async () => {
  const seen = [];
  const caller = direct({ model: "s2-pro", requestAudioImpl: fakeRequestAudio(seen) });
  const { payload, record } = caller.prepare({ profileId: "neutral", text: "줄.", temperature: 0.3, topP: 0.4 });
  await caller.send({ payload, record, outputPath: "out.mp3" });
  assert.equal(seen[0].model, "s2-pro");
  assert.ok(!("model" in payload), "model은 헤더로만 간다");
});

test("세트에 없는 성우와 reference_id 없는 성우는 조립 단계에서 걸린다", () => {
  const caller = direct();
  assert.throws(() => caller.prepare({ profileId: "excited", text: "줄.", temperature: 0.3, topP: 0.4 }), /1-ai/);
  assert.throws(() => caller.prepare({ profileId: "ghost", text: "줄.", temperature: 0.3, topP: 0.4 }), /reference_id/);
});
