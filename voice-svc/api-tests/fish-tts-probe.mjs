#!/usr/bin/env node

import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, join, parse, resolve } from "node:path";
import { loadEnvFile } from "node:process";
import { fileURLToPath } from "node:url";
import { ensureDirectory, formatRunId, loadJson, probeAudio, requestAudio, roundMs, serializeError, sha256, writeJson } from "./lib/fish-tts-lib.mjs";
import { extensionFor, getNextNumberedOutput, parseCli, requestTimestampStream, splitTextChunks, validateConfig, writeMarkdown } from "./fish-tts-probe-lib.mjs";

const TTS_ENDPOINT = "https://api.fish.audio/v1/tts";
const SSE_ENDPOINT = "https://api.fish.audio/v1/tts/stream/with-timestamp";
const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
const TOOL_ROOT = resolve(SCRIPT_DIR, "..");
const DEFAULT_CONFIG = join(SCRIPT_DIR, "fish-tts-tests.json");
const DEFAULT_TEXT_FILE = join(SCRIPT_DIR, "tts-input.txt");

try {
  loadEnvFile(join(TOOL_ROOT, ".env"));
} catch (error) {
  if (error?.code !== "ENOENT") throw error;
}

function printUsage() {
  console.log(`Fish Audio TTS 파라미터 탐침

Usage:
  node fish-tts-probe.mjs [command] [options]

Commands:
  single         단일 TTS 생성 (기본값). 아래 옵션을 바꿔가며 API 특성을 본다
  stream-sse     오디오+타임스탬프 SSE 테스트
  stream-ws      양방향 WebSocket 실시간 TTS 테스트

Common options:
  --reference-id <id>    음성 모델 ID (.env의 FISH_AUDIO_REFERENCE_ID 대체 가능)
  --model <name>         TTS 모델 (.env 또는 설정 파일 기본값 대체)
  --text <text>          직접 입력할 텍스트
  --text-file <path>     UTF-8 입력 파일 (기본값: ./tts-input.txt)
  --config <path>        테스트 설정 JSON (기본값: ./fish-tts-tests.json)
  --output-dir <path>    스트리밍 결과 루트
  --dry-run              API 호출 없이 예정 호출 수만 표시
  --help                 도움말

single 전용 옵션 — 파라미터 탐침은 여기서 한다:
  --output <path>        출력 파일명 (생략하면 fish-tts-output-NNN.ext)
  --repeat <count>       동일 요청 반복 횟수 (기본값: 3)
  --format <format>      mp3, opus, wav, pcm
  --temperature <0..1>  샘플링 온도
  --top-p <0..1>         nucleus sampling 값 (0 제외)
  --speed <0.5..2>       발화 속도
  --volume <-20..20>     음량
  --latency <mode>       normal, balanced, low

Examples:
  node ./fish-tts-probe.mjs --reference-id=MODEL_ID
  node ./fish-tts-probe.mjs --reference-id=MODEL_ID --temperature=0 --top-p=0.01 --repeat=3
  node ./fish-tts-probe.mjs --reference-id=MODEL_ID --speed=0.8 --volume=-5
  node ./fish-tts-probe.mjs stream-sse --reference-id=MODEL_ID
`);
}

function numberArg(args, key, fallback, min, max) {
  if (args[key] === undefined) return fallback;
  const value = Number(args[key]);
  if (!Number.isFinite(value) || value < min || value > max) {
    throw new Error(`--${key} 값은 ${min}~${max} 범위여야 합니다.`);
  }
  return value;
}

function integerArg(args, key, fallback, min, max) {
  if (args[key] === undefined) return fallback;
  const value = Number(args[key]);
  if (!Number.isInteger(value) || value < min || value > max) {
    throw new Error(`--${key} 값은 ${min}~${max} 범위의 정수여야 합니다.`);
  }
  return value;
}

function topPArg(args, fallback) {
  if (args["top-p"] === undefined) return fallback;
  const value = Number(args["top-p"]);
  if (!Number.isFinite(value) || value <= 0 || value > 1) {
    throw new Error("--top-p 값은 0보다 크고 1 이하여야 합니다.");
  }
  return value;
}

