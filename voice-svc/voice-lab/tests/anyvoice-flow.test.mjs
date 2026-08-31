// 임의 base 감정성우 흐름의 순수 부품 시험 — 네트워크도 자식 프로세스도 없다.
// 다루는 것: base 오버라이드(config 파생), neutral 승격 상태 전이, 클립 검토 결정,
// 화자 보정 아티팩트(쌍 구성·검증·로드).

import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { join } from "node:path";

import { PIPELINE_ROOT } from "../lib/paths.mjs";
import {
  applyBaseOverride, loadPipelineConfig, validatePipelineConfig,
} from "../lib/pipeline-config.mjs";
import {
  applyPromotion, completePromotion, promotionBlocksAxis, promotionMode,
} from "../generation/promotion.mjs";
import {
  applyClipDecisions, effectiveTargetClips, needsReview, undecidedClipIds, usableClips,
} from "../generation/clip-review.mjs";
import {
  CALIBRATION_EMBEDDING_MODEL, buildCalibrationPairs, calibrationStateFromArtifact,
  validateCalibrationArtifact,
} from "../lib/speaker-calibration.mjs";
import { reanchorThreshold } from "../lib/threshold.mjs";

const CONFIG_DIR = join(PIPELINE_ROOT, "generation", "config");

async function loadRawConfig(name) {
  return JSON.parse(await readFile(join(CONFIG_DIR, `pipeline-config.${name}.json`), "utf8"));
}

// ---------------------------------------------------------------- base 오버라이드

test("anyvoice 세트는 스키마 검증을 통과하고 promotion·human_review가 켜져 있다", async () => {
  const config = await loadPipelineConfig(join(CONFIG_DIR, "pipeline-config.anyvoice.json"));
  assert.equal(config.base.promotion, "neutral_clone");
  assert.equal(config.emotion_loop.human_review, true);
  assert.equal(config.base.reference_id, undefined, "base ID는 잡이 주입한다");
});

test("applyBaseOverride: set_name·output_file이 base별 접미사로 파생되고 원본은 불변", async () => {
  const config = await loadRawConfig("3ai");
  const next = applyBaseOverride(config, {
    reference_id: "abcd1234ef567890", voice_actor_name: "새-성우",
  });
  assert.equal(next.base.reference_id, "abcd1234ef567890");
  assert.equal(next.set_name, "3ai-babcd1234");
  assert.equal(next.output_file, "generation/artifacts/emotion-voices.3ai-babcd1234.json");
  assert.equal(next.voice_actor_name, "새-성우");
  // 원본 config는 손대지 않는다.
  assert.equal(config.set_name, "3ai");
  assert.equal(config.base.reference_id, "43910d602c1d464fa501fccddd3da386");
  assert.equal(config.voice_actor_name, "3-ai");
});

test("applyBaseOverride: 오버라이드가 없으면 같은 객체를 그대로 돌려준다", async () => {
  const config = await loadRawConfig("3ai");
  assert.equal(applyBaseOverride(config, null), config);
  assert.equal(applyBaseOverride(config, {}), config);
});

test("applyBaseOverride: 형식이 틀리면 던진다", async () => {
  const config = await loadRawConfig("3ai");
  assert.throws(() => applyBaseOverride(config, { reference_id: "한글!" }), /reference_id/);
  assert.throws(() => applyBaseOverride(config, { reference_id: "ok123", voice_actor_name: "  " }), /voice_actor_name/);
});

test("config 검증: base.promotion과 emotion_loop.human_review의 형식", async () => {
  const config = await loadRawConfig("1ai");
  const withPromotion = structuredClone(config);
  withPromotion.base.promotion = "neutral_clone";
  validatePipelineConfig(withPromotion);
  const bad = structuredClone(config);
  bad.base.promotion = "always";
  assert.throws(() => validatePipelineConfig(bad), /promotion/);
  const badReview = structuredClone(config);
  badReview.emotion_loop.human_review = "yes";
  assert.throws(() => validatePipelineConfig(badReview), /human_review/);
});

