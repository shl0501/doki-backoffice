import assert from "node:assert/strict";
import test from "node:test";

import { shortVoiceLabel } from "../lib/chat-request-lib.mjs";
import {
  buildKeymap, buildQueue, createLabelDoc, intentAgreement, labelAgreement, labelProgress,
  pendingIndex, recordLabel, removeLabel, renderAxisGuide, renderScript, verifyAgainstDraft,
} from "../evaluation/analysis/axis-label.mjs";

// 설명 5필드는 AI 분류기가 받는 것(buildClassifierPrompt의 candidates)과 같은 축이다.
const profiles = [
  {
    id: "neutral", display_name: "중립 (1-ai-중립)",
    labels: ["calm", "steady"], voice_description: "차분한 평상시 말투에 강한 프로필이다.",
    best_for: ["안내", "일상 대화"], avoid_for: ["격한 감정"], default_cues: ["calm"],
  },
  {
    id: "sad", display_name: "슬픔 (1-ai-슬픔2)",
    labels: ["sad", "lonely"], voice_description: "슬픔, 외로움, 낮은 에너지 연기에 강한 프로필이다.",
    best_for: ["슬픔", "조용한 고백"], avoid_for: ["활기찬 환호"], default_cues: ["sad"],
  },
  {
    id: "wistful", display_name: "아쉬움 (1-ai-아쉬움)",
    labels: ["wistful"], voice_description: "밝은 아쉬움과 그리움에 강한 프로필이다.",
    best_for: ["아쉬움", "회상"], avoid_for: ["강한 분노"], default_cues: ["wistful"],
  },
];
const AXES = profiles.map((profile) => profile.id);

const draft = {
  generated_at: "2026-08-12T00:00:00.000Z",
  model: "gemini-3.6-flash",
  scripts: [{
    id: "s01",
    scene: "지갑이 없어진 것을 알고 벌어진 실랑이",
    speaker: {
      name: "상혁", age: "30", role: "같이 있던 사람에게 따진다",
      personality: "의심이 앞선다", speech: "반말. 문장이 아주 짧다",
    },
    lines: [
      { index: 0, intended_axis: "neutral", text: "아까 카페에서 계산할 때까지는 있었어." },
      { index: 1, intended_axis: "wistful", text: "아버지가 졸업 선물로 주신 건데." },
      { index: 2, intended_axis: "sad", text: "안에 든 사진까지 전부 사라졌네." },
    ],
  }],
};

const setup = () => {
  const queue = buildQueue(draft);
  return { queue, doc: createLabelDoc(draft, AXES), keymap: buildKeymap(profiles, shortVoiceLabel) };
};

test("숫자 키는 프로필 순서로 고정되고 한글 이름은 기존 함수에서 온다", () => {
  const keymap = buildKeymap(profiles, shortVoiceLabel);
  assert.deepEqual(keymap, [
    { key: "1", axis: "neutral", label: "중립" },
    { key: "2", axis: "sad", label: "슬픔" },
    { key: "3", axis: "wistful", label: "아쉬움" },
  ]);
});

test("화면은 이 줄의 정답과 화자 힌트를 보여주지 않는다", () => {
  const { queue, doc, keymap } = setup();
  const options = { keymap, doc, progress: labelProgress(queue, doc, AXES), profiles };
  const screen = renderScript(queue[1], options);

  assert.ok(!screen.includes("intended"), "필드 이름조차 보이면 안 된다");
  assert.ok(!screen.includes("의심이 앞선다"), "personality는 화면에 없다");
  // 안내 블록은 현재 줄과 무관하다.
  const other = renderScript(queue[0], options);
  const guideOf = (s) => s.slice(s.indexOf("── 축 설명"));
  assert.ok(screen.includes("── 축 설명"), "축 설명 블록이 서야 한다");
  assert.equal(guideOf(screen), guideOf(other), "안내 블록은 어느 줄에서나 동일해야 한다");
  // 읽는 데 필요한 것은 보여준다.
  assert.ok(screen.includes("지갑이 없어진"), "장면은 보여준다");
  assert.ok(screen.includes("반말. 문장이 아주 짧다"), "말투는 감정을 지목하지 않는다");
  assert.ok(screen.includes("상혁"));
  // 대본 세 줄이 다 보인다.
  for (const line of draft.scripts[0].lines) assert.ok(screen.includes(line.text));
  assert.match(screen, /▶.*아버지가 졸업 선물/, "지금 묻는 줄이 표시돼야 한다");
});

test("축 안내 블록은 AI가 받는 5필드를 전부 담고 키 순서를 따른다", () => {
  const keymap = buildKeymap(profiles, shortVoiceLabel);
  const guide = renderAxisGuide(profiles, keymap);
  for (const profile of profiles) {
    assert.ok(guide.includes(profile.voice_description), `${profile.id}의 voice_description`);
    const words = [...profile.labels, ...profile.best_for, ...profile.avoid_for, ...profile.default_cues];
    for (const word of words) assert.ok(guide.includes(word), `${profile.id}의 "${word}"`);
  }
  assert.ok(guide.indexOf("[1] 중립") < guide.indexOf("[2] 슬픔"), "키 순서 = 프로필 순서");
  assert.ok(guide.indexOf("[2] 슬픔") < guide.indexOf("[3] 아쉬움"));
});

