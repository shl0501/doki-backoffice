// 백오피스 원장 seed(database/seed-data/voices/*.json)의 모양 검증. DB 도 네트워크도 모른다.
//
// seed 는 제품 저장소의 seed v3 와 **같은 UUID** 를 쓴다 — voice_id, 감정 id(= 저쪽 voice_version_emotions.id),
// 감정 모델 id(= 저쪽 source_emotion_model_id), publication.voice_version_id(= 저쪽 voice_versions.id).
// voice_id·감정 모델 id 는 publish 뒤에도 늘 같다. 감정 id 는 seed 로 만든 v1 에서만 같다 — publish 몸통에는 감정 id 가
// 없고 제품 API 가 감정 사본 id 를 새로 발급한다. voice_version_id 는 publish 때 제품 API 가 발급해 응답으로 돌려준다.
// 제품 seed 는 publish 를 거치지 않고 발행본을 직접 넣는다(설계 예외). 화면에서 이 성우에 후보를 붙여 재발행할 수 있다.

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const REFERENCE_ID = /^[A-Za-z0-9_-]{1,128}$/;
const EMOTION_ID = /^[a-z0-9][a-z0-9_-]*$/i;

function uuid(value, path) {
  if (!UUID.test(value || "")) throw new Error(`${path}는 UUID여야 합니다.`);
  return value.toLowerCase();
}
function text(value, path) {
  if (typeof value !== "string" || !value.trim()) throw new Error(`${path}가 필요합니다.`);
  return value;
}
function strings(value, path) {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) throw new Error(`${path}는 문자열 배열이어야 합니다.`);
  return value;
}
function positive(value, path) {
  if (!Number.isInteger(value) || value < 1) throw new Error(`${path}은 양의 정수여야 합니다.`);
  return value;
}

/** 파일 하나를 검증해 그대로 돌려준다. 던지면 seed 전체가 서지 않는다. */
export function validateVoiceSeed(config) {
  if (!config || typeof config !== "object") throw new Error("seed 는 JSON 객체여야 합니다.");
  if (config.version !== 1) throw new Error("backoffice voice seed version은 1이어야 합니다.");
  uuid(config.voice_id, "voice_id");
  text(config.name, "name");
  const baseline = config.baseline;
  if (!baseline || typeof baseline !== "object") throw new Error("baseline이 필요합니다.");
  uuid(baseline.id, "baseline.id");
  positive(baseline.version, "baseline.version");
  if (!REFERENCE_ID.test(baseline.provider_reference_id || "")) throw new Error("baseline.provider_reference_id는 Fish 모델 ID 형식이어야 합니다.");
  const publication = config.publication;
  if (!publication || typeof publication !== "object") throw new Error("publication이 필요합니다.");
  uuid(publication.id, "publication.id");
  positive(publication.version, "publication.version");
  uuid(publication.voice_version_id, "publication.voice_version_id");
  if (!Array.isArray(config.emotions) || !config.emotions.length) throw new Error("emotions는 비어 있을 수 없습니다.");
  const seen = { emotion: new Set(), id: new Set(), model: new Set() };
  for (const entry of config.emotions) {
    const path = `emotions[${entry?.emotion ?? "?"}]`;
    if (!EMOTION_ID.test(entry?.emotion || "")) throw new Error(`${path}.emotion 형식이 잘못됐습니다.`);
    uuid(entry.id, `${path}.id`);
    for (const key of ["display_name", "voice_description"]) text(entry[key], `${path}.${key}`);
    for (const key of ["labels", "best_for", "avoid_for", "default_cues"]) {
      if (!strings(entry[key], `${path}.${key}`).length) throw new Error(`${path}.${key}는 비어 있을 수 없습니다 — 분류 근거다.`);
    }
    if (entry.prosody !== undefined && (!entry.prosody || typeof entry.prosody !== "object" || Array.isArray(entry.prosody))) {
      throw new Error(`${path}.prosody는 객체여야 합니다.`);
    }
    const model = entry.model;
    if (!model || typeof model !== "object") throw new Error(`${path}.model이 필요합니다.`);
    uuid(model.id, `${path}.model.id`);
    positive(model.version, `${path}.model.version`);
    if (!REFERENCE_ID.test(model.provider_reference_id || "")) throw new Error(`${path}.model.provider_reference_id는 Fish 모델 ID 형식이어야 합니다.`);
    if (seen.emotion.has(entry.emotion)) throw new Error(`중복 emotion입니다: ${entry.emotion}`);
    if (seen.id.has(entry.id)) throw new Error(`중복 emotion id입니다: ${entry.id}`);
    if (seen.model.has(model.id)) throw new Error(`중복 model id입니다: ${model.id}`);
    seen.emotion.add(entry.emotion); seen.id.add(entry.id); seen.model.add(model.id);
  }
  return config;
}

/** seed 한 벌이 제품 API 로 보냈을 publish 몸통 — voice_publications.payload 에 그대로 남긴다. */
export function seedPublishPayload(config) {
  return {
    name: config.name,
    baseline: {
      id: config.baseline.id, version: config.baseline.version,
      provider: config.baseline.provider ?? "fish", provider_reference_id: config.baseline.provider_reference_id,
    },
    emotions: config.emotions.map((entry) => ({
      emotion: entry.emotion, display_name: entry.display_name, voice_description: entry.voice_description,
      labels: entry.labels, best_for: entry.best_for, avoid_for: entry.avoid_for, default_cues: entry.default_cues,
      ...(entry.prosody ? { prosody: entry.prosody } : {}),
      model: {
        id: entry.model.id, version: entry.model.version,
        provider: entry.model.provider ?? "fish", provider_reference_id: entry.model.provider_reference_id,
      },
    })),
    source: { publication_id: config.publication.id, draft_id: null, draft_revision: null },
    published_by: "seed",
  };
}