test("config 검증: calibration.sort_by 필수, artifact는 비어 있지 않은 문자열", async () => {
  const config = await loadRawConfig("1ai");
  const noSort = structuredClone(config);
  delete noSort.calibration.sort_by;
  assert.throws(() => validatePipelineConfig(noSort), /sort_by/);
  const withArtifact = structuredClone(config);
  withArtifact.calibration.artifact = "data/calibration/speaker-calibration.ja.json";
  validatePipelineConfig(withArtifact);
  const emptyArtifact = structuredClone(config);
  emptyArtifact.calibration.artifact = "";
  assert.throws(() => validatePipelineConfig(emptyArtifact), /artifact/);
});

// ---------------------------------------------------------------- neutral 승격

function designState() {
  return {
    design: {
      base_reference_id: "external-base-id",
      centroid_path: "/runs/r/design/centroid/base-centroid.json",
      t_op_final: 0.71,
      reanchor: { ok: true, t_op: 0.71 },
      ko_within: { mean: 0.8, p10: 0.75 },
    },
  };
}

test("applyPromotion: pre_promotion 스냅샷을 남기고 base를 바꾸되 done은 아직 아니다", () => {
  const state = designState();
  const result = applyPromotion(state, { neutralReferenceId: "neutral-clone-id", at: "2026-08-20T00:00:00Z" });
  assert.equal(result.applied, true);
  assert.equal(state.design.base_reference_id, "neutral-clone-id");
  assert.equal(state.design.pre_promotion.base_reference_id, "external-base-id");
  assert.equal(state.design.pre_promotion.t_op_final, 0.71);
  assert.deepEqual(state.design.promotion, {
    done: false, source: "external-base-id", promoted_to: "neutral-clone-id", at: "2026-08-20T00:00:00Z",
  });
  // centroid·t_op은 여기서 건드리지 않는다.
  assert.equal(state.design.t_op_final, 0.71);

  completePromotion(state);
  assert.equal(state.design.promotion.done, true);
});

test("applyPromotion: 재적용은 no-op, 다른 대상이면 던진다", () => {
  const state = designState();
  applyPromotion(state, { neutralReferenceId: "neutral-clone-id" });
  const again = applyPromotion(state, { neutralReferenceId: "neutral-clone-id" });
  assert.equal(again.applied, false);
  assert.equal(state.design.pre_promotion.base_reference_id, "external-base-id", "스냅샷이 덮이지 않는다");
  assert.throws(() => applyPromotion(state, { neutralReferenceId: "other-id" }), /어긋/);
  assert.throws(() => applyPromotion(designState(), {}), /reference_id/);
});

test("promotionBlocksAxis: 승격 전에는 neutral만 진행할 수 있다", () => {
  const config = { base: { promotion: "neutral_clone" } };
  const state = designState();
  assert.equal(promotionMode(config), "neutral_clone");
  assert.equal(promotionMode({ base: {} }), "direct");
  assert.equal(promotionBlocksAxis(state, config, "neutral"), false);
  assert.equal(promotionBlocksAxis(state, config, "sad"), true);
  applyPromotion(state, { neutralReferenceId: "n" });
  assert.equal(promotionBlocksAxis(state, config, "sad"), true, "마킹만으로는 아직 막힌다");
  completePromotion(state);
  assert.equal(promotionBlocksAxis(state, config, "sad"), false);
  assert.equal(promotionBlocksAxis(designState(), { base: {} }, "sad"), false, "direct 모드는 막지 않는다");
});

// ---------------------------------------------------------------- 클립 검토

function reviewState() {
  return {
    emotions: {
      sad: {
        tts_used: 10,
        passed_clips: [
          { id: "sad-s0-a0", cosine: 0.8, duration_s: 6 },
          { id: "sad-s1-a0", cosine: 0.78, duration_s: 5 },
          { id: "sad-s2-a1", cosine: 0.75, duration_s: 7 },
        ],
      },
      happy: { tts_used: 64, passed_clips: [{ id: "happy-s0-a0", cosine: 0.8, duration_s: 6 }] },
    },
    review: { stage: "clips", pending: ["sad", "happy"] },
  };
}

