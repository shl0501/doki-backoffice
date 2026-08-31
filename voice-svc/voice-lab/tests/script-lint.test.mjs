// 재료 검사기 검증 — 두 층이다.
// ① fixture: 린터가 결함을 잡는가
// ② 자산: 커밋된 대본·서명·인수 대본이 불변식을 지키는가
// 네트워크·Python 없이 돈다.

import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { join } from "node:path";

import { EMOTION_IDS, LAB_CUES } from "../lib/emotion-map.mjs";
import { PIPELINE_ROOT } from "../lib/paths.mjs";
import { expectationForText } from "../lib/prosody-client.mjs";
import {
  LINT_RULES, MARGINAL_CHARS, SEC_PER_CHAR, bigramDice, commonPrefixChars,
  estimateSeconds, extractCueTags, lintAcceptanceScript, lintEmotionLoopAssets,
  normalizeForCompare, plainText, speechCharCount,
} from "../lib/script-lint.mjs";
import { EMOTION_LEXICON } from "../evaluation/analysis/axis-validation.mjs";

const readJson = async (rel) => JSON.parse(await readFile(join(PIPELINE_ROOT, rel), "utf8"));

// ─────────────────────────────────────────────────────────── ① fixture

// 출처: voice-lab/docs/generation/pipeline-design.md §8 대본 규칙
test("길이 추정 상수가 고정되어 있다", () => {
  assert.equal(SEC_PER_CHAR, 0.12);
  assert.equal(MARGINAL_CHARS, 45);
  assert.ok(estimateSeconds("가".repeat(42)) >= 5, "42자 = 5초 하한 통과");
  assert.ok(estimateSeconds("가".repeat(41)) < 5, "41자 = 미달");
});

test("기본 유틸: 태그 제거·글자수·정규화·접두·Dice", () => {
  assert.equal(plainText("[sad][soft tone] 안녕. "), "안녕.");
  assert.equal(speechCharCount("[sad]안녕 하세요"), 6);
  assert.equal(normalizeForCompare("[sad]축하한다고, 말했지만!"), "축하한다고말했지만");
  assert.deepEqual(extractCueTags("[a][b c]텍스트"), ["a", "b c"]);
  assert.equal(commonPrefixChars("축하한다고 웃으며", "축하한다고 말해"), 5);
  assert.equal(bigramDice("완전히 같은 문장이다", "완전히 같은 문장이다"), 1);
  assert.ok(bigramDice("냉장고에 재료가 남아", "발표 순서가 다가온다") < 0.1);
});

function fixtureAssets(overrides = {}) {
  const line = (seed) => `${seed} 오늘 일정은 어제 공유한 문서에 순서대로 정리해 두었으니 확인해 보면 된다.`;
  const lines = {};
  for (const axis of EMOTION_IDS) {
    lines[axis] = Array.from({ length: 8 }, (_, index) => line(`${axis}${index}`));
  }
  return {
    script: { lines: { ...lines, ...(overrides.lines ?? {}) } },
    signatures: overrides.signatures ?? null,
    heldOut: overrides.heldOut ?? [],
  };
}

// 린터에 넘기는 cue 허용 목록은 LAB_CUES(voice-lab/lib/emotion-map.mjs)다.
const OPTS = { emotionIds: EMOTION_IDS, cueAllowlist: LAB_CUES };

test("린터가 결함을 잡는다: 짧은 줄·경계 길이·태그 내장·축 집합", () => {
  const assets = fixtureAssets();
  assert.equal(lintEmotionLoopAssets(assets, OPTS).errors.length, 0, "깨끗한 fixture는 통과");

  // 41자(미달)·43자(경계)·태그 내장
  assets.script.lines.sad[0] = "가나다라마바사아자차카타파하 ".repeat(3).slice(0, 41);
  assets.script.lines.sad[1] = "구청 민원실은 이 층으로 옮겨졌고 안내판은 아직 예전 자리에 붙어 있다더라.";
  assets.script.lines.happy[0] = "[happy]태그가 대본 줄에 들어가면 사다리를 무력화하므로 잡아야 한다 사십자 넘게 채운다.";
  const result = lintEmotionLoopAssets(assets, OPTS);
  assert.ok(result.errors.some((e) => e.rule === "line-too-short" && e.axis === "sad"), "41자 미달");
  assert.ok(result.errors.some((e) => e.rule === "embedded-cue-in-line" && e.axis === "happy"), "태그 내장");

  const missingAxis = fixtureAssets();
  delete missingAxis.script.lines.wistful;
  assert.ok(lintEmotionLoopAssets(missingAxis, OPTS).errors.some((e) => e.rule === "axis-set"));

  const wrongCount = fixtureAssets();
  wrongCount.script.lines.angry = wrongCount.script.lines.angry.slice(0, 7);
  assert.ok(lintEmotionLoopAssets(wrongCount, OPTS).errors.some((e) => e.rule === "line-count"));
});

