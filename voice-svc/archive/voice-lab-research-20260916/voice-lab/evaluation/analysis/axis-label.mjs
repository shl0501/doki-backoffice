// 축 검증셋 라벨링의 순수 화면·상태 규칙 (대화형 CLI는 tools/label-axis-validation.mjs).
// 화면 문자열·키맵·진행 집계·일치율을 만든다. 화면에는 생성 의도(intended_axis)와
// 화자 personality를 싣지 않고, 저장 라벨에는 대사 원문을 함께 적는다.
// 설계: voice-lab/docs/classification/embedding-design.md §5-0

/** 숫자 키 → 축. 순서는 프로필 순서로 고정하며 줄마다 바뀌지 않는다. */
export function buildKeymap(profiles, shortLabel) {
  return profiles.map((profile, index) => ({
    key: String(index + 1),
    axis: profile.id,
    label: shortLabel(profile.display_name, profile.id),
  }));
}

/** 초안의 대본들을 라벨링 큐로 펼친다. 대본 안의 줄 순서는 그대로 둔다. */
export function buildQueue(draft) {
  return draft.scripts.flatMap((script) => script.lines.map((line) => ({
    id: `${script.id}:${line.index}`,
    script_id: script.id,
    index: line.index,
    text: line.text,
    script,
  })));
}

export function createLabelDoc(draft, axisIds) {
  return {
    draft_generated_at: draft.generated_at,
    draft_model: draft.model,
    axes: axisIds,
    labels: {},
  };
}

/** 라벨 하나. `value`는 `{ axis }` 또는 `{ excluded: true, reason }`. */
export function recordLabel(doc, item, value, at) {
  doc.labels[item.id] = { text: item.text, at, ...value };
  return doc;
}

export function removeLabel(doc, item) {
  delete doc.labels[item.id];
  return doc;
}

/** 아직 답이 안 붙은 첫 줄. 없으면 -1. */
export function pendingIndex(queue, doc, from = 0) {
  for (let i = from; i < queue.length; i += 1) {
    if (!doc.labels[queue[i].id]) return i;
  }
  for (let i = 0; i < Math.min(from, queue.length); i += 1) {
    if (!doc.labels[queue[i].id]) return i;
  }
  return -1;
}

export function labelProgress(queue, doc, axisIds) {
  const byAxis = Object.fromEntries(axisIds.map((axis) => [axis, 0]));
  let labeled = 0;
  let excluded = 0;
  for (const item of queue) {
    const entry = doc.labels[item.id];
    if (!entry) continue;
    if (entry.excluded) { excluded += 1; continue; }
    labeled += 1;
    byAxis[entry.axis] = (byAxis[entry.axis] ?? 0) + 1;
  }
  return { total: queue.length, labeled, excluded, remaining: queue.length - labeled - excluded, by_axis: byAxis };
}

/**
 * 불러온 라벨을 현재 초안과 대조한다. 초안에 없는 줄, 그리고 같은 id인데 대사가
 * 달라진 줄을 문제 문자열 목록으로 낸다. 빈 배열이면 통과.
 */
export function verifyAgainstDraft(queue, doc) {
  const byId = new Map(queue.map((item) => [item.id, item]));
  const problems = [];
  for (const [id, entry] of Object.entries(doc.labels)) {
    const item = byId.get(id);
    if (!item) { problems.push(`초안에 없는 줄에 라벨이 있습니다: ${id}`); continue; }
    if (entry.text !== item.text) {
      problems.push(`${id}의 대사가 바뀌었습니다. 라벨: "${entry.text}" / 초안: "${item.text}"`);
    }
  }
  return problems;
}

/**
 * 사람 라벨과 초안 `intended_axis`의 일치율·혼동표. 뺀 줄(excluded)은 세지 않는다.
 * 라벨 천장은 이 값이 아니라 사람↔LLM 앙상블 일치율이다
 * (설계: voice-lab/docs/classification/embedding-design.md §8).
 */
