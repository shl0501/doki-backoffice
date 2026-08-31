import assert from "node:assert/strict";
import test from "node:test";

import { buildClassifierPrompt } from "#shared/classification";
import { createLabelDoc, labelAgreement } from "../evaluation/analysis/axis-label.mjs";
import {
  ENSEMBLE_RUNS, ENSEMBLE_SPEC, axisAgreement, flippedLines, majorityLabelDoc,
  planEnsemble, sanitizeLines, softAgreement, splitOverlap, tallyVotes,
} from "../evaluation/analysis/label-ceiling.mjs";

const AXES = ["neutral", "sad", "wistful"];

const profiles = AXES.map((id) => ({
  id, display_name: `${id} (테스트)`,
  labels: [id], voice_description: `${id} 프로필이다.`,
  best_for: ["테스트"], avoid_for: ["테스트 밖"], default_cues: [id],
}));

const draft = {
  generated_at: "2026-08-12T00:00:00.000Z",
  model: "gemini-3.6-flash",
  scripts: [
    {
      id: "s01", scene: "장면 하나", speaker: { name: "가" },
      lines: [
        { index: 0, intended_axis: "neutral", text: "첫 줄이다.", flags: { lexicon: [], bracket: false } },
        { index: 1, intended_axis: "sad", text: "둘째 줄이다.", flags: { lexicon: [], bracket: false } },
        { index: 2, intended_axis: "wistful", text: "셋째 줄이다.", flags: { lexicon: [], bracket: false } },
      ],
    },
    {
      id: "s02", scene: "장면 둘", speaker: { name: "나" },
      lines: [
        { index: 0, intended_axis: "sad", text: "빠질 줄이다.", flags: { lexicon: [], bracket: false } },
      ],
    },
  ],
};

const docWith = (labels) => ({ ...createLabelDoc(draft, AXES), labels });

test("앙상블 구성은 3모델 3/3/2 = 8표다", () => {
  assert.equal(ENSEMBLE_RUNS, 8);
  assert.deepEqual(ENSEMBLE_SPEC.map((entry) => entry.runs), [3, 3, 2]);
  assert.ok(ENSEMBLE_SPEC.every((entry) => entry.model.startsWith("gemini")), "전부 Gemini 모델이다");
});

test("분류기에 넘기는 줄에서 정답이 벗겨진다 — 프롬프트에 intended가 없다", () => {
  // buildClassifierPrompt는 lines를 통째로 JSON 직렬화한다.
  const lines = sanitizeLines(draft.scripts[0]);
  assert.deepEqual(lines, [
    { index: 0, text: "첫 줄이다." },
    { index: 1, text: "둘째 줄이다." },
    { index: 2, text: "셋째 줄이다." },
  ]);
  // cue 어휘는 인자로 받는다 — 이 테스트는 그 내용을 보지 않는다.
  const prompt = buildClassifierPrompt(lines, profiles, ["calm", "sad"]);
  assert.ok(!prompt.input.includes("intended"), "의도 라벨이 프롬프트에 새면 안 된다");
  assert.ok(!prompt.input.includes("flags"), "검사 플래그도 새지 않는다");
});

test("전 줄 excluded인 대본은 부르지 않고, 호출 수는 대본×8이다", () => {
  const doc = docWith({
    "s01:0": { text: "첫 줄이다.", at: "t", axis: "neutral" },
    "s02:0": { text: "빠질 줄이다.", at: "t", excluded: true },
  });
  const plan = planEnsemble(draft, doc);
  assert.deepEqual(plan.scripts, ["s01"]);
  assert.deepEqual(plan.skipped, ["s02"]);
  assert.equal(plan.calls, 8);
  assert.equal(plan.worst_case, 16); // requestClassification 내장 재시도 최대 2회 시도
});

test("표 집계는 줄 단위 분포·모델별 분포·동표를 남긴다", () => {
  const runs = [
    { model: "a", script_id: "s01", lines: [{ index: 0, selected_profile_id: "sad" }] },
    { model: "a", script_id: "s01", lines: [{ index: 0, selected_profile_id: "sad" }] },
    { model: "b", script_id: "s01", lines: [{ index: 0, selected_profile_id: "wistful" }] },
    { model: "b", script_id: "s01", lines: [{ index: 0, selected_profile_id: "wistful" }] },
  ];
  const votes = tallyVotes(draft, runs);
  const entry = votes["s01:0"];
  assert.equal(entry.text, "첫 줄이다.");
  assert.deepEqual(entry.votes, { sad: 2, wistful: 2 });
  assert.deepEqual(entry.by_model, { a: { sad: 2 }, b: { wistful: 2 } });
  assert.equal(entry.total, 4);
  assert.equal(entry.tie, true, "2:2는 동표다");
});

