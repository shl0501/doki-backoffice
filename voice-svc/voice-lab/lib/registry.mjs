// 감정 보이스 모델 레지스트리 — 버전 채번, 종합 점수, 감정별 활성 상한 프루닝.
// 원장은 백오피스 API(8788)의 Voice 제작 원장이고, 이 모듈의 순수 함수는 레지스트리 문서 형태를 다룬다.
// 프루닝 정책: voice-lab/docs/generation/pipeline-design.md §9
//
// 쓰기 규칙: 새 모델 행을 만드는 것은 러너의 후보 등록(bulk)뿐이다. saveRegistry 는 이미 id 가 있는
// 모델의 {active, notes, gate, stress, battery, acceptance} 변화만 PATCH 한다 — id 없는 모델(addModel 로
// 방금 넣은 것)은 건너뛴다. 그 증거(gate·stress·acceptance)는 러너가 등록할 때 함께 싣는다.

import { toRegistryDoc } from "#shared/voice-models";
import { createRunCatalogApi } from "./run-catalog-api.mjs";

/** 감정 하나가 동시에 가질 수 있는 활성 모델 수의 상한. */
export const MAX_ACTIVE_PER_EMOTION = 5;

/** saveRegistry 가 원장으로 되미는 필드. 이 밖의 변화(version·title·reference_id)는 여기서 쓰지 않는다. */
const PATCHABLE = ["active", "notes", "gate", "stress", "battery", "acceptance"];

/** 제작 이력이 달릴 원장의 성우 이름. config.voice_actor_name만 읽는다. */
export function voiceActorNameFor(config) {
  const name = config?.voice_actor_name;
  if (typeof name !== "string" || !name.trim()) {
    throw new Error("config.voice_actor_name이 없습니다 — 제작 이력이 달릴 원장의 성우 이름을 설정이 명시합니다.");
  }
  return name.trim();
}

/** 검증 캐시·리포트 폴더를 가르는 세트 이름. config.set_name만 읽는다. */
export function setNameFor(config) {
  const name = config?.set_name;
  if (typeof name !== "string" || !name) {
    throw new Error("config.set_name이 없습니다 — 세트 이름은 설정이 명시합니다(파일명에서 유추하지 않습니다).");
  }
  return name;
}

const clone = (value) => JSON.parse(JSON.stringify(value ?? null));
const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/**
 * 백오피스 API(8788)를 원장으로 쓰는 저장 포트. 키는 Voice UUID 또는 이름이다.
 * 테스트가 `api` 를 스텁으로 넣는다.
 */
export function createRunCatalogRegistryStore({ api = createRunCatalogApi() } = {}) {
  const cache = new Map();     // key → 살아 있는 문서
  const snapshots = new Map(); // key → 마지막으로 원장과 맞춘 사본 (diff 의 기준)
  async function voiceFor(key) {
    if (/^[0-9a-f-]{36}$/i.test(key)) return api.voice(key);
    const listed = (await api.listVoices()).voices;
    const voice = listed.find((entry) => entry.name === key);
    if (!voice) throw new Error(`원장에 없는 Voice입니다: ${key}`);
    return api.voice(voice.id);
  }
  return {
    async loadRegistry(key) {
      if (cache.has(key)) return cache.get(key);
      const voice = await voiceFor(key);
      const rows = (voice.emotion_models ?? []).map((model) => ({ ...model, reference_id: model.provider_reference_id }));
      const registry = toRegistryDoc(rows);
      cache.set(key, registry);
      snapshots.set(key, clone(registry));
      return registry;
    },
    async saveRegistry(key, registry) {
      const before = snapshots.get(key) ?? { emotions: {} };
      const patched = [];
      for (const [emotion, list] of Object.entries(registry.emotions ?? {})) {
        const previous = before.emotions?.[emotion] ?? [];
        for (const model of list ?? []) {
          if (!model.id) continue; // 러너의 bulk 등록이 만든다
          const old = previous.find((entry) => entry.id === model.id) ?? {};
          const patch = {};
          for (const field of PATCHABLE) {
            if (!same(old[field], model[field])) patch[field] = model[field] ?? null;
          }
          if (!Object.keys(patch).length) continue;
          // active 가 꺼진 이유는 notes 의 마지막 조각이다(markInactive 가 " | " 로 덧붙인다).
          if (patch.active === false && typeof model.notes === "string") patch.reason = model.notes.split(" | ").at(-1);
          await api.updateEmotionModel(model.id, patch);
          patched.push(model.id);
        }
      }
      cache.set(key, registry);
      snapshots.set(key, clone(registry));
      return { registry, patched };
    },
  };
}

