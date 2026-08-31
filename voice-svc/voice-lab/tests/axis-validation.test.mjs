import assert from "node:assert/strict";
import test from "node:test";

import {
  EMOTION_LEXICON, SCENE_SEEDS, SCRIPT_SEEDS, buildDraftPrompt, buildLexicon, charNgrams,
  checkLeakage, checkStructure, draftJsonSchema, endsRetrospective, nearDuplicates,
  retrospectByAxis, seededShuffle, summarizeDraft, validateDraft,
} from "../evaluation/analysis/axis-validation.mjs";

const AXES = ["neutral", "sad", "happy", "angry", "anxious", "affectionate", "wistful"];

const profiles = [
  { id: "neutral", labels: ["neutral", "calm"], voice_description: "기준 음색.", best_for: ["일상 대화", "설명"] },
  { id: "sad", labels: ["sad", "lonely"], voice_description: "낮은 에너지.", best_for: ["상실"] },
  { id: "happy", labels: ["happy", "excited"], voice_description: "높은 에너지.", best_for: ["환호"] },
  { id: "angry", labels: ["angry", "frustrated"], voice_description: "대립.", best_for: ["추궁"] },
  { id: "anxious", labels: ["nervous", "scared"], voice_description: "긴장.", best_for: ["초조"] },
  { id: "affectionate", labels: ["warm"], voice_description: "다정함.", best_for: ["위로"] },
  { id: "wistful", labels: ["bittersweet"], voice_description: "지나간 것.", best_for: ["회상"] },
];

const scriptOf = (axisOrder, texts) => ({
  id: "s01",
  lines: axisOrder.map((axis, index) => ({ index, intended_axis: axis, text: texts?.[index] ?? `${index}번 줄입니다.` })),
});

test("시드가 같으면 축 순서가 같고, 축은 하나도 잃지 않는다", () => {
  assert.deepEqual(seededShuffle(AXES, 1001), seededShuffle(AXES, 1001));
  assert.notDeepEqual(seededShuffle(AXES, 1001), seededShuffle(AXES, 1002));
  for (const seed of [1000, 1007, 1019]) {
    assert.deepEqual([...seededShuffle(AXES, seed)].sort(), [...AXES].sort());
  }
  // 20대본의 첫 축이 4종 이상으로 흩어진다.
  const firsts = new Set(Array.from({ length: 20 }, (_, i) => seededShuffle(AXES, 1000 + i)[0]));
  assert.ok(firsts.size >= 4, `첫 축이 ${firsts.size}종뿐이다`);
});

test("시드는 20편이고 장면·화자가 모두 다르다", () => {
  assert.equal(SCRIPT_SEEDS.length, 20);
  assert.equal(new Set(SCENE_SEEDS).size, 20);
  assert.equal(new Set(SCRIPT_SEEDS.map((seed) => seed.speaker.name)).size, 20);
  // 화자 카드는 다섯 항목이 다 차 있어야 한다.
  for (const seed of SCRIPT_SEEDS) {
    for (const field of ["name", "age", "role", "personality", "speech"]) {
      assert.ok(seed.speaker[field]?.trim(), `${seed.speaker.name}.${field}가 비었다`);
    }
  }
  const 존댓말 = SCRIPT_SEEDS.filter((seed) => seed.speaker.speech.includes("존댓말")).length;
  assert.ok(존댓말 >= 3, `존댓말 화자가 ${존댓말}명뿐이다`);
});

test("라벨링 화면에 나가는 항목에는 감정 어휘가 없다", () => {
  // 라벨링 화면에 나가는 항목은 scene·role·speech 셋이다.
  for (const seed of SCRIPT_SEEDS) {
    for (const [field, value] of [["scene", seed.scene], ["role", seed.speaker.role], ["speech", seed.speaker.speech]]) {
      const hits = EMOTION_LEXICON.filter((word) => value.includes(word));
      assert.deepEqual(hits, [], `${seed.speaker.name}.${field}에 감정 어휘: ${hits.join(",")}`);
    }
  }
});

