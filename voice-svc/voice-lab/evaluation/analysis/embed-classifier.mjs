// 임베딩 축 분류 채점의 순수 규칙 — 앵커 텍스트 구성, 허용 집합, 채점.
// 임베딩 API를 부르는 것은 tools/probe-embed-classifier.mjs와
// tools/probe-linear-separability.mjs다.
// 설계: voice-lab/docs/classification/embedding-design.md §8-4 · §8-5

import { buildAvoidAnchor, buildAxisAnchor } from "../../lib/axis-embed-lib.mjs";
import { SPLIT_SHARE } from "./label-ceiling.mjs";

/**
 * 앵커 변형 — 축 앵커 텍스트를 어떤 프로필 필드로 짓는가.
 * `-avoid` 변형은 이 둘에서 파생되며 임베딩 후 `subtractDirection`으로 CLI가 만든다.
 */
export const ANCHOR_VARIANTS = {
  labels: ["labels"],
  "labels+desc": ["labels", "voice_description"],
};

/** `-avoid` 변형에서 avoid 앵커 방향을 뺄 때의 가중치. */
export const AVOID_WEIGHT = 0.3;

/** 축별 앵커 텍스트. 같은 텍스트는 CLI가 한 번만 임베딩한다. */
export function buildAnchorTexts(profiles) {
  return profiles.map((profile) => ({
    axis: profile.id,
    variants: Object.fromEntries(Object.entries(ANCHOR_VARIANTS).map(
      ([name, fields]) => [name, buildAxisAnchor(profile, fields)],
    )),
    avoid: buildAvoidAnchor(profile),
  }));
}

/** 판정 대상 — 라벨 문서에서 excluded가 아닌 줄만 `{ id, text, axis }`로. */
export function scoredItems(labelDoc) {
  return Object.entries(labelDoc.labels)
    .filter(([, entry]) => !entry.excluded)
    .map(([id, entry]) => ({ id, text: entry.text, axis: entry.axis }));
}

/** 허용 집합에 드는 최소 득표 수. */
export const ALLOWED_VOTE_FLOOR = 2;

/**
 * 줄별 허용 집합. 앙상블이 확고한 줄은 사람 라벨 하나가 정답이고,
 * 갈린 줄(top_share < SPLIT_SHARE)만 "사람 라벨 ∪ 2표 이상 받은 축"으로 넓힌다.
 */
export function allowedSets(items, ceilingVotes) {
  const allowed = {};
  for (const item of items) {
    const entry = ceilingVotes?.[item.id];
    const set = new Set([item.axis]);
    if (entry?.total && entry.top_share < SPLIT_SHARE) {
      for (const [axis, count] of Object.entries(entry.votes)) {
        if (count >= ALLOWED_VOTE_FLOOR) set.add(axis);
      }
    }
    allowed[item.id] = [...set].sort();
  }
  return allowed;
}

/**
 * 채점. prediction 하나 = `{ id, predicted, margin }`.
 * strict = 사람 라벨과 일치, allowed = 허용 집합 안. 천장 대비 상대값은 여기서
 * 내지 않고 CLI가 따로 계산한다.
 */
export function scorePredictions(items, predictions, allowed) {
  const byId = new Map(predictions.map((prediction) => [prediction.id, prediction]));
  const byAxis = {};
  const predictedCounts = {};
  const confusion = {};
  const margins = [];
  let n = 0;
  let strict = 0;
  let inAllowed = 0;
  for (const item of items) {
    const prediction = byId.get(item.id);
    if (!prediction) continue;
    n += 1;
    const row = (byAxis[item.axis] ??= { n: 0, strict: 0, allowed: 0 });
    row.n += 1;
    predictedCounts[prediction.predicted] = (predictedCounts[prediction.predicted] ?? 0) + 1;
    if (Number.isFinite(prediction.margin)) margins.push(prediction.margin);
    if (prediction.predicted === item.axis) {
      strict += 1;
      row.strict += 1;
    } else {
      const bucket = (confusion[item.axis] ??= {});
      bucket[prediction.predicted] = (bucket[prediction.predicted] ?? 0) + 1;
    }
    if ((allowed[item.id] ?? [item.axis]).includes(prediction.predicted)) {
      inAllowed += 1;
      row.allowed += 1;
    }
  }
  return {
    n,
    strict,
    strict_rate: n ? strict / n : 0,
    allowed: inAllowed,
    allowed_rate: n ? inAllowed / n : 0,
    by_axis: byAxis,
    predicted_counts: predictedCounts, // 예측이 어느 축으로 나왔는지의 분포
    confusion,
    margin_mean: margins.length ? margins.reduce((sum, value) => sum + value, 0) / margins.length : null,
  };
}
