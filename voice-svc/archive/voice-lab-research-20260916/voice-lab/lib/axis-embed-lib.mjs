// 텍스트 임베딩으로 감정축을 비교하는 순수 벡터 연산 — L2 정규화, cosine,
// centroid, 방향 빼기, 프로필 → 앵커 텍스트 조립.
// 설계와 측정: voice-lab/docs/classification/embedding-design.md §8-1·§8-5

/** L2 정규화. 이 함수를 거친 벡터끼리는 cosine이 내적과 같다. */
export function normalize(vec) {
  let sum = 0;
  for (const value of vec) sum += value * value;
  const norm = Math.sqrt(sum);
  if (!Number.isFinite(norm) || norm === 0) throw new Error("임베딩 norm이 0 또는 비유한값입니다.");
  return vec.map((value) => value / norm);
}

/** 단위 벡터 둘의 cosine = 내적. 정규화되지 않은 것을 넣으면 값이 틀린다. */
export function cosine(a, b) {
  if (a.length !== b.length) throw new Error(`차원이 다릅니다: ${a.length} vs ${b.length}`);
  let sum = 0;
  for (let i = 0; i < a.length; i += 1) sum += a[i] * b[i];
  return sum;
}

/**
 * 여러 단위 벡터의 중심. 성분별로 더한 뒤 재정규화한다(평균 나눗셈 없음).
 * speaker_embed.py의 centroid 모드와 같은 순서다.
 */
export function centroid(vecs) {
  if (!vecs.length) throw new Error("centroid에는 벡터가 하나 이상 필요합니다.");
  const dim = vecs[0].length;
  const sum = new Array(dim).fill(0);
  for (const vec of vecs) {
    if (vec.length !== dim) throw new Error(`차원이 섞였습니다: ${dim} vs ${vec.length}`);
    for (let i = 0; i < dim; i += 1) sum[i] += vec[i];
  }
  return normalize(sum);
}

/**
 * base − weight × away를 재정규화해 돌려준다. `avoid_for` 앵커를 음의 항으로 넣는 자리.
 * 결과가 단위 벡터라 weight는 방향에만 영향을 준다.
 */
export function subtractDirection(base, away, weight = 1) {
  if (base.length !== away.length) throw new Error(`차원이 다릅니다: ${base.length} vs ${away.length}`);
  return normalize(base.map((value, i) => value - weight * away[i]));
}

/** cosine 1위 후보와 2위와의 차(margin), 그리고 내림차순 전체 순위를 돌려준다. */
export function bestMatch(vec, candidates) {
  const scored = Object.entries(candidates)
    .map(([id, proto]) => ({ id, score: cosine(vec, proto) }))
    .sort((a, b) => b.score - a.score);
  return {
    id: scored[0].id,
    score: scored[0].score,
    margin: scored.length > 1 ? scored[0].score - scored[1].score : Number.POSITIVE_INFINITY,
    ranked: scored,
  };
}

/** 분포 요약 — count·mean·std·min·p10·p50·p90·max. speaker_embed.py의 dist_summary와 같은 형태. */
export function distSummary(values) {
  if (!values.length) return { count: 0 };
  const sorted = [...values].sort((a, b) => a - b);
  const n = sorted.length;
  const mean = sorted.reduce((total, value) => total + value, 0) / n;
  const variance = n > 1 ? sorted.reduce((total, value) => total + (value - mean) ** 2, 0) / n : 0;
  const pct = (p) => sorted[Math.min(n - 1, Math.max(0, Math.round(p * (n - 1))))];
  return {
    count: n, mean, std: Math.sqrt(variance), min: sorted[0],
    p10: pct(0.1), p50: pct(0.5), p90: pct(0.9), max: sorted[n - 1],
  };
}

// ── 프로필 → 앵커 텍스트 ──────────────────────────────────────────────────
//
// 프로필의 의미 필드를 " / "로 이어 임베딩 입력 문자열 하나로 만든다.
// display_name·reference_id는 넣지 않는다.

/** 양의 앵커에 쓰는 필드. avoid_for는 buildAvoidAnchor가 따로 다룬다. */
export const ANCHOR_FIELDS = ["labels", "voice_description", "best_for"];

export function buildAxisAnchor(profile, fields = ANCHOR_FIELDS) {
  const parts = [];
  for (const field of fields) {
    const value = profile[field];
    if (Array.isArray(value)) parts.push(value.join(" "));
    else if (typeof value === "string" && value.trim()) parts.push(value.trim());
  }
  if (!parts.length) throw new Error(`${profile.id}: 앵커로 쓸 필드가 비어 있습니다 (${fields.join(", ")}).`);
  return parts.join(" / ");
}

export function buildAvoidAnchor(profile) {
  const items = profile.avoid_for;
  if (!Array.isArray(items) || !items.length) return null;
  return items.join(" ");
}
