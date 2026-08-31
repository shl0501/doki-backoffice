// Stage 4 — 인수 증거·억양 스트레스를 수집하고 최종 산출물(emotion-voices.<세트>.json)과
// report.json·similarity-report.md를 만든다.
// 설계: voice-lab/docs/generation/pipeline-design.md §2

import { readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";

import { writeJson } from "#shared";
import { EMOTIONS, EMOTION_IDS } from "../../lib/emotion-map.mjs";
import { PIPELINE_ROOT, consumeBudget } from "../run-state.mjs";
import { loadRegistry, saveRegistry } from "../../lib/registry.mjs";
import { collectAcceptanceEvidence, recordAcceptanceOnRegistry } from "../../lib/acceptance-collect.mjs";
import { stressTestEmotion } from "../../lib/prosody-stress.mjs";

function cosine(a, b) {
  let sum = 0;
  for (let i = 0; i < a.length; i += 1) sum += a[i] * b[i];
  return sum;
}

export function validateEmotionVoices(output) {
  if (output?.version !== 1) throw new Error("emotion-voices version이 1이 아닙니다.");
  if (!output.base?.reference_id) throw new Error("base.reference_id가 없습니다.");
  const ids = (output.profiles ?? []).map((profile) => profile.emotion);
  if (ids.length !== EMOTION_IDS.length || EMOTION_IDS.some((id) => !ids.includes(id))) {
    throw new Error(`profiles는 정의된 ${EMOTION_IDS.length}감정(${EMOTION_IDS.join(", ")}) 전부여야 합니다. 현재: ${ids.join(", ")}`);
  }
  for (const profile of output.profiles) {
    if (!/^[A-Za-z0-9_-]{1,128}$/.test(profile.reference_id ?? "")) {
      throw new Error(`${profile.emotion}의 reference_id가 유효하지 않습니다.`);
    }
  }
  return output;
}

export async function run(ctx) {
  const { config, state, save, log } = ctx;

  const missing = EMOTION_IDS.filter((id) => !state.emotions[id]?.reference_id || !state.emotions[id]?.final_gate?.passed);
  if (missing.length) throw new Error(`미완성 감정이 있습니다: ${missing.join(", ")}`);

  // ── 인수 증거 수집 + 억양 스트레스 — 둘 다 런 예산에서 차감 ─────────────────
  //
  // 인수 증거: 전담 성우+태그 vs 이 런의 중립 성우+같은 태그. 축당 Fish ≤36회이고
  // 중립 축은 제외한다. 출력은 측정 리포트와 검토 플래그이며 합불은 없다(verdict_by: human).
  // 스트레스: 새 버전의 억양 위반율. 축당 줄 ≤12 × reps.
  const loop = config.emotion_loop;
  const acceptanceEnabled = loop.acceptance_evidence !== false;
  const stressReps = loop.auto_stress_reps ?? 0;
  if (acceptanceEnabled || stressReps > 0) {
    const registry = await loadRegistry(config);
    const versionOf = (emotionId, referenceId) =>
      (registry.emotions[emotionId] ?? []).find((entry) => entry.reference_id === referenceId)?.version
        ?? state.emotions[emotionId].pending_version;
    const anchor = {
      reference_id: state.emotions.neutral.reference_id,
      version: versionOf("neutral", state.emotions.neutral.reference_id),
    };
    const onTts = () => consumeBudget(state, config, "tts_calls");

    for (const emotion of EMOTIONS) {
      const record = state.emotions[emotion.id];
      const model = { reference_id: record.reference_id, version: versionOf(emotion.id, record.reference_id) };

      if (acceptanceEnabled && emotion.id !== "neutral" && !record.acceptance_evidence) {
        const report = await collectAcceptanceEvidence({ config, emotion, model, anchor, apiKey: ctx.apiKey, onTts });
        record.acceptance_evidence = { flags: report.evidence.flags, verdict_by: "human" };
        recordAcceptanceOnRegistry(registry, emotion.id, report);
        log(`${emotion.id} 인수 증거: 플래그 ${report.evidence.flags.length}개 — 합불은 청취에서`);
        await save(state);
      }

      if (stressReps > 0 && !record.stress) {
        const result = await stressTestEmotion({
          config, registry, emotion, model, reps: stressReps, apiKey: ctx.apiKey, onTts,
        });
        record.stress = { success_rate: result.success_rate, violations: result.violations, passed: result.passed };
        await save(state);
      }
    }
    await saveRegistry(registry, config);
  }

  // base + 7감정 8×8 centroid 유사도 행렬
  const baseCentroid = JSON.parse(await readFile(state.design.centroid_path, "utf8")).centroid;
  const entries = [
    { key: "base", centroid: baseCentroid },
    ...EMOTIONS.map((emotion) => ({ key: emotion.id, centroid: state.emotions[emotion.id].centroid })),
  ];
  const matrix = {};
  for (const rowEntry of entries) {
    matrix[rowEntry.key] = {};
    for (const colEntry of entries) {
      matrix[rowEntry.key][colEntry.key] = Number(cosine(rowEntry.centroid, colEntry.centroid).toFixed(4));
    }
  }

  const output = validateEmotionVoices({
    version: 1,
    created_at: new Date().toISOString(),
    run_id: state.run_id,
    tts_model: config.fish.model,
    threshold: {
      t_op: state.design.t_op_final,
      calibration_threshold_eer: state.calibration.threshold_eer,
      calibration_eer: state.calibration.eer,
      calibration_auc: state.calibration.auc,
      reanchor: state.design.reanchor,
    },
    base: {
      reference_id: state.design.base_reference_id,
      centroid_within: state.design.ko_within,
    },
    profiles: EMOTIONS.map((emotion) => {
      const record = state.emotions[emotion.id];
      return {
        emotion: emotion.id,
        label_ko: emotion.label_ko,
        reference_id: record.reference_id,
        primary_cues: emotion.cue_ladder[0],
        gate: { mean: record.final_gate.mean, min: record.final_gate.min },
        clone_clip_count: record.clone_clips.length,
      };
    }),
    similarity_matrix: matrix,
  });

  const outputPath = join(PIPELINE_ROOT, config.output_file ?? "generation/artifacts/emotion-voices.1ai.json");
  await writeJson(outputPath, output);

  const report = {
    run_id: state.run_id,
    budget_used: state.budget,
    budget_caps: config.budget,
    calibration: state.calibration,
    design: { ...state.design, candidates: undefined },
    emotions: Object.fromEntries(EMOTION_IDS.map((id) => {
      const record = state.emotions[id];
      const attempts = record.attempts.length;
      const passRate = attempts ? record.passed_clips.length / attempts : 0;
      return [id, {
        reference_id: record.reference_id,
        attempts,
        passed: record.passed_clips.length,
        pass_rate: Number(passRate.toFixed(3)),
        tts_used: record.tts_used,
        final_gate: record.final_gate,
        acceptance: record.acceptance_evidence ?? null,
        stress: record.stress ?? null,
      }];
    })),
    similarity_matrix: matrix,
  };
  await writeJson(join(ctx.runDir, "report.json"), report);

  const md = [
    `# voice-lab 결과 (${state.run_id})`,
    "",
    `- 보정: EER=${state.calibration.eer.toFixed(4)}, AUC=${state.calibration.auc.toFixed(4)}, threshold_eer=${state.calibration.threshold_eer.toFixed(4)}`,
    `- 운용 임계값 T_op=${state.design.t_op_final.toFixed(4)} (${state.design.reanchor.reason})`,
    `- base reference_id: \`${state.design.base_reference_id}\``,
    "",
    "## 감정 프로필",
    "",
    "| 감정 | reference_id | 게이트 mean | 게이트 min | 시도 | 통과율 |",
    "|---|---|---|---|---|---|",
    ...EMOTIONS.map((emotion) => {
      const record = state.emotions[emotion.id];
      const summary = report.emotions[emotion.id];
      return `| ${emotion.label_ko}(${emotion.id}) | \`${record.reference_id}\` | ${record.final_gate.mean.toFixed(4)} | ${record.final_gate.min.toFixed(4)} | ${summary.attempts} | ${(summary.pass_rate * 100).toFixed(0)}% |`;
    }),
    "",
    "## centroid 유사도 행렬 (base + 7감정)",
    "",
    `| | ${entries.map((entry) => entry.key).join(" | ")} |`,
    `|---|${entries.map(() => "---").join("|")}|`,
    ...entries.map((rowEntry) =>
      `| **${rowEntry.key}** | ${entries.map((colEntry) => matrix[rowEntry.key][colEntry.key].toFixed(4)).join(" | ")} |`),
    "",
    "## 검증 상태 — 감정 합불은 사람 청취 대기",
    "",
    "화자·억양은 기계가 걸렀지만 **감정이 실렸는지의 합불은 이 리포트에 없다** — blind 청취가 낸다.",
    "",
    ...EMOTIONS.map((emotion) => {
      const record = state.emotions[emotion.id];
      const flags = record.acceptance_evidence?.flags ?? [];
      const stress = record.stress;
      const parts = [
        emotion.id === "neutral" ? "인수: 비교 원점" : record.acceptance_evidence ? `인수 증거 플래그 ${flags.length}개` : "인수 증거 없음",
        stress ? `스트레스 ${(stress.success_rate * 100).toFixed(1)}% (${stress.passed ? "PASS" : "FAIL"})` : "스트레스 미실행",
      ];
      return `- ${emotion.label_ko}(${emotion.id}): ${parts.join(" · ")}${flags.length ? ` — ${flags.join(" / ")}` : ""}`;
    }),
    "",
    "## 예산 사용",
    "",
    `- TTS: ${state.budget.tts_calls}/${config.budget.tts_calls}`,
    `- voice-design: ${state.budget.voice_design_requests}/${config.budget.voice_design_requests}`,
    `- 모델 생성: ${state.budget.model_creates}/${config.budget.model_creates}`,
    "",
  ].join("\n");
  await writeFile(join(ctx.runDir, "similarity-report.md"), md);

  state.stage = "done";
  state.status = "done";
  log(`완료. 산출물: ${outputPath}, 리포트: ${join(ctx.runDir, "similarity-report.md")}`);
  return save(state);
}
