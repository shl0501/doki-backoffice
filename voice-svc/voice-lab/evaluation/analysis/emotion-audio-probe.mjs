// 오디오 감정 분리 점검의 순수 집계 함수 — 런 자격, 짝 수집, 분할, centroid 채점.
// 음원 스캔·임베딩·측정은 tools/probe-emotion-audio.mjs가 한다.
// 설계: voice-lab/docs/emotion/audio-probe.md

/**
 * 이 A/B 런을 짝 비교에 써도 되는지 `{ ok, reason }`으로.
 * 런 id가 기준 시점 이후이고, 음성 세트가 같고, 현재 축 집합 밖의 축이 없어야 한다.
 */
export function runEligibility(manifest, { set, axisIds, minRunId, runId }) {
  if (minRunId && runId && runId < minRunId) return { ok: false, reason: `모델 교체 이전 (< ${minRunId})` };

  const profileFile = String(manifest?.profile_file ?? "");
  const runSet = /\.3ai\./.test(profileFile) ? "3ai" : /\.1ai\./.test(profileFile) ? "1ai" : null;
  if (runSet !== set) return { ok: false, reason: `세트 불일치 (${runSet ?? "알 수 없음"})` };

  const axes = [...new Set((manifest?.results ?? []).map((row) => row.profile_id))];
  const stale = axes.filter((axis) => !axisIds.includes(axis));
  if (stale.length) return { ok: false, reason: `폐기된 축 포함 (${stale.join(", ")})` };
  return { ok: true, reason: null };
}

/** A/B 런의 세그먼트 파일 이름 규칙. `A-r1-l000` */
export function segmentId({ letter, repetition, line_index: lineIndex }) {
  return `${letter}-r${repetition}-l${String(lineIndex).padStart(3, "0")}`;
}

/**
 * 같은 줄의 baseline/routed 짝을 모은다. 한쪽만 통과한 줄과 두 조건의 성우가
 * 같은 줄은 버린다.
 */
export function collectPairs(manifest) {
  const byLine = new Map();
  for (const row of manifest?.results ?? []) {
    if (row.status !== "passed") continue;
    const key = `${row.repetition}:${row.line_index}`;
    const slot = byLine.get(key) ?? {};
    slot[row.condition] = row;
    byLine.set(key, slot);
  }
  const lines = manifest?.lines ?? [];
  const pairs = [];
  for (const [key, slot] of byLine) {
    if (!slot.baseline || !slot.routed) continue;
    if (slot.routed.profile_id === slot.baseline.profile_id) continue;
    const [repetition, lineIndex] = key.split(":").map(Number);
    pairs.push({
      repetition,
      line_index: lineIndex,
      axis: slot.routed.profile_id,
      baseline_id: segmentId(slot.baseline),
      routed_id: segmentId(slot.routed),
      text: lines[lineIndex]?.text ?? null,
    });
  }
  return pairs.sort((a, b) => a.repetition - b.repetition || a.line_index - b.line_index);
}

/**
 * 축마다 id를 정렬해 앞쪽을 기준 만들기(fit), 뒤쪽을 시험(test)으로 가른다.
 * 난수를 쓰지 않으므로 같은 입력이면 같은 분할이 나온다.
 */
export function splitFitTest(idsByAxis, fitRatio = 0.5) {
  const fit = {};
  const test = {};
  for (const [axis, ids] of Object.entries(idsByAxis)) {
    const sorted = [...ids].sort();
    const cut = Math.max(1, Math.floor(sorted.length * fitRatio));
    fit[axis] = sorted.slice(0, cut);
    test[axis] = sorted.slice(cut);
  }
  return { fit, test };
}

/** 내적. 입력이 단위 벡터라는 가정이라 값이 곧 코사인이다. */
export function dot(a, b) {
  if (a.length !== b.length) throw new Error(`차원이 다릅니다: ${a.length} vs ${b.length}`);
  let sum = 0;
  for (let i = 0; i < a.length; i += 1) sum += a[i] * b[i];
  return sum;
}

export function nearestAxis(vec, centroids) {
  let best = null;
  let second = -Infinity;
  for (const [axis, centroid] of Object.entries(centroids)) {
    const score = dot(vec, centroid);
    if (!best || score > best.score) { second = best?.score ?? -Infinity; best = { axis, score }; }
    else if (score > second) second = score;
  }
  return best ? { ...best, margin: best.score - second } : null;
}

