export const EMOTION_ALLOWLIST = [
  "neutral", "calm", "curious", "happy", "excited", "playful", "delighted",
  "grateful", "affectionate", "sad", "lonely", "disappointed", "regretful",
  "angry", "frustrated", "nervous", "scared", "surprised", "embarrassed",
  "confused", "relieved", "sarcastic", "determined",
];

export function splitScriptIntoLines(text) {
  if (typeof text !== "string" || !text.trim()) throw new Error("분류할 대본이 비어 있습니다.");
  const lines = text.split(/\r?\n/).filter((line) => line.trim().length > 0).map((line, index) => ({ index, text: line }));
  if (!lines.length) throw new Error("분류할 대본 줄을 찾지 못했습니다.");
  return lines;
}

function assertAllowedCues(allowedCues) {
  if (!Array.isArray(allowedCues) || !allowedCues.length) {
    throw new Error("허용 cue 어휘가 필요합니다 — 엔트리가 cue_vocabulary에서 읽어 넘깁니다.");
  }
}

export function buildClassifierPrompt(lines, profiles, allowedCues) {
  assertAllowedCues(allowedCues);
  const candidates = profiles.map(({ id, display_name, labels, voice_description, best_for, avoid_for, default_cues }) => (
    { id, display_name, labels, voice_description, best_for, avoid_for, default_cues }
  ));
  return {
    instructions: [
      "You classify each Korean TTS line and choose one human-curated voice profile.",
      "Analyze the complete script for context, but return exactly one result per input index.",
      "Never rewrite, quote, merge, split, translate, or normalize the original text.",
      "Choose one primary emotion, one intensity, and one or two compatible S2 bracket cues.",
      "Cues are delivery directions only. Do not put dialogue text inside cues.",
      "Prefer one clear emotion per line and avoid conflicting or excessive acting directions.",
    ].join("\n"),
    input: JSON.stringify({ candidates, allowed_cues: allowedCues, lines }),
  };
}

function classificationJsonSchema(profiles, allowedCues) {
  return {
    type: "object", additionalProperties: false, required: ["lines"], properties: {
      lines: { type: "array", items: { type: "object", additionalProperties: false,
        required: ["index", "profile_id", "primary_emotion", "intensity", "cues", "reason"],
        properties: {
          index: { type: "integer", minimum: 0 },
          profile_id: { type: "string", enum: profiles.map((profile) => profile.id) },
          primary_emotion: { type: "string", enum: EMOTION_ALLOWLIST },
          intensity: { type: "string", enum: ["low", "medium", "high"] },
          cues: { type: "array", minItems: 1, maxItems: 2, items: { type: "string", enum: allowedCues } },
          reason: { type: "string", minLength: 1 },
        } },
      },
    },
  };
}

export function buildClassificationRequest(lines, profiles, model, serviceTier = null, allowedCues) {
  const prompt = buildClassifierPrompt(lines, profiles, allowedCues);
  return { model, ...(serviceTier ? { service_tier: serviceTier } : {}), reasoning: { effort: "low" }, store: false,
    instructions: prompt.instructions, input: prompt.input,
    text: { format: { type: "json_schema", name: "fish_tts_emotion_routing",
      description: "Line-by-line emotion cues and Fish voice profile routing without rewriting dialogue.",
      strict: true, schema: classificationJsonSchema(profiles, allowedCues) } } };
}

export function formatAnnotatedLine(text, cues, allowedCues) {
  assertAllowedCues(allowedCues);
  if (typeof text !== "string" || !text.length) throw new Error("감정 cue를 적용할 원문이 비어 있습니다.");
  if (!Array.isArray(cues) || cues.length < 1 || cues.length > 2) throw new Error("감정 cue는 1~2개여야 합니다.");
  if (new Set(cues).size !== cues.length || cues.some((cue) => !allowedCues.includes(cue))) {
    throw new Error("허용되지 않았거나 중복된 감정 cue가 있습니다.");
  }
  return `${cues.map((cue) => `[${cue}]`).join("")} ${text}`;
}