function apiRequest(defaults, text, referenceId, overrides = {}) {
  const request = {
    ...defaults,
    ...overrides,
    text,
    reference_id: referenceId,
    prosody: {
      ...(defaults.prosody || {}),
      ...(overrides.prosody || {}),
    },
  };
  delete request.words_per_chunk;
  delete request.chunk_delay_ms;
  if (request.format !== "mp3") delete request.mp3_bitrate;
  if (request.format !== "opus") delete request.opus_bitrate;
  return request;
}

async function loadText(args) {
  if (args.text && args["text-file"]) {
    throw new Error("--text와 --text-file은 동시에 사용할 수 없습니다.");
  }
  if (args.text) return args.text;
  const path = resolve(args["text-file"] || DEFAULT_TEXT_FILE);
  const text = await readFile(path, "utf8");
  if (!text) throw new Error(`텍스트 파일이 비어 있습니다: ${path}`);
  console.log(`Text file: ${path}`);
  return text;
}

async function createRunDirectory(args) {
  if (args["output-dir"]) return ensureDirectory(resolve(args["output-dir"]));
  const root = await ensureDirectory(join(SCRIPT_DIR, "results"));
  const base = formatRunId();
  for (let suffix = 0; ; suffix += 1) {
    const name =
      suffix === 0 ? base : `${base}-${String(suffix + 1).padStart(2, "0")}`;
    const candidate = join(root, name);
    try {
      await mkdir(candidate);
      return candidate;
    } catch (error) {
      if (error?.code !== "EEXIST") throw error;
    }
  }
}

function resultFailure(id, error, request, secrets) {
  return {
    id,
    status: "failed",
    request,
    error: serializeError(error, secrets),
  };
}

async function runSingle(context) {
  const { args, config, apiKey, model, referenceId, text } = context;
  const format = args.format || config.defaults.format;
  if (!["mp3", "opus", "wav", "pcm"].includes(format)) {
    throw new Error("--format은 mp3, opus, wav, pcm 중 하나여야 합니다.");
  }
  const latency = args.latency || config.defaults.latency;
  if (!["normal", "balanced", "low"].includes(latency)) {
    throw new Error("--latency는 normal, balanced, low 중 하나여야 합니다.");
  }
  const request = apiRequest(config.defaults, text, referenceId, {
    format,
    latency,
    temperature: numberArg(
      args,
      "temperature",
      config.defaults.temperature,
      0,
      1,
    ),
    top_p: topPArg(args, config.defaults.top_p),
    prosody: {
      speed: numberArg(args, "speed", config.defaults.prosody.speed, 0.5, 2),
      volume: numberArg(
        args,
        "volume",
        config.defaults.prosody.volume,
        -20,
        20,
      ),
    },
  });
  const repetitions = integerArg(args, "repeat", 3, 1, 100);
  const results = [];
  console.log(`POST ${TTS_ENDPOINT}`);
  console.log("Request:", JSON.stringify(request, null, 2));
  console.log(`반복 호출: ${repetitions}회`);

  for (let repetition = 1; repetition <= repetitions; repetition += 1) {
    const outputPath = args.output
      ? repeatedOutputPath(args.output, repetition, repetitions, format)
      : await getNextNumberedOutput(
          join(SCRIPT_DIR, "outputs", "fish-tts-output"),
          extensionFor(format),
        );
    console.log(`\n[${repetition}/${repetitions}] 생성 중...`);
    const result = await requestAudio({
      endpoint: TTS_ENDPOINT,
      apiKey,
      model,
      request,
      outputPath,
    });
    results.push(result);
    console.log(`응답 저장 완료: ${outputPath}`);
    console.log(`크기: ${result.bytes.toLocaleString()} bytes`);
    console.log(
      `TTFA: ${result.first_audio_ms} ms / 총 ${result.total_ms} ms / ${result.chunk_count} chunks`,
    );
  }
  return results;
}

