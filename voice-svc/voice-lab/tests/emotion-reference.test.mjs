// 외부 기준표 집계의 순수 함수 검사. 네트워크·Python·ffmpeg 없이 돈다 —
// 손으로 계산할 수 있는 fixture만 쓴다.

import test from "node:test";
import assert from "node:assert/strict";

import {
  AXIS_TO_CORPUS_EMOTION, CORPUS_ADAPTERS, REFERENCE_FEATURES,
  axesWithoutReference, buildNeutralPairs, buildRepetitionPairs, mad, median,
  pairedDifferences, parseRavdessFilename, quantile, repetitionNoiseFloor,
  signTestP, summarizeBucket,
} from "../lib/emotion-reference.mjs";

// ─────────────────────────────────────────────────────────── 코퍼스 어댑터

test("RAVDESS 파일 이름: 일곱 칸을 메타데이터로 푼다", () => {
  const meta = parseRavdessFilename("03-01-06-01-02-01-12.wav");
  assert.deepEqual(meta, {
    speaker: "actor12", emotion: "fearful", intensity: "normal",
    text_id: "s02", take: "01", gender: "F",
  });
  // 배우 번호 홀수 = 남성
  assert.equal(parseRavdessFilename("03-01-01-01-01-01-11.wav").gender, "M");
  // 확장자가 없어도 같게 푼다
  assert.equal(parseRavdessFilename("03-01-04-02-01-02-03").emotion, "sad");
});

test("RAVDESS 파일 이름: 형식 밖은 null — 조용히 섞이지 않는다", () => {
  assert.equal(parseRavdessFilename("02-01-06-01-02-01-12.wav"), null, "영상(02)은 안 쓴다");
  assert.equal(parseRavdessFilename("03-02-06-01-02-01-12.wav"), null, "노래 채널(02)은 안 쓴다");
  assert.equal(parseRavdessFilename("03-01-09-01-02-01-12.wav"), null, "없는 감정 코드");
  assert.equal(parseRavdessFilename("03-01-06-03-02-01-12.wav"), null, "없는 강도 코드");
  assert.equal(parseRavdessFilename("03-01-06-01-02-01.wav"), null, "칸 수 부족");
  assert.equal(parseRavdessFilename("readme.txt"), null);
});

test("코퍼스 등록부: 어댑터가 계약을 갖춘다", () => {
  for (const [id, adapter] of Object.entries(CORPUS_ADAPTERS)) {
    assert.equal(adapter.id, id);
    assert.equal(typeof adapter.parse, "function");
    assert.ok(adapter.license, `${id} 라이선스 표기`);
    assert.ok(adapter.source, `${id} 출처`);
  }
});

// ─────────────────────────────────────────────────────────────── 짝 만들기

const entry = (id, speaker, emotion, text_id, take, intensity = "normal") =>
  ({ id, speaker, emotion, text_id, take, intensity });

test("짝 만들기: 화자·문장·회차가 같은 중립에만 붙는다", () => {
  const entries = [
    entry("n-a-s1-1", "A", "neutral", "s1", "1"),
    entry("sad-a-s1-1", "A", "sad", "s1", "1"),
    entry("hap-a-s1-1", "A", "happy", "s1", "1"),
    // 화자가 다르다 — A의 중립에 붙으면 안 된다
    entry("sad-b-s1-1", "B", "sad", "s1", "1"),
    // 문장이 다르다 — 붙으면 안 된다
    entry("sad-a-s2-1", "A", "sad", "s2", "1"),
  ];
  const { pairs, unpaired, neutral_count } = buildNeutralPairs(entries);
  assert.equal(neutral_count, 1);
  assert.equal(pairs.length, 2);
  assert.deepEqual(pairs.map((p) => p.target_id).sort(), ["hap-a-s1-1", "sad-a-s1-1"]);
  for (const pair of pairs) assert.equal(pair.neutral_id, "n-a-s1-1");
  // 짝이 없으면 버리고 사유를 남긴다 — 다른 중립에 억지로 붙이지 않는다
  assert.equal(unpaired.length, 2);
  assert.deepEqual(unpaired.map((u) => u.id).sort(), ["sad-a-s2-1", "sad-b-s1-1"]);
});