test("결정 전에는 전부 미결이고, 목표는 usable 기준이다", () => {
  const state = reviewState();
  const record = state.emotions.sad;
  assert.deepEqual(undecidedClipIds(record), ["sad-s0-a0", "sad-s1-a0", "sad-s2-a1"]);
  assert.equal(needsReview(record), true);
  assert.equal(usableClips(record).length, 3);
  assert.equal(effectiveTargetClips(record, { target_clips: 16 }), 16);
});

test("applyClipDecisions: 승인·제외·추가 샘플링을 적용하고 state.review를 지운다", () => {
  const state = reviewState();
  const { applied, warnings } = applyClipDecisions(state, {
    sad: { approved: ["sad-s0-a0", "sad-s2-a1"], rejected: ["sad-s1-a0"], resample: 2 },
    happy: { approved: ["happy-s0-a0"], rejected: [] },
  }, { perEmotionCap: 64, at: "2026-08-20T01:00:00Z" });

  assert.deepEqual(applied, ["sad", "happy"]);
  const sad = state.emotions.sad;
  assert.deepEqual(sad.review.approved, ["sad-s0-a0", "sad-s2-a1"]);
  assert.deepEqual(sad.review.rejected, ["sad-s1-a0"]);
  assert.equal(sad.review.extra_requested, 2);
  assert.equal(needsReview(sad), false);
  assert.deepEqual(usableClips(sad).map((clip) => clip.id), ["sad-s0-a0", "sad-s2-a1"], "제외는 목표에서 빠진다");
  assert.equal(effectiveTargetClips(sad, { target_clips: 16 }), 18, "추가 샘플링은 목표를 올린다");
  assert.equal(state.review, undefined, "검토 요청 표식은 소비된다");
  // happy는 cap 소진 상태지만 resample을 안 했으니 경고 없음
  assert.deepEqual(warnings, []);
});

test("applyClipDecisions: cap 소진 축의 추가 샘플링은 경고를 남긴다", () => {
  const state = reviewState();
  const { warnings } = applyClipDecisions(state, {
    happy: { approved: ["happy-s0-a0"], rejected: [], resample: 4 },
  }, { perEmotionCap: 64 });
  assert.equal(warnings.length, 1);
  assert.match(warnings[0], /happy/);
  assert.match(warnings[0], /캡/);
});

test("applyClipDecisions: 이전 결정과 병합되고 거절이 이긴다", () => {
  const state = reviewState();
  applyClipDecisions(state, { sad: { approved: ["sad-s0-a0"], rejected: [] } });
  // 재수집 후 두 번째 사이클 — 이전에 승인한 클립을 이번에 제외
  applyClipDecisions(state, { sad: { approved: ["sad-s1-a0"], rejected: ["sad-s0-a0"] } });
  const review = state.emotions.sad.review;
  assert.deepEqual(review.approved, ["sad-s1-a0"]);
  assert.deepEqual(review.rejected, ["sad-s0-a0"]);
});

test("applyClipDecisions: 모르는 축·모르는 클립·이상한 resample은 통째로 거절", () => {
  assert.throws(() => applyClipDecisions(reviewState(), { angry: { approved: [] } }), /알 수 없는 축/);
  assert.throws(() => applyClipDecisions(reviewState(), { sad: { approved: ["ghost-clip"] } }), /없는 클립/);
  assert.throws(() => applyClipDecisions(reviewState(), { sad: { approved: [], resample: -1 } }), /resample/);
  assert.throws(() => applyClipDecisions(reviewState(), {}), /비어/);
  assert.throws(() => applyClipDecisions(reviewState(), null), /객체/);
});

// ---------------------------------------------------------------- 보정 아티팩트

