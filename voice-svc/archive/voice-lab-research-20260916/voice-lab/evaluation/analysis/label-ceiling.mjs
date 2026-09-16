// 라벨 천장(사람 라벨 ↔ LLM 앙상블 일치율) 측정의 순수 규칙 — 호출 계획, 표 집계,
// 다수결·소프트·축별 일치율, 복합감정 판정표. LLM을 부르는 것은
// tools/probe-label-ceiling.mjs다.
// 설계: voice-lab/docs/classification/embedding-design.md §6 · §8

/** 앙상블 구성 — 모델과 각 모델의 호출 횟수. */
export const ENSEMBLE_SPEC = [
  { model: "gemini-3.6-flash", runs: 3 },
  { model: "gemini-3.5-flash-lite", runs: 3 },
  { model: "gemini-3.5-flash", runs: 2 },
];

export const ENSEMBLE_RUNS = ENSEMBLE_SPEC.reduce((total, entry) => total + entry.runs, 0);

/** "갈린 줄"의 경계 — 최다 득표 비율이 이 값 미만이면 앙상블이 갈렸다고 본다. */
export const SPLIT_SHARE = 0.75;

/** 분류기에 넘길 줄 — `index`와 `text`만 남기고 `intended_axis`·`flags`는 벗긴다. */
export function sanitizeLines(script) {
  return script.lines.map((line) => ({ index: line.index, text: line.text }));
}

/**
 * 호출 계획 `{ scripts, skipped, calls, worst_case }`. 전 줄이 excluded인 대본은
 * `skipped`로 빠지고 호출 수에 들지 않는다. `worst_case`는 `requestClassification`의
 * 내장 재시도(최대 2회 시도)를 반영한 값이다.
 */
export function planEnsemble(draft, labelDoc) {
  const scripts = [];
  const skipped = [];
  for (const script of draft.scripts) {
    const allExcluded = script.lines.every(
      (line) => labelDoc.labels[`${script.id}:${line.index}`]?.excluded,
    );
    (allExcluded ? skipped : scripts).push(script.id);
  }
  const calls = scripts.length * ENSEMBLE_RUNS;
  return { scripts, skipped, calls, worst_case: calls * 2 };
}

/**
 * 표 집계. run 하나 = `{ model, script_id, lines: [{index, selected_profile_id}] }`
 * (실패한 run은 넣지 않는다 — 그 줄의 표는 실제 응답 수 기준이 된다).
 */
export function tallyVotes(draft, runs) {
  const textOf = new Map();
  for (const script of draft.scripts) {
    for (const line of script.lines) textOf.set(`${script.id}:${line.index}`, line.text);
  }
  const votes = {};
  for (const run of runs) {
    for (const line of run.lines) {
      const id = `${run.script_id}:${line.index}`;
      const entry = (votes[id] ??= { text: textOf.get(id), votes: {}, by_model: {} });
      entry.votes[line.selected_profile_id] = (entry.votes[line.selected_profile_id] ?? 0) + 1;
      const bucket = (entry.by_model[run.model] ??= {});
      bucket[line.selected_profile_id] = (bucket[line.selected_profile_id] ?? 0) + 1;
    }
  }
  for (const entry of Object.values(votes)) {
    const sorted = Object.entries(entry.votes).sort((a, b) => b[1] - a[1]);
    entry.total = sorted.reduce((sum, [, count]) => sum + count, 0);
    entry.top = sorted[0][0];
    entry.top_share = entry.total ? sorted[0][1] / entry.total : 0;
    entry.tie = sorted.length > 1 && sorted[1][1] === sorted[0][1];
  }
  return votes;
}

/**
 * 다수결을 라벨 문서 모양으로 — `labelAgreement(사람 문서, 이 문서)`에 그대로
 * 물릴 수 있다. 동표 줄은 라벨을 만들지 않아 비교에서 빠진다.
 */
export function majorityLabelDoc(votes, axes, at) {
  const labels = {};
  for (const [id, entry] of Object.entries(votes)) {
    if (entry.tie) continue;
    labels[id] = { text: entry.text, at, axis: entry.top };
  }
  return { axes, labels };
}

/** 사람 답이 표의 몇 %를 받았는가의 평균 — 다수결보다 부드러운 보조 천장. */
export function softAgreement(votes, labelDoc) {
  let lines = 0;
  let mass = 0;
  for (const [id, human] of Object.entries(labelDoc.labels)) {
    if (human.excluded) continue;
    const entry = votes[id];
    if (!entry?.total) continue;
    lines += 1;
    mass += (entry.votes[human.axis] ?? 0) / entry.total;
  }
  return { lines, mean_share: lines ? mass / lines : 0 };
}

/** 축별 다수결 일치 — 분모는 사람 라벨 기준. 동표는 same으로 세지 않는다. */
export function axisAgreement(votes, labelDoc) {
  const byAxis = {};
  for (const [id, human] of Object.entries(labelDoc.labels)) {
    if (human.excluded) continue;
    const entry = votes[id];
    if (!entry?.total) continue;
    const row = (byAxis[human.axis] ??= { lines: 0, same: 0, tied: 0 });
    row.lines += 1;
    if (entry.tie) row.tied += 1;
    else if (entry.top === human.axis) row.same += 1;
  }
  return byAxis;
}

/** 사람이 두 라운드에서 축을 바꾼 줄 — 양쪽 다 답한 줄만 본다. */
export function flippedLines(docA, docB) {
  const flipped = [];
  for (const [id, a] of Object.entries(docA.labels)) {
    const b = docB.labels[id];
    if (!b || a.excluded || b.excluded) continue;
    if (a.axis !== b.axis) flipped.push(id);
  }
  return flipped;
}

/**
 * "앙상블이 갈렸는가 × 사람이 라운드 간 답을 바꿨는가"의 2×2 표와 갈린 줄 id 목록.
 * 1차에서 답이 없거나 excluded였던 줄은 뒤집힘을 판정할 수 없어 stable로 센다.
 * 해석: voice-lab/docs/classification/embedding-design.md §8-3
 */
export function splitOverlap(votes, flippedIds, labelDoc) {
  const flipped = new Set(flippedIds);
  const table = { flipped_split: 0, flipped_solid: 0, stable_split: 0, stable_solid: 0 };
  const splitIds = [];
  for (const [id, human] of Object.entries(labelDoc.labels)) {
    if (human.excluded) continue;
    const entry = votes[id];
    if (!entry?.total) continue;
    const split = entry.top_share < SPLIT_SHARE;
    if (split) splitIds.push(id);
    table[`${flipped.has(id) ? "flipped" : "stable"}_${split ? "split" : "solid"}`] += 1;
  }
  return { table, split_ids: splitIds };
}