test("회상형 어미는 문장 끝에서만 센다", () => {
  assert.equal(endsRetrospective("예전엔 명절마다 다 같이 만두도 빚고 그랬는데."), true);
  assert.equal(endsRetrospective("작년 이맘때도 우리는 여기서 나란히 앉아있었는데"), true);
  // 문장 중간에 있는 것은 어미가 아니다.
  assert.equal(endsRetrospective("그랬는데도 나는 그냥 웃었어."), false);
  assert.equal(endsRetrospective("이 컵, 아직도 못 버렸네."), false);

  const flat = [
    { axis: "wistful", text: "그때는 다 같이 모였는데." },
    { axis: "wistful", text: "이 컵, 아직 못 버렸네." },
    { axis: "sad", text: "이제 아무도 없어." },
  ];
  assert.deepEqual(retrospectByAxis(flat, ["wistful", "sad"]), {
    wistful: { total: 2, hits: 1 }, sad: { total: 1, hits: 0 },
  });
});

test("감정을 이름 부르는 줄은 잡고, 행동·신체 묘사는 통과시킨다", () => {
  assert.deepEqual(checkLeakage("그때는 정말 슬펐어.", EMOTION_LEXICON).lexicon, ["슬펐"]);
  assert.deepEqual(checkLeakage("손이 자꾸 떨려서 컵을 놓쳤어. 눈물이 났어.", EMOTION_LEXICON).lexicon, []);
  assert.deepEqual(checkLeakage("한숨만 나오네. 미안하다는 말은 했어.", EMOTION_LEXICON).lexicon, []);
});

test("대괄호는 라벨 누출이다", () => {
  // 서명 대사에는 감정 태그가 섞이지 않아야 한다.
  assert.equal(checkLeakage("[anxious] 어떡하지.", EMOTION_LEXICON).bracket, true);
  assert.equal(checkLeakage("어떡하지.", EMOTION_LEXICON).bracket, false);
});

test("금지어는 영문 labels·축 id를 얹되 best_for는 얹지 않는다", () => {
  const lexicon = buildLexicon(profiles);
  assert.ok(lexicon.includes("bittersweet"), "영문 labels는 금지어에 들어간다");
  assert.ok(lexicon.includes("affectionate"), "축 id도 금지어에 들어간다");
  // 픽스처의 neutral.best_for에는 "설명"·"일상 대화"가 있다.
  assert.ok(!lexicon.includes("설명"), "best_for에서 파생하면 안 된다");
  assert.ok(!lexicon.includes("일상 대화"));
});

test("구조 검사는 줄 수·축 누락·축 중복을 각각 잡는다", () => {
  assert.deepEqual(checkStructure(scriptOf(AXES), AXES), []);

  const short = scriptOf(AXES.slice(0, 6));
  const shortProblems = checkStructure(short, AXES);
  assert.ok(shortProblems.some((p) => p.includes("줄 수가 6")));
  assert.ok(shortProblems.some((p) => p.includes("빠진 축: wistful")));

  const dup = scriptOf(["neutral", "sad", "sad", "angry", "anxious", "affectionate", "wistful"]);
  assert.ok(checkStructure(dup, AXES).some((p) => p.includes("두 번 나왔습니다: sad")));

  const empty = scriptOf(AXES, ["", "a", "b", "c", "d", "e", "f"]);
  assert.ok(checkStructure(empty, AXES).some((p) => p.includes("대사가 비어 있습니다")));

  assert.deepEqual(checkStructure({}, AXES), ["lines가 배열이 아닙니다."]);
});

