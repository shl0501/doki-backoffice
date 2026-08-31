#!/usr/bin/env node
// 감정별 활성 모델 상한과 종합 점수에 따라 레지스트리 프루닝 후보를 계산한다.
// `--apply`는 후보의 active 상태를 false로 갱신하고, Fish 계정 정리 대상은 별도
// 목록으로 출력한다.
//
// 사용:
//   node voice-lab/tools/prune-registry.mjs                       # 현황 + 정리 후보 목록 (읽기만)
//   node voice-lab/tools/prune-registry.mjs --config=voice-lab/generation/config/pipeline-config.3ai.json
//   node voice-lab/tools/prune-registry.mjs --apply               # 후보를 비활성 표시 (로컬만)
//
// 외부 호출 0.

import { join } from "node:path";

import { loadRepoEnv, parseFlags } from "#shared";

import { EMOTION_IDS } from "../lib/emotion-map.mjs";
import { loadPipelineConfig } from "../lib/pipeline-config.mjs";
import { PIPELINE_ROOT } from "../lib/paths.mjs";
import {
  MAX_ACTIVE_PER_EMOTION, activeModels, closeRegistry, compositeScore, loadRegistry, markInactive,
  protectedReferenceIds, pruneCandidates, saveRegistry, voiceActorNameFor,
} from "../lib/registry.mjs";

const args = parseFlags(process.argv.slice(2));

const configPath = args.config
  ? join(process.cwd(), String(args.config))
  : join(PIPELINE_ROOT, "generation", "config", "pipeline-config.1ai.json");

async function main() {
  loadRepoEnv(join(PIPELINE_ROOT, ".."));
  const config = await loadPipelineConfig(configPath);
  const registry = await loadRegistry(config);
  const protectedIds = await protectedReferenceIds();

  console.log(`레지스트리: ${voiceActorNameFor(config)} (원장)`);
  console.log(`활성 상한: 감정당 ${MAX_ACTIVE_PER_EMOTION} · 보호(서버 프로필 사용 중): ${protectedIds.size}개\n`);

  const toDeactivate = [];
  const remoteCleanup = [];

  for (const emotionId of EMOTION_IDS) {
    const entries = registry.emotions[emotionId] ?? [];
    if (!entries.length) continue;
    const active = activeModels(registry, emotionId)
      .sort((a, b) => compositeScore(b) - compositeScore(a));
    const candidates = pruneCandidates(registry, emotionId, {})
      .filter((model) => !protectedIds.has(model.reference_id));
    toDeactivate.push(...candidates.map((model) => ({ emotionId, model })));

    console.log(`── ${emotionId} · 활성 ${active.length}/${MAX_ACTIVE_PER_EMOTION}`);
    for (const model of active) {
      const tags = [
        protectedIds.has(model.reference_id) ? "보호" : null,
        candidates.includes(model) ? "정리 후보" : null,
        model.battery ? "battery" : null,
        model.stress?.passed ? "stress✓" : model.stress ? "stress✗" : null,
      ].filter(Boolean).join(" · ");
      console.log(`   v${String(model.version).padEnd(2)} ${model.reference_id}  점수 ${compositeScore(model).toFixed(4)}${tags ? `  [${tags}]` : ""}`);
    }
    for (const model of entries.filter((entry) => !entry.active)) {
      remoteCleanup.push({ emotionId, model });
    }
  }

  if (remoteCleanup.length) {
    console.log(`\n── 비활성 모델 ${remoteCleanup.length}개 — Fish 계정에 남아 있을 수 있다 (원격 삭제는 사람이)`);
    for (const { emotionId, model } of remoteCleanup) {
      console.log(`   ${emotionId} v${model.version} ${model.reference_id}  (${model.deleted_at ?? "?"})`);
    }
  }

  if (!toDeactivate.length) {
    console.log("\n정리할 초과분 없음.");
    return;
  }

  console.log(`\n정리 후보 ${toDeactivate.length}개 (상한 초과 · compositeScore 최저 순):`);
  for (const { emotionId, model } of toDeactivate) {
    console.log(`   ${emotionId} v${model.version} ${model.reference_id}  점수 ${compositeScore(model).toFixed(4)}`);
  }

  if (!args.apply) {
    console.log("\n(읽기 전용 — 비활성 표시하려면 --apply. 로컬 기록만 바뀌고 되돌릴 수 있다.)");
    return;
  }

  for (const { emotionId, model } of toDeactivate) {
    markInactive(registry, emotionId, model.reference_id,
      `활성 상한 ${MAX_ACTIVE_PER_EMOTION} 초과 — prune-registry로 비활성`);
  }
  await saveRegistry(registry, config);
  console.log(`\n${toDeactivate.length}개 비활성 표시 완료 → ${voiceActorNameFor(config)} (원장)`);
  console.log("원격(Fish 계정) 모델은 그대로다 — 지울지는 위 목록을 보고 사람이 정한다.");
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
}).finally(closeRegistry);
