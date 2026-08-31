// 평가 TTS — Fish 직접 호출. 요청 조립의 정본은 제품 API(8787)의 GET /tts/recipe다.
// 레시피 계약과 호출자 규칙: docs/product-api-v1.md §GET /tts/recipe

import { requestAudio } from "#shared";

// 레시피 없이 Fish 요청 기본값을 지어내지 않는다.
const RECIPE_MISSING = "제품 API(8787)가 TTS 레시피를 주지 않습니다(GET /api/v1/tts/recipe). "
  + "Voice Lab은 레시피 없이 Fish 요청 기본값을 지어내지 않습니다.";
const KEY_MISSING = "이 저장소 .env에 FISH_AUDIO_API_KEY가 필요합니다.";

// 일시 오류(429·5xx·네트워크)는 1초 후 한 번 재시도하고 요청 오류(4xx)는 즉시 던진다.
async function withRetry(run) {
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await run();
    } catch (error) {
      const retryable = !error?.status || error.status === 429 || error.status >= 500;
      if (!retryable || attempt === 2) throw error;
      await new Promise((wait) => setTimeout(wait, 1000));
    }
  }
}

/**
 * 한 줄을 오디오로 만드는 호출자. `prepare()`가 보낼 페이로드와 기록할 요청을 가르고,
 * `send()`가 실제 호출을 한다(실패한 호출도 기록할 요청을 그대로 남기기 위해서다).
 *
 * @param recipe            `GET /tts/recipe` 응답
 * @param voiceSet          `GET /voices`의 세트 하나 — reference_id·prosody·model_version_id의 출처
 * @param model             Fish 모델 식별자. 없으면 레시피의 model
 * @param requestAudioImpl  테스트용 주입점 (기본 `#shared`의 requestAudio)
 */
export function createTtsCaller({
  recipe = null,
  voiceSet,
  model = null,
  apiKey = process.env.FISH_AUDIO_API_KEY,
  requestAudioImpl = requestAudio,
}) {
  if (!voiceSet) throw new Error("TTS 호출에는 GET /voices의 보이스 세트가 필요합니다.");
  if (!recipe) throw new Error(RECIPE_MISSING);
  if (!recipe.endpoint) throw new Error("레시피에 endpoint가 없습니다.");
  if (!recipe.request || typeof recipe.request !== "object") throw new Error("레시피에 request가 없습니다.");
  if (!model && !recipe.model) throw new Error("레시피에 model이 없습니다.");
  if (!apiKey) throw new Error(KEY_MISSING);
  const recipeVersion = recipe.recipe_version ?? null;

  function findProfile(profileId) {
    const found = (voiceSet.profiles ?? []).find((profile) => profile.id === profileId);
    if (!found) throw new Error(`세트 ${voiceSet.set}에 없는 성우입니다: ${profileId}`);
    return found;
  }

  return {
    recipe_version: recipeVersion,

    /** @returns {{ payload: object, record: object }} payload는 회선에, record는 런 기록에 간다. */
    prepare({ profileId, text, temperature, topP }) {
      const profile = findProfile(profileId);
      if (!profile.reference_id) throw new Error(`성우 ${profileId}에 reference_id가 없습니다(GET /voices).`);
      // 몸통 = recipe.request + 요청마다 갈리는 넷 + prosody 병합(레시피 기반 위에 프로필 키 단위).
      const payload = {
        ...recipe.request,
        text,
        reference_id: profile.reference_id,
        prosody: { ...(recipe.request.prosody ?? {}), ...(profile.prosody ?? {}) },
        temperature,
        top_p: topP,
      };
      return {
        payload,
        record: {
          ...payload,
          tts_via: "direct",
          recipe_version: recipeVersion,
          reference_id: profile.reference_id,
          model_version_id: profile.model_version_id ?? null,
        },
      };
    },

    async send({ payload, record = null, outputPath }) {
      const outcome = await withRetry(() => requestAudioImpl({
        endpoint: recipe.endpoint,
        apiKey,
        model: model ?? recipe.model,
        request: payload,
        outputPath,
      }));
      // 오디오는 제품 asset이 아니라 백오피스 API(8788)가 받는다.
      return { ...outcome, audio_asset_id: null, request: record ?? payload };
    },
  };
}
