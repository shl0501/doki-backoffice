#!/usr/bin/env node
// 인수 증거 수집 CLI — 수집·집계는 lib/acceptance-collect.mjs와 lib/acceptance.mjs가
// 하고 여기는 인자 해석과 콘솔 출력만 맡는다. --dry-run은 호출 없이 Fish 예정 호출 수와
// 캐시 적중만 낸다.
// 비용·캐시 규칙: voice-lab/docs/generation/pipeline-design.md §Stage 4
//
// 사용:
//   node voice-lab/tools/accept-emotion-model.mjs --config=voice-lab/generation/config/pipeline-config.3ai.json --dry-run
//   node voice-lab/tools/accept-emotion-model.mjs --config=… [--emotion=all|sad,wistful]
//     [--version=N(기본: 레지스트리 활성 최신)] [--update-registry]

import { readFile } from "node:fs/promises";
import { join, resolve } from "node:path";

import { loadRepoEnv, parseFlags, serializeError } from "#shared";
import {
  acceptancePlan, collectAcceptanceEvidence, countMisses, loadAcceptanceLines,
  loadEmotionalAcceptanceLines, recordAcceptanceOnRegistry,
} from "../lib/acceptance-collect.mjs";
import { EMOTIONS } from "../lib/emotion-map.mjs";
import { loadPipelineConfig } from "../lib/pipeline-config.mjs";
import { activeModels, closeRegistry, loadRegistry, saveRegistry, setNameFor } from "../lib/registry.mjs";
import { PIPELINE_ROOT } from "../lib/paths.mjs";
import { loadVoiceProfileSnapshot } from "../lib/voice-catalog.mjs";

const ROOT = join(PIPELINE_ROOT, "..");
const fmt = (value, digits = 2) => (Number.isFinite(value) ? value.toFixed(digits) : "—");

function latestActive(registry, emotionId, version) {
  const candidates = activeModels(registry, emotionId);
  if (!candidates.length) throw new Error(`${emotionId}의 활성 모델이 레지스트리에 없습니다`);
  const model = version
    ? candidates.find((entry) => entry.version === Number(version))
    : [...candidates].sort((a, b) => b.version - a.version)[0];
  if (!model) throw new Error(`${emotionId} v${version} 를 찾지 못했습니다`);
  return model;
}

