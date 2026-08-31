#!/usr/bin/env node
// 감정 보이스 자동 구축 파이프라인 오케스트레이터 — 4스테이지를 순서대로 돌리고
// 진행을 state.json에 적는다.
// 설계: voice-lab/docs/generation/pipeline-design.md
//
// 사용:
//   node voice-lab/generation/run-pipeline.mjs                     # 새 런, 전체 스테이지
//   node voice-lab/generation/run-pipeline.mjs --dry-run           # 호출 계획/예산만 출력
//   node voice-lab/generation/run-pipeline.mjs --resume=<run-id>   # 중단 지점부터 재개
//   node voice-lab/generation/run-pipeline.mjs --resume=<id> --select-candidate=2
//   node voice-lab/generation/run-pipeline.mjs --stage=calibration # 해당 스테이지만
//   node voice-lab/generation/run-pipeline.mjs --resume=<id> --rebuild-axis=wistful [--rebuild-mode=reclone] [--dry-run]
//     # 기존 기록을 보존하고 지정한 감정축의 새 세대를 만든다.
//   옵션: --config=<path> --auto-select
//        --run-id=<id>   # 새 런의 ID를 지정한다
//        --base-reference-id=<id> [--voice-actor-name=<이름>]
//                        # 새 런의 base를 덮는다. set_name·output_file에 base별 접미사가
//                        # 붙고, 값은 state.base_override에 보존된다. --resume과 함께 쓸 수 없다.
//        --seed-calibration-from=<run-id>
//                        # 기존 런의 보정 결과를 복사하고 design-base로 건너뛴다.
//        --clip-decisions=<path>  # 클립 검토 결정 JSON({decisions:{<축>:{approved,rejected,resample}}})
//                        # — human_review 멈춤(awaiting_user)의 재개와 함께 쓴다.

import { readFile } from "node:fs/promises";
import { join } from "node:path";

import { ensureDirectory, formatRunId, serializeError, loadRepoEnv } from "#shared";
import { EMOTION_IDS } from "../lib/emotion-map.mjs";
import { applyBaseOverride, loadPipelineConfig } from "../lib/pipeline-config.mjs";
import { applyClipDecisions } from "./clip-review.mjs";
import { archiveEmotionRecord, prepareReclone } from "./rebuild.mjs";
import { PIPELINE_ROOT, STAGES, createState, loadState, resolveConfigPath, runDir, saveState } from "./run-state.mjs";

const ROOT = join(PIPELINE_ROOT, "..");
loadRepoEnv(ROOT);

function parseArgs(argv) {
  const flags = {};
  for (const arg of argv) {
    if (!arg.startsWith("--")) throw new Error(`알 수 없는 인자: ${arg}`);
    const [key, value] = arg.slice(2).split("=");
    flags[key.replaceAll("-", "_")] = value ?? true;
  }
  return flags;
}

