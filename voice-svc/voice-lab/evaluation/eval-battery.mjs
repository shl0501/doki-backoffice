#!/usr/bin/env node
// 검증 배터리: 다양한 시나리오로 라우터 A/B 런을 돌리고 화자+억양을 통합 채점한다.
// 결과는 프로필별 집계 + 레지스트리 battery 필드 갱신.
//
// 사용: node voice-lab/evaluation/eval-battery.mjs [--briefs=idx,idx,...] [--label=round1]
//           [--set=1-ai] [--server=http://127.0.0.1:8787]
//
// 실행 시 8787 제품 API와 8788 백오피스 카탈로그 API가 필요하다.

import { execFile } from "node:child_process";
import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { promisify } from "node:util";

import { resolve } from "node:path";

import { ensureDirectory, formatRunId, writeJson, parseFlags, loadJson } from "#shared";
import { loadPipelineConfig } from "../lib/pipeline-config.mjs";
import { PIPELINE_ROOT, RESULTS_ROOT } from "../lib/paths.mjs";
import { JUDGED_EXPECTATIONS } from "../lib/prosody-client.mjs";
import { createProductApi } from "../lib/product-api.mjs";
import { closeRegistry, loadRegistry, saveRegistry, updateBattery } from "../lib/registry.mjs";

const execFileAsync = promisify(execFile);
const ROOT = join(PIPELINE_ROOT, "..");
// 세트는 백엔드 진열 목록의 이름으로 고른다.
const DEFAULT_SET = "1-ai";
const DEFAULT_SERVER = "http://127.0.0.1:8787";

const DEFAULT_BRIEFS = [
  "연락 두절 오해로 다툰 연인이 밤 통화로 서운함을 쏟아내다 화해하는 장면",
  "합격 소식을 듣고 연인과 함께 환호하며 축하 파티를 계획하는 들뜬 저녁 장면",
  "야근에 지친 연인을 다정하게 위로하고 재워주는 늦은 밤 통화 장면",
  "건강검진 결과를 기다리며 불안해하는 연인을 안심시키다 함께 걱정도 나누는 장면",
  "첫 동거를 앞두고 설렘과 긴장, 사소한 걱정과 애정이 뒤섞인 이사 전날 대화 장면",
  "질투 섞인 오해로 토라진 연인을 달래다가 장난스럽게 화해하는 장면",
  // round2 세트 — round1과 독립적인 상황들
  "약속에 늦은 연인을 기다리다 걱정이 원망으로, 다시 안도로 바뀌는 카페 장면",
  "연인의 실직 소식을 듣고 함께 속상해하다 담담하게 앞날을 응원하는 장면",
  "깜짝 여행 티켓을 내밀며 신나서 일정을 쏟아내는 주말 아침 장면",
  "오래된 사진첩을 함께 넘기며 그리움과 애틋함, 웃음이 오가는 밤 장면",
  "사소한 말실수로 서운해진 연인에게 사과하고 다정하게 풀어주는 장면",
  "천둥 치는 밤 무서워하는 연인을 안심시키며 곁을 지키는 장면",
  // 학교물 세트
  "학교 축제 준비로 방과 후 교실에 남은 두 사람이 설렘과 장난, 사소한 실수의 당황을 주고받는 장면",
  "시험 결과가 나온 날 속상해하는 짝꿍을 위로하다 하굣길에 진심을 고백하게 되는 장면",
  // 혼합 감정 검증 세트 (아쉬움 축 포함)
  "일이 연달아 꼬인 하루에 잔뜩 투덜대던 연인이, 짧은 만남 뒤 헤어지기 아쉬워하며 다음을 약속하는 저녁 장면",
];

const args = parseFlags(process.argv.slice(2));

async function runRouter(brief, setName) {
  const { stdout } = await execFileAsync("node", [
    join(PIPELINE_ROOT, "tools", "run-ab-batch.mjs"),
    `--set=${setName}`,
    "--generate-script", `--script-brief=${brief}`,
    "--temperature=0.3", "--top-p=0.4",
  ], { cwd: ROOT, windowsHide: true, timeout: 480_000, maxBuffer: 8 * 1024 * 1024 });
  // 실행기가 내보내는 기계용 JSON 줄에서 런 ID를 읽는다.
  const line = stdout.split(/\r?\n/).find((row) => row.startsWith("{") && row.includes('"run_id"'));
  if (!line) throw new Error("런 ID JSON 줄을 찾지 못했습니다.\n" + stdout.slice(-500));
  return JSON.parse(line).run_id;
}

