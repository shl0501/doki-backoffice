// speaker_embed.py 호출 규약. 결과는 파일로만 주고받는다 (stdout은 로그 전용).

import { execFile } from "node:child_process";
import { access, readFile, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

import { ensureDirectory } from "#shared";

const execFileAsync = promisify(execFile);
const PY_DIR = join(dirname(fileURLToPath(import.meta.url)), "..", "py");
// venv 위치. VOICE_PIPELINE_VENV로 덮지 않으면 voice-lab/py/.venv를 쓴다.
const VENV_DIR = process.env.VOICE_PIPELINE_VENV || join(PY_DIR, ".venv");
const VENV_PYTHON = join(VENV_DIR, "Scripts", "python.exe");
const SCRIPT = join(PY_DIR, "speaker_embed.py");

export async function assertVenvReady() {
  try {
    await access(VENV_PYTHON);
  } catch {
    throw new Error(
      `Python venv가 없습니다: ${VENV_PYTHON}\n` +
      "먼저 실행하세요: powershell -File voice-lab/py/setup-venv.ps1",
    );
  }
  return VENV_PYTHON;
}

async function runTool(mode, flags, { timeoutMs, script = SCRIPT }) {
  await assertVenvReady();
  const args = [script, mode];
  for (const [key, value] of Object.entries(flags)) {
    if (value !== undefined && value !== null) args.push(`--${key}`, String(value));
  }
  await execFileAsync(VENV_PYTHON, args, {
    windowsHide: true,
    timeout: timeoutMs,
    maxBuffer: 16 * 1024 * 1024,
    env: { ...process.env, PYTHONUTF8: "1", HF_HOME: join(PY_DIR, ".cache") },
  });
}

function timeoutForFiles(count) {
  return 120_000 + 2_000 * count;
}

// Python CLI와 주고받는 jsonl 쓰기 — 한 줄에 객체 하나, 끝에 개행 하나.
export async function writeJsonl(path, rows) {
  await ensureDirectory(dirname(path));
  await writeFile(path, rows.map((row) => JSON.stringify(row)).join("\n") + "\n");
}

async function readJson(path) {
  return JSON.parse(await readFile(path, "utf8"));
}

export async function readJsonl(path) {
  const text = await readFile(path, "utf8");
  return text.split("\n").filter(Boolean).map((line) => JSON.parse(line));
}

// clips: [{id, wav}] → embeddings jsonl 경로와 파싱 결과를 반환
export async function embedClips(clips, workDir, name = "clips") {
  const inPath = join(workDir, `${name}.wavs.jsonl`);
  const outPath = join(workDir, `${name}.emb.jsonl`);
  await writeJsonl(inPath, clips.map(({ id, wav }) => ({ id, wav })));
  await runTool("embed", { in: inPath, out: outPath }, { timeoutMs: timeoutForFiles(clips.length) });
  return { path: outPath, rows: await readJsonl(outPath) };
}

export async function buildCentroid(embJsonlPath, outPath) {
  await runTool("centroid", { in: embJsonlPath, out: outPath }, { timeoutMs: 120_000 });
  return readJson(outPath);
}

export async function scoreAgainstProfile(embJsonlPath, profilePath, outPath) {
  await runTool("score", { in: embJsonlPath, profile: profilePath, out: outPath }, { timeoutMs: 120_000 });
  return readJson(outPath);
}

// pairs: [{a, b, label:'same'|'diff'}]
export async function calibrateThreshold(embJsonlPath, pairs, workDir) {
  const pairsPath = join(workDir, "calibration-pairs.json");
  const outPath = join(workDir, "calibration.json");
  await ensureDirectory(workDir);
  await writeFile(pairsPath, JSON.stringify({ pairs }, null, 2));
  await runTool("calibrate", { in: embJsonlPath, pairs: pairsPath, out: outPath }, { timeoutMs: 300_000 });
  return readJson(outPath);
}

// ── 감정 표현 (emotion_embed.py) ────────────────────────────────────────────
//
// 화자용과 같은 embed/centroid/score 계약을 쓰므로 아래 함수들은 스크립트 경로와
// 타임아웃만 바꿔 runTool을 부른다.
// 모델 선택: voice-lab/docs/emotion/audio-probe.md 부록 B

const EMOTION_SCRIPT = join(PY_DIR, "emotion_embed.py");

export async function emotionEmbedClips(clips, workDir, name = "clips") {
  const inPath = join(workDir, `${name}.wavs.jsonl`);
  const outPath = join(workDir, `${name}.emotion-emb.jsonl`);
  await writeJsonl(inPath, clips.map(({ id, wav }) => ({ id, wav })));
  await runTool("embed", { in: inPath, out: outPath }, {
    timeoutMs: 300_000 + 6_000 * clips.length, script: EMOTION_SCRIPT,
  });
  return { path: outPath, rows: await readJsonl(outPath) };
}

export async function buildEmotionCentroid(embJsonlPath, outPath) {
  await runTool("centroid", { in: embJsonlPath, out: outPath }, { timeoutMs: 300_000, script: EMOTION_SCRIPT });
  return readJson(outPath);
}
