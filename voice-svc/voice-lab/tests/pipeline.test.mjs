import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { join } from "node:path";

import {
  EMOTIONS, EMOTION_IDS, LAB_CUES, RETRY_LADDER, cuesForAttempt, samplingForAttempt,
} from "../lib/emotion-map.mjs";
import { annotate } from "../lib/emotion-map.mjs";
import { buildTtsRequest, loadPipelineConfig, setNameMap, validatePipelineConfig } from "../lib/pipeline-config.mjs";
import { PIPELINE_ROOT } from "../lib/paths.mjs";
import { BudgetExceededError, consumeBudget, createState } from "../generation/run-state.mjs";
import { mulberry32, operationalThreshold, reanchorThreshold } from "../lib/threshold.mjs";
import { validateEmotionVoices } from "../generation/stages/40-finalize.mjs";

// ---------------------------------------------------------------- emotion-map

test("감정 축이 정확히 정의되어 있다 (7축, 짜증 제외)", () => {
  assert.deepEqual(EMOTION_IDS, [
    "neutral", "sad", "happy", "angry", "anxious", "affectionate", "wistful",
  ]);
});

// LAB_CUES는 실험실이 쓰기로 한 cue 집합이다(voice-lab/lib/emotion-map.mjs).
test("사다리의 cue는 실험실이 쓰기로 한 집합 안에 있다", () => {
  const used = new Set();
  for (const emotion of EMOTIONS) {
    for (const rung of emotion.cue_ladder) for (const cue of rung) used.add(cue);
  }
  assert.ok([...used].every((cue) => LAB_CUES.includes(cue)), "사다리의 cue가 LAB_CUES 밖이다");
});

test("재시도 래더: 시도 인덱스가 넘치면 마지막 단을 반복한다", () => {
  assert.deepEqual(cuesForAttempt("sad", 0), ["sad"]);
  assert.deepEqual(cuesForAttempt("sad", 99), cuesForAttempt("sad", RETRY_LADDER.length - 1));
  const sampling = samplingForAttempt(1);
  assert.equal(sampling.temperature, 0.5);
  assert.equal(sampling.top_p, 0.6);
  assert.equal(samplingForAttempt(3).next_line, true);
});

test("angry처럼 cue 사다리가 짧아도 rung 인덱스가 안전하다", () => {
  assert.deepEqual(cuesForAttempt("angry", 3), ["angry", "shouting"]);
});

// ---------------------------------------------------------------- 임계값 수식

const calibration = {
  threshold_eer: 0.42,
  same: { mean: 0.71, std: 0.06 },
  diff: { mean: 0.18, std: 0.07 },
};

test("T_op = max(eer+margin, μ_diff+kσ)", () => {
  // eer+0.05 = 0.47, diff측 0.18+3*0.07 = 0.39 → 0.47
  assert.equal(operationalThreshold(calibration, { margin: 0.05, sigmaMult: 3 }), 0.47);
  // sigma 쪽이 더 크면 그쪽이 선택된다
  const tight = operationalThreshold(calibration, { margin: 0.0, sigmaMult: 5 });
  assert.ok(Math.abs(tight - 0.53) < 1e-9);
});

test("재앵커링: KO within이 충분하면 임계값 유지", () => {
  const result = reanchorThreshold({
    tOp: 0.47, calibration,
    koWithin: { mean: 0.7, p10: 0.55 },
    reanchorMargin: 0.02, margin: 0.05,
  });
  assert.equal(result.ok, true);
  assert.equal(result.adjusted, false);
  assert.equal(result.t_op, 0.47);
});

test("재앵커링: KO within이 부족하면 비율 보정", () => {
  const result = reanchorThreshold({
    tOp: 0.47, calibration,
    koWithin: { mean: 0.6, p10: 0.45 }, // p10 < 0.49 → 보정 발동
    reanchorMargin: 0.02, margin: 0.05,
  });
  assert.equal(result.ok, true);
  assert.equal(result.adjusted, true);
  const expected = 0.42 * (0.6 / 0.71) + 0.05;
  assert.ok(Math.abs(result.t_op - expected) < 1e-9);
});

