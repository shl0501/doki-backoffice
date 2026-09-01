// 외부 제품 API(8787, 제품 백엔드)의 엔드포인트 바인딩.
// 제품 면 계약: docs/product-api-v1.md · backoffice 면 계약: docs/backoffice-api-v1.md
// 남은 일: backoffice 면 호출을 BACKOFFICE_TOKEN으로 교체 (docs/backoffice-api-v1.md 머리말)
import { apiToken, createClient } from "./client.js";

const { apiUrl, getJson, postJson, sendJson, socketUrl } = createClient({
  base: import.meta.env.VITE_EMOTION_VOICE_BASE,
});

// 성우 제작·운영 창구의 베이스. 구 무접두 경로는 404다.
const BACKOFFICE = "/api/v1/backoffice";

export const emotionVoice = {
  health: () => getJson("/api/v1/health"),
  tones: () => getJson("/api/v1/tones"),
  voices: () => getJson("/api/v1/voices"),
  voiceCapabilities: () => getJson("/api/v1/voice-capabilities"),
  socketUrl: () => socketUrl("/api/v1/tts/studio"),
  assetUrl: (id) => apiUrl(
    `/api/v1/tts/assets/${encodeURIComponent(id)}/content${apiToken ? `?token=${encodeURIComponent(apiToken)}` : ""}`,
  ),

  // ── 성우 제작 상태·이력 (backoffice 면) ──
  // deleteVoiceModel의 target: 없으면 기록, `remote`는 Fish 계정의 원격 모델,
  // `audio`는 오디오 자산. 설계: docs/BACKOFFICE-UI.md §5
  // Voice/baseline/emotion-model/version publication API.
  listVoices: () => getJson(`${BACKOFFICE}/voices`),
  createVoice: ({ name, providerReferenceId, title = null }) => postJson(`${BACKOFFICE}/voices`, {
    name, baseline: { provider: "fish", provider_reference_id: providerReferenceId, title },
  }),
  getVoice: (id) => getJson(`${BACKOFFICE}/voices/${id}`),
  addVoiceBaseline: (id, providerReferenceId, title = null) => postJson(
    `${BACKOFFICE}/voices/${id}/baselines`,
    { provider: "fish", provider_reference_id: providerReferenceId, title },
  ),
  upsertVoiceEmotion: (id, emotion, metadata) => sendJson(
    "PUT", `${BACKOFFICE}/voices/${id}/emotions/${encodeURIComponent(emotion)}`, metadata,
  ),
  reviewEmotionModel: (modelId, reviewStatus, rejectionReason = null) => sendJson(
    "PATCH", `${BACKOFFICE}/voice-emotion-models/${modelId}/review`,
    { review_status: reviewStatus, rejection_reason: rejectionReason },
  ),
  saveVoiceDraft: (id, { baselineVersionId, emotionModelIds, expectedRevision = null }) => sendJson(
    "PUT", `${BACKOFFICE}/voices/${id}/draft`,
    { baseline_version_id: baselineVersionId, emotion_model_ids: emotionModelIds, expected_revision: expectedRevision },
  ),
  publishVoice: (id, expectedRevision = null) => postJson(
    `${BACKOFFICE}/voices/${id}/publish`, { expected_revision: expectedRevision },
  ),
  evaluateVoice: async (id, payload) => {
    const response = await fetch(apiUrl(`${BACKOFFICE}/voices/${id}/evaluation`), {
      method: "POST",
      headers: { "content-type": "application/json", ...(apiToken ? { authorization: `Bearer ${apiToken}` } : {}) },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      let body = null;
      try { body = await response.json(); } catch { /* audio/error body is not guaranteed to be JSON */ }
      throw new Error(body?.error ?? `HTTP ${response.status}`);
    }
    return response.blob();
  },
};
