import assert from "node:assert/strict";
import test from "node:test";

import {
  ANCHOR_FIELDS, bestMatch, buildAvoidAnchor, buildAxisAnchor,
  centroid, cosine, distSummary, normalize, subtractDirection,
} from "../lib/axis-embed-lib.mjs";

const profile = {
  id: "happy",
  display_name: "기쁨 (1-ai-기쁨)",
  reference_id: "95d560a98d6348b59f7f09fc028222f0",
  labels: ["happy", "excited", "playful", "delighted"],
  voice_description: "밝고 높은 에너지, 설렘, 장난기 있는 연기에 강한 동일 성우 프로필이다.",
  best_for: ["기쁨", "설렘", "장난", "흥분"],
  avoid_for: ["침울한 독백", "위협", "절망"],
  default_cues: ["happy"],
};

test("정규화된 벡터의 cosine은 내적이고 자기 자신과는 1이다", () => {
  const unit = normalize([3, 4]);
  assert.deepEqual(unit, [0.6, 0.8]);
  assert.equal(cosine(unit, unit), 1);
  assert.equal(cosine(normalize([1, 0]), normalize([0, 1])), 0);
});

test("영벡터와 차원 불일치는 조용히 넘어가지 않는다", () => {
  assert.throws(() => normalize([0, 0]), /norm이 0/);
  assert.throws(() => cosine([1, 0], [1, 0, 0]), /차원이 다릅니다/);
});

test("centroid는 정규화 → 합 → 재정규화 순서다", () => {
  // voice-lab/py/speaker_embed.py의 mode_centroid와 같은 순서다.
  const a = normalize([1, 0]);
  const b = normalize([0, 1]);
  const mid = centroid([a, b]);
  assert.ok(Math.abs(cosine(mid, a) - cosine(mid, b)) < 1e-12, "두 벡터에서 같은 거리여야 한다");
  assert.ok(Math.abs(Math.hypot(...mid) - 1) < 1e-12, "결과는 단위 벡터다");
  // 개수가 늘어도 방향이 같으면 결과가 같다.
  assert.deepEqual(centroid([a, a, a]), a);
  assert.throws(() => centroid([]), /하나 이상/);
});

test("bestMatch는 1위와 2위의 마진을 같이 준다", () => {
  const candidates = { x: normalize([1, 0]), y: normalize([0, 1]) };
  const match = bestMatch(normalize([1, 0.2]), candidates);
  assert.equal(match.id, "x");
  assert.ok(match.margin > 0);
  assert.deepEqual(match.ranked.map((r) => r.id), ["x", "y"]);
  // 후보가 하나뿐이면 마진은 무한대다.
  assert.equal(bestMatch(normalize([1, 0]), { x: normalize([1, 0]) }).margin, Number.POSITIVE_INFINITY);
});

test("subtractDirection은 밀어낸 뒤 다시 단위 벡터를 낸다", () => {
  const base = normalize([1, 1]);
  const away = normalize([0, 1]);
  const pushed = subtractDirection(base, away, 0.5);
  assert.ok(Math.abs(Math.hypot(...pushed) - 1) < 1e-12);
  assert.ok(cosine(pushed, away) < cosine(base, away), "밀어낸 방향과 멀어져야 한다");
});

test("앵커는 축을 정의하는 필드만 담고 화자 식별자는 뺀다", () => {
  const anchor = buildAxisAnchor(profile);
  assert.match(anchor, /happy excited playful delighted/);
  assert.match(anchor, /밝고 높은 에너지/);
  assert.match(anchor, /기쁨 설렘 장난 흥분/);
  assert.doesNotMatch(anchor, /1-ai/, "display_name은 앵커에 없다");
  assert.doesNotMatch(anchor, /95d560a9/, "reference_id는 앵커에 없다");
  assert.equal(buildAvoidAnchor(profile), "침울한 독백 위협 절망");
});

test("앵커 필드를 골라 쓸 수 있고, 비면 즉시 실패한다", () => {
  assert.equal(buildAxisAnchor(profile, ["labels"]), "happy excited playful delighted");
  assert.deepEqual(ANCHOR_FIELDS, ["labels", "voice_description", "best_for"]);
  assert.throws(() => buildAxisAnchor({ id: "x" }, ["labels"]), /앵커로 쓸 필드가 비어 있습니다/);
  assert.equal(buildAvoidAnchor({ id: "x" }), null);
});

test("distSummary는 speaker_embed.py와 같은 자루를 낸다", () => {
  const summary = distSummary([1, 2, 3, 4, 5]);
  assert.equal(summary.count, 5);
  assert.equal(summary.mean, 3);
  assert.equal(summary.min, 1);
  assert.equal(summary.p50, 3);
  assert.equal(summary.max, 5);
  assert.deepEqual(distSummary([]), { count: 0 });
});
