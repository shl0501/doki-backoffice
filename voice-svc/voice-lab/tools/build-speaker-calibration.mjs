#!/usr/bin/env node
// 화자 보정 아티팩트 생성기 — 인기 보이스에게 보정 대본을 읽혀 same/diff 코사인
// 분포와 EER·T_op를 재서 data/calibration/speaker-calibration.<언어>.json에 쓴다.
// 런은 `config.calibration.artifact`로 이 파일을 로드한다.
// 설계: voice-lab/docs/emotion/calibration.md §9 · 형식: docs/JSON-FORMATS.md
//
// 사용:
//   node voice-lab/tools/build-speaker-calibration.mjs --dry-run
//   node voice-lab/tools/build-speaker-calibration.mjs [--config=<pipeline config>]
//     [--language=ja] [--voices=16] [--lines-per-emotion=2] [--diff-pairs=3000]
//     [--out=voice-lab/data/calibration/speaker-calibration.<language>.json]

import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { ensureDirectory, loadRepoEnv, parseFlags, pathExists, requestAudio, writeJson } from "#shared";
import { EMOTION_IDS, annotate } from "../lib/emotion-map.mjs";
import { prepareForEmbedding, safeFileId } from "../lib/ffmpeg-client.mjs";
import { embedClips, calibrateThreshold } from "../lib/embedding-client.mjs";
import { buildTtsRequest, loadPipelineConfig } from "../lib/pipeline-config.mjs";
import {
  CALIBRATION_ARTIFACT_VERSION, CALIBRATION_EMBEDDING_MODEL, buildCalibrationPairs,
} from "../lib/speaker-calibration.mjs";
import { operationalThreshold } from "../lib/threshold.mjs";
import { searchTrainedVoices } from "../generation/fish-api.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const LAB_ROOT = resolve(HERE, "..");
const REPO_ROOT = resolve(LAB_ROOT, "..");

loadRepoEnv(REPO_ROOT);
const args = parseFlags(process.argv.slice(2));

const configPath = resolve(REPO_ROOT, String(
  args.config ?? "voice-lab/generation/config/pipeline-config.1ai.json",
));

