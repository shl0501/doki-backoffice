import assert from "node:assert/strict";
import test from "node:test";

import { PROBE_DEFAULTS, crossValidate, predictSoftmax, trainSoftmax } from "../evaluation/analysis/linear-probe.mjs";

// 3차원에서 선형 분리 가능한 두 무리 — 프로브가 원리적으로 옳은지 보는 최소 재료.
const makeItems = () => {
  const items = [];
  for (let i = 0; i < 12; i += 1) {
    items.push({ id: `a${i}`, axis: "sad", vec: [1, 0.1 * (i % 3), 0] });
    items.push({ id: `b${i}`, axis: "happy", vec: [0, 0.1 * (i % 3), 1] });
  }
  return items;
};
const CLASSES = ["sad", "happy"];
const HYPER = { epochs: 200, lr: 0.5, l2: 0.01 };

test("선형 분리 가능한 데이터는 교차검증에서도 전부 맞힌다", () => {
  const items = makeItems();
  const predictions = crossValidate({
    items, vectorOf: (item) => item.vec, classes: CLASSES, folds: items.length, ...HYPER,
  });
  assert.equal(predictions.length, items.length);
  for (const prediction of predictions) {
    const item = items.find((candidate) => candidate.id === prediction.id);
    assert.equal(prediction.predicted, item.axis, `${item.id}가 틀렸다`);
  }
});

test("학습은 결정적이다 — 같은 입력이면 가중치와 예측이 같다", () => {
  const items = makeItems();
  const train = () => trainSoftmax({
    vectors: items.map((item) => item.vec), labels: items.map((item) => item.axis),
    classes: CLASSES, ...HYPER,
  });
  const first = train();
  const second = train();
  assert.deepEqual([...first.weights], [...second.weights]);
  assert.deepEqual([...first.bias], [...second.bias]);
});

test("예측 확률은 합이 1이고 margin은 1위−2위다", () => {
  const items = makeItems();
  const model = trainSoftmax({
    vectors: items.map((item) => item.vec), labels: items.map((item) => item.axis),
    classes: CLASSES, ...HYPER,
  });
  const result = predictSoftmax(model, [1, 0, 0]);
  const total = Object.values(result.probs).reduce((sum, p) => sum + p, 0);
  assert.ok(Math.abs(total - 1) < 1e-9);
  assert.equal(result.top, "sad");
  assert.ok(Math.abs(result.margin - (result.probs.sad - result.probs.happy)) < 1e-12);
});

test("교차검증은 자기 채점을 하지 않는다 — 혼자 엇나간 라벨은 다수를 따라간다", () => {
  // sad 자리에 있는데 happy로 라벨된 한 점: 자기가 학습에서 빠진 폴드에서는
  // 나머지가 만든 모델이 sad로 예측해야 한다. 자기 라벨을 외웠다면 happy가 나온다.
  const items = makeItems();
  items.push({ id: "odd", axis: "happy", vec: [1, 0, 0] });
  const predictions = crossValidate({
    items, vectorOf: (item) => item.vec, classes: CLASSES, folds: items.length, ...HYPER,
  });
  const odd = predictions.find((prediction) => prediction.id === "odd");
  assert.equal(odd.predicted, "sad", "자기 라벨이 새면 happy가 나온다");
});

test("L2 벌점이 커지면 가중치가 줄어든다", () => {
  const items = makeItems();
  const norm = (l2) => {
    const model = trainSoftmax({
      vectors: items.map((item) => item.vec), labels: items.map((item) => item.axis),
      classes: CLASSES, epochs: 200, lr: 0.5, l2,
    });
    return Math.sqrt(model.weights.reduce((sum, w) => sum + w * w, 0));
  };
  assert.ok(norm(1) < norm(0.001), "벌점이 클수록 가중치 노름이 작아야 한다");
});

test("classes 밖 라벨과 빈 표본은 조용히 넘어가지 않는다", () => {
  assert.throws(() => trainSoftmax({ vectors: [], labels: [], classes: CLASSES, ...HYPER }), /표본이 없습니다/);
  assert.throws(() => trainSoftmax({
    vectors: [[1, 0, 0]], labels: ["angry"], classes: CLASSES, ...HYPER,
  }), /classes에 없는 라벨/);
});

test("기본 하이퍼파라미터가 고정되어 있다", () => {
  assert.deepEqual(PROBE_DEFAULTS, { epochs: 200, lr: 0.5, l2: 0.01 });
});
