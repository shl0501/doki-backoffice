import { createHash } from "node:crypto";
import { access, mkdir, readFile, writeFile } from "node:fs/promises";
import { execFile } from "node:child_process";
import { extname, join, resolve } from "node:path";
import { loadEnvFile } from "node:process";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);

/**
 * 저장소 루트의 환경 파일을 읽는다. 읽은 파일 이름 배열을 돌려준다.
 *
 *   APP_ENV 없음  → .env
 *   APP_ENV=<이름> → .env.<이름> → .env 순
 *
 * 먼저 읽은 파일의 값이 이긴다(loadEnvFile은 이미 있는 값을 덮지 않는다).
 * 오버레이 규칙: api-tests/README.md §3.2
 */
export function loadRepoEnv(repoRoot) {
  const profile = process.env.APP_ENV;
  const files = profile ? [`.env.${profile}`, ".env"] : [".env"];
  const loaded = [];
  for (const name of files) {
    try {
      loadEnvFile(join(repoRoot, name));
      loaded.push(name);
    } catch (error) {
      if (error?.code !== "ENOENT") throw error;
    }
  }
  // APP_ENV를 지정했는데 그 파일이 없으면 경고만 내고 .env로 계속한다.
  if (profile && !loaded.includes(`.env.${profile}`)) {
    console.warn(`⚠ APP_ENV=${profile} 인데 .env.${profile} 파일이 없습니다. .env만 사용합니다.`);
  }
  return loaded;
}

export async function loadJson(path) {
  return JSON.parse(await readFile(resolve(path), "utf8"));
}

/**
 * 도구 CLI의 느슨한 플래그 파싱 — `--dry-run --set=3ai` → `{dry_run: true, set: "3ai"}`.
 * 값의 `=`는 첫 개만 가르고, 모르는 플래그도 검증 없이 그대로 담는다.
 */
export function parseFlags(argv) {
  return Object.fromEntries(argv.map((arg) => {
    const [key, value] = arg.replace(/^--/, "").split("=");
    return [key.replaceAll("-", "_"), value ?? true];
  }));
}

/** 경로 존재 여부. */
export async function pathExists(path) {
  return access(path).then(() => true, () => false);
}

export function formatRunId(date = new Date()) {
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`;
}

export async function ensureDirectory(path) {
  await mkdir(path, { recursive: true });
  return path;
}

export function sha256(data) {
  return createHash("sha256").update(data).digest("hex");
}

export function redactSecrets(value, secrets = []) {
  let text = String(value ?? "");
  for (const secret of secrets) {
    if (secret) text = text.split(secret).join("[REDACTED]");
  }
  return text;
}

export function serializeError(error, secrets = []) {
  return {
    name: error?.name || "Error",
    message: redactSecrets(error?.message || error, secrets),
    status: error?.status,
  };
}

export async function requestAudio({ endpoint, apiKey, model, request, outputPath, timeoutMs = 120_000 }) {
  const startedAt = new Date().toISOString();
  const start = performance.now();
  const response = await fetch(endpoint, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
      model,
    },
    body: JSON.stringify(request),
    signal: AbortSignal.timeout(timeoutMs),
  });
  const headersMs = roundMs(performance.now() - start);

  if (!response.ok) {
    const body = await response.text();
    const error = new Error(`Fish Audio API 오류 (${response.status} ${response.statusText})\n${body}`);
    error.status = response.status;
    throw error;
  }
  if (!response.body) throw new Error("Fish Audio 응답 본문이 없습니다.");

  const reader = response.body.getReader();
  const chunks = [];
  let firstAudioMs = null;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    if (!value?.byteLength) continue;
    if (firstAudioMs === null) firstAudioMs = roundMs(performance.now() - start);
    chunks.push(Buffer.from(value));
  }

  const audio = Buffer.concat(chunks);
  if (audio.length === 0) throw new Error("Fish Audio가 빈 오디오를 반환했습니다.");
  await writeFile(outputPath, audio);
  const probe = await probeAudio(outputPath);

  return {
    status: "passed",
    started_at: startedAt,
    output: outputPath,
    request,
    bytes: audio.length,
    sha256: sha256(audio),
    content_type: response.headers.get("content-type"),
    headers_ms: headersMs,
    first_audio_ms: firstAudioMs,
    total_ms: roundMs(performance.now() - start),
    chunk_count: chunks.length,
    probe,
  };
}

function rounded(value) {
  return Number(value.toFixed(6));
}

export async function probeAudio(path) {
  if (extname(path).toLowerCase() === ".pcm") {
    return { available: false, reason: "raw PCM은 별도 포맷 정보 없이 probe하지 않습니다." };
  }
  try {
    const { stdout } = await execFileAsync("ffprobe", [
      "-v", "error",
      "-show_entries", "format=duration,bit_rate:stream=codec_name,sample_rate,channels,bit_rate",
      "-of", "json",
      path,
    ], { encoding: "utf8", windowsHide: true, maxBuffer: 10 * 1024 * 1024 });
    const metadata = JSON.parse(stdout);
    const { stdout: pcm } = await execFileAsync("ffmpeg", [
      "-v", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", "44100", "pipe:1",
    ], { encoding: "buffer", windowsHide: true, maxBuffer: 100 * 1024 * 1024 });
    let meanVolumeDb = null;
    try {
      const { stderr } = await execFileAsync("ffmpeg", [
        "-hide_banner", "-i", path, "-af", "volumedetect", "-f", "null", "-",
      ], { encoding: "utf8", windowsHide: true, maxBuffer: 10 * 1024 * 1024 });
      const match = stderr.match(/mean_volume:\s*(-?[\d.]+) dB/);
      if (match) meanVolumeDb = Number(match[1]);
    } catch {
      // 볼륨 측정만 실패하면 mean_volume_db를 null로 두고 나머지를 돌려준다.
    }
    return {
      available: true,
      duration_seconds: Number(metadata.format?.duration),
      format_bit_rate: numberOrNull(metadata.format?.bit_rate),
      streams: (metadata.streams || []).map((stream) => ({
        codec: stream.codec_name,
        sample_rate: numberOrNull(stream.sample_rate),
        channels: numberOrNull(stream.channels),
        bit_rate: numberOrNull(stream.bit_rate),
      })),
      pcm_sha256: sha256(pcm),
      mean_volume_db: meanVolumeDb,
    };
  } catch (error) {
    return { available: false, reason: error?.code === "ENOENT" ? "FFmpeg/FFprobe를 찾지 못했습니다." : error.message };
  }
}

function numberOrNull(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

export async function writeJson(path, value) {
  await writeFile(path, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

/** 밀리초를 소수점 두 자리로 반올림한다. */
export function roundMs(value) {
  return Number(value.toFixed(2));
}
