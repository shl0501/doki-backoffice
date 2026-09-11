// 제품 API 클라이언트 — publish·retire·발행 조회(제품 API의 backoffice 면 `/api/v1/backoffice`)와
// TTS 레시피(제품 면). 계약: docs/backoffice-api-v1.md · docs/product-api-v1.md
//
// 토큰 하나(VOICE_SVC_BACKOFFICE_TOKEN)로 네 경로를 다 부른다 — 제품 API 의 backoffice 토큰은
// 제품 면도 통과하는 superset 이다. 오류에는 `status`(이 서버가 답할 코드, 502)와
// `upstream_status`(제품 API 가 답한 코드)를 함께 싣는다 — 4xx 와 5xx 를 publisher 가 갈라 다룬다.

const RECIPE_TTL_MS = 60_000;

export function createVoiceSvcClient({
  base = process.env.VOICE_SVC_BASE || process.env.EMOTION_VOICE_SERVER || "http://127.0.0.1:8787",
  token = process.env.VOICE_SVC_BACKOFFICE_TOKEN || process.env.API_TOKEN || null,
  fetchImpl = fetch,
  timeoutMs = 30_000,
} = {}) {
  const root = String(base).replace(/\/+$/, "");
  const headers = (extra = {}) => ({ ...(token ? { authorization: `Bearer ${token}` } : {}), ...extra });

  async function toError(response, url) {
    let detail = "";
    try {
      const body = await response.json();
      detail = body?.error ?? body?.message ?? JSON.stringify(body);
    } catch {
      detail = (await response.text().catch(() => "")).slice(0, 500);
    }
    const error = new Error(`제품 API ${response.status} (${url}): ${detail}`);
    error.status = 502;
    error.upstream_status = response.status;
    error.upstream_body = detail;
    return error;
  }

  async function send(method, path, { body, extraHeaders = {} } = {}) {
    const url = `${root}${path}`;
    let response;
    try {
      response = await fetchImpl(url, {
        method,
        headers: headers({ ...(body !== undefined ? { "content-type": "application/json" } : {}), ...extraHeaders }),
        ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
        signal: AbortSignal.timeout(timeoutMs),
      });
    } catch (cause) {
      // 연결 실패·타임아웃 — upstream_status 없음. publisher 는 이걸 "재시도 가능" 으로 본다.
      const error = new Error(`제품 API 에 닿지 못했습니다 (${url}): ${cause?.message ?? cause}`);
      error.status = 502;
      error.cause = cause;
      throw error;
    }
    if (!response.ok) throw await toError(response, url);
    return response.json();
  }

  let recipeCache = null;

  return {
    base: root,
    /** PUT /api/v1/backoffice/voices/:id/publish — 201 새 버전 · 200 재생. 둘 다 성공이다. */
    publish: (voiceId, payload, { idempotencyKey } = {}) => send(
      "PUT", `/api/v1/backoffice/voices/${encodeURIComponent(voiceId)}/publish`,
      { body: payload, extraHeaders: idempotencyKey ? { "idempotency-key": idempotencyKey } : {} },
    ),
    retire: (voiceId) => send("POST", `/api/v1/backoffice/voices/${encodeURIComponent(voiceId)}/retire`, { body: {} }),
    /** 발행 이력. 각 version 의 `source.publication_id` 로 "이미 발행됐는가" 를 대조한다. */
    published: (voiceId) => send("GET", `/api/v1/backoffice/voices/${encodeURIComponent(voiceId)}`),
    /** Fish 요청 조립 레시피(제품 면, 과금 0). 60초 캐시 — 부팅마다 바뀌는 값이 아니다. */
    async recipe() {
      if (recipeCache && Date.now() - recipeCache.at < RECIPE_TTL_MS) return recipeCache.value;
      const value = await send("GET", "/api/v1/tts/recipe");
      recipeCache = { at: Date.now(), value };
      return value;
    },
  };
}