test("짝 만들기: 중립 자신은 짝의 대상이 되지 않는다", () => {
  const entries = [entry("n1", "A", "neutral", "s1", "1")];
  const { pairs, unpaired } = buildNeutralPairs(entries);
  assert.equal(pairs.length, 0);
  assert.equal(unpaired.length, 0);
});

test("반복짝: 같은 화자·감정·강도·문장의 테이크끼리만 짝이 된다", () => {
  const entries = [
    entry("a1", "A", "sad", "s1", "01"), entry("a2", "A", "sad", "s1", "02"),
    entry("b1", "A", "sad", "s2", "01"), entry("b2", "A", "sad", "s2", "02"),
    // 강도가 다르면 짝이 아니다
    entry("c1", "A", "angry", "s1", "01", "strong"), entry("c2", "A", "angry", "s1", "01", "normal"),
    // 홀로 남은 테이크
    entry("d1", "B", "happy", "s1", "01"),
  ];
  const { pairs, unpaired } = buildRepetitionPairs(entries);
  assert.equal(pairs.length, 2);
  assert.deepEqual(pairs.map((p) => [p.a_id, p.b_id]), [["a1", "a2"], ["b1", "b2"]]);
  assert.equal(unpaired.length, 3, "강도 불일치 2건(각각 홀로) + d1");
});

test("반복짝 잡음 바닥: |차이|의 중앙값 — 손계산과 맞는다", () => {
  const pairs = [
    { emotion: "neutral", intensity: "normal", key: "k1", a_id: "a1", b_id: "a2" },
    { emotion: "neutral", intensity: "normal", key: "k2", a_id: "b1", b_id: "b2" },
    { emotion: "neutral", intensity: "normal", key: "k3", a_id: "c1", b_id: "c2" },
  ];
  const measurements = new Map([
    ["a1", { ok: true, f0_median_hz: 200 }], ["a2", { ok: true, f0_median_hz: 204 }],   // |4|
    ["b1", { ok: true, f0_median_hz: 210 }], ["b2", { ok: true, f0_median_hz: 202 }],   // |8|
    ["c1", { ok: true, f0_median_hz: 220 }], ["c2", { ok: false }],                      // 측정 실패 — 제외
  ]);
  const floor = repetitionNoiseFloor(pairs, measurements, ["f0_median_hz"]);
  assert.equal(floor.f0_median_hz.n, 2);
  assert.equal(floor.f0_median_hz.median_abs, 6, "(4+8)/2");
});

// ─────────────────────────────────────────────────────────────── 기술통계

test("중앙값·사분위·MAD", () => {
  assert.equal(median([3, 1, 4, 2]), 2.5);
  assert.equal(median([3, 1, 2]), 2);
  assert.equal(median([]), null);
  assert.equal(quantile([1, 2, 3, 4], 0.25), 1.75);
  assert.equal(quantile([1, 2, 3, 4], 0.75), 3.25);
  // 중앙값 2.5, 절대편차 [1.5,0.5,0.5,1.5] → 중앙값 1.0
  assert.equal(mad([1, 2, 3, 4]), 1);
});

test("부호검정: 손계산과 맞는다", () => {
  // 전부 같은 부호 n=6 → 2 × 0.5^6 = 0.03125
  assert.equal(signTestP([1, 2, 3, 4, 5, 6]).p, 0.03125);
  assert.equal(signTestP([-1, -2, -3, -4, -5, -6]).p, 0.03125);
  // n=4에 3:1 → 2 × P(X≤1) = 2 × 5/16 = 0.625
  assert.ok(Math.abs(signTestP([1, 1, 1, -1]).p - 0.625) < 1e-12);
  // 반반이면 기각하지 않는다
  assert.equal(signTestP([1, -1]).p, 1);
  // 0은 세지 않는다(관례) — 남은 둘이 전부 양수라 n=2
  const withZero = signTestP([0, 0, 1, 2]);
  assert.equal(withZero.n, 2);
  assert.equal(withZero.positive, 2);
  // 잴 것이 없으면 기각하지 않는다
  assert.equal(signTestP([]).p, 1);
});