test("린터가 결함을 잡는다: 근접 중복·완전 중복·held-out 겹침", () => {
  const assets = fixtureAssets();
  // 접두 5자 초과 — 축 간 (경고)
  assets.script.lines.sad[2] = "축하한다고 말해 줬지만 사실은 나만 제자리에 남은 것 같아 마음이 무거웠다.";
  assets.script.lines.wistful[2] = "축하한다고 웃으며 말했지만 속으로는 조금 허탈한 기분이 들어 말을 아꼈다.";
  const nearDup = lintEmotionLoopAssets(assets, OPTS);
  assert.ok(nearDup.warnings.some((w) => w.rule === "near-duplicate-cross-axis"), "축 간 근접 중복은 경고");

  // 완전 동일 — 오류
  assets.script.lines.angry[3] = assets.script.lines.happy[3];
  assert.ok(lintEmotionLoopAssets(assets, OPTS).errors.some((e) => e.rule === "duplicate-line"));

  // held-out 겹침 — 오류
  const held = fixtureAssets({ heldOut: [fixtureAssets().script.lines.neutral[0]] });
  assert.ok(lintEmotionLoopAssets(held, OPTS).errors.some((e) => e.rule === "held-out-overlap"));
});

test("린터가 결함을 잡는다: 서명 — 태그는 경고, allowlist 밖·짝 불일치·너무 짧음은 오류", () => {
  const assets = fixtureAssets({
    signatures: {
      sad: "[sobbing]오빠 안돼 왜 벌써 간거야 나는 혼자 어떻게 살라고.",
      angry: "[화남아님]allowlist에 없는 태그를 단 서명은 오류로 잡아야 한다.",
      happy: "[laughing 짝이 안 맞는 대괄호는 오류다 마흔 자를 채워서 길이는 통과시킨다.",
      wistful: "너무 짧다.",
    },
  });
  const result = lintEmotionLoopAssets(assets, OPTS);
  assert.ok(result.warnings.some((w) => w.rule === "signature-embedded-cue" && w.axis === "sad"), "태그 내장은 경고다");
  assert.ok(result.errors.some((e) => e.rule === "unknown-cue-tag" && e.axis === "angry"));
  assert.ok(result.errors.some((e) => e.rule === "unbalanced-bracket" && e.axis === "happy"));
  assert.ok(result.errors.some((e) => e.rule === "signature-too-short" && e.axis === "wistful"));
});

test("인수 대본 린터: 길이·감정 어휘·대괄호·기존 대본 겹침을 잡는다", () => {
  const good = "약속 장소는 사거리에서 오른쪽으로 돌면 나오는 회색 건물 일 층 안내데스크 앞이다.";
  const good2 = "다음 정기 점검은 첫째 주 수요일 오전으로 잡혀 있고 안내문은 게시판에 붙어 있다.";
  assert.equal(lintAcceptanceScript([good, good2],
    { lexicon: EMOTION_LEXICON, existingTexts: [], expectedCount: 2 }).errors.length, 0);

  const bad = lintAcceptanceScript([
    "짧다.",
    "오늘은 정말 슬프고 우울한 날이라 아무것도 손에 잡히지 않는 기분이 든다고 말했다.",
    "[calm]태그가 들어간 인수 문장은 조건이 달라지므로 오류로 잡아야 한다 길이는 채운다.",
    good,
  ], { lexicon: EMOTION_LEXICON, existingTexts: [good], expectedCount: 4 });
  assert.ok(bad.errors.some((e) => e.rule === "length"));
  assert.ok(bad.errors.some((e) => e.rule === "emotion-lexicon" && /슬프|우울/.test(e.detail)));
  assert.ok(bad.errors.some((e) => e.rule === "bracket"));
  assert.ok(bad.errors.some((e) => e.rule === "overlap-existing"), "기존 대본과 동일 문장");
});

