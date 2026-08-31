// 감정·cue 어휘를 제품 API의 `GET /voices` 응답에서 받는다. 상수로 복제하지 않는다.
// 정의처: voice-lab/docs/classification/embedding-design.md §어휘의 정의처

import { createProductApi } from "./product-api.mjs";

export const DEFAULT_SERVER = "http://127.0.0.1:8787";

const REQUIRED = ["emotion_allowlist", "cue_allowlist", "cue_descriptions", "service_tiers"];

/**
 * `GET /voices` → { emotionAllowlist, cueAllowlist, cueDescriptions, serviceTiers }.
 * REQUIRED 중 하나라도 응답에 없으면 던진다. 외부 과금은 없다.
 */
export async function loadVocabulary({ base = DEFAULT_SERVER, token = process.env.API_TOKEN || null } = {}) {
  let voices;
  try {
    voices = await createProductApi({ base, token }).voices();
  } catch (error) {
    throw new Error(
      `어휘를 받으려면 백엔드가 떠 있어야 합니다 (${base}). \`pnpm.cmd serve\`를 먼저 띄우세요.\n원인: ${error.message}`,
    );
  }
  const missing = REQUIRED.filter((key) => !voices[key]);
  if (missing.length) {
    throw new Error(`GET /voices 응답에 ${missing.join(", ")}가 없습니다 — 백엔드가 옛 버전입니다.`);
  }
  return {
    emotionAllowlist: voices.emotion_allowlist,
    cueAllowlist: voices.cue_allowlist,
    cueDescriptions: voices.cue_descriptions,
    serviceTiers: voices.service_tiers,
  };
}
