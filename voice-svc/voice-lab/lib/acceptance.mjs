// 인수 증거 조립(순수 계산). 생성·측정은 lib/acceptance-collect.mjs가 한다.
//
// 입력 짝:
//   대상(target) 전담 감정 성우 + 감정 태그  ┐ 같은 문장, 같은 태그 —
//   기준(anchor) 중립 성우      + 같은 태그  ┘ 다른 것은 성우뿐이다.
//
// 지표별로 Δ(대상 − 기준)의 중앙값·MAD, 문헌 기대 방향과의 부호 일치율,
// 사람 반복짝 잡음 바닥 대비, 사람 배우 대역 위치, 검토 플래그를 낸다.
// 합불 필드는 만들지 않는다.
// 눈금과 문장 수 12의 출처: voice-lab/docs/emotion/calibration.md §7

import { AXIS_AROUSAL } from "./emotion-gate.mjs";
import { REFERENCE_FEATURES, mad, median, signTestP } from "./emotion-reference.mjs";

/** 부호 경향이 섰다고 보는 리포트 눈금 — 12문장 중 9개(0.75). 판정선이 아니다. */
export const EVIDENCE_SIGN_RATE_MARK = 0.75;

const round = (value, digits = 3) => (Number.isFinite(value) ? Number(value.toFixed(digits)) : null);

/**
 * 사람 배우 대역 — 기준표(emotion-reference.*.json)의 감정 행에서
 * [min(q25), max(q75)]를 강도에 걸쳐 편다. 기준이 없는 감정은 null.
 */
export function envelopeBand(referenceEmotions, corpusEmotion, feature) {
  const rows = (referenceEmotions ?? []).filter((row) => row.emotion === corpusEmotion);
  const cells = rows.map((row) => row.per_feature?.[feature]).filter((cell) => cell?.n);
  if (!cells.length) return null;
  const byIntensity = {};
  for (const row of rows) {
    const cell = row.per_feature?.[feature];
    if (cell?.n) byIntensity[row.intensity ?? "-"] = { q25: cell.q25, q75: cell.q75 };
  }
  return {
    lo: Math.min(...cells.map((cell) => cell.q25)),
    hi: Math.max(...cells.map((cell) => cell.q75)),
    by_intensity: byIntensity,
  };
}

/** 값이 대역의 어디에 있나 — within | below | above. 대역이 없으면 null. */
export function classifyAgainstBand(value, band) {
  if (!band || !Number.isFinite(value)) return null;
  if (value < band.lo) return "below";
  if (value > band.hi) return "above";
  return "within";
}

/**
 * 값이 q25~q75 안에 드는 강도 이름들 — ["normal","strong"]의 부분집합.
 * 대역이 없거나 값이 유한하지 않으면 빈 배열.
 */
export function matchingIntensityBands(band, value) {
  if (!band?.by_intensity || !Number.isFinite(value)) return [];
  return Object.entries(band.by_intensity)
    .filter(([, range]) => value >= range.q25 && value <= range.q75)
    .map(([intensity]) => intensity);
}

/**
 * 인수 증거를 조립한다. 합불 필드는 만들지 않는다.
 *
 * @param axis       감정 축 id (AXIS_AROUSAL에 없는 축은 던진다 — neutral 포함)
 * @param pairedRows [{ text_id, target, anchor }] — target = 전담 성우+태그,
 *                   anchor = 중립 성우+같은 태그. 둘 다 prosody_check 행.
 * @param reference  emotion-reference.*.json 문서 (emotions·axis_mapping·repetition_noise)
 * @returns { axis, corpus_emotion, direction, pairs, per_feature, flags }
 *
 * 지표별로 남기는 것:
 *   median/mad        Δ(전담 − 중립)의 요약
 *   sign_rate         기대 방향으로 움직인 짝의 비율 (0이 아닌 Δ만 분모)
 *   p_sign            두쪽 부호검정 p값
 *   noise_floor       사람 반복짝 잡음 바닥 (기준표 repetition_noise.neutral)
 *   above_noise       |중앙값| ≥ 잡음 바닥인가. 바닥이 없으면 null
 *   envelope          사람 배우 대역 [lo, hi]와 그 안에서의 위치. 기준 없는 축은 null
 */
