// Generation 설정 파일(`pipeline-config.<세트>.json`)의 검증과 TTS 요청 조립.
// set_name은 캐시·산출물 세트를, voice_actor_name은 제작 이력이 귀속될 원장 성우를
// 식별하며 output_file은 세트 산출물 경로를 지정한다.

import { readFile, readdir } from "node:fs/promises";
import { join } from "node:path";

import { GENERATION_CONFIG_ROOT } from "./paths.mjs";

// Fish 보이스 reference_id의 형식. 잡 flags·CLI 플래그·config 검증이 모두 이 패턴을 쓴다.
export const REFERENCE_ID_PATTERN = /^[A-Za-z0-9_-]{1,128}$/;

function assertNumber(value, name, { min = -Infinity, max = Infinity, integer = false } = {}) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < min || value > max
    || (integer && !Number.isInteger(value))) {
    throw new Error(`config.${name} 값이 잘못되었습니다: ${value}`);
  }
  return value;
}

export function validatePipelineConfig(config) {
  if (!config || typeof config !== "object") throw new Error("config가 객체가 아닙니다.");

  // set_name은 검증 캐시 폴더 이름이 되므로 파일명에 안전한 형식만 받는다.
  if (typeof config.set_name !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_-]*$/.test(config.set_name)) {
    throw new Error("config.set_name이 필요합니다 — 검증 캐시 폴더 이름이 이 값으로 갈립니다 (영숫자로 시작, 하이픈·밑줄 허용).");
  }
  // voice_actor_name은 제작 이력을 연결할 PostgreSQL 원장의 성우 이름이다.
  if (typeof config.voice_actor_name !== "string" || !config.voice_actor_name.trim()) {
    throw new Error("config.voice_actor_name이 필요합니다 — 제작 이력이 달릴 원장의 성우 이름입니다.");
  }

  const fish = config.fish;
  if (!fish?.tts_endpoint?.startsWith("https://")) throw new Error("config.fish.tts_endpoint가 필요합니다.");
  if (!fish?.voice_design_endpoint?.startsWith("https://")) throw new Error("config.fish.voice_design_endpoint가 필요합니다.");
  if (!fish?.model) throw new Error("config.fish.model이 필요합니다.");
  if (!fish?.tts_defaults || typeof fish.tts_defaults !== "object") throw new Error("config.fish.tts_defaults가 필요합니다.");

  const cal = config.calibration;
  assertNumber(cal?.voice_count, "calibration.voice_count", { min: 2, max: 20, integer: true });
  assertNumber(cal?.lines_per_emotion, "calibration.lines_per_emotion", { min: 1, max: 4, integer: true });
  assertNumber(cal?.diff_pair_count, "calibration.diff_pair_count", { min: 20, max: 5000, integer: true });
  assertNumber(cal?.seed, "calibration.seed", { min: 0, integer: true });
  assertNumber(cal?.margin, "calibration.margin", { min: 0, max: 0.3 });
  assertNumber(cal?.sigma_mult, "calibration.sigma_mult", { min: 0, max: 6 });
  if (!cal?.language) throw new Error("config.calibration.language가 필요합니다.");
  if (typeof cal?.sort_by !== "string" || !cal.sort_by.trim()) {
    throw new Error("config.calibration.sort_by가 필요합니다 — 보정 보이스 검색 정렬 기준입니다.");
  }
  // artifact: 사전 생성된 화자 보정 세트 경로(PIPELINE_ROOT 기준 상대 또는 절대).
  // 값이 있으면 Stage 1이 런타임 보정을 건너뛰고 이 파일을 로드한다.
  if (cal?.artifact !== undefined && (typeof cal.artifact !== "string" || !cal.artifact.trim())) {
    throw new Error("config.calibration.artifact는 비어 있지 않은 경로 문자열이어야 합니다.");
  }

  const design = config.voice_design;
  if (typeof design?.instruction !== "string") throw new Error("config.voice_design.instruction이 필요합니다 (빈 문자열이면 실행 시 에러).");
  if (typeof design?.language !== "string" || !design.language.trim()) {
    throw new Error("config.voice_design.language가 필요합니다 — Voice Design 요청에 그대로 전달되는 언어 코드입니다.");
  }
  assertNumber(design?.n, "voice_design.n", { min: 1, max: 4, integer: true });
  assertNumber(design?.rounds_cap, "voice_design.rounds_cap", { min: 1, max: 5, integer: true });

  const base = config.base;
  if (base?.reference_id !== undefined && !REFERENCE_ID_PATTERN.test(base.reference_id)) {
    throw new Error("config.base.reference_id 형식이 잘못되었습니다.");
  }
  // promotion: 외부 base를 그대로 쓸지(direct), neutral 축 클론을 base로 승격할지(neutral_clone).
  // 생략하면 direct로 동작한다.
  if (base?.promotion !== undefined && !["neutral_clone", "direct"].includes(base.promotion)) {
    throw new Error("config.base.promotion은 neutral_clone|direct 중 하나여야 합니다.");
  }
  assertNumber(base?.clip_count, "base.clip_count", { min: 3, max: 20, integer: true });
  assertNumber(base?.centroid_line_count, "base.centroid_line_count", { min: 3, max: 12, integer: true });
  assertNumber(base?.reanchor_margin, "base.reanchor_margin", { min: 0, max: 0.2 });

  const loop = config.emotion_loop;
  assertNumber(loop?.target_clips, "emotion_loop.target_clips", { min: 2, max: 20, integer: true });
  assertNumber(loop?.target_seconds, "emotion_loop.target_seconds", { min: 20, max: 600 });
  assertNumber(loop?.min_clip_seconds, "emotion_loop.min_clip_seconds", { min: 2, max: 30 });
  assertNumber(loop?.per_emotion_tts_cap, "emotion_loop.per_emotion_tts_cap", { min: 4, max: 200, integer: true });
  assertNumber(loop?.final_gate_min_delta, "emotion_loop.final_gate_min_delta", { min: 0, max: 0.2 });
  if (loop?.visibility !== undefined && !["public", "unlist", "private"].includes(loop.visibility)) {
    throw new Error("config.emotion_loop.visibility는 public|unlist|private 중 하나여야 합니다.");
  }
  // 인수 증거와 스트레스 검사는 선택 설정이며 생략 시 실행 기본값을 사용한다.
  if (loop?.acceptance_evidence !== undefined && typeof loop.acceptance_evidence !== "boolean") {
    throw new Error("config.emotion_loop.acceptance_evidence는 boolean이어야 합니다.");
  }
  if (loop?.auto_stress_reps !== undefined) {
    assertNumber(loop.auto_stress_reps, "emotion_loop.auto_stress_reps", { min: 0, max: 50, integer: true });
  }
  // human_review: 켜면 감정 루프가 클론 전에 awaiting_user로 멈추고 사람이 클립을
  // 승인/제외한다. 생략하면 false다.
  if (loop?.human_review !== undefined && typeof loop.human_review !== "boolean") {
    throw new Error("config.emotion_loop.human_review는 boolean이어야 합니다.");
  }

  // emotion_gate: 생략하면 게이트를 끈 것이다. 켤 때는 `enabled` 외의 키를 받지 않는다 —
  // 오타(`enabld`)가 조용히 게이트를 끄는 일을 막는다.
  if (loop?.emotion_gate !== undefined) {
    const gate = loop.emotion_gate;
    if (!gate || typeof gate !== "object" || typeof gate.enabled !== "boolean") {
      throw new Error("config.emotion_loop.emotion_gate는 { enabled: boolean } 객체여야 합니다.");
    }
    const unknown = Object.keys(gate).filter((key) => key !== "enabled");
    if (unknown.length) throw new Error(`config.emotion_loop.emotion_gate에 모르는 키가 있습니다: ${unknown.join(", ")}`);
  }

  const budget = config.budget;
  assertNumber(budget?.tts_calls, "budget.tts_calls", { min: 1, integer: true });
  assertNumber(budget?.voice_design_requests, "budget.voice_design_requests", { min: 1, integer: true });
  assertNumber(budget?.model_creates, "budget.model_creates", { min: 1, integer: true });

  return config;
}

