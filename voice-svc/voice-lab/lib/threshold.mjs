// 화자 동일성 운용 임계값 T_op와 언어 재앵커링의 순수 계산.
// 결과는 state의 calibration·design 블록에 기록된다.
// 두 식의 출처: voice-lab/docs/emotion/calibration.md §8

// T_op = max(threshold_eer + margin, μ_diff + sigma_mult·σ_diff)
export function operationalThreshold(calibration, { margin, sigmaMult }) {
  const byMargin = calibration.threshold_eer + margin;
  const bySigma = calibration.diff.mean + sigmaMult * calibration.diff.std;
  return Math.max(byMargin, bySigma);
}

// JA→KO 재앵커링. koWithin.p10이 tOp + reanchorMargin 이상이면 그대로 두고,
// 아니면 koWithin.mean / same.mean 비율로 threshold_eer를 보정한다.
// 보정값이 diff 분리선(μ_diff + 2σ_diff) 이하면 { ok: false }를 돌려준다.
export function reanchorThreshold({ tOp, calibration, koWithin, reanchorMargin, margin }) {
  const need = tOp + reanchorMargin;
  if (koWithin.p10 >= need) {
    return { ok: true, adjusted: false, t_op: tOp, reason: `p10(within_ko)=${koWithin.p10.toFixed(4)} ≥ ${need.toFixed(4)}` };
  }
  const ratio = koWithin.mean / calibration.same.mean;
  const adjusted = calibration.threshold_eer * ratio + margin;
  const separationFloor = calibration.diff.mean + 2 * calibration.diff.std;
  if (adjusted <= separationFloor) {
    return {
      ok: false, adjusted: true, t_op: adjusted,
      reason: `보정 임계값 ${adjusted.toFixed(4)}이 diff 분리선 ${separationFloor.toFixed(4)} 이하 — 언어 전이가 과도합니다.`,
    };
  }
  return { ok: true, adjusted: true, t_op: adjusted, reason: `비율 보정 (×${ratio.toFixed(4)})` };
}

// mulberry32 의사난수 생성기. 같은 seed면 같은 수열을 낸다.
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function random() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
