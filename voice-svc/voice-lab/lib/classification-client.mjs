import { buildClassificationRequest, validateClassification } from "#shared/classification";
import { buildChatRequest, isGeminiModel, normalizeChatUsage } from "./chat-request-lib.mjs";

async function once({ client, model, serviceTier, lines, profiles, allowedCues, timeoutMs }) {
  const request = buildClassificationRequest(lines, profiles, model, isGeminiModel(model) ? null : serviceTier, allowedCues);
  if (isGeminiModel(model)) {
    const response = await client.chat.completions.create(buildChatRequest(request), { timeout: timeoutMs });
    const text = response.choices?.[0]?.message?.content;
    if (!text) throw new Error("Gemini 분류 응답이 비어 있습니다.");
    return { endpoint: "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
      response_id: response.id ?? null, model: response.model ?? model, usage: normalizeChatUsage(response.usage),
      lines: validateClassification(JSON.parse(text), lines, profiles, allowedCues) };
  }
  const response = await client.responses.create(request, { timeout: timeoutMs });
  if (response.status && response.status !== "completed") throw new Error(`OpenAI 분류가 완료되지 않았습니다: ${response.status}`);
  if (!response.output_text) throw new Error("OpenAI 분류 응답의 output_text가 없습니다.");
  return { endpoint: "https://api.openai.com/v1/responses", response_id: response.id ?? null,
    model: response.model ?? model, usage: response.usage ?? null,
    lines: validateClassification(JSON.parse(response.output_text), lines, profiles, allowedCues) };
}

export async function requestClassification(options) {
  let lastError;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try { return await once({ timeoutMs: 60_000, serviceTier: null, ...options }); }
    catch (error) {
      lastError = error;
      if (attempt || (error?.status && error.status !== 429 && error.status < 500)) throw error;
    }
  }
  throw lastError;
}