// ─────────────────────────────────────────────────────────── ② 커밋된 자산

test("감정 루프 재료: 커밋된 자산이 린터 error 0 — 경고는 알려진 종류만", async () => {
  const script = await readJson("assets/emotion-script-ko.json");
  const heldOut = (await readFile(join(PIPELINE_ROOT, "assets", "validation-script-ko.txt"), "utf8"))
    .split("\n").map((line) => line.trim()).filter(Boolean);
  assert.ok(heldOut.length >= 4, "held-out 4줄 이상");

  for (const file of ["emotion-signature-texts.1ai.json", "emotion-signature-texts.3ai.json"]) {
    const asset = await readJson(join("assets", file));
    // 현재 7축에는 모두 서명이 있고 목록 밖의 annoyed는 포함하지 않는다.
    for (const id of EMOTION_IDS) {
      const text = asset.texts[id];
      const joined = Array.isArray(text) ? text.join(" ") : text;
      assert.ok(typeof joined === "string" && joined.length > 0, `${file} ${id} 서명`);
    }
    assert.ok(!("annoyed" in asset.texts), `${file} 짜증 축 없음`);

    const result = lintEmotionLoopAssets({ script, signatures: asset.texts, heldOut }, OPTS);
    if (result.errors.length) {
      assert.fail(`${file} 기준 오류 ${result.errors.length}건:\n` + result.errors
        .map((e) => `  ${e.rule} ${e.axis ?? ""}${e.index !== undefined ? "#" + e.index : ""}: ${e.detail}`).join("\n"));
    }
    // 경고 건수는 고정하지 않는다 — 새 "종류"가 생기는 것만 잡는다
    const knownWarnings = new Set(["line-length-marginal", "signature-embedded-cue", "near-duplicate-cross-axis"]);
    for (const warning of result.warnings) {
      assert.ok(knownWarnings.has(warning.rule), `모르는 경고 종류: ${warning.rule} (${warning.detail})`);
      assert.equal(LINT_RULES[warning.rule].severity, "warning");
    }
  }
});

test("인수 대본 자산: 12문장 · 감정 중립 · 평서 어미 · 기존 대본과 미중복", async () => {
  const acceptance = await readJson("assets/acceptance-script-ko.json");
  const script = await readJson("assets/emotion-script-ko.json");
  const stress = await readJson("assets/prosody-stress-script-ko.json");
  const signatures = await readJson("assets/emotion-signature-texts.3ai.json");
  const heldOut = (await readFile(join(PIPELINE_ROOT, "assets", "validation-script-ko.txt"), "utf8"))
    .split("\n").map((line) => line.trim()).filter(Boolean);

  const existingTexts = [
    ...Object.values(script.lines).flat(),
    ...Object.values(stress.lines ?? {}).flat(),
    ...Object.values(signatures.texts).map((s) => (Array.isArray(s) ? s.join(" ") : s)).filter(Boolean),
    ...heldOut,
  ];
  const result = lintAcceptanceScript(acceptance.lines, { lexicon: EMOTION_LEXICON, existingTexts });
  if (result.errors.length) {
    assert.fail(`인수 대본 오류 ${result.errors.length}건:\n` + result.errors
      .map((e) => `  ${e.rule}${e.index !== undefined ? " #" + e.index : ""}: ${e.detail}`).join("\n"));
  }
  // 억양 게이트가 판정할 수 있는 평서 어미여야 한다.
  for (const line of acceptance.lines) {
    assert.equal(expectationForText(line), "statement", `평서 판정 불가: ${line}`);
  }
  assert.ok(acceptance.note.includes("전용하지 않는다"), "용도 명시가 note에 있다");
});
