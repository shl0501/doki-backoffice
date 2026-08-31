#!/usr/bin/env node
// 배치 A/B 실행기.
// 같은 대본을 baseline(중립 성우 + 원문)과 routed(감정 성우 + cue)로 생성하고,
// 반복별 블라인드 배정·오디오 계측·합본·런 기록을 구성한다.
// 분류는 8787 제품 API, 런 기록은 8788 백오피스 카탈로그 API를 사용한다.
// TTS는 8787의 GET /tts/recipe로 조립해 Fish를 직접 부른다 (evaluation/ab/tts.mjs).

import { mkdir, readFile } from "node:fs/promises";
import { basename, join, resolve } from "node:path";

import {
  ensureDirectory, formatRunId, loadJson, loadRepoEnv, serializeError,
} from "#shared";
import { splitScriptIntoLines, validateProvidedClassification } from "#shared/classification";

import { buildGenerationJobs, chooseBlindMappings, evaluationCsv } from "./ab/run.mjs";
import { numberOption, parseRouterCli, usageText } from "./ab/cli.mjs";
import { createTtsCaller } from "./ab/tts.mjs";
import { concatSegments } from "../lib/ffmpeg-client.mjs";
import { markdownSummary, splitCallRecord } from "../lib/run-record.mjs";
import { DEFAULT_SCRIPT_BRIEF, requestScriptGeneration, SCRIPT_EMOTION_TARGETS } from "../lib/script-generation.mjs";
import { PIPELINE_ROOT, RESULTS_ROOT } from "../lib/paths.mjs";
import { createProductApi } from "../lib/product-api.mjs";
import { createRunCatalogApi } from "../lib/run-catalog-api.mjs";
import { createBatchRunStore } from "../lib/batch-run-store.mjs";

const REPO_ROOT = resolve(PIPELINE_ROOT, "..");
// --text/--text-file이 없을 때 읽는 기본 대본.
const DEFAULT_TEXT_FILE = join(PIPELINE_ROOT, "assets", "emotion-coverage-script.txt");
const DEFAULT_SERVER = "http://127.0.0.1:8787";
const DEFAULT_SET = "1-ai";

loadRepoEnv(REPO_ROOT);

async function loadText(args) {
  if (args.text && args["text-file"]) throw new Error("--text와 --text-file은 함께 사용할 수 없습니다.");
  if (args.text) return args.text;
  const path = resolve(args["text-file"] || DEFAULT_TEXT_FILE);
  const value = await readFile(path, "utf8");
  if (!value.trim()) throw new Error(`대본 파일이 비어 있습니다: ${path}`);
  return value;
}

// 로컬 런 스크래치는 Voice Lab 자체 결과 루트에 둔다.
async function createRunDirectory(args) {
  if (args["output-dir"]) {
    const candidate = resolve(args["output-dir"]);
    try {
      await mkdir(candidate);
      return candidate;
    } catch (error) {
      if (error?.code === "EEXIST") throw new Error(`--output-dir가 이미 존재합니다: ${candidate}`);
      throw error;
    }
  }
  const root = await ensureDirectory(RESULTS_ROOT);
  const base = formatRunId();
  for (let suffix = 0; ; suffix += 1) {
    const name = suffix === 0 ? base : `${base}-${String(suffix + 1).padStart(2, "0")}`;
    const candidate = join(root, name);
    try {
      await mkdir(candidate);
      return candidate;
    } catch (error) {
      if (error?.code !== "EEXIST") throw error;
    }
  }
}

/** `GET /voices` 응답에서 세트 하나를 고른다. baseline 성우가 없으면 던진다. */
function pickSet(voices, setName) {
  const found = (voices.sets ?? []).find((entry) => entry.set === setName);
  if (!found) {
    const names = (voices.sets ?? []).map((entry) => entry.set).join(", ") || "(없음)";
    throw new Error(`알 수 없는 보이스 세트입니다: ${setName} (가능: ${names})`);
  }
  if (!found.baseline_profile_id) throw new Error(`세트 ${setName}에 baseline 성우가 없습니다.`);
  return found;
}

