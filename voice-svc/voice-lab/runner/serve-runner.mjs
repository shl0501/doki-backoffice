#!/usr/bin/env node
// 백오피스 API(8788)의 잡을 폴링해 생성 파이프라인을 자식 프로세스로 한 번에 하나씩 띄우고,
// 디스크의 state.json을 감시해 백오피스 API(8788)로 되밀어 준다. 판단은 runner-lib.mjs에 있다.
// 프로토콜: voice-lab/docs/generation/runner-protocol.md
//
// 사용:
//   pnpm voice-lab:runner                 # 폴링 시작 (Ctrl+C로 정지)
//   VOICE_LAB_RUNNER_ID=workstation-1 …   # 러너 이름 고정 (기본은 호스트명)

import { spawn } from "node:child_process";
import { appendFile, readFile, readdir, stat, writeFile } from "node:fs/promises";
import { hostname } from "node:os";
import { dirname, join } from "node:path";

import { ensureDirectory, formatRunId, loadRepoEnv, serializeError } from "#shared";
import { statePath } from "../generation/run-state.mjs";
import { GENERATION_CONFIG_ROOT, PIPELINE_ROOT } from "../lib/paths.mjs";
import { loadPipelineConfig } from "../lib/pipeline-config.mjs";
import { createRunCatalogApi } from "../lib/run-catalog-api.mjs";
import { createProductApi } from "../lib/product-api.mjs";
import {
  buildPipelineArgs, buildSnapshot, mapResultToStatus, pendingCandidateUploads,
  pendingClipReviewUploads, validateBaseOverrideFlags, validateConfigSet,
  withCandidateAssets, withClipReviewAssets,
} from "./runner-lib.mjs";

const ROOT = join(PIPELINE_ROOT, "..");
loadRepoEnv(ROOT);

const POLL_MS = 5_000;        // 빈 큐를 다시 두드리기까지
const WATCH_MS = 2_000;       // state.json mtime을 보는 주기
const KEEPALIVE_MS = 30_000;  // 상태가 안 변해도 살아 있다고 말하는 주기
const LOG_TAIL_LINES = 200;
const KILL_GRACE_MS = 10_000;
const RESUME_NOTE = "runner 재시작으로 중단 — resume 가능";

// 러너 이름은 기계에 고정된다(pid를 섞지 않는다) — 시작 복구가 이 이름으로 잔해를 찾는다.
const RUNNER_ID = process.env.VOICE_LAB_RUNNER_ID || hostname();
const PIPELINE_ENTRY = join(PIPELINE_ROOT, "generation", "run-pipeline.mjs");
const SECRETS = () => [process.env.FISH_AUDIO_API_KEY, process.env.OPENAI_API_KEY].filter(Boolean);

const sleep = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

const api = createRunCatalogApi();
const voiceApi = createProductApi({
  base: process.env.EMOTION_VOICE_SERVER || "http://127.0.0.1:8787",
  token: process.env.BACKOFFICE_TOKEN || process.env.API_TOKEN || null,
});
let stopping = false;
let active = null; // 지금 도는 잡 하나 (동시 실행은 하나) — { job, runId, child, exited, cancel() }

// ── 설정 세트 ────────────────────────────────────────────────────────────────

/** 이 기계가 돌릴 수 있는 세트 = 디렉터리에 있는 설정 파일. 매 폴링마다 다시 읽는다. */
async function discoverConfigSets() {
  const entries = await readdir(GENERATION_CONFIG_ROOT);
  return entries
    .map((name) => /^pipeline-config\.([A-Za-z0-9_-]+)\.json$/.exec(name)?.[1])
    .filter(Boolean)
    .sort();
}

const configPathFor = (set) => join(GENERATION_CONFIG_ROOT, `pipeline-config.${set}.json`);

// ── 백오피스 API(8788) 보고 ──────────────────────────────────────────────────

/**
 * 상태 보고 한 번. 응답에 실려 오는 `cancel_requested`가 취소를 전달한다.
 * 보고가 실패하면 콘솔에 남기고 null을 돌려준다 — 자식은 계속 돈다.
 */
