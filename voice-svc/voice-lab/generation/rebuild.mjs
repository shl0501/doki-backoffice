// 감정축 재생성(--rebuild-axis)의 순수 상태 전이.
// 기존 기록을 emotions_history로 옮기고, 세대 번호를 산출물 폴더와 클립 id에 섞는다.
// 설계: voice-lab/docs/generation/pipeline-design.md §6

import { join } from "node:path";

/**
 * 세대별 산출물 폴더. 1세대는 `emotions/<축>/`, 2세대부터 `emotions/<축>/g<N>/`.
 */
export function emotionStageDir(runRoot, emotionId, generation = 1) {
  const base = join(runRoot, "emotions", emotionId);
  return generation > 1 ? join(base, `g${generation}`) : base;
}

/**
 * 클립 id. 1세대는 `<축>-s<슬롯>-a<시도>`, 2세대부터 `<축>-g<N>-s<슬롯>-a<시도>`.
 * 측정 캐시가 이 id로 파일 이름을 만든다.
 */
export function emotionClipId(emotionId, generation, slot, attempt) {
  return generation > 1
    ? `${emotionId}-g${generation}-s${slot}-a${attempt}`
    : `${emotionId}-s${slot}-a${attempt}`;
}

/**
 * 축 기록을 사유·시각과 함께 아카이브하고 다음 세대의 빈 수집 상태를 만든다.
 */
export function archiveEmotionRecord(state, emotionId, reason) {
  const record = state.emotions?.[emotionId];
  const generation = (record?.generation ?? 1) + (record ? 1 : 0);
  if (record) {
    const history = state.emotions_history ??= {};
    (history[emotionId] ??= []).push({
      ...record,
      generation: record.generation ?? 1,
      archived_at: new Date().toISOString(),
      archive_reason: reason ?? null,
    });
  }
  state.emotions[emotionId] = {
    passed_clips: [], attempts: [], tts_used: 0, reference_id: null, final_gate: null,
    generation, // 아카이브가 일어났으면 이전+1, 빈 축이었으면 1
  };
  return { generation, archived: Boolean(record) };
}

/**
 * 재클론 준비 — 수집한 클립은 유지하고, 감정 게이트가 flat으로 기록한 통과 클립만
 * excluded에 넣은 뒤 클론·최종 게이트를 다시 돌도록 기록을 되돌린다.
 *
 * 제외할 flat 클립이 없거나 제외 후 남는 클립이 minRemaining 미만이면
 * `{ ok: false, reason }`. 성공하면 `{ ok: true, excluded, remaining }`.
 */
export function prepareReclone(record, { minRemaining = 2 } = {}) {
  if (!record) return { ok: false, reason: "기록이 없다 — 이 축은 아직 만들어진 적이 없다" };
  const excluded = new Set(record.excluded ?? []);
  const flatPassedIds = (record.attempts ?? [])
    .filter((attempt) => attempt.passed && attempt.emotion === "flat")
    .map((attempt) => attempt.clip)
    .filter((id) => !excluded.has(id));
  if (!flatPassedIds.length) {
    return { ok: false, reason: "제외할 감정 flat 클립이 없다 — 재수집(--rebuild-mode 기본값)으로 가야 한다" };
  }
  const remaining = (record.passed_clips ?? [])
    .filter((clip) => !excluded.has(clip.id) && !flatPassedIds.includes(clip.id));
  if (remaining.length < minRemaining) {
    return { ok: false, reason: `flat 제외 후 남는 클립 ${remaining.length}개 (<${minRemaining}) — 재수집으로 가야 한다` };
  }
  record.excluded = [...excluded, ...flatPassedIds];
  record.reference_id = null;
  record.final_gate = null;
  delete record.pending_version; // 새 클론은 새 버전 번호를 받는다
  delete record.reclone_left;    // 재시도 예산을 다시 채운다
  delete record.abandoned;
  return { ok: true, excluded: flatPassedIds, remaining: remaining.length };
}