function repeatedOutputPath(output, repetition, repetitions, format) {
  const absolute = resolve(output);
  if (repetitions === 1) return absolute;
  const parts = parse(absolute);
  const extension = parts.ext || `.${extensionFor(format)}`;
  const name = parts.ext ? parts.name : parts.base;
  return join(
    parts.dir,
    `${name}-${String(repetition).padStart(2, "0")}${extension}`,
  );
}

async function runSse(context, suiteDir) {
  const settings = context.config.streaming.sse;
  const request = apiRequest(
    context.config.defaults,
    context.text,
    context.referenceId,
    settings,
  );
  const outputPath = join(suiteDir, `stream.${extensionFor(request.format)}`);
  const timelinePath = join(suiteDir, "timeline.json");
  try {
    const result = await requestTimestampStream({
      endpoint: SSE_ENDPOINT,
      apiKey: context.apiKey,
      model: context.model,
      request,
      outputPath,
      timelinePath,
    });
    return {
      id: "stream-sse",
      status: "passed",
      call_count: 1,
      note: `${result.chunk_count} audio chunks, ${result.alignment_segment_count} segments`,
      results: [{ id: "sse", ...result }],
    };
  } catch (error) {
    return {
      id: "stream-sse",
      status: "failed",
      call_count: 1,
      note: serializeError(error, [context.apiKey]).message,
      results: [resultFailure("sse", error, request, [context.apiKey])],
    };
  }
}

async function requestWebSocket({
  context,
  request,
  outputPath,
  wordsPerChunk,
  chunkDelayMs,
}) {
  const { FishAudioClient, RealtimeEvents } = await import("fish-audio");
  const client = new FishAudioClient({ apiKey: context.apiKey });
  const textChunks = splitTextChunks(context.text, wordsPerChunk);
  const startedAt = new Date().toISOString();
  const start = performance.now();
  const audioChunks = [];
  let openMs = null;
  let firstAudioMs = null;

  async function* textStream() {
    for (const chunk of textChunks) {
      yield chunk;
      if (chunkDelayMs > 0)
        await new Promise((resolveDelay) =>
          setTimeout(resolveDelay, chunkDelayMs),
        );
    }
  }

  const connection = await client.textToSpeech.convertRealtime(
    request,
    textStream(),
    context.model,
  );
  return new Promise((resolvePromise, rejectPromise) => {
    let settled = false;
    const timer = setTimeout(
      () =>
        finishError(new Error("WebSocket TTS가 120초 안에 끝나지 않았습니다.")),
      120_000,
    );

    const finishError = (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      connection.close();
      rejectPromise(error);
    };

    const finishSuccess = async () => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try {
        const audio = Buffer.concat(audioChunks);
        if (audio.length === 0)
          throw new Error("WebSocket에서 오디오 청크를 받지 못했습니다.");
        await writeFile(outputPath, audio);
        const result = {
          status: "passed",
          started_at: startedAt,
          output: outputPath,
          request,
          text_chunk_count: textChunks.length,
          bytes: audio.length,
          sha256: sha256(audio),
          open_ms: openMs,
          first_audio_ms: firstAudioMs,
          total_ms: roundMs(performance.now() - start),
          chunk_count: audioChunks.length,
          probe: await probeAudio(outputPath),
        };
        connection.close();
        resolvePromise(result);
      } catch (error) {
        connection.close();
        rejectPromise(error);
      }
    };

    connection.on(RealtimeEvents.OPEN, () => {
      openMs = roundMs(performance.now() - start);
    });
    connection.on(RealtimeEvents.AUDIO_CHUNK, (chunk) => {
      if (firstAudioMs === null)
        firstAudioMs = roundMs(performance.now() - start);
      audioChunks.push(Buffer.from(chunk));
    });
    connection.on(RealtimeEvents.ERROR, finishError);
    connection.on(RealtimeEvents.CLOSE, finishSuccess);
  });
}

