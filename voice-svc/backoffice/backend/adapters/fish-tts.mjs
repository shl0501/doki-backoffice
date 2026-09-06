// Fish REST TTS — 후보 청취(audition) 전용 최소 클라이언트. fetch 만 쓰고 바이트를 모으지 않는다.
//
// voice-lab 의 fish-tts-lib 를 import 하지 않는 이유: 그쪽은 파일로 받아 ffprobe/ffmpeg 로 계측하는
// 경로이고 이 이미지에는 ffmpeg 도 voice-lab 소스도 없다(Dockerfile 이 backend/ 만 담는다).
// 요청 몸통의 정본은 voice-svc `GET /api/v1/tts/recipe` 다 — 여기서 기본값을 지어내지 않는다.

/**
 * 레시피 + 청취 입력 → Fish TTSRequest.
 * `recipe.request` 가 몸통의 바닥(포맷·정규화 등), `evaluation_defaults` 가 온도·top_p 기본값이다.
 */
export function buildAuditionRequest({ recipe, text, referenceId, temperature, topP, prosody = {} }) {
  if (!recipe?.request || !recipe?.model || !recipe?.endpoint) throw new Error("TTS 레시피가 불완전합니다 — voice-svc 의 GET /tts/recipe 를 확인하세요.");
  if (typeof text !== "string" || !text.trim()) throw new Error("text is required");
  const defaults = recipe.evaluation_defaults ?? {};
  const request = {
    ...recipe.request,
    text,
    reference_id: referenceId,
    temperature: temperature ?? defaults.temperature,
    top_p: topP ?? defaults.top_p,
  };
  const merged = { ...(recipe.request.prosody ?? {}), ...(prosody ?? {}) };
  if (Object.keys(merged).length) request.prosody = merged;
  else delete request.prosody;
  return request;
}

/** @returns {{ contentType: string|null, body: ReadableStream }} 웹 스트림 — 호출부가 흘린다. */
export async function requestSpeech({ apiKey, endpoint, model, request, fetchImpl = fetch, timeoutMs = 120_000 }) {
  if (!apiKey) {
    const error = new Error("FISH_AUDIO_API_KEY 가 없어 후보를 들을 수 없습니다.");
    error.status = 503;
    throw error;
  }
  const response = await fetchImpl(endpoint, {
    method: "POST",
    headers: { Authorization: `Bearer ${apiKey}`, "Content-Type": "application/json", model },
    body: JSON.stringify(request),
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!response.ok) {
    const body = await response.text().catch(() => "");
    const error = new Error(`Fish Audio API 오류 (${response.status} ${response.statusText})\n${body}`);
    error.status = 502;
    error.upstream_status = response.status;
    throw error;
  }
  if (!response.body) throw Object.assign(new Error("Fish Audio 응답 본문이 없습니다."), { status: 502 });
  return { contentType: response.headers.get("content-type") ?? "audio/mpeg", body: response.body };
}
