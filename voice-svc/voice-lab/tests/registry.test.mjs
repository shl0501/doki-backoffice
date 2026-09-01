// 레지스트리 순수 로직, 특히 프루닝 계약을 검사한다. 네트워크·외부 프로세스 없음.

import test from "node:test";
import assert from "node:assert/strict";

import {
  MAX_ACTIVE_PER_EMOTION, activeModels, addModel, bestActive, compositeScore,
  markInactive, nextVersion, protectedReferenceIds, pruneCandidates, setNameFor,
} from "../lib/registry.mjs";

const model = (version, referenceId, { gateMean = 0.9, active = true, battery = null } = {}) => ({
  version, reference_id: referenceId, title: `t${version}`, created_at: "2026-08-12T00:00:00Z",
  gate: { mean: gateMean, min: gateMean - 0.02, prosody_violations: 0 },
  battery, active, notes: null,
});

test("nextVersion: 활성 여부 무관하게 전체 최대 + 1", () => {
  const registry = { version: 1, emotions: { sad: [model(1, "a"), model(3, "b", { active: false })] } };
  assert.equal(nextVersion(registry, "sad"), 4);
  assert.equal(nextVersion(registry, "happy"), 1);
});

test("compositeScore: 배터리가 있으면 게이트보다 우선하고 억양 위반이 감점된다", () => {
  const gateOnly = model(1, "a", { gateMean: 0.95 });
  const withBattery = model(2, "b", {
    gateMean: 0.99, battery: { speaker_mean: 0.8, judged: 10, prosody_violations: 1 },
  });
  assert.equal(compositeScore(gateOnly), 0.95);
  // 0.8 - 2×(1/10) = 0.6 — 배터리가 있으면 게이트 값(0.99)을 쓰지 않는다
  assert.ok(Math.abs(compositeScore(withBattery) - 0.6) < 1e-12);
});

test("pruneCandidates: 상한 이내면 빈 배열", () => {
  const registry = { version: 1, emotions: { sad: [model(1, "a"), model(2, "b")] } };
  assert.deepEqual(pruneCandidates(registry, "sad", {}), []);
});

test("pruneCandidates: 초과분을 최저 점수부터, 보호 대상은 제외", () => {
  const entries = [
    model(1, "worst", { gateMean: 0.80 }),
    model(2, "low", { gateMean: 0.85 }),
    model(3, "mid", { gateMean: 0.90 }),
    model(4, "good", { gateMean: 0.93 }),
    model(5, "better", { gateMean: 0.95 }),
    model(6, "best", { gateMean: 0.97 }),
    model(7, "extra", { gateMean: 0.96 }),
  ];
  const registry = { version: 1, emotions: { sad: entries } };
  // 활성 7, keep 5 → 2개가 후보. 최저 둘 = worst, low
  const candidates = pruneCandidates(registry, "sad", { keep: 5 });
  assert.deepEqual(candidates.map((m) => m.reference_id), ["worst", "low"]);
  // worst가 보호되면 그다음 최저가 후보가 된다
  const protectedRun = pruneCandidates(registry, "sad", { keep: 5, protectedId: "worst" });
  assert.deepEqual(protectedRun.map((m) => m.reference_id), ["low", "mid"]);
});

test("markInactive: 가역 — active만 끄고 사유를 덧붙이며 나머지는 보존", () => {
  const registry = { version: 1, emotions: { sad: [model(1, "a")] } };
  registry.emotions.sad[0].notes = "원래 메모";
  markInactive(registry, "sad", "a", "상한 초과");
  const entry = registry.emotions.sad[0];
  assert.equal(entry.active, false);
  assert.ok(entry.deleted_at);
  assert.equal(entry.notes, "원래 메모 | 상한 초과");
  assert.equal(entry.reference_id, "a", "reference_id는 그대로 — 되돌릴 수 있다");
  entry.active = true; // 원상복구 시나리오
  assert.deepEqual(activeModels(registry, "sad").map((m) => m.reference_id), ["a"]);
});

test("addModel 뒤 프루닝 흐름: 상한을 넘긴 등록이 최저점 비활성으로 이어진다", () => {
  const registry = { version: 1, emotions: {} };
  for (let index = 0; index < MAX_ACTIVE_PER_EMOTION; index += 1) {
    addModel(registry, "sad", {
      version: index + 1, reference_id: `m${index}`, title: `t${index}`,
      gate: { mean: 0.9 + index * 0.01, min: 0.88, prosody_violations: 0 },
    });
  }
  addModel(registry, "sad", {
    version: 6, reference_id: "new", title: "t6",
    gate: { mean: 0.99, min: 0.97, prosody_violations: 0 },
  });
  const candidates = pruneCandidates(registry, "sad", { protectedId: "new" });
  assert.equal(candidates.length, 1);
  assert.equal(candidates[0].reference_id, "m0", "최저 점수(0.90)가 첫 후보");
  markInactive(registry, "sad", candidates[0].reference_id, "자동");
  assert.equal(activeModels(registry, "sad").length, MAX_ACTIVE_PER_EMOTION);
});

test("bestActive: 활성 중 최고 점수, 전부 비활성이면 null", () => {
  const registry = {
    version: 1,
    emotions: { sad: [model(1, "a", { gateMean: 0.9 }), model(2, "b", { gateMean: 0.95 })] },
  };
  assert.equal(bestActive(registry, "sad").reference_id, "b");
  markInactive(registry, "sad", "a", "x");
  markInactive(registry, "sad", "b", "x");
  assert.equal(bestActive(registry, "sad"), null);
});

test("protectedReferenceIds: current Voice version의 모델 reference만 모은다", async () => {
  const api = {
    adminVoices: async () => ({ voices: [{ id: "v1", current_version_id: "published-1" }] }),
    voice: async () => ({
      versions: [{ id: "published-1", emotions: [{ emotion_model_id: "m1" }, { emotion_model_id: "m2" }] }],
      emotion_models: [
        { id: "m1", provider_reference_id: "ref-sad" },
        { id: "m2", provider_reference_id: "ref-happy" },
        { id: "draft-only", provider_reference_id: "not-protected" },
      ],
    }),
  };
  const ids = await protectedReferenceIds({ api });
  assert.deepEqual([...ids].sort(), ["ref-happy", "ref-sad"]);
});

test("protectedReferenceIds: 진열 세트가 없으면 빈 집합", async () => {
  const ids = await protectedReferenceIds({ api: { adminVoices: async () => ({ voices: [] }) } });
  assert.equal(ids.size, 0);
});

// ── 세트 이름 ───────────────────────────────────────────────────────────────

test("setNameFor: 설정이 명시한 이름을 그대로 쓴다", () => {
  assert.equal(setNameFor({ set_name: "1ai" }), "1ai");
  assert.equal(setNameFor({ set_name: "3ai" }), "3ai");
});

test("setNameFor: set_name 누락은 오류로 처리한다", () => {
  assert.throws(() => setNameFor({}), /set_name/);
  assert.throws(() => setNameFor(undefined), /set_name/);
  // 다른 설정 필드에서 세트 이름을 유추하지 않는다.
  assert.throws(() => setNameFor({ output_file: "emotion-voices.3ai.json" }), /set_name/);
});
