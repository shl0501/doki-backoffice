// 완성 모델의 문미 억양 스트레스 검사.
// 감정별 12문장 × reps의 판정 가능 어미를 생성하고 성공률 0.99를 요구한다.
// finalize와 CLI가 `runs/stress-<세트>-<축>-v<버전>/` 캐시를 공유한다.

import { join } from "node:path";

import { ensureDirectory, requestAudio, writeJson, pathExists, loadJson } from "#shared";
import { annotate } from "./emotion-map.mjs";
import { toWav16kMono } from "./ffmpeg-client.mjs";
import { buildTtsRequest } from "./pipeline-config.mjs";
import { PIPELINE_ROOT } from "./paths.mjs";
import { expectationForText, judgeContour, measureContours } from "./prosody-client.mjs";
import { setNameFor } from "./registry.mjs";

const PASS_RATE = 0.99;

// onTts는 Fish 호출마다 불리며 파이프라인이 런 예산을 차감하는 데 사용한다.
export async function stressTestEmotion({ config, registry, emotion, model, reps, apiKey, onTts }) {
  const script = await loadJson(join(PIPELINE_ROOT, "assets", "prosody-stress-script-ko.json"));
  const lines = script.lines[emotion.id];
  if (!lines?.length) throw new Error(`스트레스 대본에 ${emotion.id} 줄이 없습니다.`);
  const primaryCues = emotion.cue_ladder[0];

  const workDir = await ensureDirectory(join(PIPELINE_ROOT, "runs", `stress-${setNameFor(config)}-${emotion.id}-v${model.version}`));

  // 1) 생성 (idempotent)
  const clips = [];
  let generated = 0;
  for (let lineIndex = 0; lineIndex < lines.length; lineIndex += 1) {
    for (let rep = 0; rep < reps; rep += 1) {
      const id = `l${String(lineIndex).padStart(2, "0")}-r${String(rep).padStart(2, "0")}`;
      const mp3 = join(workDir, "mp3", `${id}.mp3`);
      clips.push({ id, mp3, text: lines[lineIndex] });
      if (await pathExists(mp3)) continue;
      await ensureDirectory(join(workDir, "mp3"));
      onTts?.();
      await requestAudio({
        endpoint: config.fish.tts_endpoint, apiKey, model: config.fish.model,
        request: buildTtsRequest(config, {
          text: annotate(lines[lineIndex], primaryCues),
          referenceId: model.reference_id,
        }),
        outputPath: mp3,
      });
      generated += 1;
      if (generated % 20 === 0) console.log(`  [${emotion.id}] 생성 ${generated}...`);
    }
  }

  // 2) wav 변환 + F0 판정
  const wavClips = [];
  for (const clip of clips) {
    const wav = join(workDir, "wav", `${clip.id}.wav`);
    if (!(await pathExists(wav))) await toWav16kMono(clip.mp3, wav);
    wavClips.push({ id: clip.id, wav });
  }
  const contours = await measureContours(wavClips, join(workDir, "prosody"), "stress");

  let measured = 0;
  let violations = 0;
  let soft = 0;
  const violationList = [];
  for (const clip of clips) {
    const contour = contours.get(clip.id);
    if (!contour?.ok) continue;
    const expect = expectationForText(clip.text);
    const verdict = judgeContour(expect, contour.contour, contour.final_delta_st);
    measured += 1;
    if (verdict === "violation") {
      violations += 1;
      violationList.push({ id: clip.id, text: clip.text, delta_st: contour.final_delta_st });
    } else if (verdict === "soft") {
      soft += 1;
    }
  }
  const rate = measured > 0 ? 1 - violations / measured : 0;
  const passed = measured >= clips.length * 0.9 && rate >= PASS_RATE;

  const result = {
    emotion: emotion.id, version: model.version, reference_id: model.reference_id,
    total: clips.length, generated_new: generated, measured, violations, soft,
    success_rate: Number(rate.toFixed(4)), passed, violation_list: violationList,
    work_dir: workDir,
  };
  await writeJson(join(workDir, "stress-report.json"), result);
  console.log(`[${emotion.id} v${model.version}] ${measured}판정 / 위반 ${violations} / soft ${soft} → 성공률 ${(rate * 100).toFixed(1)}% ${passed ? "PASS" : "FAIL"}`);

  // 레지스트리 갱신
  const entry = (registry.emotions[emotion.id] ?? []).find((item) => item.reference_id === model.reference_id);
  if (entry) {
    entry.stress = {
      n: clips.length, measured, violations, soft,
      success_rate: result.success_rate, passed,
      updated_at: new Date().toISOString(),
    };
  }
  return result;
}
