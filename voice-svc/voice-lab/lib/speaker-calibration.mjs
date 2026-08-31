// 화자 보정의 순수 부품 — same/diff 쌍 구성, 아티팩트 검증, state 변환.
// Stage 1(stages/10-calibration.mjs)과 tools/build-speaker-calibration.mjs가
// 같은 쌍 구성 함수를 부른다.
// 아티팩트 계약과 파일 형식: voice-lab/docs/emotion/calibration.md §9

import { mulberry32 } from "./threshold.mjs";

export const CALIBRATION_EMBEDDING_MODEL = "speechbrain/spkrec-ecapa-voxceleb";
export const CALIBRATION_ARTIFACT_VERSION = 1;

/**
 * 같은 보이스 안의 클립 조합 전수(same)에, 서로 다른 보이스에서 뽑은 diff 쌍을
 * `mulberry32(seed)`로 diffPairCount개까지 더한다. 같은 clips·같은 seed면 같은 쌍이 나온다.
 *
 * @param clips       [{ id, voiceIndex }]
 * @param preparedIds 임베딩까지 성공한 id 집합. 여기 없는 클립은 뺀다
 * @returns { pairs: [{a, b, label:"same"|"diff"}], sameCount, diffCount }
 */
export function buildCalibrationPairs({ clips, preparedIds, seed, diffPairCount }) {
  const byVoice = new Map();
  for (const clip of clips) {
    if (!preparedIds.has(clip.id)) continue;
    if (!byVoice.has(clip.voiceIndex)) byVoice.set(clip.voiceIndex, []);
    byVoice.get(clip.voiceIndex).push(clip.id);
  }
  const pairs = [];
  for (const ids of byVoice.values()) {
    for (let i = 0; i < ids.length; i += 1) {
      for (let j = i + 1; j < ids.length; j += 1) {
        pairs.push({ a: ids[i], b: ids[j], label: "same" });
      }
    }
  }
  const sameCount = pairs.length;
  const random = mulberry32(seed);
  const voiceIndexes = [...byVoice.keys()];
  let diffCount = 0;
  let guard = 0;
  while (diffCount < diffPairCount && guard < diffPairCount * 20) {
    guard += 1;
    const va = voiceIndexes[Math.floor(random() * voiceIndexes.length)];
    const vb = voiceIndexes[Math.floor(random() * voiceIndexes.length)];
    if (va === vb) continue;
    const a = byVoice.get(va)[Math.floor(random() * byVoice.get(va).length)];
    const b = byVoice.get(vb)[Math.floor(random() * byVoice.get(vb).length)];
    pairs.push({ a, b, label: "diff" });
    diffCount += 1;
  }
  return { pairs, sameCount, diffCount };
}

const finite = (value) => typeof value === "number" && Number.isFinite(value);

/**
 * 아티팩트 형식·메타 대조. 통과하면 아티팩트를 그대로 돌려주고, 아니면 어긋난
 * 항목을 열거한 오류를 던진다.
 *
 * 형식: version 일치, t_op·eer·auc·threshold_eer가 유한한 수, same·diff의 mean·std 존재.
 * 메타: 임베딩 모델, `calibration`의 language·sort_by·margin·sigma_mult.
 * 보이스 목록은 대조하지 않는다.
 */
export function validateCalibrationArtifact(artifact, config) {
  if (!artifact || typeof artifact !== "object") throw new Error("보정 아티팩트가 객체가 아닙니다.");
  if (artifact.version !== CALIBRATION_ARTIFACT_VERSION) {
    throw new Error(`보정 아티팩트 version이 ${CALIBRATION_ARTIFACT_VERSION}이 아닙니다: ${artifact.version}`);
  }
  for (const field of ["t_op", "eer", "auc", "threshold_eer"]) {
    if (!finite(artifact[field])) throw new Error(`보정 아티팩트에 ${field}가 없거나 숫자가 아닙니다.`);
  }
  for (const bucket of ["same", "diff"]) {
    if (!finite(artifact[bucket]?.mean) || !finite(artifact[bucket]?.std)) {
      throw new Error(`보정 아티팩트 ${bucket}.mean/std가 필요합니다 — 재앵커링이 직접 참조합니다.`);
    }
  }
  const meta = artifact.meta;
  if (!meta?.embedding) throw new Error("보정 아티팩트 meta.embedding(임베딩 모델 식별자)이 필요합니다.");

  const cal = config.calibration;
  const mismatches = [];
  if (meta.embedding !== CALIBRATION_EMBEDDING_MODEL) {
    mismatches.push(`임베딩 모델 ${meta.embedding} ≠ ${CALIBRATION_EMBEDDING_MODEL}`);
  }
  if (meta.search?.language !== cal.language) {
    mismatches.push(`언어 ${meta.search?.language} ≠ config ${cal.language}`);
  }
  if (meta.search?.sort_by !== cal.sort_by) {
    mismatches.push(`sort_by ${meta.search?.sort_by} ≠ config ${cal.sort_by}`);
  }
  if (meta.params?.margin !== cal.margin) {
    mismatches.push(`margin ${meta.params?.margin} ≠ config ${cal.margin}`);
  }
  if (meta.params?.sigma_mult !== cal.sigma_mult) {
    mismatches.push(`sigma_mult ${meta.params?.sigma_mult} ≠ config ${cal.sigma_mult}`);
  }
  if (mismatches.length) {
    throw new Error(
      `보정 아티팩트가 현재 설정과 다른 조건으로 생성되었습니다 — 차단합니다:\n  ${mismatches.join("\n  ")}\n`
      + "아티팩트를 다시 생성(tools/build-speaker-calibration.mjs)하거나 config를 맞추세요.",
    );
  }
  return artifact;
}

/** 아티팩트 → state.calibration. 재앵커링·리포트가 읽는 필드를 전부 채운다. */
export function calibrationStateFromArtifact(artifact, { path }) {
  return {
    voices: artifact.meta?.voices ?? [],
    eer: artifact.eer,
    auc: artifact.auc,
    threshold_eer: artifact.threshold_eer,
    same: artifact.same,
    diff: artifact.diff,
    t_op: artifact.t_op,
    skipped_clips: [],
    artifact: { path, version: artifact.version, generated_at: artifact.generated_at ?? null },
  };
}