async function main() {
  loadRepoEnv(ROOT);
  const args = parseFlags(process.argv.slice(2));

  const configPath = resolve(ROOT, String(args.config ?? "voice-lab/generation/config/pipeline-config.3ai.json"));
  const config = await loadPipelineConfig(configPath);
  const setName = setNameFor(config);
  const lines = await loadAcceptanceLines();
  const emotionalScript = await loadEmotionalAcceptanceLines();

  const registry = await loadRegistry(config);
  const anchor = latestActive(registry, "neutral", args.anchor_version); // 비교 원점 = 중립 성우

  const emotionIds = !args.emotion || args.emotion === "all" || args.emotion === true
    ? EMOTIONS.map((emotion) => emotion.id).filter((id) => id !== "neutral")
    : String(args.emotion).split(",").map((value) => value.trim());

  const targets = [];
  for (const emotionId of emotionIds) {
    if (emotionId === "neutral") throw new Error("neutral은 비교 원점이다 — 증거 수집 대상이 아니다");
    const emotion = EMOTIONS.find((entry) => entry.id === emotionId);
    if (!emotion) throw new Error(`알 수 없는 감정: ${emotionId}`);
    const model = latestActive(registry, emotionId, args.version);
    const plan = acceptancePlan(config, {
      emotion, model, anchor, lines, emotionalLines: emotionalScript[emotionId] ?? [],
    });
    targets.push({
      emotion, model, plan,
      targetMisses: await countMisses([...plan.targetClips, ...plan.emotionalTargetClips]),
      anchorMisses: await countMisses([...plan.anchorClips, ...plan.emotionalAnchorClips]),
    });
  }
  const plannedCalls = targets.reduce((sum, t) => sum + t.targetMisses + t.anchorMisses, 0);

  if (args.dry_run) {
    console.log(JSON.stringify({
      tool: "accept-emotion-model",
      decision: "",
      set: setName,
      verdict_by: "human",                 // 리포트의 판정 주체 표기
      anchor: { emotion: "neutral", version: anchor.version, reference_id: anchor.reference_id },
      our_voices_used_as_standard: false,  // 기준 수치가 외부 사람 배우 표에서 왔음을 표시
      lines: { neutral: lines.length, emotional_per_axis: "축별 6 (assets/acceptance-emotional-script-ko.json)" },
      targets: targets.map((t) => {
        const total = t.plan.targetClips.length + t.plan.emotionalTargetClips.length;
        return {
          emotion: t.emotion.id, version: t.model.version, cues: t.plan.cues,
          target: { cached: total - t.targetMisses, to_generate: t.targetMisses },
          anchor: { cached: total - t.anchorMisses, to_generate: t.anchorMisses },
        };
      }),
      planned_fish_calls: plannedCalls,
      planned_llm_calls: 0,
      writes: targets.map((t) => t.plan.dir),
    }, null, 2));
    return;
  }

  const apiKey = process.env.FISH_AUDIO_API_KEY;
  if (plannedCalls > 0 && !apiKey) throw new Error(".env에 FISH_AUDIO_API_KEY가 필요합니다.");

  console.log(`══ 인수 증거 수집 · ${setName} · 문장 ${lines.length}개 · Fish ${plannedCalls}회 예정 ══`);
  console.log(`  비교 원점: 중립 성우 v${anchor.version} + 각 축의 자기 태그`);

  for (const { emotion, model } of targets) {
    const report = await collectAcceptanceEvidence({ config, emotion, model, anchor, apiKey });
    const { evidence } = report;

    console.log(`\n[${emotion.id} v${model.version}] 태그 [${report.cues.join("][")}] · 짝 ${evidence.pairs} · 억양 위반 ${report.prosody_violations} → 합불은 청취에서`);
    for (const [feature, cell] of Object.entries(evidence.per_feature)) {
      if (!cell.n) { console.log(`    ${feature.padEnd(20)} 측정 없음`); continue; }
      const noise = cell.above_noise === null ? "바닥 없음" : cell.above_noise ? "잡음 위" : "잡음 아래";
      const envelope = cell.envelope ? `대역 ${cell.envelope.placement}` : "기준 없음";
      console.log(
        `    ${feature.padEnd(20)} Δ중앙값 ${fmt(cell.median).padStart(8)} · 기대방향 ${Math.round(cell.sign_rate * 100)}%`
        + ` · ${noise} · ${envelope}`,
      );
    }
    for (const flag of evidence.flags) console.log(`    ⚠ ${flag}`);

    if (report.evidence_emotional) {
      console.log(`  ── 감정 대본 조건 (실전 관찰 — 대역 비교는 참고) ──`);
      for (const [feature, cell] of Object.entries(report.evidence_emotional.per_feature)) {
        if (!cell.n) continue;
        const noise = cell.above_noise === null ? "바닥 없음" : cell.above_noise ? "잡음 위" : "잡음 아래";
        console.log(
          `    ${feature.padEnd(20)} Δ중앙값 ${fmt(cell.median).padStart(8)} · 기대방향 ${Math.round(cell.sign_rate * 100)}% · ${noise}`,
        );
      }
      for (const flag of report.evidence_emotional.flags) console.log(`    ⚠ (감정 대본) ${flag}`);
    }

    if (args.update_registry) recordAcceptanceOnRegistry(registry, emotion.id, report);
  }
  if (args.update_registry) await saveRegistry(registry, config);

// ── 현역 반영에 사용할 reference_id 대조표 — 이 도구는 읽기만 한다 ─────────
  console.log(`\n── reference_id 대조 (voice-lab ↔ server 프로필) ──`);
  let voicesDoc = null;
  let serverDoc = null;
  try { voicesDoc = JSON.parse(await readFile(join(PIPELINE_ROOT, config.output_file ?? "generation/artifacts/emotion-voices.1ai.json"), "utf8")); } catch { /* 없으면 표에 — 로 */ }
  try { serverDoc = (await loadVoiceProfileSnapshot({ set: setName })).config; } catch { /* API가 없으면 표에 — 로 */ }
  for (const { emotion, model } of targets) {
    const voiceRef = voicesDoc?.profiles?.find((profile) => profile.emotion === emotion.id)?.reference_id;
    const serverRef = serverDoc?.profiles?.find((profile) => profile.id === emotion.id)?.reference_id;
    const aligned = model.reference_id === voiceRef && voiceRef === serverRef;
    console.log(
      `  ${emotion.id.padEnd(13)} 검사 ${model.reference_id.slice(0, 8)}…`
      + ` · voices ${voiceRef ? voiceRef.slice(0, 8) + "…" : "—"}`
      + ` · server ${serverRef ? serverRef.slice(0, 8) + "…" : "—"}`
      + `  ${aligned ? "일치" : "⚠ 불일치 — 이관은 사람이 한다"}`,
    );
  }

  console.log(`\n증거 수집 완료 — 합불은 blind 청취 화면에서 사람이 낸다.`);
}

if (process.argv[1] && process.argv[1].endsWith("accept-emotion-model.mjs")) {
  main().catch((error) => {
    console.error(serializeError(error, [process.env.FISH_AUDIO_API_KEY]).message);
    process.exitCode = 1;
  }).finally(closeRegistry);
}