test("다수결 문서는 동표를 라벨로 만들지 않고, labelAgreement에 그대로 물린다", () => {
  const runs = [
    { model: "a", script_id: "s01", lines: [
      { index: 0, selected_profile_id: "neutral" }, { index: 1, selected_profile_id: "sad" }, { index: 2, selected_profile_id: "sad" },
    ] },
    { model: "b", script_id: "s01", lines: [
      { index: 0, selected_profile_id: "neutral" }, { index: 1, selected_profile_id: "sad" }, { index: 2, selected_profile_id: "wistful" },
    ] },
  ];
  const votes = tallyVotes(draft, runs);
  const ensembleDoc = majorityLabelDoc(votes, AXES, "t");
  assert.equal(ensembleDoc.labels["s01:0"].axis, "neutral");
  assert.equal(ensembleDoc.labels["s01:1"].axis, "sad");
  assert.equal(ensembleDoc.labels["s01:2"], undefined, "1:1 동표는 라벨이 없다");

  // 사람 문서와 그대로 비교 — 동표 줄은 자동 제외되어 비교 2줄·일치 1줄.
  const informed = docWith({
    "s01:0": { text: "첫 줄이다.", at: "t", axis: "neutral" },
    "s01:1": { text: "둘째 줄이다.", at: "t", axis: "wistful" },
    "s01:2": { text: "셋째 줄이다.", at: "t", axis: "sad" },
  });
  const queue = draft.scripts.flatMap((script) => script.lines.map((line) => ({
    id: `${script.id}:${line.index}`, text: line.text,
  })));
  const agreement = labelAgreement(queue, informed, ensembleDoc);
  assert.equal(agreement.compared, 2);
  assert.equal(agreement.same, 1);
  assert.deepEqual(agreement.confusion, { wistful: { sad: 1 } });
});

test("소프트 천장은 사람 답의 득표율 평균이고, excluded·표 없는 줄은 뺀다", () => {
  const votes = tallyVotes(draft, [
    { model: "a", script_id: "s01", lines: [{ index: 0, selected_profile_id: "neutral" }] },
    { model: "a", script_id: "s01", lines: [{ index: 0, selected_profile_id: "sad" }] },
  ]);
  const informed = docWith({
    "s01:0": { text: "첫 줄이다.", at: "t", axis: "neutral" }, // 득표율 1/2
    "s01:1": { text: "둘째 줄이다.", at: "t", axis: "sad" },   // 표가 없다 → 제외
    "s02:0": { text: "빠질 줄이다.", at: "t", excluded: true },  // 뺀 줄 → 제외
  });
  const soft = softAgreement(votes, informed);
  assert.equal(soft.lines, 1);
  assert.equal(soft.mean_share, 0.5);

  const byAxis = axisAgreement(votes, informed);
  assert.deepEqual(byAxis, { neutral: { lines: 1, same: 0, tied: 1 } }); // 1:1 동표는 same이 아니다
});

test("뒤집힌 줄과 갈린 줄의 2×2 — 경계는 top_share < 0.75", () => {
  const blind = docWith({
    "s01:0": { text: "첫 줄이다.", at: "t", axis: "sad" },      // informed에서 neutral로 뒤집힘
    "s01:1": { text: "둘째 줄이다.", at: "t", axis: "sad" },     // 유지
  });
  const informed = docWith({
    "s01:0": { text: "첫 줄이다.", at: "t", axis: "neutral" },
    "s01:1": { text: "둘째 줄이다.", at: "t", axis: "sad" },
    "s01:2": { text: "셋째 줄이다.", at: "t", axis: "wistful" }, // 1차에 없다 → stable로 센다
  });
  assert.deepEqual(flippedLines(blind, informed), ["s01:0"]);

  const votes = {
    "s01:0": { text: "첫 줄이다.", votes: { neutral: 2, sad: 2 }, by_model: {}, total: 4, top: "neutral", top_share: 0.5, tie: true },
    "s01:1": { text: "둘째 줄이다.", votes: { sad: 3, wistful: 1 }, by_model: {}, total: 4, top: "sad", top_share: 0.75, tie: false },
    "s01:2": { text: "셋째 줄이다.", votes: { wistful: 2, sad: 2 }, by_model: {}, total: 4, top: "wistful", top_share: 0.5, tie: true },
  };
  const { table, split_ids } = splitOverlap(votes, flippedLines(blind, informed), informed);
  // 0.75는 경계 밖(확고), 0.5는 갈림. s01:0=뒤집힘+갈림, s01:1=유지+확고, s01:2=유지+갈림.
  assert.deepEqual(table, { flipped_split: 1, flipped_solid: 0, stable_split: 1, stable_solid: 1 });
  assert.deepEqual(split_ids.sort(), ["s01:0", "s01:2"]);
});
