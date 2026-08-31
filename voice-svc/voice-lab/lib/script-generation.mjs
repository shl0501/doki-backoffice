// Evaluation용 한국어 1인 대본 16줄을 OpenAI로 생성한다.
// 원문은 감정 태그 없이 저장하고, 분류 단계가 routed 조건의 태그를 결정한다.
// baseline과 routed는 동일한 원문을 사용한다.

// 대본 생성은 OpenAI Responses API만 부른다.
const OPENAI_RESPONSES_ENDPOINT = "https://api.openai.com/v1/responses";

// 생성 대본 16줄의 감정 슬롯과 그 순서. 검증용 대본 생성 전용이며 제품의
// 감정·cue 허용목록과는 별개 목록이다.
export const SCRIPT_EMOTION_TARGETS = [
  "neutral", "excited", "playful", "grateful", "lonely", "regretful",
  "frustrated", "scared", "surprised", "embarrassed", "relieved", "secretive",
  "sarcastic", "determined", "conciliatory", "bittersweet",
];

/** --script-brief를 주지 않았을 때의 장면 지시. 배터리는 자기 브리프 목록을 따로 쓴다. */
export const DEFAULT_SCRIPT_BRIEF = "한 명의 젊은 한국인 여성 화자가 친밀한 상대와 대화한다. 평온한 시작에서 장난과 기쁨, 불안과 서운함, 분노와 후회, 솔직한 고백과 안도, 따뜻하지만 아쉬운 마무리로 이어지는 하나의 자연스러운 장면을 작성한다.";

export function buildScriptGenerationRequest(model, brief) {
  return {
    model,
    reasoning: { effort: "low" },
    store: false,
    instructions: [
      "Write one coherent Korean single-speaker dialogue script for TTS evaluation.",
      "Return exactly one natural spoken line for each supplied emotion target and preserve target order.",
      "The lines must form a continuous emotional scene instead of unrelated sample sentences.",
      "Do not include emotion tags, square brackets, labels, speaker names, numbering, or stage directions in dialogue text.",
      "Keep each line concise enough for one TTS request and let wording and punctuation express the intended emotion.",
    ].join("\n"),
    input: JSON.stringify({ brief, targets: SCRIPT_EMOTION_TARGETS.map((emotion, index) => ({ index, emotion })) }),
    text: {
      format: {
        type: "json_schema",
        name: "fish_tts_generated_script",
        description: "A coherent Korean dialogue covering the requested emotion targets without TTS cue tags.",
        strict: true,
        schema: {
          type: "object",
          additionalProperties: false,
          required: ["title", "summary", "lines"],
          properties: {
            title: { type: "string", minLength: 1 },
            summary: { type: "string", minLength: 1 },
            lines: {
              type: "array",
              minItems: SCRIPT_EMOTION_TARGETS.length,
              maxItems: SCRIPT_EMOTION_TARGETS.length,
              items: {
                type: "object",
                additionalProperties: false,
                required: ["index", "intended_emotion", "text"],
                properties: {
                  index: { type: "integer", minimum: 0 },
                  intended_emotion: { type: "string", enum: SCRIPT_EMOTION_TARGETS },
                  text: { type: "string", minLength: 1 },
                },
              },
            },
          },
        },
      },
    },
  };
}

export function validateGeneratedScript(payload) {
  if (!payload?.title?.trim() || !payload?.summary?.trim()) {
    throw new Error("생성 대본의 제목 또는 요약이 누락되었습니다.");
  }
  if (!Array.isArray(payload.lines) || payload.lines.length !== SCRIPT_EMOTION_TARGETS.length) {
    throw new Error(`생성 대본은 정확히 ${SCRIPT_EMOTION_TARGETS.length}줄이어야 합니다.`);
  }
  const byIndex = new Map();
  for (const item of payload.lines) {
    if (!Number.isInteger(item.index) || byIndex.has(item.index)) throw new Error("생성 대본 index가 잘못되었습니다.");
    byIndex.set(item.index, item);
  }
  const lines = SCRIPT_EMOTION_TARGETS.map((target, index) => {
    const item = byIndex.get(index);
    if (!item || item.intended_emotion !== target) {
      throw new Error(`생성 대본 ${index}번 줄의 감정 목표가 일치하지 않습니다.`);
    }
    if (typeof item.text !== "string" || !item.text.trim()) throw new Error(`생성 대본 ${index}번 줄이 비어 있습니다.`);
    if (/[\[\]]/.test(item.text)) throw new Error(`생성 대본 ${index}번 줄에 감정 태그가 포함되었습니다.`);
    return { index, intended_emotion: target, text: item.text.trim() };
  });
  return { title: payload.title.trim(), summary: payload.summary.trim(), lines };
}

export async function requestScriptGeneration({ client, model, brief, timeoutMs = 60_000 }) {
  if (!client?.responses?.create) throw new Error("OpenAI Responses 클라이언트가 필요합니다.");
  const request = buildScriptGenerationRequest(model, brief);
  let lastError;
  for (let attempt = 1; attempt <= 2; attempt += 1) {
    try {
      const response = await client.responses.create(request, { timeout: timeoutMs });
      if (response.status && response.status !== "completed") {
        throw new Error(`OpenAI 대본 생성이 완료되지 않았습니다: ${response.status}`);
      }
      if (!response.output_text) throw new Error("OpenAI 대본 생성 응답에 output_text가 없습니다.");
      return {
        endpoint: OPENAI_RESPONSES_ENDPOINT,
        response_id: response.id || null,
        model: response.model || model,
        usage: response.usage || null,
        ...validateGeneratedScript(JSON.parse(response.output_text)),
      };
    } catch (error) {
      lastError = error;
      const retryableHttp = error?.status === 429 || error?.status >= 500;
      const invalidOutput = !error?.status;
      if (attempt === 2 || (!retryableHttp && !invalidOutput)) throw error;
    }
  }
  throw lastError;
}