test("재앵커링: diff 분리선이 깨지면 ok=false", () => {
  const result = reanchorThreshold({
    tOp: 0.47, calibration,
    koWithin: { mean: 0.25, p10: 0.1 }, // 극단적 하락 → 보정값이 diff 대역까지 내려감
    reanchorMargin: 0.02, margin: 0.05,
  });
  assert.equal(result.ok, false);
});

// ---------------------------------------------------------------- config / 상태

test("커밋된 config 3종은 스키마 검증을 통과한다", async () => {
  await loadPipelineConfig(join(PIPELINE_ROOT, "generation", "config", "pipeline-config.1ai.json"));
  await loadPipelineConfig(join(PIPELINE_ROOT, "generation", "config", "pipeline-config.smoke.json"));
  const threeAi = await loadPipelineConfig(join(PIPELINE_ROOT, "generation", "config", "pipeline-config.3ai.json"));
  assert.equal(threeAi.base.reference_id, "43910d602c1d464fa501fccddd3da386");
  assert.ok(threeAi.emotion_loop.title_template.includes("{version}"));
  assert.equal(threeAi.set_name, "3ai");
  assert.equal(threeAi.voice_actor_name, "3-ai"); // 원장의 성우 이름 — 세트 이름과 다르다
});

test("스트레스 대본: 감정별 12문장(평서 10 + 감탄 2), 전부 hard 판정 가능 어미", async () => {
  const { expectationForText } = await import("../lib/prosody-client.mjs");
  const script = JSON.parse(await readFile(join(PIPELINE_ROOT, "assets", "prosody-stress-script-ko.json"), "utf8"));
  for (const id of EMOTION_IDS) {
    const lines = script.lines[id];
    assert.equal(lines?.length, 12, `${id} 줄 수`);
    let exclamations = 0;
    for (const line of lines) {
      const expect = expectationForText(line);
      assert.ok(["statement", "statement-lenient", "exclamation"].includes(expect),
        `${id} "${line}" → ${expect} (판정 불가 어미)`);
      if (expect === "exclamation") exclamations += 1;
    }
    assert.equal(exclamations, 2, `${id} 감탄문 수`);
  }
});

test("레지스트리: 원장의 성우 이름은 설정이 명시한다", async () => {
  const { voiceActorNameFor } = await import("../lib/registry.mjs");
  assert.equal(voiceActorNameFor({ voice_actor_name: "3-ai" }), "3-ai");
  assert.throws(() => voiceActorNameFor({}), /voice_actor_name/);
  assert.throws(() => voiceActorNameFor({ set_name: "3ai" }), /voice_actor_name/);
});

test("잘못된 config는 거부된다", async () => {
  const config = JSON.parse(await readFile(join(PIPELINE_ROOT, "generation", "config", "pipeline-config.1ai.json"), "utf8"));
  const broken = structuredClone(config);
  broken.calibration.voice_count = 1; // min 2
  assert.throws(() => validatePipelineConfig(broken), /voice_count/);
  const broken2 = structuredClone(config);
  delete broken2.fish.tts_endpoint;
  assert.throws(() => validatePipelineConfig(broken2), /tts_endpoint/);
  const broken3 = structuredClone(config);
  broken3.base.reference_id = "한글은 안됨!";
  assert.throws(() => validatePipelineConfig(broken3), /reference_id/);
  // emotion_gate: 오타가 조용히 게이트를 끄지 않도록 키를 닫는다.
  const gateTypo = structuredClone(config);
  gateTypo.emotion_loop.emotion_gate = { enabld: true };
  assert.throws(() => validatePipelineConfig(gateTypo), /emotion_gate/);
  const gateType = structuredClone(config);
  gateType.emotion_loop.emotion_gate = { enabled: "yes" };
  assert.throws(() => validatePipelineConfig(gateType), /emotion_gate/);
  const noLanguage = structuredClone(config);
  delete noLanguage.voice_design.language;
  assert.throws(() => validatePipelineConfig(noLanguage), /voice_design\.language/);
  const ok = structuredClone(config);
  delete ok.emotion_loop.emotion_gate; // 생략 = 게이트 꺼짐
  validatePipelineConfig(ok);
  const broken4 = structuredClone(config);
  broken4.emotion_loop.visibility = "secret";
  assert.throws(() => validatePipelineConfig(broken4), /visibility/);
});