export function intentAgreement(queue, doc) {
  const intentById = new Map(queue.map((item) => [
    item.id, item.script.lines.find((line) => line.index === item.index)?.intended_axis,
  ]));
  let compared = 0;
  let same = 0;
  const confusion = {};
  for (const [id, entry] of Object.entries(doc.labels)) {
    if (entry.excluded) continue;
    const intent = intentById.get(id);
    if (!intent) continue;
    compared += 1;
    if (intent === entry.axis) same += 1;
    else {
      const bucket = (confusion[intent] ??= {});
      bucket[entry.axis] = (bucket[entry.axis] ?? 0) + 1;
    }
  }
  return { compared, same, rate: compared ? same / compared : 0, confusion };
}

/**
 * 두 라벨 문서(예: 1차 blind ↔ informed)의 일치율. 어느 한쪽이라도 답이 없거나
 * 뺀 줄(excluded)은 세지 않는다. confusion은 `[docA의 축][docB의 축] = n`.
 */
export function labelAgreement(queue, docA, docB) {
  let compared = 0;
  let same = 0;
  const confusion = {};
  for (const item of queue) {
    const a = docA.labels[item.id];
    const b = docB.labels[item.id];
    if (!a || !b || a.excluded || b.excluded) continue;
    compared += 1;
    if (a.axis === b.axis) same += 1;
    else {
      const bucket = (confusion[a.axis] ??= {});
      bucket[b.axis] = (bucket[b.axis] ?? 0) + 1;
    }
  }
  return { compared, same, rate: compared ? same / compared : 0, confusion };
}

/**
 * 축 안내 블록. 분류기가 candidates로 받는 설명 5필드(labels · voice_description ·
 * best_for · avoid_for · default_cues)를 그대로 적는다. 출력은 어느 줄에서나
 * 문자 단위로 동일하다.
 */
export function renderAxisGuide(profiles, keymap) {
  const out = ["── 축 설명 · AI 분류기가 받는 것과 같은 내용 ──"];
  profiles.forEach((profile, index) => {
    const entry = keymap[index];
    out.push(`[${entry.key}] ${entry.label} · ${profile.labels.join("·")} · cue: ${profile.default_cues.join("·")}`);
    out.push(`    ${profile.voice_description}`);
    out.push(`    잘 맞음: ${profile.best_for.join(" · ")} / 피함: ${profile.avoid_for.join(" · ")}`);
  });
  return out.join("\n");
}

/**
 * 한 줄을 물어보는 화면 문자열. 대본 전체를 싣되 이미 답한 줄은 ✓/✕ 표시만 하고
 * 어떤 축으로 답했는지는 싣지 않으며, 화자 personality와 `intended_axis`도 싣지
 * 않는다. `profiles`를 주면 대본과 키 안내 사이에 축 안내 블록이 선다.
 */
export function renderScript(item, { keymap, doc, progress, profiles }) {
  const { script } = item;
  const speaker = script.speaker ?? {};
  const head = [
    `━━ ${script.id}  ${script.scene}`,
    speaker.name ? `   화자: ${speaker.name}(${speaker.age}) · ${speaker.role}` : null,
    speaker.speech ? `   말투: ${speaker.speech}` : null,
    "",
  ].filter((line) => line !== null);

  const body = script.lines.map((line) => {
    const id = `${script.id}:${line.index}`;
    const isTarget = line.index === item.index;
    const done = doc.labels[id] ? (doc.labels[id].excluded ? "✕" : "✓") : " ";
    const mark = isTarget ? "▶" : " ";
    return `${mark} ${done} ${line.text}`;
  });

  const guide = profiles ? ["", renderAxisGuide(profiles, keymap)] : [];

  const keys = keymap.map((entry) => `[${entry.key}]${entry.label}`).join(" ");
  const foot = [
    "",
    `   ${keys}`,
    "   [x]이 줄 빼기  [u]직전 취소  [q]저장하고 나가기",
    `   진행 ${progress.labeled + progress.excluded}/${progress.total}` +
      (progress.excluded ? ` (뺀 줄 ${progress.excluded})` : ""),
  ];
  return [...head, ...body, ...guide, ...foot].join("\n");
}
