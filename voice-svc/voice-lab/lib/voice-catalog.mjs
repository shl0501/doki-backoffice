import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { validateVoiceProfiles } from "#shared/voice-profiles";
import { createProductApi } from "./product-api.mjs";

const normalizeSet = (set) => /^\d+ai$/.test(set) ? set.replace("ai", "-ai") : set;

export async function loadVoiceProfileSnapshot({
  set,
  api = createProductApi({
    base: process.env.EMOTION_VOICE_SERVER || "http://127.0.0.1:8787",
    token: process.env.API_TOKEN || null,
  }),
} = {}) {
  const payload = await api.voices();
  const wanted = normalizeSet(String(set));
  const selected = payload.sets?.find((entry) => entry.set === wanted);
  if (!selected) throw new Error(`GET /voices에 없는 세트입니다: ${wanted}`);
  const config = validateVoiceProfiles({
    version: 1,
    character_id: selected.set,
    baseline_profile_id: selected.baseline_profile_id,
    profiles: selected.profiles,
  });
  const canonical = JSON.stringify(config);
  return {
    config,
    snapshot: {
      captured_at: new Date().toISOString(),
      sha256: createHash("sha256").update(canonical).digest("hex"),
      set: selected.set,
      payload: config,
    },
  };
}

export async function loadVoiceProfiles({ path = null, set = "1-ai", api } = {}) {
  if (!path) return loadVoiceProfileSnapshot({ set, api });
  const config = validateVoiceProfiles(JSON.parse(await readFile(path, "utf8")));
  const canonical = JSON.stringify(config);
  return {
    config,
    snapshot: { captured_at: new Date().toISOString(), sha256: createHash("sha256").update(canonical).digest("hex"),
      set: config.character_id, payload: config, source_file: path },
  };
}
