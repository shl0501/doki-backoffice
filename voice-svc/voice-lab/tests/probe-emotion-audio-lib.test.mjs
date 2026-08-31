import assert from "node:assert/strict";
import test from "node:test";

import {
  CONTRAST_FEATURES, axisAccuracy, centroidMatrix, chanceRate, collectPairs, dot,
  featureContrast, nearestAxis, pairDirection, runEligibility, segmentId, splitFitTest,
} from "../evaluation/analysis/emotion-audio-probe.mjs";

const unit = (values) => {
  const norm = Math.hypot(...values);
  return values.map((v) => v / norm);
};

test("세그먼트 id는 A/B 런의 파일 이름 규칙을 따른다", () => {
  assert.equal(segmentId({ letter: "A", repetition: 1, line_index: 0 }), "A-r1-l000");
  assert.equal(segmentId({ letter: "B", repetition: 2, line_index: 15 }), "B-r2-l015");
});

const MANIFEST = {
  lines: [{ text: "0번 줄" }, { text: "1번 줄" }, { text: "2번 줄" }],
  results: [
    { repetition: 1, letter: "A", condition: "baseline", line_index: 0, profile_id: "neutral", status: "passed" },
    { repetition: 1, letter: "B", condition: "routed", line_index: 0, profile_id: "sad", status: "passed" },
    // 짝이 안 맞는 줄 — routed만 있다
    { repetition: 1, letter: "B", condition: "routed", line_index: 1, profile_id: "angry", status: "passed" },
    // routed가 중립이라 비교 대상이 없다
    { repetition: 1, letter: "A", condition: "baseline", line_index: 2, profile_id: "neutral", status: "passed" },
    { repetition: 1, letter: "B", condition: "routed", line_index: 2, profile_id: "neutral", status: "passed" },
  ],
};

const AXES = ["neutral", "sad", "happy", "angry", "anxious", "affectionate", "wistful"];
const eligibilityOpts = { set: "3ai", axisIds: AXES, minRunId: "20260808-003629" };

test("오염된 A/B 런은 사유와 함께 걸러진다", () => {
  // 제외된 런은 사유와 함께 반환된다.
  const good = { profile_file: "…/fish-voice-profiles.3ai.json", results: [{ profile_id: "sad" }] };
  assert.deepEqual(
    runEligibility(good, { ...eligibilityOpts, runId: "20260808-011934" }),
    { ok: true, reason: null },
  );

  // ① 현재 축 집합에 없는 annoyed
  const stale = { ...good, results: [{ profile_id: "sad" }, { profile_id: "annoyed" }] };
  assert.match(runEligibility(stale, { ...eligibilityOpts, runId: "20260808-011934" }).reason, /폐기된 축.*annoyed/);

  // ② 세트 불일치
  const otherSet = { ...good, profile_file: "…/fish-voice-profiles.1ai.json" };
  assert.match(runEligibility(otherSet, { ...eligibilityOpts, runId: "20260808-011934" }).reason, /세트 불일치.*1ai/);

  // ③ 기준 시점(minRunId) 이전 런은 제외된다.
  assert.match(runEligibility(good, { ...eligibilityOpts, runId: "20260807-224046" }).reason, /모델 교체 이전/);
});

test("짝은 같은 문장의 baseline/routed가 둘 다 있을 때만 만든다", () => {
  const pairs = collectPairs(MANIFEST);
  assert.equal(pairs.length, 1);
  assert.deepEqual(pairs[0], {
    repetition: 1, line_index: 0, axis: "sad",
    baseline_id: "A-r1-l000", routed_id: "B-r1-l000", text: "0번 줄",
  });
});

test("실패한 세그먼트는 짝에 들어가지 않는다", () => {
  const withFailure = {
    ...MANIFEST,
    results: MANIFEST.results.map((row) => (row.line_index === 0 && row.condition === "routed" ? { ...row, status: "failed" } : row)),
  };
  assert.equal(collectPairs(withFailure).length, 0);
});

test("분할은 결정적이다 — 같은 입력이면 같은 fit/test", () => {
  const ids = { sad: ["c", "a", "d", "b"], happy: ["y", "x"] };
  const first = splitFitTest(ids);
  const second = splitFitTest(ids);
  assert.deepEqual(first, second);
  assert.deepEqual(first.fit.sad, ["a", "b"]);
  assert.deepEqual(first.test.sad, ["c", "d"]);
  // 클립이 하나뿐이어도 fit이 비지 않는다.
  assert.deepEqual(splitFitTest({ x: ["only"] }).fit.x, ["only"]);
});