async function main() {
  const config = await loadPipelineConfig(configPath);
  const cal = config.calibration;

  const language = String(args.language ?? cal.language);
  const voiceCount = Number(args.voices ?? 16);
  const linesPerEmotion = Number(args.lines_per_emotion ?? cal.lines_per_emotion);
  const diffPairCount = Number(args.diff_pairs ?? 3000);
  const seed = Number(args.seed ?? cal.seed);
  if (!Number.isInteger(voiceCount) || voiceCount < 2 || voiceCount > 50) {
    throw new Error(`--voices 값이 잘못되었습니다: ${args.voices} (2~50)`);
  }

  const scriptRelative = `assets/calibration-script-${language}.json`;
  const scriptPath = join(LAB_ROOT, scriptRelative);
  if (!(await pathExists(scriptPath))) {
    throw new Error(`보정 대본이 없습니다: ${scriptPath} — ${language} 세트를 만들려면 대본부터 준비해야 합니다.`);
  }
  const script = JSON.parse(await readFile(scriptPath, "utf8"));
  const lines = [];
  for (const emotionId of EMOTION_IDS) {
    const pool = script.lines.filter((line) => line.emotion === emotionId);
    if (pool.length < linesPerEmotion) {
      throw new Error(`보정 대본에 ${emotionId} 줄이 부족합니다 (${pool.length} < ${linesPerEmotion})`);
    }
    lines.push(...pool.slice(0, linesPerEmotion));
  }

  const workRoot = join(LAB_ROOT, "runs", `speaker-calibration-${language}`);
  const outPath = resolve(REPO_ROOT, String(
    args.out ?? `voice-lab/data/calibration/speaker-calibration.${language}.json`,
  ));
  const plannedTts = voiceCount * lines.length;
  const samePairsPerVoice = (lines.length * (lines.length - 1)) / 2;

  if (args.dry_run) {
    console.log(JSON.stringify({
      tool: "build-speaker-calibration",
      config: configPath,
      language,
      sort_by: cal.sort_by,
      voices: voiceCount,
      lines: lines.length,
      planned_fish_tts: plannedTts,
      planned_voice_searches: 1,
      same_pairs_estimate: voiceCount * samePairsPerVoice,
      diff_pairs: diffPairCount,
      seed,
      embedding: CALIBRATION_EMBEDDING_MODEL,
      writes: [workRoot, outPath],
      note: "TTS는 free 티어($0)지만 레이트리밋 시간이 든다. 파일 존재 시 클립 단위로 건너뛴다(멱등).",
    }, null, 2));
    return;
  }

  const apiKey = process.env.FISH_AUDIO_API_KEY;
  if (!apiKey) throw new Error(".env에 FISH_AUDIO_API_KEY가 필요합니다.");

  // 1) 보이스 수집 — 목록은 아티팩트 meta에 그대로 저장된다.
  console.log(`인기 보이스 검색: language=${language}, sort_by=${cal.sort_by}, ${voiceCount}명`);
  const voices = await searchTrainedVoices({
    apiKey, language, sortBy: cal.sort_by, limit: voiceCount,
  });
  for (const [index, voice] of voices.entries()) {
    console.log(`  [${index}] ${voice.title} (tasks=${voice.task_count})`);
  }

  // 2) 보이스 × 줄 TTS. 클립 파일이 이미 있으면 건너뛴다.
  const audioDir = await ensureDirectory(join(workRoot, "audio"));
  const clips = [];
  let ttsCalls = 0;
  for (let v = 0; v < voices.length; v += 1) {
    for (let l = 0; l < lines.length; l += 1) {
      const line = lines[l];
      const id = safeFileId(`v${v}-${line.emotion}-${l}`);
      const outputPath = join(audioDir, `${id}.mp3`);
      clips.push({ id, voiceIndex: v, emotion: line.emotion, source: outputPath });
      if (await pathExists(outputPath)) continue;
      ttsCalls += 1;
      console.log(`TTS ${clips.length}/${voices.length * lines.length}: ${id}`);
      await requestAudio({
        endpoint: config.fish.tts_endpoint, apiKey, model: config.fish.model,
        request: buildTtsRequest(config, {
          text: annotate(line.text, line.cues ?? []),
          referenceId: voices[v].reference_id,
        }),
        outputPath,
      });
    }
  }
  console.log(`TTS 완료 — 새 호출 ${ttsCalls}회, 캐시 ${clips.length - ttsCalls}개`);

  // 3) 전처리 + 임베딩
  const { prepared, skipped } = await prepareForEmbedding(
    clips, join(workRoot, "wav"), { minSeconds: config.embedding.min_clip_seconds_embed },
  );
  if (skipped.length) console.log(`짧아서 제외된 클립 ${skipped.length}개`);
  const { path: embPath } = await embedClips(prepared, workRoot, "calibration");
  const preparedIds = new Set(prepared.map((clip) => clip.id));

  // 4) 쌍 구성 → EER 보정 → 운용 임계값 (Stage 1과 같은 절차)
  const { pairs, sameCount, diffCount } = buildCalibrationPairs({
    clips, preparedIds, seed, diffPairCount,
  });
  console.log(`쌍 구성: same ${sameCount}개, diff ${diffCount}개`);
  const calibration = await calibrateThreshold(embPath, pairs, workRoot);
  const tOp = operationalThreshold(calibration, { margin: cal.margin, sigmaMult: cal.sigma_mult });

  // 5) 아티팩트 저장. 필드 형식: docs/JSON-FORMATS.md §화자 보정 아티팩트
  const artifact = {
    version: CALIBRATION_ARTIFACT_VERSION,
    generated_at: new Date().toISOString(),
    t_op: tOp,
    eer: calibration.eer,
    auc: calibration.auc,
    threshold_eer: calibration.threshold_eer,
    same: { ...calibration.same, n: sameCount },
    diff: { ...calibration.diff, n: diffCount },
    meta: {
      embedding: CALIBRATION_EMBEDDING_MODEL,
      script: `voice-lab/${scriptRelative}`,
      search: { language, sort_by: cal.sort_by },
      voices,
      params: { margin: cal.margin, sigma_mult: cal.sigma_mult, seed, diff_pair_count: diffPairCount },
    },
    limits: [
      "보정 도메인은 인기 보이스의 " + language.toUpperCase() + " 발화다 — 운용(KO) 격차는 런타임 재앵커링이 처리한다.",
      "diff 분포의 순도는 보이스 선별에 달려 있다 — 비슷한 톤이 몰리면 T_op가 과하게 오른다.",
      "재생성 트리거는 임베딩 모델·문장 세트 교체뿐이다. 보이스 인기 순위의 자연 변동은 트리거가 아니다.",
    ],
  };
  await ensureDirectory(dirname(outPath));
  await writeJson(outPath, artifact);
  console.log(`\n보정 아티팩트 → ${outPath}`);
  console.log(`  T_op=${tOp.toFixed(4)} EER=${calibration.eer.toFixed(4)} AUC=${calibration.auc.toFixed(4)} `
    + `threshold_eer=${calibration.threshold_eer.toFixed(4)}`);
  console.log("런에서 쓰려면 config.calibration.artifact에 이 경로(voice-lab 기준 상대)를 넣으세요:");
  console.log(`  "artifact": "data/calibration/speaker-calibration.${language}.json"`);
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
