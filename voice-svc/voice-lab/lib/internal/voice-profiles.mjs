const PROFILE_ID_PATTERN = /^[a-z0-9][a-z0-9_-]*$/i;
const REFERENCE_ID_PATTERN = /^[A-Za-z0-9_-]{1,128}$/;

/** seed 파일과 API snapshot이 공유하는 voice profile 계약을 검증한다. */
export function validateVoiceProfiles(config) {
  if (!config || typeof config !== "object") throw new Error("프로필 설정은 JSON 객체여야 합니다.");
  if (config.version !== 1) throw new Error("voice profile version은 1이어야 합니다.");
  if (typeof config.character_id !== "string" || !config.character_id.trim()) {
    throw new Error("character_id가 필요합니다. 화면이 이 값으로 세트를 식별하고 표기합니다.");
  }
  if (!Array.isArray(config.profiles)) throw new Error("voice profile은 배열이어야 합니다.");

  const ids = new Set();
  for (const profile of config.profiles) {
    if (!PROFILE_ID_PATTERN.test(profile.id || "")) throw new Error(`잘못된 profile id입니다: ${profile.id}`);
    if (ids.has(profile.id)) throw new Error(`중복 profile id입니다: ${profile.id}`);
    ids.add(profile.id);
    if (!REFERENCE_ID_PATTERN.test(profile.reference_id || "")) {
      throw new Error(`${profile.id}.reference_id는 Fish Audio 모델 ID 형식이어야 합니다.`);
    }
    for (const key of ["display_name", "voice_description"]) {
      if (typeof profile[key] !== "string" || !profile[key].trim()) throw new Error(`${profile.id}.${key}가 필요합니다.`);
    }
    for (const key of ["labels", "best_for", "avoid_for", "default_cues"]) {
      if (!Array.isArray(profile[key]) || profile[key].some((item) => typeof item !== "string")) {
        throw new Error(`${profile.id}.${key}는 문자열 배열이어야 합니다.`);
      }
    }
    if (profile.prosody !== undefined) {
      if (!profile.prosody || typeof profile.prosody !== "object" || Array.isArray(profile.prosody)) {
        throw new Error(`${profile.id}.prosody는 객체여야 합니다.`);
      }
      if (profile.prosody.speed !== undefined
        && (!Number.isFinite(profile.prosody.speed) || profile.prosody.speed < 0.5 || profile.prosody.speed > 2)) {
        throw new Error(`${profile.id}.prosody.speed는 0.5~2 범위여야 합니다.`);
      }
      if (profile.prosody.volume !== undefined
        && (!Number.isFinite(profile.prosody.volume) || profile.prosody.volume < -20 || profile.prosody.volume > 20)) {
        throw new Error(`${profile.id}.prosody.volume은 -20~20 범위여야 합니다.`);
      }
      if (profile.prosody.normalize_loudness !== undefined
        && typeof profile.prosody.normalize_loudness !== "boolean") {
        throw new Error(`${profile.id}.prosody.normalize_loudness는 boolean이어야 합니다.`);
      }
      if (Object.keys(profile.prosody).length === 0) throw new Error(`${profile.id}.prosody에 하나 이상의 설정이 필요합니다.`);
    }
  }
  if (!ids.has(config.baseline_profile_id)) throw new Error("baseline_profile_id가 profiles에 존재하지 않습니다.");
  return config;
}
