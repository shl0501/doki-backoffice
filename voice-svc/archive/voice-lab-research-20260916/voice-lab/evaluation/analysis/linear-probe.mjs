// 선형 프로브의 순수 규칙 — 소프트맥스 회귀 학습·예측·교차검증.
// 임베딩 API를 부르는 것은 tools/probe-linear-separability.mjs다.
// 학습에 난수가 없고(가중치 0 초기화·셔플 없음) 폴드 배정도 결정적이라,
// 같은 입력이면 항상 같은 결과가 나온다.
// 설계: voice-lab/docs/classification/embedding-design.md §8-6

/** 기본 하이퍼파라미터 — CLI 플래그로 덮어쓰고, 쓰인 값은 산출물에 실린다. */
export const PROBE_DEFAULTS = { epochs: 200, lr: 0.5, l2: 0.01 };

/**
 * 소프트맥스 회귀 학습. 표본 순서대로 도는 SGD이고 셔플이 없다.
 * vectors는 정규화된 벡터 배열, labels는 같은 길이의 축 id 배열.
 */
export function trainSoftmax({ vectors, labels, classes, epochs, lr, l2 }) {
  const n = vectors.length;
  if (!n) throw new Error("학습 표본이 없습니다.");
  const d = vectors[0].length;
  const k = classes.length;
  const classIndex = new Map(classes.map((axis, index) => [axis, index]));
  const y = labels.map((label) => {
    const index = classIndex.get(label);
    if (index === undefined) throw new Error(`classes에 없는 라벨입니다: ${label}`);
    return index;
  });

  const weights = new Float64Array(k * d);
  const bias = new Float64Array(k);
  const scores = new Float64Array(k);

  for (let epoch = 0; epoch < epochs; epoch += 1) {
    for (let i = 0; i < n; i += 1) {
      const x = vectors[i];
      let max = -Infinity;
      for (let c = 0; c < k; c += 1) {
        let score = bias[c];
        const offset = c * d;
        for (let j = 0; j < d; j += 1) score += weights[offset + j] * x[j];
        scores[c] = score;
        if (score > max) max = score;
      }
      let sum = 0;
      for (let c = 0; c < k; c += 1) {
        scores[c] = Math.exp(scores[c] - max);
        sum += scores[c];
      }
      for (let c = 0; c < k; c += 1) {
        const grad = scores[c] / sum - (c === y[i] ? 1 : 0);
        const offset = c * d;
        const step = lr * grad;
        const decay = (lr * l2) / n;
        for (let j = 0; j < d; j += 1) {
          weights[offset + j] -= step * x[j] + decay * weights[offset + j];
        }
        bias[c] -= step;
      }
    }
  }
  return { classes, dims: d, weights, bias };
}

/** 한 벡터의 예측 — `{ probs, top, margin }`. margin은 1위−2위 확률. */
export function predictSoftmax(model, x) {
  const { classes, dims, weights, bias } = model;
  const k = classes.length;
  const raw = new Array(k);
  let max = -Infinity;
  for (let c = 0; c < k; c += 1) {
    let score = bias[c];
    const offset = c * dims;
    for (let j = 0; j < dims; j += 1) score += weights[offset + j] * x[j];
    raw[c] = score;
    if (score > max) max = score;
  }
  let sum = 0;
  for (let c = 0; c < k; c += 1) {
    raw[c] = Math.exp(raw[c] - max);
    sum += raw[c];
  }
  const ranked = classes.map((axis, c) => ({ axis, prob: raw[c] / sum }))
    .sort((a, b) => b.prob - a.prob);
  return {
    probs: Object.fromEntries(ranked.map((entry) => [entry.axis, entry.prob])),
    top: ranked[0].axis,
    margin: ranked.length > 1 ? ranked[0].prob - ranked[1].prob : 1,
  };
}

/**
 * 교차검증 — 줄마다 그 줄을 학습에 쓰지 않은 모델의 예측을 모은다.
 * folds = 표본 수면 leave-one-out. 폴드 배정은 `index % folds`다.
 */
export function crossValidate({ items, vectorOf, classes, folds, epochs, lr, l2 }) {
  const foldCount = Math.min(folds, items.length);
  const predictions = [];
  for (let fold = 0; fold < foldCount; fold += 1) {
    const train = [];
    const held = [];
    items.forEach((item, index) => {
      (index % foldCount === fold ? held : train).push(item);
    });
    if (!held.length) continue;
    const model = trainSoftmax({
      vectors: train.map((item) => vectorOf(item)),
      labels: train.map((item) => item.axis),
      classes, epochs, lr, l2,
    });
    for (const item of held) {
      const result = predictSoftmax(model, vectorOf(item));
      predictions.push({ id: item.id, predicted: result.top, margin: result.margin, probs: result.probs });
    }
  }
  return predictions;
}
