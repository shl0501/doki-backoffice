// 후보 청취 — 이 백엔드의 유일한 과금 경로. 원장에서 대상(baseline 또는 후보)의 Fish 참조를 찾고,
// voice-svc 의 레시피로 요청을 조립해 Fish 를 직접 부른다. 아무것도 저장하지 않는다.
// 키는 FISH_AUDIO_API_KEY 하나이고 없으면 503 이다 — 화면은 그 사실을 그대로 보여 준다.

import { buildAuditionRequest, requestSpeech } from "../adapters/fish-tts.mjs";
import { httpError } from "../http/v1/respond.mjs";

export function createVoiceAudition({ ledger, voiceSvc, apiKey = null, synthesize = requestSpeech }) {
  if (!ledger || !voiceSvc) throw new Error("createVoiceAudition requires ledger and voiceSvc");
  return {
    enabled: Boolean(apiKey),

    async speak(voiceId, body = {}) {
      if (!apiKey) throw httpError(503, "FISH_AUDIO_API_KEY 가 없어 후보를 들을 수 없습니다.");
      if (typeof body.text !== "string" || !body.text.trim()) throw httpError(400, "text is required");
      const target = await ledger.auditionTarget(voiceId, { baseline_id: body.baseline_id ?? null, emotion_model_id: body.emotion_model_id ?? null });
      if (!target) throw httpError(404, "audition target not found in this voice");
      let recipe;
      try {
        recipe = await voiceSvc.recipe();
      } catch (error) {
        throw httpError(502, `TTS 레시피를 받지 못했습니다: ${error.message}`);
      }
      let request;
      try {
        request = buildAuditionRequest({
          recipe, text: body.text, referenceId: target.provider_reference_id,
          temperature: body.temperature, topP: body.top_p, prosody: target.prosody,
        });
      } catch (error) {
        throw httpError(400, error.message);
      }
      const speech = await synthesize({ apiKey, endpoint: recipe.endpoint, model: recipe.model, request });
      return {
        contentType: speech.contentType,
        body: speech.body,
        headers: {
          "x-voice-id": target.voice_id,
          "x-tts-reference-id": target.provider_reference_id,
          "x-recipe-version": String(recipe.recipe_version ?? ""),
          ...(target.kind === "baseline" ? { "x-baseline-id": target.baseline_id } : { "x-emotion-model-id": target.emotion_model_id }),
        },
      };
    },
  };
}
