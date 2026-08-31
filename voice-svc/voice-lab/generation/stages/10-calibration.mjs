// Stage 1 — 인기 성우로 same/diff 화자 유사도 분포를 만들고 운용 임계값 T_op를 도출한다.
// config.calibration.artifact가 있으면 TTS 없이 사전 생성된 아티팩트를 로드한다.
// 임계의 출처: voice-lab/docs/emotion/calibration.md

import { readFile } from "node:fs/promises";
import { isAbsolute, join } from "node:path";

import { ensureDirectory, requestAudio, pathExists } from "#shared";
import { EMOTION_IDS } from "../../lib/emotion-map.mjs";
import { prepareForEmbedding, safeFileId } from "../../lib/ffmpeg-client.mjs";
import { embedClips, calibrateThreshold } from "../../lib/embedding-client.mjs";
import { annotate } from "../../lib/emotion-map.mjs";
import { searchTrainedVoices } from "../fish-api.mjs";
import { buildTtsRequest } from "../../lib/pipeline-config.mjs";
import {
  buildCalibrationPairs, calibrationStateFromArtifact, validateCalibrationArtifact,
} from "../../lib/speaker-calibration.mjs";
import { PIPELINE_ROOT, consumeBudget } from "../run-state.mjs";
import { cleanWorkDirectory, workDirectory } from "../workspace.mjs";
import { operationalThreshold } from "../../lib/threshold.mjs";

export async function run(ctx) {
  const { config, state, save, apiKey, log } = ctx;
  const cal = config.calibration;
  const stageDir = join(ctx.runDir, "calibration");
  const workDir = workDirectory(ctx.runDir, "calibration");

  if (state.calibration?.t_op !== undefined) {
    log("calibration 이미 완료 — 건너뜀");
    state.stage = "design-base";
    const saved = await save(state);
    await cleanWorkDirectory(workDir);
    return saved;
  }

  // 사전 생성된 보정 아티팩트가 있으면 로드하고 meta를 현재 config와 대조한 뒤 끝낸다 (TTS 0회).
  // 재앵커링은 아티팩트에 없다 — Stage 2가 런마다 새로 잰다.
  if (cal.artifact) {
    const artifactPath = isAbsolute(cal.artifact) ? cal.artifact : join(PIPELINE_ROOT, cal.artifact);
    const artifact = validateCalibrationArtifact(
      JSON.parse(await readFile(artifactPath, "utf8")), config,
    );
    state.calibration = calibrationStateFromArtifact(artifact, { path: cal.artifact });
    state.stage = "design-base";
    log(`보정 아티팩트 로드: ${cal.artifact} — T_op=${state.calibration.t_op.toFixed(4)}, `
      + `${state.calibration.voices.length}성우, 생성 ${artifact.generated_at ?? "?"} (TTS 0회)`);
    return save(state);
  }

  // 1) 인기 성우 수집. state에 목록이 있으면 다시 검색하지 않는다.
  if (!state.calibration?.voices) {
    log(`인기 보이스 검색: language=${cal.language}, sort_by=${cal.sort_by}, ${cal.voice_count}명`);
    const voices = await searchTrainedVoices({
      apiKey, language: cal.language, sortBy: cal.sort_by, limit: cal.voice_count,
    });
    state.calibration = { voices };
    await save(state);
    log(voices.map((voice, index) => `  [${index}] ${voice.title} (tasks=${voice.task_count})`).join("\n"));
  }
  const voices = state.calibration.voices;

  // 2) 보정 대본 로드 — 감정별 lines_per_emotion줄
  const scriptPath = join(PIPELINE_ROOT, "assets", "calibration-script-ja.json");
  const script = JSON.parse(await readFile(scriptPath, "utf8"));
  const lines = [];
  for (const emotionId of EMOTION_IDS) {
    const pool = script.lines.filter((line) => line.emotion === emotionId);
    if (pool.length < cal.lines_per_emotion) {
      throw new Error(`보정 대본에 ${emotionId} 줄이 부족합니다 (${pool.length} < ${cal.lines_per_emotion})`);
    }
    lines.push(...pool.slice(0, cal.lines_per_emotion));
  }

  // 3) 성우 × 줄 TTS 생성 (파일 존재 시 건너뛰는 클립 단위 idempotency)
  const audioDir = await ensureDirectory(join(stageDir, "audio"));
  const clips = [];
  for (let v = 0; v < voices.length; v += 1) {
    for (let l = 0; l < lines.length; l += 1) {
      const line = lines[l];
      const id = safeFileId(`v${v}-${line.emotion}-${l}`);
      const outputPath = join(audioDir, `${id}.mp3`);
      clips.push({ id, voiceIndex: v, emotion: line.emotion, source: outputPath });
      if (await pathExists(outputPath)) continue;
      consumeBudget(state, config, "tts_calls");
      const request = buildTtsRequest(config, {
        text: annotate(line.text, line.cues ?? []),
        referenceId: voices[v].reference_id,
      });
      log(`TTS ${clips.length}/${voices.length * lines.length}: ${id}`);
      await requestAudio({
        endpoint: config.fish.tts_endpoint, apiKey, model: config.fish.model,
        request, outputPath,
      });
      await save(state);
    }
  }

  // 4) 전처리 + 임베딩
  const { prepared, skipped } = await prepareForEmbedding(
    clips, join(workDir, "wav"), { minSeconds: config.embedding.min_clip_seconds_embed },
  );
  if (skipped.length) log(`짧아서 제외된 클립 ${skipped.length}개: ${skipped.map((s) => s.id).join(", ")}`);
  const { path: embPath } = await embedClips(prepared, workDir, "calibration");
  const preparedIds = new Set(prepared.map((clip) => clip.id));

  // 5) same/diff 쌍 구성 (시드 고정). tools/build-speaker-calibration.mjs와 같은 함수를 쓴다.
  const { pairs } = buildCalibrationPairs({
    clips, preparedIds, seed: cal.seed, diffPairCount: cal.diff_pair_count,
  });

  // 6) EER 보정 + 운용 임계값
  const calibration = await calibrateThreshold(embPath, pairs, workDir);
  const tOp = operationalThreshold(calibration, { margin: cal.margin, sigmaMult: cal.sigma_mult });

  state.calibration = {
    voices,
    eer: calibration.eer,
    auc: calibration.auc,
    threshold_eer: calibration.threshold_eer,
    same: calibration.same,
    diff: calibration.diff,
    t_op: tOp,
    skipped_clips: skipped,
  };
  state.stage = "design-base";
  log(`보정 완료: EER=${calibration.eer.toFixed(4)}, threshold_eer=${calibration.threshold_eer.toFixed(4)}, AUC=${calibration.auc.toFixed(4)}, T_op=${tOp.toFixed(4)}`);
  const saved = await save(state);
  await cleanWorkDirectory(workDir);
  return saved;
}
