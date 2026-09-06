// 백오피스 원장 seed — 고정 UUID 와 voice-svc seed v3 와의 식별자 일치, CLI dry-run. DB 없음.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { seedPublishPayload, validateVoiceSeed } from "../lib/voice-seed.mjs";

// voice-svc 의 seed v3(server/database/seed-data/voice-profiles)와 같은 값이어야 한다 — 두 원장이 같은 성우를 가리킨다.
const FILES = {
  "1ai.json": { voiceId: "61a12029-bc92-4753-97b5-1eb3c71b962c", voiceVersionId: "b6eb6bcf-ad02-4610-a88f-4842c4abd3e8" },
  "3ai.json": { voiceId: "8c714355-5555-471e-a565-b09c7c2edb50", voiceVersionId: "7711ea50-e047-42e2-b2ca-3673f447a490" },
};

function load(file) {
  return JSON.parse(readFileSync(new URL(`../database/seed-data/voices/${file}`, import.meta.url), "utf8"));
}

test("seed 는 voice-svc seed v3 와 같은 voice_id·voice_version_id 를 쓰고 감정 7개가 전부 발행본이다", () => {
  const all = new Set();
  for (const [file, expected] of Object.entries(FILES)) {
    const seed = validateVoiceSeed(load(file));
    assert.equal(seed.voice_id, expected.voiceId);
    assert.equal(seed.publication.voice_version_id, expected.voiceVersionId);
    assert.equal(seed.publication.version, 1);
    assert.equal(seed.baseline.version, 1);
    assert.equal(seed.emotions.length, 7);
    const neutral = seed.emotions.find((entry) => entry.emotion === "neutral");
    assert.equal(neutral.model.provider_reference_id, seed.baseline.provider_reference_id, "baseline 은 neutral 프로필의 Fish 참조다");
    for (const id of [seed.voice_id, seed.baseline.id, seed.publication.id, seed.publication.voice_version_id, ...seed.emotions.flatMap((e) => [e.id, e.model.id])]) {
      assert.equal(all.has(id), false, `${file} UUID 가 겹치면 안 된다: ${id}`);
      all.add(id);
    }
  }
});

test("seedPublishPayload 는 voice-svc publish 계약 모양이다 — source.publication_id 가 곧 멱등 키", () => {
  const seed = load("1ai.json");
  const payload = seedPublishPayload(seed);
  assert.equal(payload.name, "1-ai");
  assert.deepEqual(Object.keys(payload.baseline), ["id", "version", "provider", "provider_reference_id"]);
  assert.equal(payload.emotions.length, 7);
  assert.deepEqual(Object.keys(payload.emotions[0].model), ["id", "version", "provider", "provider_reference_id"]);
  assert.deepEqual(payload.source, { publication_id: seed.publication.id, draft_id: null, draft_revision: null });
  assert.equal(payload.published_by, "seed");
});

test("검증은 UUID·분류 근거·중복을 거절한다", () => {
  const bad = load("1ai.json");
  bad.voice_id = "not-a-uuid";
  assert.throws(() => validateVoiceSeed(bad), /voice_id/);
  const empty = load("1ai.json");
  empty.emotions[0].best_for = [];
  assert.throws(() => validateVoiceSeed(empty), /best_for/);
  const duplicate = load("1ai.json");
  duplicate.emotions[1].model.id = duplicate.emotions[0].model.id;
  assert.throws(() => validateVoiceSeed(duplicate), /중복 model id/);
  const v2 = load("1ai.json");
  v2.version = 2;
  assert.throws(() => validateVoiceSeed(v2), /version은 1/);
});

test("Seed CLI dry-run 은 DB 없이 고정 UUID 두 개와 14개 감정을 검증한다", () => {
  const command = fileURLToPath(new URL("../commands/seed-voices.mjs", import.meta.url));
  const result = spawnSync(process.execPath, [command, "--dry-run"], { encoding: "utf8" });
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /61a12029-bc92-4753-97b5-1eb3c71b962c/);
  assert.match(result.stdout, /8c714355-5555-471e-a565-b09c7c2edb50/);
  assert.match(result.stdout, /합계 Voice 2 · 감정 14/);
});
