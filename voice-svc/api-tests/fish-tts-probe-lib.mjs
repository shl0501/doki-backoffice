// fish-tts-probe.mjs 전용의 테스트 가능한 순수 코어.

import { access, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

import { probeAudio, roundMs, sha256, writeJson } from "./lib/fish-tts-lib.mjs";

export const COMMANDS = new Set([
  "single",
  "stream-sse",
  "stream-ws",
]);

export function parseCli(argv) {
  const args = {};
  let command = "single";
  let index = 0;

  if (argv[0] && !argv[0].startsWith("--")) {
    if (!COMMANDS.has(argv[0])) {
      throw new Error(`알 수 없는 명령입니다: ${argv[0]}`);
    }
    command = argv[0];
    index = 1;
  }

  for (; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--") {
      continue;
    }
    if (arg === "--help" || arg === "-h") {
      args.help = true;
      continue;
    }
    if (arg === "--dry-run") {
      args["dry-run"] = true;
      continue;
    }
    if (!arg.startsWith("--")) {
      throw new Error(`알 수 없는 인자입니다: ${arg}`);
    }

    const equalsIndex = arg.indexOf("=");
    if (equalsIndex !== -1) {
      const key = arg.slice(2, equalsIndex);
      const value = arg.slice(equalsIndex + 1);
      if (!key || !value) throw new Error(`${arg} 형식을 확인해 주세요.`);
      args[key] = value;
      continue;
    }

    const key = arg.slice(2);
    const value = argv[index + 1];
    if (!value || value.startsWith("--")) {
      throw new Error(`${arg} 값을 입력해 주세요.`);
    }
    args[key] = value;
    index += 1;
  }

  return { command, args };
}

export function validateConfig(config) {
  if (!config || typeof config !== "object") {
    throw new Error("테스트 설정은 JSON 객체여야 합니다.");
  }
  if (!config.model || typeof config.model !== "string") {
    throw new Error("config.model이 필요합니다.");
  }
  if (!config.defaults || typeof config.defaults !== "object") {
    throw new Error("config.defaults가 필요합니다.");
  }

  const defaults = config.defaults;
  validateRange(defaults.temperature, 0, 1, "defaults.temperature");
  validateTopP(defaults.top_p, "defaults.top_p");
  validateRange(defaults.chunk_length, 100, 300, "defaults.chunk_length");
  if (!["mp3", "opus", "wav", "pcm"].includes(defaults.format)) {
    throw new Error("defaults.format은 mp3, opus, wav, pcm 중 하나여야 합니다.");
  }
  if (!["normal", "balanced", "low"].includes(defaults.latency)) {
    throw new Error("defaults.latency는 normal, balanced, low 중 하나여야 합니다.");
  }
  validateRange(defaults.prosody?.speed, 0.5, 2, "defaults.prosody.speed");
  validateRange(defaults.prosody?.volume, -20, 20, "defaults.prosody.volume");

  const streaming = config.streaming;
  if (!streaming?.sse || !streaming?.websocket) {
    throw new Error("streaming.sse와 streaming.websocket 설정이 필요합니다.");
  }
  for (const [name, settings] of Object.entries(streaming)) {
    if (!["mp3", "opus", "wav", "pcm"].includes(settings.format)) {
      throw new Error(`streaming.${name}.format이 올바르지 않습니다.`);
    }
    if (!["normal", "balanced", "low"].includes(settings.latency)) {
      throw new Error(`streaming.${name}.latency가 올바르지 않습니다.`);
    }
    validateRange(settings.chunk_length, 100, 300, `streaming.${name}.chunk_length`);
  }
  validateRange(streaming.websocket.words_per_chunk, 1, 50, "streaming.websocket.words_per_chunk");
  validateRange(streaming.websocket.chunk_delay_ms, 0, 10_000, "streaming.websocket.chunk_delay_ms");
  return config;
}

function validateRange(value, min, max, name) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < min || value > max) {
    throw new Error(`${name}은(는) ${min}~${max} 범위의 숫자여야 합니다.`);
  }
}

function validateTopP(value, name) {
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0 || value > 1) {
    throw new Error(`${name}은(는) 0보다 크고 1 이하여야 합니다.`);
  }
}

export function extensionFor(format) {
  return format === "pcm" ? "pcm" : format;
}

export async function getNextNumberedOutput(prefix, extension) {
  for (let number = 1; ; number += 1) {
    const candidate = resolve(`${prefix}-${String(number).padStart(3, "0")}.${extension}`);
    try {
      await access(candidate);
    } catch (error) {
      if (error?.code === "ENOENT") return candidate;
      throw error;
    }
  }
}

export function createSseParser(onEvent) {
  const decoder = new TextDecoder();
  let buffer = "";

  function dispatch(rawEvent) {
    const data = [];
    let event = "message";
    for (const line of rawEvent.split(/\r?\n/)) {
      if (!line || line.startsWith(":")) continue;
      const separator = line.indexOf(":");
      const field = separator === -1 ? line : line.slice(0, separator);
      let value = separator === -1 ? "" : line.slice(separator + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "data") data.push(value);
      if (field === "event") event = value;
    }
    if (data.length > 0) onEvent({ event, data: data.join("\n") });
  }

  function drain(final = false) {
    while (true) {
      const match = buffer.match(/\r?\n\r?\n/);
      if (!match || match.index === undefined) break;
      const raw = buffer.slice(0, match.index);
      buffer = buffer.slice(match.index + match[0].length);
      dispatch(raw);
    }
    if (final && buffer.trim()) {
      dispatch(buffer);
      buffer = "";
    }
  }

  return {
    feed(chunk) {
      buffer += decoder.decode(chunk, { stream: true });
      drain(false);
    },
    end() {
      buffer += decoder.decode();
      drain(true);
    },
  };
}

