import assert from "node:assert/strict";
import test from "node:test";

import { EMOTION_IDS } from "../lib/emotion-map.mjs";
import {
  AROUSAL_CUES, AXIS_AROUSAL, AXIS_GATE_MODE, REQUIRED_AGREEMENT, clipPasses, judgeEmotion,
  shouldAbandonAxis,
} from "../lib/emotion-gate.mjs";

/** 각성이 오른 클립 / 내린 클립을 만드는 도우미. */
const clip = (f0, db, rate) => ({ f0_median_hz: f0, intensity_mean_db: db, voiced_rate_hz: rate });
const NEUTRAL = clip(220, 65, 3.5);

test("각성 방향은 고활성 축이 +1, 저활성 축이 −1이고 neutral에는 규칙이 없다", () => {
  assert.equal(AXIS_AROUSAL.angry.direction, 1);
  assert.equal(AXIS_AROUSAL.happy.direction, 1);
  assert.equal(AXIS_AROUSAL.anxious.direction, 1);
  assert.equal(AXIS_AROUSAL.sad.direction, -1, "sad는 저활성이다");
  assert.equal(AXIS_AROUSAL.affectionate.direction, -1, "다정함은 저활성이다");
  assert.equal(AXIS_AROUSAL.wistful.direction, -1);

  assert.ok(!AXIS_AROUSAL.neutral, "neutral에는 각성 규칙이 없다");
  for (const axis of EMOTION_IDS.filter((id) => id !== "neutral")) {
    assert.ok(AXIS_AROUSAL[axis], `${axis} 규칙이 없다`);
  }
});

test("표준 각성 지표 셋을 보고 둘 이상 동의해야 통과한다", () => {
  assert.equal(AROUSAL_CUES.length, 3);
  assert.deepEqual(AROUSAL_CUES.map((c) => c.metric),
    ["f0_median_hz", "intensity_mean_db", "voiced_rate_hz"]);
  assert.equal(REQUIRED_AGREEMENT, 2);

  const strong = judgeEmotion("angry", clip(250, 66, 3.9), NEUTRAL);
  assert.equal(strong.passed, true);
  assert.equal(strong.agreed, 3);

  // F0만 오르고 강도·속도는 그대로 → 동의 1건.
  const lone = judgeEmotion("angry", clip(250, 65, 3.5), NEUTRAL);
  assert.equal(lone.passed, false);
  assert.equal(lone.verdict, "flat");
  assert.equal(lone.agreed, 1);
});

test("저활성 축은 내려가야 통과한다", () => {
  const quietSad = judgeEmotion("sad", clip(205, 64, 3.3), NEUTRAL);
  assert.equal(quietSad.passed, true, "조용한 슬픔은 통과해야 한다");

  // F0·강도·속도가 함께 오른 sad 클립.
  const wailing = judgeEmotion("sad", clip(250, 66, 3.7), NEUTRAL);
  assert.equal(wailing.passed, false, "각성이 오른 sad 클립은 통과하지 않는다");
});

test("각성 지표별 min_delta 값이 고정되어 있다", () => {
  // 출처: voice-lab/docs/emotion/calibration.md §1 min_delta의 출처
  const byMetric = Object.fromEntries(AROUSAL_CUES.map((cue) => [cue.metric, cue.min_delta]));
  assert.equal(byMetric.f0_median_hz, 5.24);
  assert.equal(byMetric.intensity_mean_db, 0.85);
  assert.equal(byMetric.voiced_rate_hz, 0.27);
});

test("게이트 모드는 축마다 enforce·observe·off로 지정된다", () => {
  assert.equal(AXIS_GATE_MODE.angry, "enforce");
  assert.equal(AXIS_GATE_MODE.happy, "enforce");
  assert.equal(AXIS_GATE_MODE.anxious, "enforce");
  assert.equal(AXIS_GATE_MODE.sad, "observe", "sad는 observe다");
  assert.equal(AXIS_GATE_MODE.affectionate, "observe", "affectionate는 observe다");
  assert.equal(AXIS_GATE_MODE.wistful, "observe");
  assert.equal(AXIS_GATE_MODE.neutral, "off");
  for (const axis of EMOTION_IDS) assert.ok(AXIS_GATE_MODE[axis], `${axis} 모드 누락`);
});

test("클립 차단은 enforce 축만 — observe·off는 flat이어도 통과하고 화자·억양은 모드와 무관하다", () => {
  const base = { speakerOk: true, prosodyOk: true };
  // enforce: 감정 판정이 차단한다
  assert.equal(clipPasses({ ...base, gateMode: "enforce", emotionOk: true }), true);
  assert.equal(clipPasses({ ...base, gateMode: "enforce", emotionOk: false }), false);
  // observe: 기록만 하고 차단하지 않는다
  assert.equal(clipPasses({ ...base, gateMode: "observe", emotionOk: false }), true);
  assert.equal(clipPasses({ ...base, gateMode: "off", emotionOk: false }), true);
  // 화자·억양 게이트는 모드와 무관하게 항상 차단한다
  assert.equal(clipPasses({ speakerOk: false, prosodyOk: true, gateMode: "observe", emotionOk: true }), false);
  assert.equal(clipPasses({ speakerOk: true, prosodyOk: false, gateMode: "off", emotionOk: true }), false);
});

test("정서가는 판정에 쓰지 않는다", () => {
  assert.ok(!AROUSAL_CUES.some((c) => ["valence", "arousal", "dominance"].includes(c.metric)));
});

test("측정 불가는 막지 않고 통과시킨다", () => {
  // 규약: voice-lab/docs/emotion/calibration.md §5 측정 불가 = 통과
  assert.equal(judgeEmotion("angry", null, NEUTRAL).passed, true);
  assert.equal(judgeEmotion("angry", clip(250, 66, 3.7), null).verdict, "unmeasured");
  assert.equal(judgeEmotion("neutral", clip(250, 66, 3.7), NEUTRAL).verdict, "no-rule");

  // 잰 지표가 하나뿐이면 필요 동의 수(2)에 못 미쳐 unmeasured다.
  const thin = judgeEmotion("angry", { f0_median_hz: 250 }, { f0_median_hz: 220 });
  assert.equal(thin.verdict, "unmeasured");
  assert.equal(thin.passed, true);
});

test("flat 판정이 연달아 쌓이면 축 포기를 알린다", () => {
  const flat = Array.from({ length: 12 }, () => ({ verdict: "flat" }));
  assert.equal(shouldAbandonAxis(flat), true);
  assert.equal(shouldAbandonAxis(flat.slice(0, 5)), false, "표본이 적으면 아직 판단하지 않는다");
  assert.equal(shouldAbandonAxis([...flat.slice(0, 10), { verdict: "ok" }, { verdict: "ok" }]), false);
  // 측정 불가는 분모에 넣지 않는다.
  assert.equal(shouldAbandonAxis([...flat, ...Array.from({ length: 30 }, () => ({ verdict: "unmeasured" }))]), true);
});
