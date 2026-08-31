import assert from "node:assert/strict";
import test from "node:test";

import {
  confusionFor, latestStressRun, passedClipDigest, renderAxisSection,
  renderListeningPage, renderWorksheet, splitTags,
} from "../evaluation/analysis/axis-definition.mjs";

// 실물 런 디렉터리를 읽지 않고 픽스처만 쓴다.

const WISTFUL_SUMMARY = {
  tts_used: 32,
  passed_clips: [
    { id: "w-s0-a0", text: "[nervous][upset]내 마음은 그런 뜻이 아닌데, 자꾸 엉뚱하게 전해져서 답답해.", cosine: 0.9315 },
    { id: "w-s6-a0", text: "[nervous][upset]내 마음은 그런 뜻이 아닌데, 자꾸 엉뚱하게 전해져서 답답해.", cosine: 0.8909 },
    { id: "w-s1-a0", text: "[disappointed] 조금만 더 일찍 용기를 냈더라면 결과가 달랐을 텐데.", cosine: 0.9208 },
    { id: "w-s7-a0", text: "[disappointed] 조금만 더 일찍 용기를 냈더라면 결과가 달랐을 텐데.", cosine: 0.9054 },
    { id: "w-s2-a1", text: "[disappointed] 하고 싶던 말이 많았는데, 결국 아무것도 전하지 못하고 돌아왔어.", cosine: 0.9315 },
    { id: "w-s9-a2", text: "[regretful] 다들 즐거워 보였는데 나만 겉돌다 온 기분이라 마음이 헛헛해.", cosine: 0.9177 },
  ],
};

test("태그와 대사를 나눈다", () => {
  assert.deepEqual(splitTags("[nervous][upset]답답해."), { tags: ["[nervous]", "[upset]"], plain: "답답해." });
  assert.deepEqual(splitTags("태그 없음"), { tags: [], plain: "태그 없음" });
});

test("투입 클립을 대사별로 접어 재료 편중을 드러낸다", () => {
  const digest = passedClipDigest(WISTFUL_SUMMARY);
  assert.equal(digest.clips, 6);
  assert.equal(digest.distinct_texts, 4);
  assert.equal(digest.pass_rate, 6 / 32);
  assert.equal(digest.top2_share, 4 / 6);

  const top = digest.texts[0];
  assert.equal(top.count, 2);
  assert.deepEqual(top.tags, ["[nervous]", "[upset]"]);
  assert.equal(top.cos_min, 0.891);
  assert.equal(top.cos_max, 0.931);

  // 화자 유사도 최하위 클립도 함께 낸다.
  assert.equal(digest.lowest.id, "w-s6-a0");
  assert.equal(digest.lowest.cosine, 0.891);
});

test("재료가 없으면 통과율을 지어내지 않는다", () => {
  const digest = passedClipDigest({ passed_clips: [], tts_used: null });
  assert.equal(digest.clips, 0);
  assert.equal(digest.pass_rate, null);
  assert.equal(digest.top2_share, null);
  assert.equal(digest.lowest, null);
});

const DRAFT = {
  scripts: [{
    id: "s01",
    lines: [
      { index: 0, intended_axis: "sad" },
      { index: 1, intended_axis: "sad" },
      { index: 2, intended_axis: "sad" },
      { index: 3, intended_axis: "wistful" },
      { index: 4, intended_axis: "happy" },
    ],
  }],
};
const LABELS = {
  labels: {
    "s01:0": { axis: "sad" },
    "s01:1": { axis: "wistful" },
    "s01:2": { excluded: true },
    "s01:3": { axis: "affectionate" },
    "s01:4": { axis: "sad" },
  },
};

test("혼동은 나간 것·들어온 것·최종을 따로 센다", () => {
  const sad = confusionFor("sad", DRAFT, LABELS);
  assert.equal(sad.intended, 3, "이 축으로 쓴 줄 (뺀 줄 포함)");
  assert.equal(sad.kept, 1);
  assert.equal(sad.excluded, 1);
  assert.deepEqual(sad.out, { wistful: 1 });
  assert.deepEqual(sad.in, { happy: 1 }, "happy로 쓴 줄이 사람 눈에는 sad였다");
  assert.equal(sad.final, 2, "최종 sad 라벨 = 유지 1 + 유입 1");

  const wistful = confusionFor("wistful", DRAFT, LABELS);
  assert.equal(wistful.kept, 0);
  assert.deepEqual(wistful.out, { affectionate: 1 });
  assert.deepEqual(wistful.in, { sad: 1 });
});