async function report(jobId, body) {
  try {
    return await api.saveGenerationJobState(jobId, body);
  } catch (error) {
    console.error(`상태 보고 실패 (${jobId}): ${serializeError(error, SECRETS()).message}`);
    return null;
  }
}

/** state.json 읽기. 150ms 간격으로 세 번까지 다시 보고, 그래도 안 되면 null이다. */
async function readStateFile(path) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      return JSON.parse(await readFile(path, "utf8"));
    } catch {
      await sleep(150);
    }
  }
  return null;
}

// ── 잡 하나 ──────────────────────────────────────────────────────────────────

async function runJob(job, configSets) {
  let configPath;
  let budgetCaps = null;
  let effectiveJob = job;
  try {
    validateConfigSet(job.config_set, configSets);
    if (!job.voice_id || !job.baseline_version_id) throw new Error("voice_id와 baseline_version_id가 없는 legacy job은 실행할 수 없습니다.");
    const voice = await voiceApi.voice(job.voice_id);
    const baseline = voice.baselines.find((entry) => entry.id === job.baseline_version_id);
    if (!baseline) throw new Error("선택한 baseline_version_id가 Voice에 속하지 않습니다.");
    effectiveJob = {
      ...job,
      flags: {
        ...(job.flags ?? {}),
        base_reference_id: baseline.provider_reference_id,
        voice_actor_name: voice.name,
      },
    };
    validateBaseOverrideFlags(effectiveJob.flags);
    configPath = configPathFor(job.config_set);
    // 예산 상한은 스냅샷에 실어 화면의 진행률 눈금이 된다.
    budgetCaps = (await loadPipelineConfig(configPath)).budget;
  } catch (error) {
    const note = serializeError(error, SECRETS()).message;
    console.error(`잡 ${job.id} 거절: ${note}`);
    await report(job.id, { status: "failed", note, finished: true });
    return;
  }

  // 재개 잡은 flags.resume이 곧 run_id, 새 런은 여기서 ID를 정한다.
  const runId = job.flags?.resume ? String(job.flags.resume) : formatRunId();
  const stateFile = statePath(runId);
  const logFile = join(dirname(stateFile), "runner.log");

  const first = await report(job.id, { status: "running", run_id: runId, note: null });
  if (first?.cancel_requested) {
    await report(job.id, { status: "cancelled", run_id: runId, note: "실행 전에 취소되었습니다.", finished: true });
    return;
  }

  await ensureDirectory(dirname(stateFile));

  // 클립 검토 결정을 런 state 폴더에 clip-decisions.json으로 떨구고 경로만 argv에 얹는다.
  let decisionsPath = null;
  if (job.flags?.resume && job.review?.decisions) {
    decisionsPath = join(dirname(stateFile), "clip-decisions.json");
    await writeFile(decisionsPath, `${JSON.stringify(job.review, null, 2)}\n`, "utf8");
  }
  const args = buildPipelineArgs({ ...effectiveJob, run_id: runId }, configPath, { decisionsPath });
  console.log(`잡 ${job.id} 시작 — run ${runId} (${args.join(" ")})`);

  const child = spawn(process.execPath, [PIPELINE_ENTRY, ...args], {
    cwd: ROOT,
    env: {
      ...process.env, VOICE_ID: job.voice_id,
      BASELINE_VERSION_ID: job.baseline_version_id, GENERATION_JOB_ID: job.id,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });

  // 마지막 LOG_TAIL_LINES줄만 백오피스 API(8788)로 간다. 전문은 이 기계의 runner.log에 쌓인다.
  const tail = [];
  const pushLine = (line) => {
    tail.push(line);
    if (tail.length > LOG_TAIL_LINES) tail.shift();
  };
  const attach = (stream) => {
    let pending = "";
    stream.setEncoding("utf8");
    stream.on("data", (chunk) => {
      appendFile(logFile, chunk).catch(() => {});
      const lines = (pending + chunk).split(/\r?\n/);
      pending = lines.pop() ?? "";
      for (const line of lines) pushLine(line);
    });
    stream.on("end", () => { if (pending) pushLine(pending); });
  };
  attach(child.stdout);
  attach(child.stderr);

  let result = null;
  const exited = new Promise((resolve) => {
    child.once("exit", (code, signal) => resolve({ code, signal }));
    child.once("error", (error) => resolve({ code: 1, signal: null, error }));
  });
  exited.then((value) => { result = value; });

  let cancelled = false;
  const cancel = () => {
    if (cancelled) return;
    cancelled = true;
    // win32에서 kill은 사실상 강제 종료다.
    child.kill();
  };
  active = { job, runId, child, exited, cancel };

  // 청취 오디오(voice-design 후보·검토 대기 클립)를 잡 자산으로 올리고 스냅샷 사본에
  // object_key를 단다. 업로드가 실패하면 콘솔에 한 줄 남기고 잡은 계속 돈다.
  const uploadedAssets = {};
  const uploadListenables = async (state) => {
    const pending = [
      ...pendingCandidateUploads(state, uploadedAssets),
      ...pendingClipReviewUploads(state, uploadedAssets),
    ];
    for (const { name, path, type } of pending) {
      try {
        const { object_key: objectKey } = await api.uploadGenerationJobAsset(
          job.id, name, await readFile(path), type ?? "audio/wav",
        );
        uploadedAssets[name] = objectKey;
      } catch (error) {
        console.error(`청취 자산 업로드 실패 (${name}): ${serializeError(error, SECRETS()).message}`);
      }
    }
    return withClipReviewAssets(withCandidateAssets(state, uploadedAssets), uploadedAssets);
  };

  let lastMtime = 0;
  let lastReportAt = Date.now();
  const pump = async () => {
    const mtime = await stat(stateFile).then((info) => info.mtimeMs, () => 0);
    const keepalive = Date.now() - lastReportAt >= KEEPALIVE_MS;
    if (mtime === lastMtime && !keepalive) return;
    lastMtime = mtime;
    lastReportAt = Date.now();
    const state = await uploadListenables(await readStateFile(stateFile));
    const answer = await report(job.id, {
      status: "running", run_id: runId,
      snapshot: buildSnapshot({ state, budgetCaps, logLines: tail, secrets: SECRETS() }),
      note: state?.note ?? null,
    });
    if (answer?.cancel_requested) {
      console.log(`잡 ${job.id} 취소 요청 — 자식을 접습니다.`);
      cancel();
    }
  };

  while (result === null) {
    await Promise.race([exited, sleep(WATCH_MS)]);
    if (result !== null) break;
    await pump().catch(() => {});
  }
  active = null;

  // 잡을 닫기 전 마지막 업로드 — 이 스냅샷이 화면에 남는 최종 상태다.
  const rawFinalState = await readStateFile(stateFile);
  const finalState = await uploadListenables(rawFinalState);
  const snapshot = buildSnapshot({ state: finalState, budgetCaps, logLines: tail, secrets: SECRETS() });
  if (cancelled) {
    await report(job.id, {
      status: "cancelled", run_id: runId, snapshot,
      note: "취소 요청으로 중단했습니다 — resume 가능", finished: true,
    });
    console.log(`잡 ${job.id} 취소됨 (run ${runId}).`);
    return;
  }

  const status = mapResultToStatus(finalState, result.code ?? 1);
  if (status === "done") {
    const candidates = Object.entries(finalState?.emotions ?? {})
      .filter(([, record]) => record?.reference_id && record?.final_gate?.passed)
      .map(([emotion, record], candidateIndex) => ({
        emotion, candidate_index: candidateIndex,
        provider: "fish", provider_reference_id: record.reference_id,
        title: `${job.id}-${emotion}-${candidateIndex}`,
        provenance: { run_id: runId, final_gate: record.final_gate },
      }));
    if (candidates.length) {
      const registered = await voiceApi.registerEmotionCandidates(job.voice_id, {
        baseline_version_id: job.baseline_version_id,
        generation_job_id: job.id,
        candidates,
      });
      await api.saveGenerationJobModelResults(job.id, registered.models.map((model) => ({
        emotion: candidates.find((candidate) => candidate.candidate_index === model.candidate_index)?.emotion,
        candidate_index: model.candidate_index,
        emotion_model_id: model.id,
      })));
    }
  }
  await report(job.id, {
    status, run_id: runId, snapshot, finished: true,
    note: finalState?.note
      ?? (status === "failed" ? `파이프라인이 종료코드 ${result.code}로 끝났습니다 — runner.log를 보세요.` : null),
  });
  console.log(`잡 ${job.id} 종료 — ${status} (run ${runId}).`);
}

// ── 부팅과 루프 ──────────────────────────────────────────────────────────────

function requireEnv() {
  if (!process.env.FISH_AUDIO_API_KEY) {
    throw new Error(".env에 FISH_AUDIO_API_KEY가 필요합니다 — 파이프라인을 실제로 돌리는 것은 이 프로세스입니다.");
  }
  if (!process.env.API_TOKEN) {
    console.warn("⚠ API_TOKEN이 없습니다 — 인증을 끈 로컬 백오피스 API(8788)에만 붙습니다.");
  }
}

/** 시작 복구 — 이 러너 이름으로 남아 있는 running 잡을 failed + RESUME_NOTE로 닫는다. */
async function recoverLeftovers() {
  const { jobs = [] } = await api.listGenerationJobs({ limit: 200 });
  const leftovers = jobs.filter((job) => job.status === "running" && job.runner_id === RUNNER_ID);
  for (const job of leftovers) {
    await report(job.id, { status: "failed", note: RESUME_NOTE, finished: true });
    console.warn(`이전 실행의 잔해를 닫았습니다: ${job.id} (run ${job.run_id ?? "-"})`);
  }
}

async function tick() {
  const configSets = await discoverConfigSets();
  const { job } = await api.claimGenerationJob({ runner_id: RUNNER_ID, config_sets: configSets });
  if (!job) return false;
  await runJob(job, configSets);
  return true;
}

/** 정지 — 도는 자식을 kill하고 최대 KILL_GRACE_MS 기다린 뒤 잡을 닫고 나간다. */
async function shutdown() {
  if (stopping) return;
  stopping = true;
  const current = active;
  if (current) {
    console.log("\n정지 요청 — 자식을 접습니다.");
    current.child.kill();
    await Promise.race([current.exited, sleep(KILL_GRACE_MS)]);
    await report(current.job.id, {
      status: "failed", run_id: current.runId, note: RESUME_NOTE, finished: true,
    });
  }
  process.exit(0);
}

async function main() {
  requireEnv();
  // 첫 목록 호출이 백오피스 API(8788) 연결 확인도 겸한다 — 못 닿으면 폴링을 시작하지 않고 끝낸다.
  try {
    await recoverLeftovers();
  } catch (error) {
    throw new Error(`백오피스 API(8788)에 닿지 못했습니다 (${api.base}): ${serializeError(error, SECRETS()).message}`);
  }
  console.log(`러너 ${RUNNER_ID} 시작 — ${api.base} / 세트 ${(await discoverConfigSets()).join(", ")}`);

  while (!stopping) {
    let worked = false;
    try {
      worked = await tick();
    } catch (error) {
      console.error(`폴링 실패: ${serializeError(error, SECRETS()).message}`);
    }
    // 잡을 하나 처리했으면 쉬지 않고 다음을 본다.
    if (!stopping && !worked) await sleep(POLL_MS);
  }
}

process.on("SIGINT", () => { shutdown().catch(() => process.exit(1)); });
process.on("SIGTERM", () => { shutdown().catch(() => process.exit(1)); });

main().catch((error) => {
  console.error(serializeError(error, SECRETS()).message);
  process.exitCode = 1;
});