test("코사인은 단위 벡터의 내적이고 차원이 다르면 즉시 실패한다", () => {
  assert.equal(dot(unit([1, 0]), unit([1, 0])), 1);
  assert.ok(Math.abs(dot(unit([1, 0]), unit([0, 1]))) < 1e-12);
  assert.throws(() => dot([1, 0], [1, 0, 0]), /차원이 다릅니다/);
});

test("가장 가까운 축과 2위와의 마진을 같이 준다", () => {
  const centroids = { sad: unit([1, 0]), happy: unit([0, 1]) };
  const match = nearestAxis(unit([1, 0.2]), centroids);
  assert.equal(match.axis, "sad");
  assert.ok(match.margin > 0);
});

test("홀드아웃 정확도는 축별 혼동까지 남긴다", () => {
  const centroids = { sad: unit([1, 0]), happy: unit([0, 1]) };
  const vectors = {
    "s1": unit([1, 0.1]), "s2": unit([0.1, 1]),   // s2는 happy로 샌다
    "h1": unit([0, 1]),
  };
  const result = axisAccuracy({ sad: ["s1", "s2"], happy: ["h1"] }, vectors, centroids);
  assert.equal(result.total, 3);
  assert.equal(result.hits, 2);
  assert.deepEqual(result.perAxis.sad.confusedWith, { happy: 1 });
  // 벡터가 없는 id는 조용히 건너뛰되 분모에도 안 들어간다.
  assert.equal(axisAccuracy({ sad: ["없음"] }, vectors, centroids).total, 0);
});

test("축 간 행렬은 가장 붙은 쌍을 짚는다", () => {
  const { matrix, closest } = centroidMatrix({
    a: unit([1, 0, 0]), b: unit([0.99, 0.14, 0]), c: unit([0, 0, 1]),
  });
  assert.equal(matrix.a.a, 1);
  assert.deepEqual(closest.pair, ["a", "b"]);
  assert.ok(closest.score > 0.98);
});

test("짝 비교는 routed가 자기 축에 더 가까운 비율을 낸다", () => {
  const centroids = { sad: unit([1, 0]) };
  const vectors = {
    r1: unit([1, 0.1]), b1: unit([0.5, 1]),   // routed가 더 가깝다
    r2: unit([0.2, 1]), b2: unit([1, 0.05]),  // 뒤집힌 경우
  };
  const pairs = [
    { axis: "sad", routed_id: "r1", baseline_id: "b1" },
    { axis: "sad", routed_id: "r2", baseline_id: "b2" },
  ];
  const result = pairDirection(pairs, vectors, centroids);
  assert.equal(result.total, 2);
  assert.equal(result.closer, 1);
  assert.equal(result.rate, 0.5);
  assert.equal(result.perAxis.sad.total, 2);
  assert.ok(Number.isFinite(result.perAxis.sad.mean_delta));
});

test("음향 대조는 축별 평균 차이를 내고 측정 실패는 뺀다", () => {
  const features = {
    r1: { ok: true, f0_median_hz: 250, intensity_mean_db: 70, hnr_mean_db: 18 },
    b1: { ok: true, f0_median_hz: 230, intensity_mean_db: 65, hnr_mean_db: 20 },
    r2: { ok: false }, b2: { ok: true, f0_median_hz: 200 },
  };
  const contrast = featureContrast([
    { axis: "sad", routed_id: "r1", baseline_id: "b1" },
    { axis: "sad", routed_id: "r2", baseline_id: "b2" },
  ], features);
  assert.equal(contrast.sad.total, 1, "측정 실패한 짝은 세지 않는다");
  assert.equal(contrast.sad.mean.f0_median_hz, 20);
  assert.equal(contrast.sad.mean.intensity_mean_db, 5);
  assert.equal(contrast.sad.mean.hnr_mean_db, -2);
  // 한쪽에만 있는 필드는 지어내지 않는다.
  assert.equal(contrast.sad.mean.voiced_rate_hz, null);
  assert.ok(CONTRAST_FEATURES.includes("intensity_mean_db"));
});

test("무작위 기대치는 축 수에서 나온다", () => {
  assert.ok(Math.abs(chanceRate(7) - 1 / 7) < 1e-12);
  assert.equal(chanceRate(0), 0);
});