// ────────────────────────────────────────────────────────── 짝 차이 집계

test("짝 차이: 측정 실패한 짝은 빠지고, 지표별로 n이 따로 센다", () => {
  const pairs = [
    { emotion: "sad", intensity: "normal", key: "k1", neutral_id: "n1", target_id: "t1" },
    { emotion: "sad", intensity: "normal", key: "k2", neutral_id: "n2", target_id: "t2" },
    // 측정이 실패한 짝 — 통째로 빠진다
    { emotion: "sad", intensity: "normal", key: "k3", neutral_id: "n3", target_id: "t3" },
  ];
  const measurements = new Map([
    ["n1", { ok: true, f0_median_hz: 200, hnr_mean_db: 10 }],
    ["t1", { ok: true, f0_median_hz: 190, hnr_mean_db: 12 }],
    // t2는 hnr이 없다 — f0에서만 세고 hnr에서는 빠진다
    ["n2", { ok: true, f0_median_hz: 210, hnr_mean_db: 10 }],
    ["t2", { ok: true, f0_median_hz: 198, hnr_mean_db: null }],
    ["n3", { ok: true, f0_median_hz: 200 }],
    ["t3", { ok: false, reason: "voiced frames < 10" }],
  ]);

  const buckets = pairedDifferences(pairs, measurements, ["f0_median_hz", "hnr_mean_db"]);
  const bucket = buckets.get("sad|normal");
  assert.equal(bucket.pairs, 2, "측정 실패한 짝은 세지 않는다");
  assert.deepEqual(bucket.diffs.f0_median_hz, [-10, -12]);
  assert.deepEqual(bucket.diffs.hnr_mean_db, [2], "한 지표가 비어도 짝 전체를 버리지 않는다");
});

test("버킷 요약: 중앙값·부호 방향·일치율", () => {
  const bucket = {
    emotion: "sad", intensity: "normal", pairs: 5,
    diffs: { f0_median_hz: [-10, -12, -8, -14, 2] },
  };
  const summary = summarizeBucket(bucket, ["f0_median_hz"]);
  const cell = summary.per_feature.f0_median_hz;
  assert.equal(cell.n, 5);
  assert.equal(cell.median, -10);
  assert.equal(cell.sign_direction, -1, "다수가 내려갔다");
  assert.equal(cell.sign_rate, 0.8, "5개 중 4개가 같은 방향");
  assert.ok(cell.q25 < cell.median && cell.median < cell.q75);
});

test("버킷 요약: 잰 것이 없는 지표는 n=0으로 남고 지어내지 않는다", () => {
  const summary = summarizeBucket(
    { emotion: "happy", intensity: null, pairs: 0, diffs: {} }, ["f0_median_hz"],
  );
  assert.deepEqual(summary.per_feature.f0_median_hz, { n: 0 });
});

// ─────────────────────────────────────────────────── 빈자리를 드러내는가

test("표준 감정 범주에 없는 축은 비워 두고, 그 사실이 출력된다", () => {
  assert.deepEqual(axesWithoutReference("ravdess").sort(), ["affectionate", "wistful"]);
  // 인접 감정으로 대리하지 않는다 — null이어야 한다
  assert.equal(AXIS_TO_CORPUS_EMOTION.ravdess.affectionate, null);
  assert.equal(AXIS_TO_CORPUS_EMOTION.ravdess.wistful, null);
  // 매핑이 있는 축은 실제 코퍼스 감정 이름이어야 한다
  assert.equal(AXIS_TO_CORPUS_EMOTION.ravdess.anxious, "fearful");
});

test("기준 지표 목록에 각성 삼총사가 들어 있다", () => {
  for (const feature of ["f0_median_hz", "intensity_mean_db", "voiced_rate_hz"]) {
    assert.ok(REFERENCE_FEATURES.includes(feature), feature);
  }
});