test("뺀 줄은 최종 수에도 유입에도 안 들어간다", () => {
  const only = confusionFor("sad", DRAFT, { labels: { "s01:0": { excluded: true } } });
  assert.equal(only.intended, 1);
  assert.equal(only.kept, 0);
  assert.equal(only.excluded, 1);
  assert.equal(only.final, 0);
});

test("스트레스 런은 번호가 가장 큰 것을 고른다", () => {
  const dirs = ["stress-3ai-sad-v1", "stress-3ai-sad-v3", "stress-3ai-sad-v5", "stress-3ai-sad-v4", "stress-3ai-angry-v3"];
  assert.equal(latestStressRun("sad", dirs, "stress-3ai-").name, "stress-3ai-sad-v5");
  assert.equal(latestStressRun("angry", dirs, "stress-3ai-").version, 3);
  assert.equal(latestStressRun("wistful", dirs, "stress-3ai-"), null);
  // 접두사가 다른 세트를 잘못 집지 않는다.
  assert.equal(latestStressRun("sad", dirs, "stress-1ai-"), null);
});

const SECTION = {
  axis: "sad",
  label_ko: "슬픔",
  display_name: "슬픔 (3-ai-슬픔-5)",
  profile: {
    labels: ["sad", "lonely"],
    voice_description: "슬픔, 외로움, 후회, 낮은 에너지 연기에 강한 동일 성우 프로필이다.",
    best_for: ["슬픔", "외로움", "후회", "조용한 고백"],
    avoid_for: ["활기찬 환호", "강한 분노", "장난"],
    default_cues: ["sad"],
  },
  signature: "[sobbing]오빠, 안돼!! 왜 벌써 간거야.",
  cue_ladder: [["sad"], ["lonely"], ["regretful"], ["sad", "sighing"]],
  digest: passedClipDigest(WISTFUL_SUMMARY),
  confusion: confusionFor("sad", DRAFT, LABELS),
  listen: {
    run: "stress-3ai-sad-v5",
    files: [{ name: "l00-r00.mp3", text: "그날 이후로는 그 노래를 …" }],
    applied_cue: ["sad"],
  },
};

test("들을 음원에 어떤 태그가 붙어 생성됐는지 밝힌다", () => {
  const section = renderAxisSection(SECTION);
  assert.match(section, /생성에 붙은 태그: `\[sad\]`/);
  assert.match(section, /실제 라우팅될 때와 같은 조건/);

  const page = renderListeningPage({ sections: [SECTION], generatedAt: "t", stressSet: "3ai" });
  assert.match(page, /음성에 붙은 태그/);
  assert.match(page, /\[sad\]/);
});

test("같은 문장 A/B: 문장 하나당 전담·중립 짝이 본문이고, 스트레스 샘플은 접힘으로 내려간다", () => {
  const withCompare = {
    ...SECTION,
    compare: {
      cues: ["sad"], target_version: 5, anchor_version: 1,
      rows: [{
        kind: "감정 대본", text: "그 사람이 쓰던 컵을 …",
        target: "../acceptance-3ai/sad-v5/mp3/e00.mp3",
        anchor: "../acceptance-3ai/anchor/mp3/abc.mp3",
      }],
    },
  };
  const page = renderListeningPage({ sections: [withCompare], generatedAt: "t", stressSet: "3ai" });
  assert.match(page, /같은 문장을 같은 태그/);
  assert.match(page, /sad-v5\/mp3\/e00\.mp3/, "전담 쪽 음원");
  assert.match(page, /anchor\/mp3\/abc\.mp3/, "중립 쪽 음원");
  const pairBlock = page.slice(page.indexOf('<ul class="pairs">'), page.indexOf("</ul>", page.indexOf('<ul class="pairs">')));
  assert.equal((pairBlock.match(/<audio /g) ?? []).length, 2, "짝 한 줄 = 전담 1 + 중립 1");
  assert.match(page, /<details class="more"><summary>전담 성우 추가 샘플/, "스트레스 샘플은 접힘으로");
  assert.ok(page.indexOf('<ul class="pairs">') < page.indexOf("l00-r00.mp3"), "짝이 본문, 샘플이 부록");

  // compare가 없는 중립 축 등은 단일 목록을 접지 않고 표시한다.
  const plain = renderListeningPage({ sections: [SECTION], generatedAt: "t", stressSet: "3ai" });
  assert.doesNotMatch(plain, /같은 문장을 같은 태그/);
  assert.doesNotMatch(plain, /details class="more"/);
  assert.match(plain, /l00-r00\.mp3/);
});

