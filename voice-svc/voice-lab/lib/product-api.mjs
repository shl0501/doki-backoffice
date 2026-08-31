// 8787 제품 API 클라이언트 — 제품 면(`/api/v1`)과 backoffice 면(`/api/v1/backoffice`) 둘 다.
// Evaluation의 분류, 프로필 조회, 평가 TTS가 제품과 같은 성우 해석·합성 경로를
// 사용하도록 HTTP 계약을 캡슐화한다. 인증은 API_TOKEN으로 전달한다.
// 계약: docs/product-api-v1.md · docs/backoffice-api-v1.md
// 남은 일: backoffice 면 호출을 BACKOFFICE_TOKEN으로 교체 (docs/backoffice-api-v1.md 머리말)

const API_PREFIX = "/api/v1";
const BACKOFFICE_PREFIX = "/api/v1/backoffice";

/** 응답 본문의 error·message를 메시지에 싣고 status를 붙인 Error를 만든다. */
async function toError(response, url) {
  let detail = "";
  try {
    const body = await response.json();
    detail = body?.error ?? body?.message ?? JSON.stringify(body);
  } catch {
    detail = (await response.text().catch(() => "")).slice(0, 500);
  }
  const error = new Error(`${url} → ${response.status} ${response.statusText}\n${detail}`);
  error.status = response.status;
  return error;
}

export function createProductApi({ base, token = null, fetchImpl = fetch, timeoutMs = 120_000 }) {
  const root = String(base).replace(/\/+$/, "");
  const endpoint = (path) => `${root}${API_PREFIX}${path}`;
  // 성우 제작·운영 창구. 구 무접두 경로는 404다.
  const backoffice = (path) => `${root}${BACKOFFICE_PREFIX}${path}`;
  const headers = (extra = {}) => ({
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...extra,
  });

  async function getJson(url) {
    const response = await fetchImpl(url, { headers: headers(), signal: AbortSignal.timeout(timeoutMs) });
    if (!response.ok) throw await toError(response, url);
    return response.json();
  }

  async function postJson(url, body) {
    const response = await fetchImpl(url, {
      method: "POST",
      headers: headers({ "content-type": "application/json" }),
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!response.ok) throw await toError(response, url);
    return response.json();
  }

  async function sendJson(method, url, body) {
    const response = await fetchImpl(url, {
      method,
      headers: headers({ "content-type": "application/json" }),
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!response.ok) throw await toError(response, url);
    return response.json();
  }

  return {
    base: root,
    classifyEndpoint: endpoint("/classify"),
    async audioAsset(assetId) {
      const url = endpoint(`/tts/assets/${encodeURIComponent(assetId)}/content`);
      const response = await fetchImpl(url, { headers: headers(), signal: AbortSignal.timeout(timeoutMs) });
      if (!response.ok) throw await toError(response, url);
      return Buffer.from(await response.arrayBuffer());
    },

    /** 세트·프로필 목록과 어휘 허용 목록. 외부 과금 없음. */
    voices: () => getJson(endpoint("/voices")),

    /** Fish 요청 조립 레시피 — 평가 TTS 몸통의 정본. 외부 과금 없음. */
    recipe: () => getJson(endpoint("/tts/recipe")),
    voiceActors: () => getJson(backoffice("/voice-actors?include_inactive=true")),
    voiceActor: (actorId) => getJson(backoffice(`/voice-actors/${encodeURIComponent(actorId)}`)),
    voiceModels: (actorId) => getJson(backoffice(`/voice-actors/${encodeURIComponent(actorId)}/model-versions`)),
    saveVoiceRegistry: (actorId, registry) => sendJson(
      "PUT", backoffice(`/voice-actors/${encodeURIComponent(actorId)}/model-versions`), { registry },
    ),
    setServing: (actorId, emotion, modelId) => sendJson(
      "PUT",
      backoffice(`/voice-actors/${encodeURIComponent(actorId)}/emotions/${encodeURIComponent(emotion)}/serving`),
      { model_id: modelId },
    ),
    pendingAssetDeletions: () => getJson(backoffice("/operations/asset-deletions")),
    completeAssetDeletion: (id, removed) => postJson(backoffice(`/operations/asset-deletions/${id}/complete`), { removed }),
    /** 대본 → 줄별 성우·cue. OpenAI 1회(백엔드에서). */
    classify: (body) => postJson(endpoint("/classify"), body),
  };
}