/** 홀드아웃 정확도 — 전체와 축별 적중 수, 그리고 무엇으로 오분류됐는지. */
export function axisAccuracy(testByAxis, vectors, centroids) {
  const perAxis = {};
  let total = 0;
  let hits = 0;
  for (const [axis, ids] of Object.entries(testByAxis)) {
    const bucket = { total: 0, hits: 0, confusedWith: {} };
    for (const id of ids) {
      const vec = vectors[id];
      if (!vec) continue;
      const match = nearestAxis(vec, centroids);
      bucket.total += 1;
      total += 1;
      if (match.axis === axis) { bucket.hits += 1; hits += 1; }
      else bucket.confusedWith[match.axis] = (bucket.confusedWith[match.axis] ?? 0) + 1;
    }
    perAxis[axis] = bucket;
  }
  return { total, hits, rate: total ? hits / total : 0, perAxis };
}

/** 축 간 centroid 코사인 행렬과 가장 붙은 쌍. */
export function centroidMatrix(centroids) {
  const axes = Object.keys(centroids);
  const matrix = {};
  let closest = { pair: null, score: -Infinity };
  for (const a of axes) {
    matrix[a] = {};
    for (const b of axes) {
      const score = dot(centroids[a], centroids[b]);
      matrix[a][b] = score;
      if (a < b && score > closest.score) closest = { pair: [a, b], score };
    }
  }
  return { matrix, closest };
}

/**
 * 짝 비교 — routed가 baseline보다 자기 축 기준점에 더 가까운 짝의 비율과
 * 축별 평균 차이.
 */
export function pairDirection(pairs, vectors, centroids) {
  const perAxis = {};
  for (const pair of pairs) {
    const centroid = centroids[pair.axis];
    const routed = vectors[pair.routed_id];
    const baseline = vectors[pair.baseline_id];
    if (!centroid || !routed || !baseline) continue;
    const delta = dot(routed, centroid) - dot(baseline, centroid);
    const bucket = (perAxis[pair.axis] ??= { total: 0, closer: 0, deltas: [] });
    bucket.total += 1;
    if (delta > 0) bucket.closer += 1;
    bucket.deltas.push(delta);
  }
  let total = 0;
  let closer = 0;
  for (const bucket of Object.values(perAxis)) {
    bucket.mean_delta = bucket.deltas.reduce((sum, d) => sum + d, 0) / bucket.deltas.length;
    bucket.rate = bucket.closer / bucket.total;
    total += bucket.total;
    closer += bucket.closer;
    delete bucket.deltas;
  }
  return { total, closer, rate: total ? closer / total : 0, perAxis };
}

/** 짝 비교의 음향판에서 쓰는 지표 목록. */
export const CONTRAST_FEATURES = [
  "f0_median_hz", "f0_std_st", "f0_range_st",
  "intensity_mean_db", "intensity_range_db", "hnr_mean_db", "voiced_rate_hz",
];

/** 축별 (routed − baseline) 지표 평균. 한쪽이라도 측정 실패면 그 짝은 세지 않는다. */
export function featureContrast(pairs, features) {
  const perAxis = {};
  for (const pair of pairs) {
    const routed = features[pair.routed_id];
    const baseline = features[pair.baseline_id];
    if (!routed?.ok || !baseline?.ok) continue;
    const bucket = (perAxis[pair.axis] ??= { total: 0, sums: {}, counts: {} });
    bucket.total += 1;
    for (const key of CONTRAST_FEATURES) {
      const a = routed[key];
      const b = baseline[key];
      if (!Number.isFinite(a) || !Number.isFinite(b)) continue;
      bucket.sums[key] = (bucket.sums[key] ?? 0) + (a - b);
      bucket.counts[key] = (bucket.counts[key] ?? 0) + 1;
    }
  }
  for (const bucket of Object.values(perAxis)) {
    bucket.mean = {};
    for (const key of CONTRAST_FEATURES) {
      bucket.mean[key] = bucket.counts[key] ? bucket.sums[key] / bucket.counts[key] : null;
    }
    delete bucket.sums;
    delete bucket.counts;
  }
  return perAxis;
}

/** 무작위 적중 기대치 = 1 / 축 수. */
export const chanceRate = (axisCount) => (axisCount ? 1 / axisCount : 0);
