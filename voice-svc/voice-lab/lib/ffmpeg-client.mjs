// ffmpeg 기반 오디오 전처리. Node에서 입력을 16kHz mono WAV로 정규화하고 Python
// 임베딩 프로세스에는 WAV 경로를 전달한다.

import { execFile } from "node:child_process";
import { writeFile } from "node:fs/promises";
import { basename, dirname, join } from "node:path";
import { promisify } from "node:util";

import { ensureDirectory, probeAudio } from "#shared";
import { LINE_GAP_SECONDS } from "#shared/audio";

const execFileAsync = promisify(execFile);

// 줄 사이에 gapSeconds만큼 무음을 끼워 넣는 ffmpeg concat 인자를 만든다.
export function buildConcatArgs(audioPaths, outputPath, gapSeconds = LINE_GAP_SECONDS) {
  if (!Array.isArray(audioPaths) || audioPaths.length === 0) throw new Error("결합할 오디오 파일이 없습니다.");
  const args = ["-hide_banner", "-loglevel", "error", "-y"];
  const labels = [];
  let inputIndex = 0;
  for (let index = 0; index < audioPaths.length; index += 1) {
    args.push("-i", audioPaths[index]);
    labels.push(`[${inputIndex}:a]`);
    inputIndex += 1;
    if (index < audioPaths.length - 1) {
      args.push("-f", "lavfi", "-t", String(gapSeconds), "-i", "anullsrc=r=44100:cl=mono");
      labels.push(`[${inputIndex}:a]`);
      inputIndex += 1;
    }
  }
  args.push(
    "-filter_complex", `${labels.join("")}concat=n=${labels.length}:v=0:a=1[out]`,
    "-map", "[out]", "-ar", "44100", "-ac", "1", "-b:a", "128k", outputPath,
  );
  return args;
}

export async function concatSegments(audioPaths, outputPath) {
  await execFileAsync("ffmpeg", buildConcatArgs(audioPaths, outputPath), {
    windowsHide: true,
    maxBuffer: 20 * 1024 * 1024,
  });
  return outputPath;
}

export async function toWav16kMono(inputPath, outputPath) {
  await ensureDirectory(dirname(outputPath));
  await execFileAsync(
    "ffmpeg",
    ["-hide_banner", "-loglevel", "error", "-y", "-i", inputPath,
      "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", outputPath],
    { windowsHide: true },
  );
  return outputPath;
}

export async function saveBase64Audio(base64, outputPath) {
  await ensureDirectory(dirname(outputPath));
  const buffer = Buffer.from(base64, "base64");
  if (buffer.length === 0) throw new Error("base64 오디오가 비어 있습니다.");
  await writeFile(outputPath, buffer);
  return { path: outputPath, bytes: buffer.length };
}

export async function durationSeconds(path) {
  const probe = await probeAudio(path);
  if (!probe?.available) return null;
  const value = Number(probe.duration_seconds);
  return Number.isFinite(value) ? value : null;
}

// 클립들을 16kHz mono wav로 변환하고 minSeconds 미만을 제외한다.
// 반환: { prepared: [{id, source, wav, duration_s}], skipped: [{id, reason}] }
export async function prepareForEmbedding(clips, wavDir, { minSeconds = 1.5 } = {}) {
  await ensureDirectory(wavDir);
  const prepared = [];
  const skipped = [];
  for (const clip of clips) {
    const wavPath = join(wavDir, `${clip.id}.wav`);
    await toWav16kMono(clip.source, wavPath);
    const duration = await durationSeconds(wavPath);
    if (duration !== null && duration < minSeconds) {
      skipped.push({ id: clip.id, reason: `too_short (${duration.toFixed(2)}s < ${minSeconds}s)` });
      continue;
    }
    prepared.push({ id: clip.id, source: clip.source, wav: wavPath, duration_s: duration });
  }
  return { prepared, skipped };
}

// 공개 모델 필수 커버 이미지 생성 (단색 배경 + 라벨 텍스트, 512x512 PNG)
export async function makeCoverImage({ text, color, outputPath }) {
  await ensureDirectory(dirname(outputPath));
  const fontPath = "C\\:/Windows/Fonts/malgunbd.ttf";
  const drawtext = `drawtext=fontfile='${fontPath}':text='${text}':fontsize=140:fontcolor=white:x=(w-text_w)/2:y=(h-text_h)/2`;
  await execFileAsync(
    "ffmpeg",
    ["-hide_banner", "-loglevel", "error", "-y",
      "-f", "lavfi", "-i", `color=c=${color}:s=512x512:d=1`,
      "-vf", drawtext, "-frames:v", "1", outputPath],
    { windowsHide: true },
  );
  return outputPath;
}

export function safeFileId(value) {
  return String(value).replaceAll(/[^A-Za-z0-9_-]/g, "_").slice(0, 80) || "clip";
}

export { basename };
