// 분류 검증용 LLM 요청을 제공자별 API 형식으로 조립한다.
// 검증 도구는 여러 모델·서비스 티어를 비교하며, 산출물에 provider·model·dimensions를
// 기록해 측정 조건을 식별한다.

export const OPENAI_RESPONSES_ENDPOINT = "https://api.openai.com/v1/responses";
export const GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/";
export const GEMINI_CHAT_ENDPOINT = `${GEMINI_OPENAI_BASE_URL}chat/completions`;

export const isGeminiModel = (model) => typeof model === "string" && model.startsWith("gemini");

/**
 * Responses 모양 요청 → chat.completions 모양. instructions는 system 메시지로,
 * input은 user 메시지로 옮기고 json_schema는 이름·스키마 그대로 싣는다.
 */
export function buildChatRequest(request) {
  return {
    model: request.model,
    messages: [
      { role: "system", content: request.instructions },
      { role: "user", content: request.input },
    ],
    response_format: {
      type: "json_schema",
      json_schema: { name: request.text.format.name, strict: true, schema: request.text.format.schema },
    },
    reasoning_effort: "low",
  };
}

/** chat.completions의 usage를 Responses의 usage 필드 이름으로 맞춘다. */
export function normalizeChatUsage(u) {
  if (!u) return null;
  return {
    input_tokens: u.prompt_tokens,
    input_tokens_details: { cached_tokens: u.prompt_tokens_details?.cached_tokens ?? 0 },
    output_tokens: u.completion_tokens,
    output_tokens_details: { reasoning_tokens: u.completion_tokens_details?.reasoning_tokens ?? 0 },
    total_tokens: u.total_tokens,
  };
}

/**
 * `display_name`의 " (" 앞부분을 짧은 이름으로 뽑는다 — "슬픔 (3-ai-슬픔2)" → "슬픔".
 * 비어 있으면 profileId를 그대로 돌려준다.
 */
export function shortVoiceLabel(displayName, profileId) {
  if (typeof displayName === "string") {
    const trimmed = displayName.split(" (")[0].trim();
    if (trimmed) return trimmed;
  }
  return profileId;
}
