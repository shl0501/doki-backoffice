import assert from "node:assert/strict";
import test from "node:test";

import {
  ALLOWED_VOTE_FLOOR, ANCHOR_VARIANTS, allowedSets, buildAnchorTexts,
  scorePredictions, scoredItems,
} from "../evaluation/analysis/embed-classifier.mjs";

const profiles = [
  {
    id: "sad", display_name: "슬픔 (1-ai-슬픔2)", reference_id: "ref-sad",
    labels: ["sad", "lonely"], voice_description: "가라앉은 슬픔 프로필이다.",
    best_for: ["슬픔"], avoid_for: ["활기찬 환호"], default_cues: ["sad"],
  },
  {
    id: "wistful", display_name: "아쉬움 (1-ai-아쉬움)", reference_id: "ref-wf",
    labels: ["wistful"], voice_description: "밝은 아쉬움 프로필이다.",
    best_for: ["회상"], avoid_for: [], default_cues: ["wistful"],
  },
];

test("앵커는 변형 2종 + 회피 텍스트고, 화자 식별자가 새지 않는다", () => {
  const anchors = buildAnchorTexts(profiles);
  assert.deepEqual(Object.keys(ANCHOR_VARIANTS), ["labels", "labels+desc"]);
  assert.deepEqual(anchors.map((anchor) => anchor.axis), ["sad", "wistful"]);
  assert.ok(anchors[0].variants["labels+desc"].includes("가라앉은 슬픔"));
  assert.equal(anchors[0].avoid, "활기찬 환호");
  assert.equal(anchors[1].avoid, null, "avoid_for가 비면 회피 앵커가 없다");
  for (const anchor of anchors) {
    for (const text of Object.values(anchor.variants)) {
      assert.ok(!text.includes("1-ai") && !text.includes("ref-"), "이름·reference_id는 축 정의가 아니다");
    }
  }
});

test("판정 대상은 informed에서 답이 붙은 줄만이다", () => {
  const doc = { labels: {
    "s01:0": { text: "가", at: "t", axis: "sad" },
    "s01:1": { text: "나", at: "t", excluded: true },
  } };
  assert.deepEqual(scoredItems(doc), [{ id: "s01:0", text: "가", axis: "sad" }]);
});

test("허용 집합 — 확고한 줄은 사람 라벨 하나, 갈린 줄만 2표 이상 축으로 넓힌다", () => {
  const items = [
    { id: "a", text: "가", axis: "sad" },     // 갈린 줄 (top_share 0.5)
    { id: "b", text: "나", axis: "wistful" }, // 확고한 줄 (top_share 0.875)
    { id: "c", text: "다", axis: "sad" },     // 표가 없는 줄
  ];
  const votes = {
    a: { votes: { wistful: 4, sad: 3, neutral: 1 }, total: 8, top: "wistful", top_share: 0.5, tie: false },
    b: { votes: { wistful: 7, sad: 1 }, total: 8, top: "wistful", top_share: 0.875, tie: false },
  };
  const allowed = allowedSets(items, votes);
  assert.equal(ALLOWED_VOTE_FLOOR, 2);
  assert.deepEqual(allowed.a, ["sad", "wistful"], "1표(neutral)는 허용 집합에 안 들어간다");
  assert.deepEqual(allowed.b, ["wistful"], "확고한 줄은 넓히지 않는다");
  assert.deepEqual(allowed.c, ["sad"], "표가 없으면 사람 라벨뿐");
});

test("채점은 strict·허용 집합·축별·편향·혼동을 한 번에 낸다", () => {
  const items = [
    { id: "a", text: "가", axis: "sad" },
    { id: "b", text: "나", axis: "sad" },
    { id: "c", text: "다", axis: "wistful" },
  ];
  const allowed = { a: ["sad", "wistful"], b: ["sad"], c: ["wistful"] };
  const predictions = [
    { id: "a", predicted: "wistful", margin: 0.1 }, // strict 오답, 허용 집합 정답
    { id: "b", predicted: "wistful", margin: 0.3 }, // 둘 다 오답
    { id: "c", predicted: "wistful", margin: 0.2 }, // 둘 다 정답
  ];
  const score = scorePredictions(items, predictions, allowed);
  assert.equal(score.n, 3);
  assert.equal(score.strict, 1);
  assert.equal(score.allowed, 2);
  assert.deepEqual(score.by_axis, {
    sad: { n: 2, strict: 0, allowed: 1 },
    wistful: { n: 1, strict: 1, allowed: 1 },
  });
  assert.deepEqual(score.predicted_counts, { wistful: 3 }, "한 축으로 몰리는 편향이 여기서 보인다");
  assert.deepEqual(score.confusion, { sad: { wistful: 2 } });
  assert.ok(Math.abs(score.margin_mean - 0.2) < 1e-12);
});

test("예측이 빠진 줄은 세지 않는다", () => {
  const items = [{ id: "a", text: "가", axis: "sad" }, { id: "b", text: "나", axis: "sad" }];
  const score = scorePredictions(items, [{ id: "a", predicted: "sad", margin: 0.5 }], { a: ["sad"], b: ["sad"] });
  assert.equal(score.n, 1);
  assert.equal(score.strict, 1);
});