async function scoreRun(runId, speakerProfile) {
  const runDir = join(RESULTS_ROOT, runId);
  // --run-id는 로컬 스크래치 또는 카탈로그 복원본을 동일한 채점 입력으로 사용한다.
  await execFileAsync("node", [
    join(PIPELINE_ROOT, "tools", "score-router-run.mjs"), `--run-id=${runId}`,
    ...(speakerProfile ? [`--profile=${speakerProfile}`] : []),
  ], { cwd: ROOT, windowsHide: true, timeout: 480_000, maxBuffer: 8 * 1024 * 1024 });
  await execFileAsync("node", [
    join(PIPELINE_ROOT, "tools", "score-prosody-run.mjs"), `--runs=${runId}`, `--out=${join(runDir, "prosody")}`,
  ], { cwd: ROOT, windowsHide: true, timeout: 480_000, maxBuffer: 8 * 1024 * 1024 });

  const manifest = await loadJson(join(runDir, "manifest.json"));
  const speaker = await loadJson(join(runDir, "speaker-scores", "speaker-score-report.json"));
  const prosody = await loadJson(join(runDir, "prosody", "prosody-report.json"));

  const segMeta = new Map();
  for (const entry of manifest.results ?? []) {
    const id = `${entry.letter}-r${entry.repetition}-l${String(entry.line_index).padStart(3, "0")}`;
    segMeta.set(id, { condition: entry.condition, profile_id: entry.profile_id });
  }
  return { runId, segMeta, speakerScores: speaker.scores, prosodySegments: prosody.segments };
}

function aggregate(runs) {
  const profiles = {}; // key: baseline | profile_id → stats
  for (const run of runs) {
    for (const [id, cosine] of Object.entries(run.speakerScores)) {
      const meta = run.segMeta.get(id);
      if (!meta) continue;
      const key = meta.condition === "baseline" ? "baseline" : meta.profile_id;
      const stats = profiles[key] ??= { cosines: [], judged: 0, violations: 0, paired_defects: 0, violation_samples: [] };
      stats.cosines.push(cosine);
    }
    const byLine = new Map(run.prosodySegments.map((seg) => [`${seg.run}:${seg.line_index}:${seg.condition}`, seg]));
    for (const seg of run.prosodySegments) {
      if (!seg.contour || !JUDGED_EXPECTATIONS.includes(seg.expect)) continue;
      const key = seg.condition === "baseline" ? "baseline" : seg.profile_id;
      const stats = profiles[key] ??= { cosines: [], judged: 0, violations: 0, paired_defects: 0, violation_samples: [] };
      stats.judged += 1;
      if (seg.verdict === "violation") {
        stats.violations += 1;
        if (stats.violation_samples.length < 5) stats.violation_samples.push(`${seg.key} "${seg.text.slice(0, 22)}…" ${seg.expect}→${seg.contour}`);
        const base = byLine.get(`${seg.run}:${seg.line_index}:baseline`);
        if (seg.condition === "routed" && base && base.verdict !== "violation") stats.paired_defects += 1;
      }
    }
  }
  return Object.fromEntries(Object.entries(profiles).map(([key, stats]) => {
    const mean = stats.cosines.reduce((sum, value) => sum + value, 0) / Math.max(1, stats.cosines.length);
    return [key, {
      segments: stats.cosines.length,
      speaker_mean: Number(mean.toFixed(4)),
      speaker_min: Number(Math.min(...stats.cosines).toFixed(4)),
      prosody_judged: stats.judged,
      prosody_violations: stats.violations,
      paired_defects: stats.paired_defects,
      violation_samples: stats.violation_samples,
    }];
  }));
}