/**
 * 저장 포트 주입점. 기본 구현은 백오피스 API(`createRunCatalogRegistryStore`)이고,
 * 테스트는 `setRegistryStore`로 메모리 구현을 넣는다.
 */
let store = null;
export function setRegistryStore(next) { store = next; }
function registryStore() { return store ??= createRunCatalogRegistryStore(); }

/** 저장 포트가 close를 제공하면 호출한다. 기본 HTTP 구현에는 없다. */
export async function closeRegistry() {
  await store?.close?.();
}

/** 성우의 제작 이력 전부. 아직 원장에 없으면 빈 문서(`{version:1, emotions:{}}`)다. */
export async function loadRegistry(config) {
  return registryStore().loadRegistry(process.env.VOICE_ID || voiceActorNameFor(config));
}

/** 문서의 변화를 원장에 되민다. id 있는 모델의 active·notes·증거만 — 새 행은 러너가 만든다. */
export async function saveRegistry(registry, config) {
  return registryStore().saveRegistry(process.env.VOICE_ID || voiceActorNameFor(config), registry);
}

export function activeModels(registry, emotionId) {
  return (registry.emotions[emotionId] ?? []).filter((model) => model.active);
}

export function nextVersion(registry, emotionId) {
  const versions = (registry.emotions[emotionId] ?? []).map((model) => model.version);
  return versions.length ? Math.max(...versions) + 1 : 1;
}

export function addModel(registry, emotionId, { version, reference_id, title, gate, notes }) {
  const list = registry.emotions[emotionId] ??= [];
  list.push({
    version,
    reference_id,
    title,
    created_at: new Date().toISOString(),
    gate: gate ?? null,
    battery: null, // {speaker_mean, speaker_min, judged, prosody_violations, runs}
    active: true,
    notes: notes ?? null,
  });
  return registry;
}

export function updateBattery(registry, emotionId, referenceId, battery) {
  const model = (registry.emotions[emotionId] ?? []).find((entry) => entry.reference_id === referenceId);
  if (model) model.battery = { ...(model.battery ?? {}), ...battery, updated_at: new Date().toISOString() };
  return registry;
}

// 종합 점수 = 화자 일관성(배터리 speaker_mean, 없으면 게이트 mean, 둘 다 없으면 0)
//              − 2 × 억양 위반율(prosody_violations / judged).
export function compositeScore(model) {
  const battery = model.battery;
  const speaker = battery?.speaker_mean ?? model.gate?.mean ?? 0;
  const judged = battery?.judged ?? 0;
  const violations = battery?.prosody_violations ?? 0;
  const violationRate = judged > 0 ? violations / judged : 0;
  return speaker - 2 * violationRate;
}

// 감정별 활성 모델이 keep을 넘으면 종합점수 최저부터 초과분만큼 비활성 후보로 반환.
// protectedId와 같은 reference_id는 후보에서 뺀다.
export function pruneCandidates(registry, emotionId, { keep = MAX_ACTIVE_PER_EMOTION, protectedId } = {}) {
  const active = activeModels(registry, emotionId);
  if (active.length <= keep) return [];
  return active
    .filter((model) => model.reference_id !== protectedId)
    .sort((a, b) => compositeScore(a) - compositeScore(b))
    .slice(0, active.length - keep);
}

export function markInactive(registry, emotionId, referenceId, reason) {
  const model = (registry.emotions[emotionId] ?? []).find((entry) => entry.reference_id === referenceId);
  if (model) {
    model.active = false;
    model.deleted_at = new Date().toISOString();
    model.notes = [model.notes, reason].filter(Boolean).join(" | ");
  }
  return registry;
}

export function bestActive(registry, emotionId) {
  const active = activeModels(registry, emotionId);
  if (!active.length) return null;
  return [...active].sort((a, b) => compositeScore(b) - compositeScore(a))[0];
}

/** 백오피스 원장이 "지금 발행돼 서비스 중" 이라고 밝힌 모델의 reference_id 집합. 프루닝이 건드리지 않는다. */
export async function protectedReferenceIds({ api = createRunCatalogApi() } = {}) {
  const ids = new Set();
  const response = await api.listVoices();
  for (const listed of response.voices ?? []) {
    if (!listed.published_version) continue;
    const voice = await api.voice(listed.id);
    for (const entry of voice.published?.emotions ?? []) {
      if (entry.provider_reference_id) ids.add(entry.provider_reference_id);
    }
  }
  return ids;
}