export function validateClassification(payload, lines, profiles, allowedCues) {
  if (!Array.isArray(payload?.lines) || payload.lines.length !== lines.length) throw new Error("분류 결과의 줄 수가 입력과 일치하지 않습니다.");
  const profileIds = profiles.map((profile) => profile.id);
  const byIndex = new Map();
  for (const item of payload.lines) {
    if (!Number.isInteger(item.index) || byIndex.has(item.index)) throw new Error("분류 결과 index가 잘못되었습니다.");
    byIndex.set(item.index, item);
  }
  return lines.map((line) => {
    const item = byIndex.get(line.index);
    if (!item) throw new Error(`줄 ${line.index}의 분류 결과가 없습니다.`);
    if (!profileIds.includes(item.profile_id)) throw new Error(`줄 ${line.index}의 profile_id가 잘못되었습니다.`);
    if (!EMOTION_ALLOWLIST.includes(item.primary_emotion)) throw new Error(`줄 ${line.index}의 primary_emotion이 잘못되었습니다.`);
    if (!["low", "medium", "high"].includes(item.intensity)) throw new Error(`줄 ${line.index}의 intensity가 잘못되었습니다.`);
    if (!item.reason?.trim()) throw new Error(`줄 ${line.index}의 분류 설명이 누락되었습니다.`);
    const annotatedText = formatAnnotatedLine(line.text, item.cues, allowedCues);
    return { index: line.index, text: line.text, annotated_text: annotatedText, selected_profile_id: item.profile_id,
      primary_emotion: item.primary_emotion, intensity: item.intensity, cues: [...item.cues], reason: item.reason.trim() };
  });
}

export function validateProvidedClassification(payload, lines, profiles, allowedCues) {
  if (!Array.isArray(payload?.lines)) throw new Error("제공된 분류 파일에는 lines 배열이 필요합니다.");
  const sourceByIndex = new Map(lines.map((line) => [line.index, line]));
  const providedByIndex = new Map();
  const normalized = payload.lines.map((item) => {
    if (!Number.isInteger(item.index) || providedByIndex.has(item.index)) throw new Error("제공된 분류의 index가 잘못되었거나 중복되었습니다.");
    providedByIndex.set(item.index, item);
    const source = sourceByIndex.get(item.index);
    if (source && item.text !== undefined && item.text !== source.text) throw new Error(`줄 ${item.index}의 제공된 text가 입력 대본과 다릅니다.`);
    if (item.profile_id && item.selected_profile_id && item.profile_id !== item.selected_profile_id) {
      throw new Error(`줄 ${item.index}의 profile_id와 selected_profile_id가 서로 다릅니다.`);
    }
    return { index: item.index, profile_id: item.selected_profile_id || item.profile_id,
      primary_emotion: item.primary_emotion, intensity: item.intensity, cues: item.cues, reason: item.reason };
  });
  const validated = validateClassification({ lines: normalized }, lines, profiles, allowedCues);
  for (const line of validated) {
    const provided = providedByIndex.get(line.index);
    if (provided.annotated_text !== undefined && provided.annotated_text !== line.annotated_text) {
      throw new Error(`줄 ${line.index}의 annotated_text가 text와 cues로 계산한 값과 다릅니다.`);
    }
  }
  return validated;
}

export function buildLastLineRequest(context, target, profiles, model, serviceTier = null, allowedCues) {
  const prompt = buildClassifierPrompt([...context, target], profiles, allowedCues);
  const schema = classificationJsonSchema(profiles, allowedCues);
  schema.properties.lines.minItems = 1;
  schema.properties.lines.maxItems = 1;
  return { model, ...(serviceTier ? { service_tier: serviceTier } : {}), reasoning: { effort: "low" }, store: false,
    instructions: [prompt.instructions, `Return exactly ONE result: the classification of the LAST line (index ${target.index}).`,
      "The earlier lines are context only. Do not classify them."].join("\n"), input: prompt.input,
    text: { format: { type: "json_schema", name: "fish_tts_emotion_routing_last",
      description: "Emotion cues and Fish voice profile for the last line only, with earlier lines as context.",
      strict: true, schema } } };
}