async function runBattery({ briefs, label, setName = DEFAULT_SET, server = DEFAULT_SERVER, speakerProfile = null, pipelineConfig = null }) {
  const batteryId = `battery-${label ?? formatRunId()}`;
  const workDir = await ensureDirectory(join(PIPELINE_ROOT, "runs", batteryId));
  // 호출 계획을 실행하기 전에 서버의 세트 목록으로 대상 세트를 검증한다.
  const client = createProductApi({ base: server, token: process.env.API_TOKEN || null });
  const voices = await client.voices();
  const voiceSet = (voices.sets ?? []).find((entry) => entry.set === setName);
  if (!voiceSet) {
    throw new Error(`알 수 없는 보이스 세트입니다: ${setName} (가능: ${(voices.sets ?? []).map((entry) => entry.set).join(", ")})`);
  }
  const runs = [];
  for (let index = 0; index < briefs.length; index += 1) {
    console.log(`[battery] 런 ${index + 1}/${briefs.length}: ${briefs[index].slice(0, 30)}…`);
    const runId = await runRouter(briefs[index], setName);
    console.log(`[battery]   → ${runId} 채점 중`);
    runs.push(await scoreRun(runId, speakerProfile));
  }
  const summary = aggregate(runs);

  // 세트별 레지스트리의 battery 필드를 갱신한다. profile id와 reference_id는
  // `GET /voices` 응답에서 온다.
  const registry = await loadRegistry(pipelineConfig);
  for (const profile of voiceSet.profiles) {
    const stats = summary[profile.id];
    if (!stats) continue;
    updateBattery(registry, profile.id, profile.reference_id, {
      speaker_mean: stats.speaker_mean,
      speaker_min: stats.speaker_min,
      judged: stats.prosody_judged,
      prosody_violations: stats.prosody_violations,
      paired_defects: stats.paired_defects,
      runs: runs.map((run) => run.runId),
      battery_id: batteryId,
    });
  }
  await saveRegistry(registry, pipelineConfig);

  const report = { battery_id: batteryId, briefs, runs: runs.map((run) => run.runId), summary };
  await writeJson(join(workDir, "battery-report.json"), report);
  const md = [
    `# 배터리 ${batteryId} (${runs.length}개 런)`,
    "",
    "| 그룹 | 세그 | 화자 mean | 화자 min | 억양 판정 n | 위반 | 짝위반 |",
    "|---|---|---|---|---|---|---|",
    ...Object.entries(summary).sort()
      .map(([key, stats]) => `| ${key} | ${stats.segments} | ${stats.speaker_mean} | ${stats.speaker_min} | ${stats.prosody_judged} | ${stats.prosody_violations} | ${stats.paired_defects} |`),
    "",
    ...Object.entries(summary).flatMap(([key, stats]) =>
      stats.violation_samples.length ? [`**${key} 위반:**`, ...stats.violation_samples.map((sample) => `- ${sample}`), ""] : []),
  ].join("\n");
  await writeFile(join(workDir, "battery-report.md"), md);
  console.log(md);
  return report;
}

// CLI 직접 실행
if (process.argv[1] && process.argv[1].endsWith("eval-battery.mjs")) {
  const indices = args.briefs
    ? String(args.briefs).split(",").map((value) => Number(value.trim()))
    : DEFAULT_BRIEFS.map((_, index) => index);
  const briefs = indices.map((index) => {
    if (!DEFAULT_BRIEFS[index]) throw new Error(`브리프 인덱스 범위 밖: ${index}`);
    return DEFAULT_BRIEFS[index];
  });
  const options = { briefs, label: args.label ? String(args.label) : undefined };
  if (args.set) options.setName = String(args.set);
  if (args.server) options.server = String(args.server);
  if (args.speaker_profile) options.speakerProfile = resolve(ROOT, String(args.speaker_profile));
  const run = async () => {
    // 지원이 끝난 옵션은 무시하지 않고 오류로 거절한다.
    if (args.profiles) {
      throw new Error("--profiles는 없어졌습니다. 세트는 --set=<이름>으로 고릅니다 (예: --set=3-ai).");
    }
    if (args.set_config) options.pipelineConfig = await loadPipelineConfig(resolve(ROOT, String(args.set_config)));
    return runBattery(options);
  };
  run().catch((error) => { console.error(error.message); process.exitCode = 1; }).finally(closeRegistry);
}