async function main() {
  const args = parseRouterCli(process.argv.slice(2));
  if (args.help) {
    console.log(usageText({ defaultServer: DEFAULT_SERVER, defaultSet: DEFAULT_SET }));
    return;
  }

  const base = args.server || process.env.EMOTION_VOICE_SERVER || DEFAULT_SERVER;
  const client = createProductApi({ base, token: process.env.API_TOKEN || null });
  const runCatalog = createRunCatalogApi({
    base: process.env.RUN_CATALOG_SERVER || "http://127.0.0.1:8788",
    token: process.env.API_TOKEN || null,
  });
  const setName = args.set || DEFAULT_SET;
  const generateScript = args["generate-script"] === true;
  const classificationPath = args["classification-file"] ? resolve(args["classification-file"]) : null;
  if (generateScript && (args.text || args["text-file"])) {
    throw new Error("--generate-script는 --text 또는 --text-file과 함께 사용할 수 없습니다.");
  }
  if (generateScript && classificationPath) {
    throw new Error("--generate-script는 --classification-file과 함께 사용할 수 없습니다.");
  }
  let lines = generateScript ? null : splitScriptIntoLines(await loadText(args));
  const repetitions = numberOption(args, "repeat", 1, 1, 10, { integer: true });
  // temperature·top_p 기본값의 정본은 레시피다. Fish를 부르지 않는 실행(dry-run·classify-only)은 레시피 없이도 진행한다.
  let recipe = null;
  let recipeError = null;
  try {
    recipe = await client.recipe();
  } catch (error) {
    if (!args["dry-run"] && !args["classify-only"]) throw error;
    recipeError = error.message;
  }
  const temperature = numberOption(args, "temperature", recipe?.evaluation_defaults?.temperature ?? null, 0, 1);
  const topP = numberOption(args, "top-p", recipe?.evaluation_defaults?.top_p ?? null, 0, 1, { exclusiveMin: true });
  const expectedLineCount = generateScript ? SCRIPT_EMOTION_TARGETS.length : lines.length;
  const plannedFishCalls = expectedLineCount * repetitions * 2;
  const scriptBrief = args["script-brief"] || DEFAULT_SCRIPT_BRIEF;

  if (args["dry-run"]) {
    // dry-run은 로컬 입력으로 호출 수를 계산하고, 서버가 응답하면 세트 정보도 포함한다.
    let voiceSet = null;
    let voicesError = null;
    try {
      voiceSet = pickSet(await client.voices(), setName);
    } catch (error) {
      voicesError = error.message;
    }
    console.log(JSON.stringify({
      server: client.base,
      voice_set: setName,
      voice_set_error: voicesError,
      recipe_version: recipe?.recipe_version ?? null,
      recipe_error: recipeError,
      baseline_profile_id: voiceSet?.baseline_profile_id ?? null,
      profile_ids: voiceSet?.profiles.map((profile) => profile.id) ?? null,
      generate_script: generateScript,
      script_brief: generateScript ? scriptBrief : null,
      lines,
      expected_line_count: expectedLineCount,
      repetitions,
      temperature,
      top_p: topP,
      classifier_model: args["classifier-model"] ?? null,
      service_tier: args["service-tier"] ?? null,
      classification_file: classificationPath,
      planned_script_generation_calls: generateScript ? 1 : 0,
      planned_classifier_calls: classificationPath ? 0 : 1,
      planned_fish_calls: plannedFishCalls,
    }, null, 2));
    return;
  }

  const voices = await client.voices();
  const voiceSet = pickSet(voices, setName);
  const profileIds = voiceSet.profiles.map((profile) => profile.id);
  if (!voices.has_openai_key && !classificationPath) {
    throw new Error("백엔드에 OPENAI_API_KEY가 없습니다. server 쪽 .env를 확인하세요.");
  }
  const model = args.model || voices.model;

  const runDir = await createRunDirectory(args);
  const runId = basename(runDir);
  // 저장 포트는 로컬 스크래치와 원격 카탈로그의 기록 순서를 캡슐화한다.
  const store = createBatchRunStore({
    runId, runDir, characterId: voiceSet.set, client: runCatalog,
    voiceSnapshot: { captured_at: new Date().toISOString(), set: voiceSet.set, payload: voiceSet },
  });
  console.log(`Storage: product HTTP API (run ${runId})`);

  let generation = null;
  if (generateScript) {
    // --generate-script는 이 프로세스의 OPENAI_API_KEY로 평가 대본을 먼저 만든다.
    const openaiKey = process.env.OPENAI_API_KEY;
    if (!openaiKey) throw new Error("--generate-script에는 이 프로세스의 OPENAI_API_KEY가 필요합니다.");
    const classifierModel = args["classifier-model"] || voices.classifier_model;
    console.log(`Generating ${SCRIPT_EMOTION_TARGETS.length}-line script with ${classifierModel} ...`);
    const { default: OpenAI } = await import("openai");
    generation = await requestScriptGeneration({
      client: new OpenAI({ apiKey: openaiKey }),
      model: classifierModel,
      brief: scriptBrief,
    });
    lines = generation.lines.map(({ index, text }) => ({ index, text }));
    await store.recordGeneration(generation, lines);
    console.log(`Generated script: ${generation.title}`);
  }

  let classification;
  if (classificationPath) {
    console.log(`Using provided classification for ${lines.length} lines ...`);
    classification = {
      endpoint: null,
      response_id: null,
      model: "provided-classification",
      usage: null,
      source_file: classificationPath,
      lines: validateProvidedClassification(await loadJson(classificationPath), lines, voiceSet.profiles),
    };
  } else {
    console.log(`Classifying ${lines.length} lines via ${client.base} ...`);
    const result = await client.classify({
      text: lines.map((line) => line.text).join("\n"),
      set: setName,
      ...(args["classifier-model"] ? { classifier_model: args["classifier-model"] } : {}),
      ...(args["service-tier"] ? { service_tier: args["service-tier"] } : {}),
    });
    // endpoint에는 실행기가 호출한 제품 API 경계를 기록한다.
    classification = {
      endpoint: client.classifyEndpoint,
      response_id: null,
      model: result.model,
      usage: result.usage ?? null,
      source_file: null,
      lines: result.lines,
    };
    if (classification.lines.length !== lines.length) {
      throw new Error(`분류 결과의 줄 수가 다릅니다: ${classification.lines.length} vs ${lines.length}`);
    }
  }
  await store.recordClassification(classification);

  // 회차별 블라인드 배정을 생성 루프에 들어가기 전에 전부 정한다.
  const mappings = chooseBlindMappings(repetitions);
  const report = {
    version: 2,
    started_at: new Date().toISOString(),
    status: args["classify-only"] ? "classified_only" : "running",
    profile_file: voiceSet.file ?? null,
    voice_set: voiceSet.set,
    server: client.base,
    model,
    temperature,
    top_p: topP,
    repetitions,
    generated_script: generateScript,
    script_brief: generateScript ? scriptBrief : null,
    planned_fish_calls: plannedFishCalls,
    baseline_profile_id: voiceSet.baseline_profile_id,
    lines: classification.lines,
    generator: generation ? {
      endpoint: generation.endpoint,
      model: generation.model,
      usage: generation.usage,
      title: generation.title,
      summary: generation.summary,
    } : null,
    classifier: {
      endpoint: classification.endpoint,
      model: classification.model,
      usage: classification.usage,
      source_file: classification.source_file || null,
    },
    results: [],
    combined_outputs: [],
  };
  await store.saveManifest(report);

  if (args["classify-only"]) {
    await store.writeSummary(markdownSummary(report));
    console.log(`\nClassification result: ${runDir}`);
    console.log(`Model: ${classification.model}`);
    console.log(`Lines: ${classification.lines.length}`);
    return;
  }

  const tts = createTtsCaller({ recipe, voiceSet, model });
  console.log(`TTS recipe: ${tts.recipe_version ?? "(no version)"}`);

  let stopped = false;
  for (let repetition = 1; repetition <= repetitions; repetition += 1) {
    const repeatId = String(repetition).padStart(2, "0");
    const jobs = buildGenerationJobs(
      classification.lines,
      profileIds,
      voiceSet.baseline_profile_id,
      mappings[repetition - 1],
    );
    for (const job of jobs) {
      const lineId = String(job.line_index + 1).padStart(3, "0");
      const target = await store.segmentTarget(job.letter, repeatId, lineId);
      const outputPath = target.path;
      // payload는 회선으로 나가고 record는 런 기록으로 간다 (recipe_version·model_version_id 포함).
      const { payload, record } = tts.prepare({
        profileId: job.profile_id, text: job.text, temperature, topP,
      });
      process.stdout.write(`[${repeatId}] ${job.letter} line ${lineId} / ${job.profile_id} ... `);
      let outcome;
      try {
        outcome = await tts.send({ payload, record, outputPath });
        console.log(`${outcome.bytes.toLocaleString()} bytes`);
      } catch (error) {
        // 실패한 호출도 요청과 직렬화한 오류를 함께 기록한다.
        outcome = { status: "failed", output: outputPath, request: record, error: serializeError(error) };
        console.log("failed");
        stopped = true;
      }
      const { entry, evidence } = splitCallRecord(repetition, job, outcome);
      report.results.push(entry);
      // 호출 증거를 먼저 기록하고 그다음 매니페스트를 갱신한다.
      await store.appendCallEvidence(evidence);
      await store.saveManifest(report);
      if (stopped) break;
    }
    if (stopped) break;
  }

  const failures = report.results.filter((item) => item.status !== "passed");
  if (failures.length === 0) {
    for (let repetition = 1; repetition <= repetitions; repetition += 1) {
      const repeatId = String(repetition).padStart(2, "0");
      for (const letter of ["A", "B"]) {
        const paths = report.results
          .filter((item) => item.repetition === repetition && item.letter === letter)
          .sort((a, b) => a.line_index - b.line_index)
          .map((item) => item.output);
        const combinedPath = join(runDir, `${letter}-${repeatId}.mp3`);
        await concatSegments(paths, combinedPath);
        const { output } = await store.saveCombined(letter, repeatId, combinedPath);
        report.combined_outputs.push({ repetition, letter, output });
      }
    }
    report.status = "passed";
  } else {
    report.status = "failed";
  }

  await store.sealBlind(mappings);
  await store.writeEvaluationCsv(evaluationCsv(mappings, repetitions));
  await store.saveManifest(report);
  await store.writeSummary(markdownSummary(report));

  // 원격 저장이 완료된 런은 스크래치를 정리하고, 미완료 런은 복구 자료로 보존한다.
  if (store.cleanupLocal && failures.length === 0) await store.cleanupLocal();

  // eval-battery가 읽는 완료 이벤트를 JSON 한 줄로 출력한다.
  console.log(JSON.stringify({ run_id: runId, storage: store.engine, status: report.status }));
  console.log(`\nResult: run ${runId} (product HTTP API)`);
  console.log(`Status: ${report.status}`);
  if (failures.length) {
    console.log(`${failures.length} TTS request(s) failed; combined A/B files were not created.`);
    process.exitCode = 1;
  }
}

main().catch((error) => {
  console.error(serializeError(error, [
    process.env.OPENAI_API_KEY, process.env.API_TOKEN, process.env.FISH_AUDIO_API_KEY,
  ]).message);
  process.exitCode = 1;
});
