// 런 state.json의 스키마와 입출력 — 스테이지·상태·예산·설정 경로를 담고,
// 임시 파일 + rename으로 쓴다. 재개(--resume)가 읽는 파일이 이것이다.
// 설계: voice-lab/docs/generation/pipeline-design.md §7

import { randomUUID } from "node:crypto";
import { readFile, rename, rm, writeFile } from "node:fs/promises";
import { basename, dirname, join, resolve } from "node:path";

import { ensureDirectory } from "#shared";
import { EMOTION_IDS } from "../lib/emotion-map.mjs";
import { GENERATION_CONFIG_ROOT, PIPELINE_ROOT, RESULTS_ROOT } from "../lib/paths.mjs";

export { PIPELINE_ROOT, RESULTS_ROOT } from "../lib/paths.mjs";

export const STAGES = ["calibration", "design-base", "emotion-loop", "finalize"];

export class BudgetExceededError extends Error {
  constructor(kind, cap) {
    super(`예산 초과: ${kind} 캡(${cap})에 도달했습니다. --resume으로 재개하기 전에 config 예산을 검토하세요.`);
    this.name = "BudgetExceededError";
    this.kind = kind;
  }
}

export function createState(runId, configPath) {
  return {
    version: 1,
    run_id: runId,
    config_path: configPath,
    created_at: new Date().toISOString(),
    updated_at: null,
    stage: "calibration",
    status: "running", // running | awaiting_user | failed | done
    note: null,
    budget: { tts_calls: 0, voice_design_requests: 0, model_creates: 0 },
    calibration: null,   // {threshold_eer, t_op, auc, eer, same, diff, voices[]}
    design: null,        // {rounds, candidates[], selected, base_reference_id, centroid_path, t_op_final, reanchor}
    emotions: Object.fromEntries(EMOTION_IDS.map((id) => [id, null])),
    // emotions[id] = {passed_clips[], attempts, tts_used, reference_id, final_gate}
  };
}

// 런의 state.json 경로. 러너도 이 함수로 감시할 파일을 찾는다.
export function statePath(runId) {
  return join(PIPELINE_ROOT, "state", runId, "state.json");
}

export function runDir(runId) {
  return join(PIPELINE_ROOT, "runs", runId);
}

export async function saveState(state) {
  state.updated_at = new Date().toISOString();
  const path = statePath(state.run_id);
  await writeStateFile(path, state);
  return state;
}

export async function writeStateFile(path, state) {
  await ensureDirectory(dirname(path));
  const temporaryPath = `${path}.${process.pid}.${randomUUID()}.tmp`;
  try {
    await writeFile(temporaryPath, `${JSON.stringify(state, null, 2)}\n`, "utf8");
    await rename(temporaryPath, path);
  } catch (error) {
    await rm(temporaryPath, { force: true }).catch(() => {});
    throw error;
  }
}

export async function loadState(runId) {
  return JSON.parse(await readFile(statePath(runId), "utf8"));
}

/**
 * 설정 경로 결정. 우선순위는 --config > 재개 런의 state.config_path > defaultPath.
 */
export async function resolveConfigPath(flags, {
  loadStateFn = loadState,
  defaultPath = join(GENERATION_CONFIG_ROOT, "pipeline-config.1ai.json"),
  cwd = process.cwd(),
  configRoot = PIPELINE_ROOT,
} = {}) {
  if (flags.config) return remapLegacyConfigPath(resolve(cwd, String(flags.config)), configRoot);
  if (flags.resume) {
    const stateConfigPath = (await loadStateFn(String(flags.resume))).config_path;
    if (stateConfigPath) return remapLegacyConfigPath(stateConfigPath, configRoot);
  }
  return defaultPath;
}

export function remapLegacyConfigPath(path, configRoot = PIPELINE_ROOT) {
  const absolute = resolve(path);
  if (dirname(absolute) !== resolve(configRoot)) return absolute;
  if (!/^pipeline-config\.[A-Za-z0-9_-]+\.json$/.test(basename(absolute))) return absolute;
  return join(configRoot, "generation", "config", basename(absolute));
}

export function consumeBudget(state, config, kind, amount = 1) {
  const cap = config.budget[kind];
  if (state.budget[kind] + amount > cap) throw new BudgetExceededError(kind, cap);
  state.budget[kind] += amount;
  return state.budget[kind];
}