export async function loadPipelineConfig(path) {
  const config = JSON.parse(await readFile(path, "utf8"));
  return validatePipelineConfig(config);
}

/**
 * 성우 이름(원장, 예: "3-ai") → 세트 이름(캐시 폴더, 예: "3ai") 표.
 * `configRoot`의 `pipeline-config.<세트>.json` 전부에서 `voice_actor_name`·`set_name` 짝을 읽는다.
 * 검증 없이 읽으므로 깨진 설정 파일은 표에서 빠질 뿐 실패하지 않는다.
 */
export async function setNameMap(configRoot = GENERATION_CONFIG_ROOT) {
  const map = new Map();
  for (const file of await readdir(configRoot)) {
    if (!/^pipeline-config\..+\.json$/.test(file)) continue;
    const config = JSON.parse(await readFile(join(configRoot, file), "utf8"));
    if (config?.voice_actor_name && config?.set_name) map.set(config.voice_actor_name, config.set_name);
  }
  return map;
}

/**
 * base 오버라이드를 적용한 config **사본**을 돌려준다. 원본 객체는 건드리지 않는다.
 *
 * reference_id를 덮으면 접미사 `-b<앞 8자>`를 set_name과 `.json`으로 끝나는
 * output_file에 붙인다. voice_actor_name은 파생하지 않고 넘어온 값만 쓴다.
 * 결과는 validatePipelineConfig를 다시 통과시켜 돌려준다.
 * 설계: voice-lab/docs/generation/pipeline-design.md §1
 */
export function applyBaseOverride(config, override) {
  if (!override || (!override.reference_id && !override.voice_actor_name)) return config;
  const next = structuredClone(config);
  if (override.reference_id !== undefined) {
    if (!REFERENCE_ID_PATTERN.test(String(override.reference_id))) {
      throw new Error(`base 오버라이드 reference_id 형식이 잘못되었습니다: ${JSON.stringify(override.reference_id)}`);
    }
    next.base.reference_id = String(override.reference_id);
    const suffix = `b${next.base.reference_id.slice(0, 8)}`;
    next.set_name = `${config.set_name}-${suffix}`;
    if (typeof next.output_file === "string" && next.output_file.endsWith(".json")) {
      next.output_file = next.output_file.replace(/\.json$/, `-${suffix}.json`);
    }
  }
  if (override.voice_actor_name !== undefined) {
    if (typeof override.voice_actor_name !== "string" || !override.voice_actor_name.trim()) {
      throw new Error("base 오버라이드 voice_actor_name이 비어 있습니다.");
    }
    next.voice_actor_name = override.voice_actor_name.trim();
  }
  return validatePipelineConfig(next);
}

export function buildTtsRequest(config, { text, temperature, topP, referenceId }) {
  const request = { ...config.fish.tts_defaults, text };
  if (temperature !== undefined) request.temperature = temperature;
  if (topP !== undefined) request.top_p = topP;
  if (referenceId) request.reference_id = referenceId;
  return request;
}
