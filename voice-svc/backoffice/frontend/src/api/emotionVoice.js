// 제품 API 의 제품 면 바인딩 — Studio 와 Blind(제품 API 를 거친 런의 오디오)가 쓴다.
// 제품 면 계약: docs/product-api-v1.md
// Voice 제작(성우·baseline·후보·검수·draft·publish·청취)은 백오피스 API 바인딩인 runCatalog.js 가 맡는다.
import { apiToken, createClient } from "./client.js";

const { apiUrl, getJson, socketUrl } = createClient({
  base: import.meta.env.VITE_EMOTION_VOICE_BASE,
});

export const emotionVoice = {
  health: () => getJson("/api/v1/health"),
  tones: () => getJson("/api/v1/tones"),
  /** 발행된(active) Voice 만. 발행 전 성우는 runCatalog.listVoices 에 있다. */
  voices: () => getJson("/api/v1/voices"),
  voiceCapabilities: () => getJson("/api/v1/voice-capabilities"),
  socketUrl: () => socketUrl("/api/v1/tts/studio"),
  assetUrl: (id) => apiUrl(
    `/api/v1/tts/assets/${encodeURIComponent(id)}/content${apiToken ? `?token=${encodeURIComponent(apiToken)}` : ""}`,
  ),
};