test("이미 답한 줄은 표시만 하고 내가 뭐라 답했는지는 숨긴다", () => {
  const { queue, doc, keymap } = setup();
  recordLabel(doc, queue[0], { axis: "sad" }, "t");
  const screen = renderScript(queue[1], { keymap, doc, progress: labelProgress(queue, doc, AXES) });
  assert.ok(screen.includes("✓"), "답한 줄이라는 표시는 있어야 한다");
  assert.ok(!screen.includes("슬픔  아까 카페"), "무엇으로 답했는지는 안 보인다");
});

test("답을 붙이면 대사 원문이 같이 적힌다", () => {
  const { queue, doc } = setup();
  recordLabel(doc, queue[0], { axis: "neutral" }, "2026-08-12T01:00:00.000Z");
  assert.deepEqual(doc.labels["s01:0"], {
    text: "아까 카페에서 계산할 때까지는 있었어.",
    at: "2026-08-12T01:00:00.000Z",
    axis: "neutral",
  });
});

test("초안이 바뀌면 옛 라벨을 조용히 재사용하지 않는다", () => {
  const { queue, doc } = setup();
  recordLabel(doc, queue[0], { axis: "neutral" }, "t");
  assert.deepEqual(verifyAgainstDraft(queue, doc), []);

  doc.labels["s01:0"].text = "다른 문장이었다.";
  assert.match(verifyAgainstDraft(queue, doc)[0], /대사가 바뀌었습니다/);

  doc.labels["s09:9"] = { text: "없는 줄", axis: "sad", at: "t" };
  assert.ok(verifyAgainstDraft(queue, doc).some((p) => /초안에 없는 줄/.test(p)));
});

test("이어서 하기 — 답이 없는 첫 줄로 가고, 다 끝나면 -1", () => {
  const { queue, doc } = setup();
  assert.equal(pendingIndex(queue, doc), 0);
  recordLabel(doc, queue[0], { axis: "neutral" }, "t");
  assert.equal(pendingIndex(queue, doc), 1);
  // 건너뛴 줄이 있으면 끝까지 간 뒤 앞으로 돌아온다.
  recordLabel(doc, queue[2], { axis: "sad" }, "t");
  assert.equal(pendingIndex(queue, doc, 2), 1);
  recordLabel(doc, queue[1], { axis: "wistful" }, "t");
  assert.equal(pendingIndex(queue, doc), -1);
});

test("뺀 줄은 답한 줄로 세지 않는다", () => {
  const { queue, doc } = setup();
  recordLabel(doc, queue[0], { axis: "neutral" }, "t");
  recordLabel(doc, queue[1], { excluded: true, reason: "감정 어휘" }, "t");
  const progress = labelProgress(queue, doc, AXES);
  assert.deepEqual(progress, {
    total: 3, labeled: 1, excluded: 1, remaining: 1,
    by_axis: { neutral: 1, sad: 0, wistful: 0 },
  });
});

test("직전 취소는 그 줄의 답을 지운다", () => {
  const { queue, doc } = setup();
  recordLabel(doc, queue[0], { axis: "neutral" }, "t");
  removeLabel(doc, queue[0]);
  assert.equal(doc.labels["s01:0"], undefined);
  assert.equal(pendingIndex(queue, doc), 0);
});

test("1차↔2차 일치율은 양쪽 다 답한 줄만 세고, 뺀 줄은 제외한다", () => {
  // blind = 설명 없이 답한 문서, informed = 축 설명을 보고 답한 문서.
  const { queue } = setup();
  const blind = createLabelDoc(draft, AXES);
  const informed = createLabelDoc(draft, AXES);
  recordLabel(blind, queue[0], { axis: "neutral" }, "t");
  recordLabel(informed, queue[0], { axis: "neutral" }, "t");    // 같음
  recordLabel(blind, queue[1], { axis: "wistful" }, "t");
  recordLabel(informed, queue[1], { axis: "sad" }, "t");        // 다름
  recordLabel(blind, queue[2], { axis: "sad" }, "t");
  recordLabel(informed, queue[2], { excluded: true }, "t");     // 한쪽이 뺀 줄 → 제외
  const agreement = labelAgreement(queue, blind, informed);
  assert.equal(agreement.compared, 2);
  assert.equal(agreement.same, 1);
  assert.equal(agreement.rate, 0.5);
  assert.deepEqual(agreement.confusion, { wistful: { sad: 1 } });
});

test("의도와의 일치율은 뺀 줄을 빼고 세고, 갈린 자리를 남긴다", () => {
  const { queue, doc } = setup();
  recordLabel(doc, queue[0], { axis: "neutral" }, "t");   // 의도와 같음
  recordLabel(doc, queue[1], { axis: "sad" }, "t");       // 의도 wistful → 사람 sad
  recordLabel(doc, queue[2], { excluded: true }, "t");    // 세지 않는다
  const agreement = intentAgreement(queue, doc);
  assert.equal(agreement.compared, 2);
  assert.equal(agreement.same, 1);
  assert.equal(agreement.rate, 0.5);
  assert.deepEqual(agreement.confusion, { wistful: { sad: 1 } });
});
