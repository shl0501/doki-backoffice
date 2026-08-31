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
  socketUrl: () => socketUrl("/api/v1/tts/studio"),
  assetUrl: (id) => apiUrl(
    `/api/v1/tts/assets/${encodeURIComponent(id)}/content${apiToken ? `?token=${encodeURIComponent(apiToken)}` : ""}`,
  ),

  // ── 성우 제작 상태·이력 (backoffice 면) ──
  // deleteVoiceModel의 target: 없으면 기록, `remote`는 Fish 계정의 원격 모델,
  // `audio`는 오디오 자산. 설계: docs/BACKOFFICE-UI.md §5
  listVoiceActors: ({ stage = null, includeInactive = false } = {}) => {
    const params = new URLSearchParams();
    if (stage) params.set("stage", stage);
    if (includeInactive) params.set("include_inactive", "true");
    return getJson(`${BACKOFFICE}/voice-actors${params.size ? `?${params}` : ""}`);
  },
  createVoiceActor: (name) => postJson(`${BACKOFFICE}/voice-actors`, { name }),
  getVoiceActor: (id) => getJson(`${BACKOFFICE}/voice-actors/${id}`),
  listVoiceModels: (id, emotion) =>
    getJson(`${BACKOFFICE}/voice-actors/${id}/model-versions${emotion ? `?emotion=${encodeURIComponent(emotion)}` : ""}`),
  setServingModel: (id, emotion, modelId) =>
    sendJson("PUT", `${BACKOFFICE}/voice-actors/${id}/emotions/${encodeURIComponent(emotion)}/serving`, { model_id: modelId }),
  setVoiceActorStage: (id, stage) => sendJson("PATCH", `${BACKOFFICE}/voice-actors/${id}/stage`, { stage }),
  setVoiceActorStatus: (id, status) => sendJson("PATCH", `${BACKOFFICE}/voice-actors/${id}/status`, { status }),
  deleteVoiceModel: (modelId, target = null) =>
    sendJson("DELETE", `${BACKOFFICE}/voice-model-versions/${modelId}${target ? `/${target}` : ""}`),
  deleteVoiceActor: (id) => sendJson("DELETE", `${BACKOFFICE}/voice-actors/${id}`),
};
