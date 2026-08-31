// 인수 증거 수집의 순수 로직 검사 — 네트워크·Python 없이 돈다.

import test from "node:test";
import assert from "node:assert/strict";

import {
  EVIDENCE_SIGN_RATE_MARK, buildAcceptanceEvidence,
  classifyAgainstBand, envelopeBand, matchingIntensityBands,
} from "../lib/acceptance.mjs";

// ── fixture ────────────────────────────────────────────────────────────────

/** 사람 배우 기준표의 최소 골격 — 대역·잡음 바닥·축 매핑. */
const reference = {
  axis_mapping: {
    neutral: "neutral", angry: "angry", happy: "happy", anxious: "fearful",
    sad: "sad", affectionate: null, wistful: null,
  },
  repetition_noise: {
    neutral: {
      f0_median_hz: { median_abs: 5.24 },
      intensity_mean_db: { median_abs: 0.85 },
      voiced_rate_hz: { median_abs: 0.27 },
    },
  },
  emotions: [
    {
      emotion: "angry", intensity: "normal",
      per_feature: { f0_median_hz: { n: 90, q25: 20, q75: 60 } },
    },
    {
      emotion: "angry", intensity: "strong",
      per_feature: { f0_median_hz: { n: 90, q25: 50, q75: 120 } },
    },
    {
      emotion: "sad", intensity: "normal",
      per_feature: { f0_median_hz: { n: 90, q25: -12, q75: 10 } },
    },
    {
      emotion: "sad", intensity: "strong",
      per_feature: { f0_median_hz: { n: 90, q25: 18, q75: 75 } },
    },
  ],
};

const ANCHOR = { ok: true, f0_median_hz: 200, intensity_mean_db: 60, voiced_rate_hz: 4 };

/** 지표별 델타(스칼라 또는 12개 배열)로 12짝을 만든다 — anchor는 중립 성우+같은 태그. */
function pairs(deltas) {
  return Array.from({ length: 12 }, (_, index) => {
    const target = { ok: true };
    for (const [feature, value] of Object.entries(deltas)) {
      target[feature] = ANCHOR[feature] + (Array.isArray(value) ? value[index] : value);
    }
    return { text_id: `l${index}`, target, anchor: ANCHOR };
  });
}

// ── 증거의 계약 ────────────────────────────────────────────────────────────

test("증거 리포트에 합불 필드가 없다 — 판정 주체는 사람", () => {
  const evidence = buildAcceptanceEvidence({
    axis: "angry",
    pairedRows: pairs({ f0_median_hz: 30, intensity_mean_db: 3, voiced_rate_hz: 0.5 }),
    reference,
  });
  assert.equal(evidence.verdict_by, "human");
  assert.equal("passed" in evidence, false);
  assert.equal("verdict" in evidence, false);
  for (const cell of Object.values(evidence.per_feature)) {
    assert.equal("agreed" in cell, false, "지표 수준에도 합불이 없다");
  }
  assert.equal(EVIDENCE_SIGN_RATE_MARK, 0.75, "부호율 눈금은 0.75다");
});

test("중립 성우와 모르는 축은 증거 수집 대상이 아니다 — 던진다", () => {
  assert.throws(() => buildAcceptanceEvidence({ axis: "neutral", pairedRows: [], reference }), /비교 원점/);
  assert.throws(() => buildAcceptanceEvidence({ axis: "unknown", pairedRows: [], reference }), /비교 원점|등록/);
});

// ── 지표별 증거 ────────────────────────────────────────────────────────────

test("지표 증거: Δ요약·기대방향 부호율·잡음 바닥 대비·대역 위치가 남는다", () => {
  const evidence = buildAcceptanceEvidence({
    axis: "angry",
    pairedRows: pairs({ f0_median_hz: 30, intensity_mean_db: 3, voiced_rate_hz: 0.5 }),
    reference,
  });
  const f0 = evidence.per_feature.f0_median_hz;
  assert.equal(f0.n, 12);
  assert.equal(f0.median, 30);
  assert.equal(f0.sign_rate, 1);
  assert.equal(f0.noise_floor, 5.24);
  assert.equal(f0.above_noise, true);
  assert.equal(f0.envelope.placement, "within"); // 사람 배우 [20,120] 안
  assert.deepEqual(evidence.flags, []);
});

test("하강 데이터는 상승 축에서 부호율 0으로 기록될 뿐 차단되지 않는다", () => {
  const evidence = buildAcceptanceEvidence({
    axis: "anxious",
    pairedRows: pairs({ f0_median_hz: -30, intensity_mean_db: -3, voiced_rate_hz: -0.5 }),
    reference,
  });
  assert.equal(evidence.per_feature.f0_median_hz.sign_rate, 0);
  assert.equal(evidence.per_feature.f0_median_hz.above_noise, true, "|중앙값|은 잡음 위 — 방향과 무관");
  assert.equal("passed" in evidence, false);
});

test("잡음 바닥 아래의 차이는 above_noise:false — 전 지표가 그러면 중립과 구분되지 않을 가능성 플래그", () => {
  const evidence = buildAcceptanceEvidence({
    axis: "angry",
    pairedRows: pairs({ f0_median_hz: 2, intensity_mean_db: 0.3, voiced_rate_hz: 0.1 }),
    reference,
  });
  assert.equal(evidence.per_feature.f0_median_hz.above_noise, false);
  assert.equal(evidence.flags.some((flag) => flag.includes("중립과 구분되지 않을 가능성")), true);
});