test("표면 중복은 잡지만 의미 충돌은 못 잡는다", () => {
  const repeat = [
    { id: "a", text: "그날은 정말 아무 말도 못 했어." },
    { id: "b", text: "그날은 정말 아무 말도 못 하겠더라." },
  ];
  assert.ok(nearDuplicates(repeat)[0].score >= 0.5, "표면 반복은 잡힌다");

  // 어절 하나만 겹치는 의미 충돌 쌍 — 문자 n-gram 점수는 0.2 미만이다.
  const semantic = [
    { id: "a", text: "축하한다고 말해 줬지만, 사실은 나만 제자리에 남겨진 것 같아서 마음이 무거웠어." },
    { id: "b", text: "축하한다고 웃으며 말했지만, 속으로는 조금 서운했어." },
  ];
  assert.equal(nearDuplicates(semantic).length, 0, "임계 0.5로는 안 잡힌다");
  assert.ok(nearDuplicates(semantic, { threshold: 0 })[0].score < 0.2);
});

test("n-gram은 공백·문장부호를 무시한다", () => {
  assert.deepEqual([...charNgrams("가나다라")], ["가나다", "나다라"]);
  assert.deepEqual([...charNgrams("가 나, 다! 라")], ["가나다", "나다라"]);
  assert.deepEqual([...charNgrams("가나")], []);
});

test("스키마가 7축을 enum으로 잠그고 줄 수를 고정한다", () => {
  const schema = draftJsonSchema(AXES);
  assert.deepEqual(schema.properties.lines.items.properties.intended_axis.enum, AXES);
  assert.equal(schema.properties.lines.minItems, 7);
  assert.equal(schema.properties.lines.maxItems, 7);
  assert.equal(schema.additionalProperties, false);
});

test("프롬프트는 감정 이름 금지·sad↔wistful 분기·어미 제약·화자를 담는다", () => {
  const seed = SCRIPT_SEEDS[0];
  const prompt = buildDraftPrompt({ scene: seed.scene, speaker: seed.speaker, axisOrder: AXES, profiles });
  assert.match(prompt.instructions, /never name an emotion/i);
  assert.match(prompt.instructions, /Distinguish sad from wistful/i);
  assert.match(prompt.instructions, /No square brackets/i);
  assert.match(prompt.instructions, /했었는데/, "회상형 어미 금지");
  assert.match(prompt.instructions, /Speak as the given character/i);
  const input = JSON.parse(prompt.input);
  assert.equal(input.scene, seed.scene);
  assert.equal(input.speaker.speech, seed.speaker.speech);
  assert.deepEqual(input.targets.map((t) => t.axis), AXES);
  assert.throws(() => buildDraftPrompt({ scene: "x", speaker: {}, axisOrder: ["nope"], profiles }), /프로필에 없는 축/);
});

test("검증은 축 순서가 요청과 다르면 거절한다", () => {
  // 스키마는 enum만 보장하고 순서는 보장하지 않는다.
  const payload = { scene_title: "제목", ...scriptOf(AXES) };
  assert.equal(validateDraft(payload, { axisOrder: AXES }).lines.length, 7);

  const swapped = { scene_title: "제목", ...scriptOf([...AXES].reverse()) };
  assert.throws(() => validateDraft(swapped, { axisOrder: AXES }), /축이 요청과 다릅니다/);
  assert.throws(() => validateDraft({ ...payload, scene_title: "  " }, { axisOrder: AXES }), /제목이 비어 있습니다/);
});

test("집계는 축별 줄 수와 누출을 함께 낸다", () => {
  const scripts = [
    { id: "s01", lines: AXES.map((axis, index) => ({ index, intended_axis: axis, text: `${index}번 줄입니다.` })) },
    { id: "s02", lines: AXES.map((axis, index) => ({ index, intended_axis: axis, text: index === 1 ? "너무 슬퍼." : `다른 ${index}번 줄.` })) },
  ];
  const summary = summarizeDraft(scripts, EMOTION_LEXICON, AXES);
  assert.equal(summary.lines, 14);
  assert.deepEqual(Object.values(summary.by_axis), Array(7).fill(2));
  assert.equal(summary.leaks.length, 1);
  assert.equal(summary.leaks[0].id, "s02:1");
  assert.deepEqual(summary.leaks[0].flags.lexicon, ["슬퍼"]);
});