function printDryRun(config, baseOverride = null) {
  const cal = config.calibration;
  const calTts = cal.voice_count * EMOTION_IDS.length * cal.lines_per_emotion;
  const usesExistingBase = Boolean(config.base.reference_id);
  const usesPromotion = config.base.promotion === "neutral_clone";
  const designTts = config.base.centroid_line_count + (usesExistingBase ? 0 : config.base.clip_count);
  const loopMin = config.emotion_loop.target_clips * EMOTION_IDS.length;
  const loopMax = config.emotion_loop.per_emotion_tts_cap * EMOTION_IDS.length;
  const gateTts = 4 * EMOTION_IDS.length;
  // 감정 게이트: 문장마다 중립 기준본 1회. 문장 수는 대본 9줄 + 서명 1줄이 상한이다.
  const emotionGateTts = config.emotion_loop.emotion_gate?.enabled ? 10 * EMOTION_IDS.length : 0;
  // 인수 증거: 축당 36회(중립 대본 12 + 감정 대본 6, 전담·중립 성우 양쪽), 중립 축은 제외.
  // 억양 스트레스: 축당 줄 ≤12 × reps.
  const acceptanceTts = (config.emotion_loop.acceptance_evidence !== false)
    ? 36 * (EMOTION_IDS.length - 1) : 0;
  const stressReps = config.emotion_loop.auto_stress_reps ?? 0;
  const stressTts = stressReps * 12 * EMOTION_IDS.length;
  const finalizeLine = acceptanceTts || stressTts
    ? `Stage 4 finalize    : 인수 증거 TTS ≤${acceptanceTts} + 스트레스 TTS ≤${stressTts} (감정 합불은 사람 청취)`
    : "Stage 4 finalize    : 네트워크 호출 없음";
  const designLines = usesExistingBase
    ? [`Stage 2 design-base : 기존 base ${config.base.reference_id}`, `                      + TTS ${designTts}회 (centroid) + 클론 0회`]
    : [
      `Stage 2 design-base : voice-design ${config.voice_design.rounds_cap}회 이하 (후보 n=${config.voice_design.n}, 요청당 ~2000크레딧)`,
      `                      + TTS ${designTts}회 (base 클립 ${config.base.clip_count} + centroid ${config.base.centroid_line_count}) + 클론 1회`,
    ];
  console.log([
    "=== dry-run: 호출 계획 (네트워크 호출 없음) ===",
    ...(baseOverride?.reference_id
      ? [`base 오버라이드     : ${baseOverride.reference_id} → set ${config.set_name}${baseOverride.voice_actor_name ? ` (성우 ${baseOverride.voice_actor_name})` : ""}`]
      : []),
    cal.artifact
      ? `Stage 1 calibration : 아티팩트 로드 (${cal.artifact}) — TTS 0회`
      : `Stage 1 calibration : TTS ${calTts}회 (${cal.voice_count}성우 × ${EMOTION_IDS.length}감정 × ${cal.lines_per_emotion}줄) + GET /model 검색`,
    ...designLines,
    `Stage 3 emotion-loop: TTS ${loopMin}~${loopMax}회 + 게이트 TTS ${gateTts}회${emotionGateTts ? ` + 감정 게이트 중립본 ~${emotionGateTts}회` : ""} + 클론 ${EMOTION_IDS.length}~${EMOTION_IDS.length * (1 + (config.emotion_loop.reclone_retries || 0))}회`,
    ...(usesPromotion
      ? [`                      + 승격 재앵커링 TTS ${config.base.centroid_line_count}회 (neutral 클론을 base로 승격 후 centroid 재생성)`]
      : []),
    finalizeLine,
    "",
    "=== 예산 캡 ===",
    `TTS 호출        : ${config.budget.tts_calls}`,
    `voice-design    : ${config.budget.voice_design_requests}`,
    `모델 생성       : ${config.budget.model_creates}`,
    "",
    usesExistingBase
      ? "voice_design.instruction: 기존 base 사용으로 적용되지 않음"
      : config.voice_design.instruction.trim()
      ? `voice_design.instruction: "${config.voice_design.instruction.slice(0, 60)}..."`
      : "경고: voice_design.instruction이 비어 있습니다 — Stage 2에서 중단됩니다.",
  ].join("\n"));
}

/**
 * 재생성 계획을 JSON으로 출력한다 — 네트워크 호출 없음.
 * 기존 런의 state를 읽어 축별 다음 세대와 최악 예산을 세고, reclone 모드는 state 복사본에
 * prepareReclone을 돌려 실행 가능 여부(feasible)를 함께 낸다.
 */
async function printRebuildDryRun(config, runId, axes, mode) {
  const state = await loadState(runId);
  const loop = config.emotion_loop;
  const gateNeutral = loop.emotion_gate?.enabled ? 10 : 0;
  const plan = axes.map((axisId) => {
    if (mode === "reclone") {
      const preview = prepareReclone(structuredClone(state.emotions?.[axisId] ?? null));
      return {
        axis: axisId, mode,
        feasible: preview.ok,
        ...(preview.ok
          ? { exclude_flat_clips: preview.excluded.length, clips_remaining: preview.remaining }
          : { reason: preview.reason }),
        worst_case: { tts: 4, model_creates: 1 + (loop.reclone_retries || 0) },
      };
    }
    const generation = (state.emotions?.[axisId]?.generation ?? 1) + (state.emotions?.[axisId] ? 1 : 0);
    return {
      axis: axisId, mode, next_generation: generation,
      worst_case: {
        tts: loop.per_emotion_tts_cap + 4 + gateNeutral,
        model_creates: 1 + (loop.reclone_retries || 0),
      },
    };
  });
  console.log(JSON.stringify({
    tool: "run-pipeline --rebuild-axis",
    decision: "",
    run_id: runId,
    trigger: "human",
    preserves: "이전 기록은 emotions_history, 이전 오디오는 기존 폴더 그대로",
    plan,
    budget_remaining: {
      tts_calls: config.budget.tts_calls - (state.budget?.tts_calls ?? 0),
      model_creates: config.budget.model_creates - (state.budget?.model_creates ?? 0),
    },
  }, null, 2));
}