test("buildCalibrationPairs: same 전수 + 시드 고정 diff, 같은 성우끼리 diff 없음", () => {
  const clips = [];
  for (let v = 0; v < 3; v += 1) {
    for (let l = 0; l < 4; l += 1) clips.push({ id: `v${v}-l${l}`, voiceIndex: v });
  }
  const preparedIds = new Set(clips.map((clip) => clip.id));
  const first = buildCalibrationPairs({ clips, preparedIds, seed: 42, diffPairCount: 30 });
  const second = buildCalibrationPairs({ clips, preparedIds, seed: 42, diffPairCount: 30 });
  assert.equal(first.sameCount, 3 * 6, "성우당 C(4,2)=6");
  assert.equal(first.diffCount, 30);
  assert.deepEqual(first.pairs, second.pairs, "시드 고정 → 결정적");
  const voiceOf = (id) => id.split("-")[0];
  for (const pair of first.pairs) {
    if (pair.label === "diff") assert.notEqual(voiceOf(pair.a), voiceOf(pair.b));
    else assert.equal(voiceOf(pair.a), voiceOf(pair.b));
  }
  // 임베딩에서 탈락한 클립은 쌍에 못 들어간다
  const partial = buildCalibrationPairs({
    clips, preparedIds: new Set(["v0-l0", "v0-l1", "v1-l0"]), seed: 42, diffPairCount: 5,
  });
  assert.equal(partial.sameCount, 1);
});

const ARTIFACT = {
  version: 1,
  generated_at: "2026-08-20T00:00:00Z",
  t_op: 0.7046,
  eer: 0.1302,
  auc: 0.9571,
  threshold_eer: 0.4802,
  same: { mean: 0.82, std: 0.05, n: 1400 },
  diff: { mean: 0.18, std: 0.07, n: 3000 },
  meta: {
    embedding: CALIBRATION_EMBEDDING_MODEL,
    script: "voice-lab/assets/calibration-script-ja.json",
    search: { language: "ja", sort_by: "task_count" },
    voices: [{ reference_id: "abc", title: "성우", task_count: 1 }],
    params: { margin: 0.05, sigma_mult: 3, seed: 20260807, diff_pair_count: 3000 },
  },
};

const ARTIFACT_CONFIG = {
  calibration: { language: "ja", sort_by: "task_count", margin: 0.05, sigma_mult: 3 },
};

test("validateCalibrationArtifact: 합격과 차단", () => {
  const ok = validateCalibrationArtifact(structuredClone(ARTIFACT), ARTIFACT_CONFIG);
  assert.equal(ok.t_op, 0.7046);

  const noSame = structuredClone(ARTIFACT);
  delete noSame.same;
  assert.throws(() => validateCalibrationArtifact(noSame, ARTIFACT_CONFIG), /same/);

  const wrongVersion = structuredClone(ARTIFACT);
  wrongVersion.version = 2;
  assert.throws(() => validateCalibrationArtifact(wrongVersion, ARTIFACT_CONFIG), /version/);

  const wrongLanguage = structuredClone(ARTIFACT);
  wrongLanguage.meta.search.language = "ko";
  assert.throws(() => validateCalibrationArtifact(wrongLanguage, ARTIFACT_CONFIG), /차단/);

  const wrongMargin = structuredClone(ARTIFACT);
  wrongMargin.meta.params.margin = 0.1;
  assert.throws(() => validateCalibrationArtifact(wrongMargin, ARTIFACT_CONFIG), /margin/);
});

test("아티팩트에서 만든 state.calibration으로 재앵커링이 그대로 동작한다", () => {
  const calibration = calibrationStateFromArtifact(structuredClone(ARTIFACT), {
    path: "data/calibration/speaker-calibration.ja.json",
  });
  assert.equal(calibration.t_op, 0.7046);
  assert.equal(calibration.artifact.generated_at, "2026-08-20T00:00:00Z");
  assert.equal(calibration.voices.length, 1);

  // 재앵커링의 참조 필드(same.mean, diff.mean/std, threshold_eer)가 전부 살아 있다.
  const kept = reanchorThreshold({
    tOp: calibration.t_op, calibration,
    koWithin: { mean: 0.8, p10: 0.75 }, reanchorMargin: 0.02, margin: 0.05,
  });
  assert.equal(kept.ok, true);
  assert.equal(kept.adjusted, false);

  const adjusted = reanchorThreshold({
    tOp: calibration.t_op, calibration,
    koWithin: { mean: 0.7, p10: 0.6 }, reanchorMargin: 0.02, margin: 0.05,
  });
  assert.equal(adjusted.ok, true);
  assert.equal(adjusted.adjusted, true);
  const expected = 0.4802 * (0.7 / 0.82) + 0.05;
  assert.ok(Math.abs(adjusted.t_op - expected) < 1e-9);
});
