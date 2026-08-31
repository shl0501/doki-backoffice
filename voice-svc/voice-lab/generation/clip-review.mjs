// 클립 단위 사람 검토(config.emotion_loop.human_review)의 순수 상태 전이.
// 축별 승인/제외/추가 샘플링 결정을 state.emotions.<축>.review에 병합하고,
// 감정 루프가 쓸 수집 목표·클론 재료·검토 필요 여부를 계산한다.
// 설계: voice-lab/docs/generation/pipeline-design.md §4

/** 아직 사람이 결정하지 않은 통과 클립 id들. */
export function undecidedClipIds(record) {
  const decided = new Set([
    ...(record?.review?.approved ?? []),
    ...(record?.review?.rejected ?? []),
  ]);
  return (record?.passed_clips ?? []).filter((clip) => !decided.has(clip.id)).map((clip) => clip.id);
}

/** 제외되지 않은 통과 클립 — 수집 목표와 클론 재료를 세는 기준. */
export function usableClips(record) {
  const rejected = new Set(record?.review?.rejected ?? []);
  return (record?.passed_clips ?? []).filter((clip) => !rejected.has(clip.id));
}

/** 이 축의 수집 목표 — 추가 샘플링 요청만큼 클립 목표가 올라간다. */
export function effectiveTargetClips(record, loop) {
  return loop.target_clips + (record?.review?.extra_requested ?? 0);
}

/** 사람 결정이 더 필요한가 — 결정 안 된 클립이 하나라도 있으면 참. */
export function needsReview(record) {
  return undecidedClipIds(record).length > 0;
}

/**
 * 백오피스에서 온 결정을 state에 적용한다.
 *
 * decisions = { <축>: { approved: [클립id], rejected: [클립id], resample?: n } }
 *
 * 같은 축의 이전 결정과 병합하고, 같은 클립이 approved와 rejected 양쪽에 오면
 * rejected가 이긴다. extra_requested는 누적된다.
 * 모르는 축·모르는 클립 id가 하나라도 있으면 아무것도 적용하지 않고 던진다.
 * 반환: { applied: [적용된 축], warnings: [문장] }
 */
export function applyClipDecisions(state, decisions, { perEmotionCap = null, at = new Date().toISOString() } = {}) {
  if (!decisions || typeof decisions !== "object" || Array.isArray(decisions)) {
    throw new Error("클립 결정은 { <축>: { approved, rejected, resample } } 객체여야 합니다.");
  }
  const applied = [];
  const warnings = [];
  const axes = Object.entries(decisions);
  if (!axes.length) throw new Error("클립 결정이 비어 있습니다.");

  for (const [axis, decision] of axes) {
    const record = state.emotions?.[axis];
    if (!record) throw new Error(`알 수 없는 축: ${axis}`);
    const known = new Set((record.passed_clips ?? []).map((clip) => clip.id));
    const approved = [...new Set(decision?.approved ?? [])];
    const rejected = [...new Set(decision?.rejected ?? [])];
    for (const id of [...approved, ...rejected]) {
      if (!known.has(id)) throw new Error(`${axis}에 없는 클립 id: ${id}`);
    }
    const resample = Number(decision?.resample ?? 0);
    if (!Number.isInteger(resample) || resample < 0 || resample > 50) {
      throw new Error(`${axis}의 resample 값이 잘못되었습니다: ${decision?.resample}`);
    }

    const prev = record.review ?? { approved: [], rejected: [], extra_requested: 0 };
    const nextRejected = [...new Set([...(prev.rejected ?? []), ...rejected])];
    const rejectedSet = new Set(nextRejected);
    record.review = {
      approved: [...new Set([...(prev.approved ?? []), ...approved])].filter((id) => !rejectedSet.has(id)),
      rejected: nextRejected,
      extra_requested: (prev.extra_requested ?? 0) + resample,
      decided_at: at,
    };
    applied.push(axis);

    if (resample > 0 && perEmotionCap !== null && (record.tts_used ?? 0) >= perEmotionCap) {
      warnings.push(
        `${axis}: 추가 샘플링 ${resample}개를 요청했지만 TTS 캡(${perEmotionCap})이 이미 소진되었습니다 — `
        + "config의 per_emotion_tts_cap을 올리고 재개해야 실제로 수집됩니다.",
      );
    }
  }

  // 검토 요청 표식을 지운다. 다음 멈춤이 필요하면 감정 루프가 새로 세운다.
  delete state.review;
  return { applied, warnings };
}