async function main() {
  const flags = parseArgs(process.argv.slice(2));
  // 재개는 state.config_path에 적힌 설정을 읽는다.
  const configPath = await resolveConfigPath(flags);
  let config = await loadPipelineConfig(configPath);
  if (flags.resume && !flags.config) console.log(`설정: ${configPath} (런 state에서)`);

  // base 오버라이드 플래그 — 새 런에서만 받는다.
  const overrideFromFlags = flags.base_reference_id
    ? {
      reference_id: String(flags.base_reference_id),
      ...(flags.voice_actor_name ? { voice_actor_name: String(flags.voice_actor_name) } : {}),
    }
    : null;
  if (overrideFromFlags && flags.resume) {
    throw new Error("--base-reference-id는 재개와 함께 쓸 수 없습니다 — 오버라이드는 그 런의 state가 보존합니다.");
  }
  if (flags.voice_actor_name && !flags.base_reference_id) {
    throw new Error("--voice-actor-name은 --base-reference-id와 함께 씁니다.");
  }

  // 축 재생성은 기존 런의 기록을 바탕으로 실행한다.
  const rebuildAxes = flags.rebuild_axis
    ? String(flags.rebuild_axis).split(",").map((value) => value.trim()).filter(Boolean)
    : [];
  const rebuildMode = String(flags.rebuild_mode ?? "recollect");
  if (rebuildAxes.length) {
    for (const axisId of rebuildAxes) {
      if (!EMOTION_IDS.includes(axisId)) throw new Error(`알 수 없는 축: ${axisId} (${EMOTION_IDS.join(", ")})`);
    }
    if (!["recollect", "reclone"].includes(rebuildMode)) {
      throw new Error(`--rebuild-mode는 recollect|reclone 중 하나다: ${rebuildMode}`);
    }
    if (!flags.resume) throw new Error("재생성은 기존 런에서만 한다 — --resume=<run-id>와 함께");
    if (flags.dry_run) {
      await printRebuildDryRun(config, String(flags.resume), rebuildAxes, rebuildMode);
      return;
    }
  }

  if (flags.dry_run) {
    printDryRun(applyBaseOverride(config, overrideFromFlags), overrideFromFlags);
    return;
  }

  const apiKey = process.env.FISH_AUDIO_API_KEY;
  if (!apiKey) throw new Error(".env에 FISH_AUDIO_API_KEY가 필요합니다.");

  let state;
  if (flags.resume) {
    state = await loadState(String(flags.resume));
    if (state.status === "awaiting_user" && (flags.select_candidate !== undefined || flags.auto_select)) {
      state.status = "running";
      state.note = null;
    } else if (state.status === "failed" || state.status === "needs_attention") {
      state.status = "running"; // failed·needs_attention 런도 재개를 허용한다
      state.note = null;
    }
    // 클립 검토 결정 — 러너(또는 사람)가 떨군 JSON을 적용하고 멈춤을 푼다.
    if (flags.clip_decisions) {
      const payload = JSON.parse(await readFile(String(flags.clip_decisions), "utf8"));
      const { applied, warnings } = applyClipDecisions(state, payload.decisions ?? payload, {
        perEmotionCap: config.emotion_loop.per_emotion_tts_cap,
      });
      console.log(`클립 결정 적용: ${applied.join(", ")}`);
      for (const warning of warnings) console.log(`⚠ ${warning}`);
      state.status = "running";
      state.note = null;
      await saveState(state);
    }
    // 기존 축 기록은 아카이브하고 emotion-loop에서 새 세대 또는 새 클론을 시작한다.
    if (rebuildAxes.length) {
      for (const axisId of rebuildAxes) {
        if (rebuildMode === "reclone") {
          const result = prepareReclone(state.emotions[axisId]);
          if (!result.ok) throw new Error(`[${axisId}] 재클론 불가: ${result.reason}`);
          console.log(`[${axisId}] 재클론 준비 — flat 클립 ${result.excluded.length}개 제외, 재료 ${result.remaining}개로 다시 굽는다`);
        } else {
          const { generation } = archiveEmotionRecord(state, axisId, "사람 재생성 지시 (--rebuild-axis)");
          console.log(`[${axisId}] ${generation}세대 재수집 — 이전 기록은 emotions_history에, 이전 오디오는 제자리에 보존`);
        }
      }
      state.stage = "emotion-loop";
      state.status = "running";
      state.note = null;
      await saveState(state);
    }
  } else {
    // --run-id가 없으면 새 ID를 만든다.
    state = createState(String(flags.run_id ?? formatRunId()), configPath);
    // 오버라이드를 state에 보존한다 — 재개가 여기서 다시 읽는다.
    if (overrideFromFlags) state.base_override = overrideFromFlags;
    // 기존 런의 보정 결과를 복사하고 design-base로 건너뛴다.
    if (flags.seed_calibration_from) {
      const source = await loadState(String(flags.seed_calibration_from));
      if (source.calibration?.t_op === undefined) {
        throw new Error(`런 ${flags.seed_calibration_from}에 재사용할 보정 결과가 없습니다.`);
      }
      state.calibration = structuredClone(source.calibration);
      state.stage = "design-base";
      console.log(`보정 재사용: ${flags.seed_calibration_from} (T_op=${state.calibration.t_op.toFixed(4)})`);
    }
    await saveState(state);
    console.log(`새 런: ${state.run_id}`);
  }

  // 새 런·재개 모두 state.base_override를 config 사본에 적용한다.
  if (state.base_override) {
    config = applyBaseOverride(config, state.base_override);
    console.log(`base 오버라이드 적용: ${state.base_override.reference_id} → set ${config.set_name}`);
  }

  const ctx = {
    config,
    state,
    save: saveState,
    runDir: await ensureDirectory(runDir(state.run_id)),
    apiKey,
    flags: {
      selectCandidate: flags.select_candidate,
      autoSelect: Boolean(flags.auto_select),
    },
    log: (message) => console.log(`[${state.stage}] ${message}`),
  };

  const stageModules = {
    "calibration": () => import("./stages/10-calibration.mjs"),
    "design-base": () => import("./stages/20-design-base.mjs"),
    "emotion-loop": () => import("./stages/30-emotion-loop.mjs"),
    "finalize": () => import("./stages/40-finalize.mjs"),
  };

  if (flags.stage) {
    const name = String(flags.stage);
    if (!STAGES.includes(name)) throw new Error(`알 수 없는 스테이지: ${name} (${STAGES.join(", ")})`);
    const module = await stageModules[name]();
    await module.run(ctx);
  } else {
    while (state.status === "running" && state.stage !== "done") {
      const module = await stageModules[state.stage]();
      await module.run(ctx);
      if (state.status === "awaiting_user") {
        console.log("\n사용자 입력 대기 상태로 저장했습니다. 위 안내대로 --resume 하세요.");
        return;
      }
    }
  }

  if (state.stage === "done") {
    console.log(`\n파이프라인 완료 (run ${state.run_id}).`);
    console.log(`예산 사용: TTS ${state.budget.tts_calls}, voice-design ${state.budget.voice_design_requests}, 클론 ${state.budget.model_creates}`);
  } else if (state.status === "needs_attention") {
    console.log(`\n⚠ 일부 축이 접혀 멈췄습니다 (run ${state.run_id}).`);
    console.log(`   ${state.note}`);
  }
}

main().catch((error) => {
  console.error(serializeError(error, [process.env.FISH_AUDIO_API_KEY, process.env.OPENAI_API_KEY]).message);
  process.exitCode = 1;
}).finally(async () => {
  // 레지스트리가 연결 풀을 쥐고 있으면 닫는다.
  const { closeRegistry } = await import("../lib/registry.mjs");
  await closeRegistry();
});
