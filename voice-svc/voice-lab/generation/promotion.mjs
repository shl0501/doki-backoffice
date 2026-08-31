// neutral 클론 → base 승격의 순수 상태 전이.
// 마킹(applyPromotion)과 완료(completePromotion) 두 단계로 나뉘고, 사이에 호출자가
// 승격된 base로 centroid·재앵커링을 다시 돌린다.
// 설계: voice-lab/docs/generation/pipeline-design.md §3

export function promotionMode(config) {
  return config?.base?.promotion ?? "direct";
}

/**
 * 승격 마킹 — pre_promotion 스냅샷을 남기고 base_reference_id를 중립 클론으로 바꾼다.
 * centroid·t_op_final은 건드리지 않는다(buildCentroidAndReanchor가 갈아 끼운다).
 * 이미 마킹돼 있으면 no-op이고, 기록된 대상과 다른 클론이 오면 던진다.
 */
export function applyPromotion(state, { neutralReferenceId, at = new Date().toISOString() } = {}) {
  if (!neutralReferenceId) throw new Error("승격할 중립 클론 reference_id가 없습니다.");
  if (state.design?.promotion) {
    if (state.design.promotion.promoted_to !== neutralReferenceId) {
      throw new Error(
        `승격 대상이 어긋납니다: 기록 ${state.design.promotion.promoted_to} ≠ 현재 중립 클론 ${neutralReferenceId}`,
      );
    }
    return { applied: false, reason: "이미 마킹됨" };
  }
  state.design.pre_promotion = {
    base_reference_id: state.design.base_reference_id,
    centroid_path: state.design.centroid_path,
    t_op_final: state.design.t_op_final,
    reanchor: state.design.reanchor,
    ko_within: state.design.ko_within,
  };
  state.design.base_reference_id = neutralReferenceId;
  state.design.promotion = {
    done: false,
    source: state.design.pre_promotion.base_reference_id,
    promoted_to: neutralReferenceId,
    at,
  };
  return { applied: true };
}

/** 승격 완료 — 승격된 base의 centroid·재앵커링이 성공한 뒤에만 부른다. */
export function completePromotion(state) {
  if (!state.design?.promotion) throw new Error("승격 마킹 없이 완료할 수 없습니다.");
  state.design.promotion.done = true;
  return state.design.promotion;
}

/** 승격이 이 축을 막는가 — neutral_clone 모드에서 승격 미완이면 neutral 외 축은 참. */
export function promotionBlocksAxis(state, config, axisId) {
  if (promotionMode(config) !== "neutral_clone") return false;
  if (axisId === "neutral") return false;
  return !state.design?.promotion?.done;
}