export function buildTimeline(alignmentEntries) {
  const chunks = [...alignmentEntries]
    .map(([chunkSeq, value]) => ({ chunk_seq: Number(chunkSeq), ...value }))
    .sort((a, b) => a.chunk_seq - b.chunk_seq);
  const segments = [];
  const warnings = [];

  for (const chunk of chunks) {
    const offset = Number(chunk.chunk_audio_offset_sec || 0);
    let previousEnd = -Infinity;
    for (const segment of chunk.alignment?.segments || []) {
      const start = Number(segment.start);
      const end = Number(segment.end);
      if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) {
        warnings.push(`chunk ${chunk.chunk_seq}: 잘못된 구간 ${JSON.stringify(segment)}`);
        continue;
      }
      if (start < previousEnd) warnings.push(`chunk ${chunk.chunk_seq}: 구간 시간이 역행합니다.`);
      previousEnd = end;
      segments.push({
        chunk_seq: chunk.chunk_seq,
        text: segment.text,
        start: start + offset,
        end: end + offset,
      });
    }
  }
  return { chunks, segments, warnings };
}

export async function requestTimestampStream({ endpoint, apiKey, model, request, outputPath, timelinePath, timeoutMs = 120_000 }) {
  const startedAt = new Date().toISOString();
  const start = performance.now();
  const response = await fetch(endpoint, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      model,
    },
    body: JSON.stringify(request),
    signal: AbortSignal.timeout(timeoutMs),
  });
  const headersMs = roundMs(performance.now() - start);
  if (!response.ok) {
    const body = await response.text();
    const error = new Error(`Fish Audio SSE 오류 (${response.status} ${response.statusText})\n${body}`);
    error.status = response.status;
    throw error;
  }
  if (!response.body) throw new Error("Fish Audio SSE 응답 본문이 없습니다.");

  const audioChunks = [];
  const alignments = new Map();
  let eventCount = 0;
  let firstAudioMs = null;
  const parser = createSseParser(({ data }) => {
    if (!data || data === "[DONE]") return;
    const payload = JSON.parse(data);
    eventCount += 1;
    if (payload.audio_base64) {
      const audio = Buffer.from(payload.audio_base64, "base64");
      if (audio.length > 0) {
        if (firstAudioMs === null) firstAudioMs = roundMs(performance.now() - start);
        audioChunks.push(audio);
      }
    }
    if (payload.alignment && Number.isInteger(payload.chunk_seq)) {
      alignments.set(payload.chunk_seq, {
        content: payload.content,
        chunk_audio_offset_sec: payload.chunk_audio_offset_sec,
        alignment: payload.alignment,
      });
    }
  });

  const reader = response.body.getReader();
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    parser.feed(value);
  }
  parser.end();

  const audio = Buffer.concat(audioChunks);
  if (audio.length === 0) throw new Error("SSE 스트림에서 오디오 청크를 받지 못했습니다.");
  const timeline = buildTimeline(alignments.entries());
  await writeFile(outputPath, audio);
  await writeJson(timelinePath, timeline);

  return {
    status: "passed",
    started_at: startedAt,
    output: outputPath,
    timeline: timelinePath,
    request,
    bytes: audio.length,
    sha256: sha256(audio),
    content_type: response.headers.get("content-type"),
    headers_ms: headersMs,
    first_audio_ms: firstAudioMs,
    total_ms: roundMs(performance.now() - start),
    chunk_count: audioChunks.length,
    event_count: eventCount,
    alignment_chunk_count: alignments.size,
    alignment_segment_count: timeline.segments.length,
    timeline_warnings: timeline.warnings,
    probe: await probeAudio(outputPath),
  };
}

export function splitTextChunks(text, wordsPerChunk = 7) {
  const tokens = text.match(/\S+\s*/g) || [];
  const chunks = [];
  for (let index = 0; index < tokens.length; index += wordsPerChunk) {
    chunks.push(tokens.slice(index, index + wordsPerChunk).join(""));
  }
  return chunks.length > 0 ? chunks : [text];
}

export async function writeMarkdown(path, report) {
  const lines = [
    "# Fish Audio TTS 테스트 결과",
    "",
    `- 실행 시각: ${report.started_at}`,
    `- 모델: ${report.model}`,
    `- 명령: ${report.command}`,
    `- 전체 상태: ${report.status}`,
    "",
    "| 테스트 | 상태 | 호출 수 | 비고 |",
    "|---|---:|---:|---|",
  ];
  for (const suite of report.suites) {
    lines.push(`| ${suite.id} | ${suite.status} | ${suite.call_count ?? 0} | ${String(suite.note || "").replaceAll("|", "\\|")} |`);
  }
  lines.push("", "자세한 요청 설정과 측정값은 `summary.json`을 확인하세요.", "");
  await writeFile(path, lines.join("\n"), "utf8");
}