export function buildAcceptanceEvidence({ axis, pairedRows, reference }) {
  const rule = AXIS_AROUSAL[axis];
  if (!rule) throw new Error(`${axis}는 증거 수집 대상이 아니다 — 중립 성우는 비교 원점이고, 모르는 축은 등록부터`);
  const direction = rule.direction;
  const corpusEmotion = reference?.axis_mapping?.[axis] ?? null;
  const noiseFloors = reference?.repetition_noise?.neutral ?? {};

  const perFeature = {};
  const flags = [];
  for (const feature of REFERENCE_FEATURES) {
    const deltas = pairedRows
      .filter((row) => row.target?.ok !== false && row.anchor?.ok !== false)
      .map((row) => row.target?.[feature] - row.anchor?.[feature])
      .filter((delta) => Number.isFinite(delta));
    if (!deltas.length) { perFeature[feature] = { n: 0 }; continue; }

    const med = median(deltas);
    const test = signTestP(deltas);
    const expected = deltas.filter((delta) => delta * direction > 0).length;
    const nonzero = deltas.filter((delta) => delta !== 0).length;
    const floor = noiseFloors[feature]?.median_abs ?? null;
    const band = envelopeBand(reference?.emotions, corpusEmotion, feature);

    perFeature[feature] = {
      n: deltas.length,
      median: round(med),
      mad: round(mad(deltas)),
      sign_rate: round(nonzero ? expected / nonzero : 0, 3),
      p_sign: round(test.p, 6),
      noise_floor: floor,
      above_noise: Number.isFinite(floor) ? Math.abs(med) >= floor : null,
      envelope: band ? { lo: round(band.lo), hi: round(band.hi), placement: classifyAgainstBand(med, band) } : null,
      intensity_bands: matchingIntensityBands(band, med),
    };

    // 강도 과잉 플래그. strong 대역이 normal 대역보다 기대 방향 쪽에 있을 때만
    // 걸고(그렇지 않은 축에서는 이 비교가 방향을 뒤집는다), 중앙값이 그 strong
    // 대역 밖으로 더 나가면 청취 확인 문구를 붙인다.
    const strongEdge = band?.by_intensity?.strong;
    const normalEdge = band?.by_intensity?.normal;
    const strongIsFurther = strongEdge && normalEdge
      && (direction > 0 ? strongEdge.q75 > normalEdge.q75 : strongEdge.q25 < normalEdge.q25);
    if (strongIsFurther && (direction > 0 ? med > strongEdge.q75 : med < strongEdge.q25)) {
      flags.push(`${feature}: 사람 강한 연기 대역 초과 — 강도 과잉 의심, 청취에서 확인`);
    }
  }

  // 잰 지표가 전부 잡음 바닥 아래거나, 잰 지표가 2개 미만이면 플래그를 남긴다.
  const measured = Object.values(perFeature).filter((cell) => cell.n > 0);
  if (measured.length && measured.every((cell) => cell.above_noise === false)) {
    flags.push("모든 지표에서 전담·중립 성우 차이가 사람 반복 잡음 아래 — 전담 성우가 태그 소화에서 중립과 구분되지 않을 가능성. 청취 필수");
  }
  if (measured.length < 2) {
    flags.push("측정 가능한 지표가 2개 미만 — 증거가 부족하다. 측정 실패 원인부터 확인");
  }

  return {
    axis,
    corpus_emotion: corpusEmotion,
    direction,
    pairs: pairedRows.length,
    per_feature: perFeature,
    flags,
    // 판정 주체 표시. 이 리포트에는 합불 값이 없다.
    verdict_by: "human",
  };
}
