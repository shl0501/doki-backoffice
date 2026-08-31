// 클립이 목표 각성 방향으로 움직였는지 판정하는 감정 게이트.
// 대상 클립과 같은 문장의 중립 기준본을 지표별로 빼서 방향·크기를 본다.
// 출처: voice-lab/docs/emotion/calibration.md

/**
 * 각성 판정에 쓰는 지표 셋과 지표별 최소 이동량.
 *   f0_median_hz      Hz — 유성 구간 F0 중앙값
 *   intensity_mean_db dB — 라우드니스
 *   voiced_rate_hz    Hz — 유성 구간 전환 수 / 길이 (발화속도 근사)
 * min_delta는 기대 방향 이동량이 이 값 이상이어야 "움직였다"로 세는 경계다.
 */
export const AROUSAL_CUES = [
  { metric: "f0_median_hz", min_delta: 5.24 },
  { metric: "intensity_mean_db", min_delta: 0.85 },
  { metric: "voiced_rate_hz", min_delta: 0.27 },
];

/** 임계가 잠정임을 알리는 표식. 감정 루프가 켜질 때 경고 로그를 낼지를 가른다. */
export const THRESHOLDS_ARE_PROVISIONAL = true;

/** 통과에 필요한 동의 지표 수 — 세 지표 중 둘. */
export const REQUIRED_AGREEMENT = 2;

/**
 * 축별 게이트 모드.
 *   enforce  판정 결과가 클립 합불을 차단한다.
 *   observe  판정은 하고 기록하되 차단하지 않는다.
 *   off      판정 대상이 아니다.
 */
export const AXIS_GATE_MODE = {
  angry: "enforce", happy: "enforce", anxious: "enforce",
  sad: "observe", affectionate: "observe", wistful: "observe",
  neutral: "off",
};

/**
 * 축별 각성 기대 방향. `direction`은 +1(올라야 함)·−1(내려야 함)이고 판정에 쓴다.
 * `family`는 리포트 표기, `f0_range_hint`는 기록 전용으로 판정에 쓰지 않는다.
 * `neutral`은 비교 기준선이라 항목이 없다.
 */
export const AXIS_AROUSAL = {
  angry: { direction: 1, family: "고활성 — 분노", f0_range_hint: 1 },
  happy: { direction: 1, family: "고활성 — 기쁨", f0_range_hint: 1 },
  anxious: { direction: 1, family: "고활성 — 공포/불안", f0_range_hint: -1 },
  sad: { direction: -1, family: "저활성 — 슬픔", f0_range_hint: -1 },
  wistful: { direction: -1, family: "저활성 — 아쉬움/회상", f0_range_hint: -1 },
  affectionate: { direction: -1, family: "저활성 — 다정함", f0_range_hint: -1 },
};

/**
 * 클립 하나의 감정 판정.
 *
 * @param axis    감정 축 id
 * @param target  이 클립의 측정값 (prosody_check.py 출력 행)
 * @param neutral 같은 문장을 중립 cue로 만든 것의 측정값
 * @returns { passed, verdict, agreed?, need?, direction?, cues?, note? }
 *          verdict: ok(동의 충족) | flat(동의 부족) | no-rule(축 규칙 없음)
 *                   | unmeasured(잴 수 있는 지표가 필요 수보다 적음)
 *          cues: [{ metric, delta, agreed }] — delta는 기대 방향 기준 이동량
 *
 * 측정하지 못한 경우는 passed: true로 돌려준다.
 */
export function judgeEmotion(axis, target, neutral) {
  const rule = AXIS_AROUSAL[axis];
  if (!rule) return { passed: true, verdict: "no-rule", note: `${axis}는 게이트 대상이 아니다` };
  if (!target || !neutral) return { passed: true, verdict: "unmeasured", note: "기준 클립이 없다" };

  const cues = [];
  for (const cue of AROUSAL_CUES) {
    const a = target[cue.metric];
    const b = neutral[cue.metric];
    if (!Number.isFinite(a) || !Number.isFinite(b)) continue;
    const delta = (a - b) * rule.direction;   // 기대 방향 기준 이동량
    cues.push({ metric: cue.metric, delta: Number(delta.toFixed(4)), agreed: delta >= cue.min_delta });
  }
  if (!cues.length) return { passed: true, verdict: "unmeasured", note: "측정값이 없다" };

  const agreed = cues.filter((cue) => cue.agreed).length;
  // 잴 수 있었던 지표가 필요 동의 수보다 적으면 통과로 돌려준다.
  if (cues.length < REQUIRED_AGREEMENT) {
    return { passed: true, verdict: "unmeasured", agreed, cues, note: "지표가 부족하다" };
  }
  return {
    passed: agreed >= REQUIRED_AGREEMENT,
    verdict: agreed >= REQUIRED_AGREEMENT ? "ok" : "flat",
    agreed,
    need: REQUIRED_AGREEMENT,
    direction: rule.direction,
    cues,
  };
}

/**
 * 클립 최종 합불. 화자·억양이 통과해야 하고, 감정 판정은 gateMode가
 * `enforce`인 축에서만 합불에 반영한다.
 */
export function clipPasses({ speakerOk, prosodyOk, gateMode, emotionOk }) {
  if (!speakerOk || !prosodyOk) return false;
  return gateMode === "enforce" ? Boolean(emotionOk) : true;
}

/** 판정이 실제로 난 시도가 minAttempts 이상이고 그중 flat 비율이 flatRatio 이상이면 true. */
export function shouldAbandonAxis(verdicts, { minAttempts = 12, flatRatio = 0.9 } = {}) {
  const judged = verdicts.filter((v) => v.verdict === "ok" || v.verdict === "flat");
  if (judged.length < minAttempts) return false;
  return judged.filter((v) => v.verdict === "flat").length / judged.length >= flatRatio;
}