// set_name은 검증 캐시 폴더 이름(`stress-<세트>-…`·`acceptance-<세트>`)에 들어가는 값이라
// 점·공백처럼 폴더명에 못 쓰는 글자를 받지 않는다.
// 설계: voice-lab/docs/generation/pipeline-design.md §1 세트와 런의 관계
test("set_name이 없거나 폴더명에 못 쓰는 꼴이면 거부된다", async () => {
  const config = JSON.parse(await readFile(join(PIPELINE_ROOT, "generation", "config", "pipeline-config.1ai.json"), "utf8"));
  assert.equal(validatePipelineConfig(structuredClone(config)).set_name, "1ai");
  for (const bad of [undefined, "", "3 ai", "jp.2", "-x"]) {
    const broken = structuredClone(config);
    broken.set_name = bad;
    assert.throws(() => validatePipelineConfig(broken), /set_name/);
  }
});

test("예산 캡 초과 시 BudgetExceededError", async () => {
  const config = await loadPipelineConfig(join(PIPELINE_ROOT, "generation", "config", "pipeline-config.smoke.json"));
  const state = createState("test-run", "config.json");
  for (let i = 0; i < config.budget.model_creates; i += 1) {
    consumeBudget(state, config, "model_creates");
  }
  assert.throws(() => consumeBudget(state, config, "model_creates"), BudgetExceededError);
  assert.equal(state.budget.model_creates, config.budget.model_creates);
});

test("상태 초기형: 정의된 감정축 슬롯과 stage=calibration", () => {
  const state = createState("run-1", "cfg");
  assert.equal(state.stage, "calibration");
  assert.deepEqual(Object.keys(state.emotions), EMOTION_IDS);
  assert.equal(state.status, "running");
});

test("mulberry32는 시드 고정 시 결정적이다", () => {
  const a = mulberry32(42);
  const b = mulberry32(42);
  const seqA = [a(), a(), a()];
  const seqB = [b(), b(), b()];
  assert.deepEqual(seqA, seqB);
  for (const value of seqA) assert.ok(value >= 0 && value < 1);
});

// ---------------------------------------------------------------- 요청 빌더

test("annotate는 cue를 원문 앞에만 붙인다", () => {
  assert.equal(annotate("안녕", ["sad", "lonely"]), "[sad][lonely] 안녕");
  assert.equal(annotate("안녕", []), "안녕");
});

test("buildTtsRequest는 defaults를 복제하고 오버라이드만 바꾼다", async () => {
  const config = await loadPipelineConfig(join(PIPELINE_ROOT, "generation", "config", "pipeline-config.1ai.json"));
  const request = buildTtsRequest(config, { text: "hi", temperature: 0.3, referenceId: "abc" });
  assert.equal(request.text, "hi");
  assert.equal(request.temperature, 0.3);
  assert.equal(request.reference_id, "abc");
  assert.equal(request.top_p, config.fish.tts_defaults.top_p);
  assert.equal(config.fish.tts_defaults.reference_id, undefined); // 원본 오염 없음
  assert.equal(config.fish.tts_defaults.text, undefined);
});

// ---------------------------------------------------------------- 산출물 검증