test("사람 강한 연기 대역을 문헌 방향으로 넘으면 강도 과잉 플래그 — 차단이 아니라 청취 재촉", () => {
  const evidence = buildAcceptanceEvidence({
    axis: "angry",
    pairedRows: pairs({ f0_median_hz: 150, intensity_mean_db: 3, voiced_rate_hz: 0.5 }), // strong q75=120 초과
    reference,
  });
  assert.equal(evidence.flags.some((flag) => flag.includes("강도 과잉")), true);
  assert.equal(evidence.per_feature.f0_median_hz.envelope.placement, "above");
});

test("강도 과잉 플래그: 강한 대역이 문헌 방향과 반대인 축(sad)에서는 달지 않는다", () => {
  // fixture의 sad 대역: normal [-12,10], strong [18,75] — 강한 대역이 기대 방향(하강)과 반대다.
  const evidence = buildAcceptanceEvidence({
    axis: "sad",
    pairedRows: pairs({ f0_median_hz: -30, intensity_mean_db: -2, voiced_rate_hz: -0.3 }),
    reference,
  });
  assert.equal(evidence.flags.some((flag) => flag.includes("강도 과잉")), false);
});

test("측정 가능한 지표가 2개 미만이면 증거 부족 플래그", () => {
  const rows = Array.from({ length: 12 }, (_, index) => ({
    text_id: `l${index}`, target: { ok: true, f0_median_hz: 230 }, anchor: ANCHOR,
  }));
  const evidence = buildAcceptanceEvidence({ axis: "angry", pairedRows: rows, reference });
  assert.equal(evidence.flags.some((flag) => flag.includes("증거가 부족")), true);
});

test("sad: 강도 대역 표시가 남는다 — 가라앉음(normal)인지 격함(strong)인지", () => {
  const evidence = buildAcceptanceEvidence({
    axis: "sad",
    pairedRows: pairs({ f0_median_hz: 45, intensity_mean_db: -2, voiced_rate_hz: 0.1 }),
    reference,
  });
  assert.deepEqual(evidence.per_feature.f0_median_hz.intensity_bands, ["strong"]);
});

test("기준 없는 축(affectionate·wistful): 빈자리를 채우지 않고 그대로 드러낸다", () => {
  const evidence = buildAcceptanceEvidence({
    axis: "affectionate",
    pairedRows: pairs({ f0_median_hz: -10, intensity_mean_db: -1, voiced_rate_hz: -0.1 }),
    reference,
  });
  assert.equal(evidence.corpus_emotion, null);
  assert.equal(evidence.per_feature.f0_median_hz.envelope, null);
  assert.equal(evidence.per_feature.f0_median_hz.above_noise, true, "잡음 바닥은 기준표 없이도 계산된다");
});

// ── 감정 대본 자산 ─────────────────────────────────────────────

test("감정 대본 자산: 6축 × 6문장 · 45~70자 · 중립 인수 대본과 미중복", async () => {
  const { readFile } = await import("node:fs/promises");
  const { join, dirname } = await import("node:path");
  const { fileURLToPath } = await import("node:url");
  const root = join(dirname(fileURLToPath(import.meta.url)), "..");
  const emotional = JSON.parse(await readFile(join(root, "assets", "acceptance-emotional-script-ko.json"), "utf8"));
  const neutral = JSON.parse(await readFile(join(root, "assets", "acceptance-script-ko.json"), "utf8"));

  const axes = Object.keys(emotional.lines).sort();
  assert.deepEqual(axes, ["affectionate", "angry", "anxious", "happy", "sad", "wistful"],
    "neutral 제외 6축 전부");
  for (const [axis, axisLines] of Object.entries(emotional.lines)) {
    assert.equal(axisLines.length, 6, `${axis} 문장 수`);
    for (const line of axisLines) {
      assert.ok(line.length >= 45 && line.length <= 70, `${axis} 길이 ${line.length}자: ${line.slice(0, 20)}…`);
      assert.ok(!/[\[\]]/.test(line), "태그 내장 금지");
      assert.ok(!neutral.lines.includes(line), "중립 인수 대본과 중복 금지");
    }
  }
  assert.match(emotional.note, /전용하지 않는다/, "용도 제한이 note에 적혀 있다");
});

// ── 대역 도우미 ────────────────────────────────────────────────────────────

test("envelope: 강도에 걸쳐 [min(q25), max(q75)] — 기준 없는 감정은 null", () => {
  const band = envelopeBand(reference.emotions, "angry", "f0_median_hz");
  assert.equal(band.lo, 20);
  assert.equal(band.hi, 120);
  assert.equal(envelopeBand(reference.emotions, "calm", "f0_median_hz"), null);
  assert.equal(classifyAgainstBand(30, band), "within");
  assert.equal(classifyAgainstBand(5, band), "below");
  assert.equal(classifyAgainstBand(150, band), "above");

  const sadBand = envelopeBand(reference.emotions, "sad", "f0_median_hz");
  assert.deepEqual(matchingIntensityBands(sadBand, 0), ["normal"]);
  assert.deepEqual(matchingIntensityBands(sadBand, 45), ["strong"]);
  assert.deepEqual(matchingIntensityBands(sadBand, 100), []);
});