test("축 절에는 사람이 채울 빈칸이 있다", () => {
  const section = renderAxisSection(SECTION);
  assert.match(section, /이 성우는 \(한 줄로\):/);
  assert.match(section, /담당해야 할 것:/);
  assert.match(section, /담당하면 안 되는 것:/);
  assert.match(section, /지금 설정과 다른 점:/);
});

test("축 절은 설정·재료·사람 라벨·들을 파일을 나란히 놓는다", () => {
  const section = renderAxisSection(SECTION);
  assert.match(section, /슬픔, 외로움, 후회/, "지금 설정의 산문");
  assert.match(section, /\[sobbing\]오빠, 안돼/, "서명 대사에 태그가 그대로 보여야 한다");
  assert.match(section, /sad → lonely → regretful → sad\+sighing/);
  assert.match(section, /통과율 \*\*19%\*\*/);
  assert.match(section, /1줄 유지/);
  assert.match(section, /l00-r00\.mp3/);
});

test("자료가 없으면 조용히 건너뛰지 않고 '자료 없음'이라고 적는다", () => {
  const bare = renderAxisSection({ axis: "wistful", label_ko: "아쉬움", profile: null, digest: null, confusion: null, listen: null });
  assert.equal((bare.match(/자료 없음/g) ?? []).length, 4);
});

test("워크시트는 7축 절과 안내 문구를 담는다", () => {
  const axes = ["neutral", "sad", "happy", "angry", "anxious", "affectionate", "wistful"];
  const sheet = renderWorksheet({
    sections: axes.map((axis) => ({ ...SECTION, axis, label_ko: axis })),
    generatedAt: "2026-08-12T00:00:00.000Z",
    sourceRun: "20260807-161230",
    stressSet: "3ai",
  });
  for (const axis of axes) assert.ok(sheet.includes(`## ${axis} —`), `${axis} 절이 없다`);
  assert.match(sheet, /정의를 담고 있지 않다/);
  assert.match(sheet, /판단 근거가 아니다/);
  assert.match(sheet, /각성 ↓/, "기대 방향 표시");
  assert.match(sheet, /소리는 바뀌지 않는다/, "정의 수정의 영향 범위 안내");
  assert.equal((sheet.match(/이 성우는 \(한 줄로\):/g) ?? []).length, 7);
});

test("듣기 페이지는 로컬 상대경로를 쓰고 HTML을 이스케이프한다", () => {
  const page = renderListeningPage({
    sections: [{ ...SECTION, listen: { run: "stress-3ai-sad-v5", files: [{ name: "l00-r00.mp3", text: "<b>꺾쇠</b> & 앰퍼샌드" }] } }],
    generatedAt: "2026-08-12T00:00:00.000Z",
    stressSet: "3ai",
  });
  assert.match(page, /src="\.\.\/stress-3ai-sad-v5\/mp3\/l00-r00\.mp3"/, "runs/axis-listening 기준 한 단계 위");
  assert.match(page, /&lt;b&gt;꺾쇠&lt;\/b&gt; &amp; 앰퍼샌드/);
  assert.ok(!page.includes("<b>꺾쇠</b>"), "원문 태그가 살아 있으면 안 된다");
  assert.match(page, /로컬 전용/, "로컬 전용 표시");
  assert.ok(!/https?:\/\//.test(page), "바깥 자원을 부르지 않는다");
});