test("validateEmotionVoices: 정의된 감정 전부 + 유효 reference_id 강제", () => {
  const valid = {
    version: 1,
    base: { reference_id: "b".repeat(32) },
    profiles: EMOTION_IDS.map((id) => ({ emotion: id, reference_id: "a".repeat(32) })),
  };
  validateEmotionVoices(valid);

  const fourOnly = { ...valid, profiles: valid.profiles.slice(0, 4) };
  assert.throws(() => validateEmotionVoices(fourOnly), /전부여야/);

  const badId = {
    ...valid,
    profiles: valid.profiles.map((profile, index) =>
      index === 0 ? { ...profile, reference_id: "안녕!" } : profile),
  };
  assert.throws(() => validateEmotionVoices(badId), /유효하지 않습니다/);
});

// ---------------------------------------------------------------- 억양 판정

test("억양 판정: 어미 분류와 청감 보정 임계(+4st)", async () => {
  const { expectationForText, judgeContour, HARD_RISE_ST } = await import("../lib/prosody-client.mjs");
  assert.equal(HARD_RISE_ST, 4.0);
  // 어미 분류
  assert.equal(expectationForText("정말 갈 거야?"), "q-yn");
  assert.equal(expectationForText("어디 가는 거야?"), "q-wh");
  assert.equal(expectationForText("집에 갈 거야."), "statement");
  assert.equal(expectationForText("성격도 급하네."), "statement-lenient");
  assert.equal(expectationForText("맛있는 거 먹으러 가자."), "statement-lenient");
  assert.equal(expectationForText("기다릴게."), "ambiguous");
  assert.equal(expectationForText("그랬거든."), "ambiguous");
  // 청감 보정: 평서문 상승은 +4st부터 hard, 미만은 soft
  assert.equal(judgeContour("statement", "rise", 5.6), "violation");
  assert.equal(judgeContour("statement", "rise", 2.99), "soft");
  assert.equal(judgeContour("statement", "fall", -3.0), "ok");
  // 관대 어미: +4st 미만 상승은 ok
  assert.equal(judgeContour("statement-lenient", "rise", 2.4), "ok");
  assert.equal(judgeContour("statement-lenient", "rise", 5.6), "violation");
  // 판정의문문 하강은 soft (수사의문문 오탐 방지)
  assert.equal(judgeContour("q-yn", "fall", -2.0), "soft");
  // 감탄문(!): 비의문형만 판정, 질문급 급상승만 위반
  assert.equal(expectationForText("우리가 드디어 해냈어!"), "exclamation");
  assert.equal(expectationForText("누구 믿고 살아가냐고!"), "ambiguous"); // 의문사+의문형
  assert.equal(expectationForText("말이 된다고 생각하냐!"), "ambiguous"); // -냐!
  assert.equal(judgeContour("exclamation", "rise", 5.0), "violation");
  assert.equal(judgeContour("exclamation", "rise", 2.5), "ok");
  assert.equal(judgeContour("exclamation", "fall", -3.0), "ok");
});

// ---------------------------------------------------------------- 자산 무결성

test("보정 대본: 정의된 감정축 × 4줄, cue는 실험실 집합 안", async () => {
  const script = JSON.parse(await readFile(join(PIPELINE_ROOT, "assets", "calibration-script-ja.json"), "utf8"));
  for (const id of EMOTION_IDS) {
    const lines = script.lines.filter((line) => line.emotion === id);
    assert.equal(lines.length, 4, `${id} 줄 수`);
    for (const line of lines) {
      for (const cue of line.cues) assert.ok(LAB_CUES.includes(cue), `cue "${cue}"`);
    }
  }
});

// 회귀: 기본 경로가 generation/config다 (한때 voice-lab/ 루트를 읽어 표가 항상 비었다 → apply-asset-deletions가 no-op).
test("setNameMap: 커밋된 설정에서 성우 이름 → 세트 이름 짝을 읽는다", async () => {
  const map = await setNameMap();
  assert.ok(map.size > 0, "설정 디렉터리에서 짝을 하나도 못 읽었다");
  assert.equal(map.get("3-ai"), "3ai");
  assert.equal(map.get("1-ai"), "1ai");
});
