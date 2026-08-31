#!/usr/bin/env node
// 억양 스트레스 CLI — 로직은 lib/prosody-stress.mjs에 있고 여기는 인자·출력만 맡는다.
//
// 호출 수와 캐시 규칙: voice-lab/docs/generation/pipeline-design.md §Stage 4
//
// 사용:
//   node voice-lab/tools/prosody-stress-test.mjs --config=voice-lab/generation/config/pipeline-config.3ai.json
//     [--emotion=all|sad,angry] [--reps=10] [--version=N]

import { join, resolve } from "node:path";

import { loadRepoEnv, parseFlags, serializeError } from "#shared";
import { EMOTIONS } from "../lib/emotion-map.mjs";
import { loadPipelineConfig } from "../lib/pipeline-config.mjs";
import { stressTestEmotion } from "../lib/prosody-stress.mjs";
import { activeModels, closeRegistry, loadRegistry, saveRegistry } from "../lib/registry.mjs";
import { PIPELINE_ROOT } from "../lib/paths.mjs";

const ROOT = join(PIPELINE_ROOT, "..");

async function main() {
  loadRepoEnv(ROOT);
  const args = parseFlags(process.argv.slice(2));
  const apiKey = process.env.FISH_AUDIO_API_KEY;
  if (!apiKey) throw new Error(".env에 FISH_AUDIO_API_KEY가 필요합니다.");
  const configPath = resolve(ROOT, String(args.config ?? "voice-lab/generation/config/pipeline-config.3ai.json"));
  const config = await loadPipelineConfig(configPath);
  const reps = Number(args.reps ?? 10);

  const emotionIds = !args.emotion || args.emotion === "all" || args.emotion === true
    ? EMOTIONS.map((emotion) => emotion.id)
    : String(args.emotion).split(",").map((value) => value.trim());

  const registry = await loadRegistry(config);
  const results = [];
  for (const emotionId of emotionIds) {
    const emotion = EMOTIONS.find((entry) => entry.id === emotionId);
    if (!emotion) throw new Error(`알 수 없는 감정: ${emotionId}`);
    const candidates = activeModels(registry, emotionId);
    if (!candidates.length) throw new Error(`${emotionId}의 활성 모델이 원장에 없습니다.`);
    const model = args.version
      ? candidates.find((entry) => entry.version === Number(args.version))
      : [...candidates].sort((a, b) => b.version - a.version)[0];
    if (!model) throw new Error(`${emotionId} v${args.version} 를 찾지 못했습니다.`);
    results.push(await stressTestEmotion({ config, registry, emotion, model, reps, apiKey }));
    await saveRegistry(registry, config);
  }

  console.log("\n=== 요약 ===");
  for (const result of results) {
    console.log(`${result.emotion} v${result.version}: ${(result.success_rate * 100).toFixed(1)}% (위반 ${result.violations}/${result.measured}) ${result.passed ? "PASS" : "FAIL"}`);
  }
  if (results.some((result) => !result.passed)) process.exitCode = 2;
}

if (process.argv[1] && process.argv[1].endsWith("prosody-stress-test.mjs")) {
  main().catch((error) => {
    console.error(serializeError(error, [process.env.FISH_AUDIO_API_KEY]).message);
    process.exitCode = 1;
  }).finally(closeRegistry);
}