async function runWebSocket(context, suiteDir) {
  const settings = context.config.streaming.websocket;
  const request = apiRequest(
    context.config.defaults,
    "",
    context.referenceId,
    settings,
  );
  const outputPath = join(suiteDir, `stream.${extensionFor(request.format)}`);
  try {
    const result = await requestWebSocket({
      context,
      request,
      outputPath,
      wordsPerChunk: settings.words_per_chunk,
      chunkDelayMs: settings.chunk_delay_ms,
    });
    return {
      id: "stream-ws",
      status: "passed",
      call_count: 1,
      note: `${result.text_chunk_count} text chunks / ${result.chunk_count} audio chunks`,
      results: [{ id: "websocket", ...result }],
    };
  } catch (error) {
    const message = serializeError(error, [context.apiKey]).message;
    return {
      id: "stream-ws",
      status: "failed",
      call_count: 1,
      note: message,
      results: [resultFailure("websocket", error, request, [context.apiKey])],
    };
  }
}

async function runSuite(id, context, runDir) {
  const suiteDir = await ensureDirectory(join(runDir, id));
  let result;
  if (id === "stream-sse") result = await runSse(context, suiteDir);
  else if (id === "stream-ws") result = await runWebSocket(context, suiteDir);
  else throw new Error(`지원하지 않는 테스트입니다: ${id}`);
  await writeJson(join(suiteDir, "summary.json"), result);
  return result;
}

function plannedCalls(command, config, args = {}) {
  return {
    single: integerArg(args, "repeat", 3, 1, 100),
    "stream-sse": 1,
    "stream-ws": 1,
  }[command];
}

async function main() {
  const { command, args } = parseCli(process.argv.slice(2));
  if (args.help) {
    printUsage();
    return;
  }

  const configPath = resolve(args.config || DEFAULT_CONFIG);
  const config = validateConfig(await loadJson(configPath));
  const model = args.model || process.env.FISH_AUDIO_MODEL || config.model;
  const apiKey = args["api-key"] || process.env.FISH_AUDIO_API_KEY;
  const referenceId =
    args["reference-id"] || process.env.FISH_AUDIO_REFERENCE_ID;

  if (args["dry-run"]) {
    console.log(
      JSON.stringify(
        {
          command,
          model,
          reference_id: referenceId || null,
          config: configPath,
          planned_calls: plannedCalls(command, config, args),
        },
        null,
        2,
      ),
    );
    return;
  }
  const missing = [];
  if (!apiKey) missing.push("--api-key 또는 FISH_AUDIO_API_KEY");
  if (!referenceId) missing.push("--reference-id 또는 FISH_AUDIO_REFERENCE_ID");
  if (missing.length > 0)
    throw new Error(`필수 입력이 없습니다: ${missing.join(", ")}`);

  const text = await loadText(args);
  const context = {
    command,
    args,
    config,
    configPath,
    apiKey,
    referenceId,
    model,
    text,
  };
  if (command === "single") {
    await runSingle(context);
    return;
  }

  const runDir = await createRunDirectory(args);
  const suiteIds = [command];
  const report = {
    started_at: new Date().toISOString(),
    command,
    model,
    reference_id: referenceId,
    config: configPath,
    input_text_file: args.text
      ? null
      : resolve(args["text-file"] || DEFAULT_TEXT_FILE),
    output_directory: runDir,
    planned_calls: plannedCalls(command, config, args),
    suites: [],
  };

  console.log(`결과 폴더: ${runDir}`);
  for (const suiteId of suiteIds) {
    console.log(`\n=== ${suiteId} ===`);
    try {
      report.suites.push(await runSuite(suiteId, context, runDir));
    } catch (error) {
      report.suites.push({
        id: suiteId,
        status: "failed",
        call_count: 0,
        note: serializeError(error, [apiKey]).message,
        results: [],
      });
    }
  }
  report.finished_at = new Date().toISOString();
  report.status = report.suites.every((suite) => suite.status === "passed")
    ? "passed"
    : "failed";
  await writeJson(join(runDir, "summary.json"), report);
  await writeMarkdown(join(runDir, "summary.md"), report);
  console.log(`\n전체 상태: ${report.status}`);
  console.log(`보고서: ${join(runDir, "summary.md")}`);
  if (report.status === "failed") process.exitCode = 1;
}

main().catch((error) => {
  console.error(
    serializeError(error, [process.env.FISH_AUDIO_API_KEY]).message,
  );
  process.exitCode = 1;
});
