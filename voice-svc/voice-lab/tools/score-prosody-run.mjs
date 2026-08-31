#!/usr/bin/env node
// 한국어 문미 억양 위반 검사 — A/B 배치 런의 세그먼트를 소급 분석한다.
//
// 집계 2축:
//  A) 규칙 위반율: 원문이 '?'로 끝나면 상승, '.'로 끝나면 하강 기대 (의문사 의문문은 관대 처리)
//  B) 짝 비교: 같은 줄에서 baseline은 기대에 맞는데 routed만 위반한 비율
//
// 판정 규칙의 근거: voice-lab/docs/emotion/audio-probe.md 부록 A
//
// 사용: node voice-lab/tools/score-prosody-run.mjs --runs=<run-id-1>,<run-id-2>
//       (--runs 생략 시 voice-lab/results 아래 speaker-scores가 있는 런 전부)

import { execFile } from "node:child_process";
import { readdir, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { promisify } from "node:util";

import { ensureDirectory, formatRunId, loadRepoEnv, writeJson, parseFlags, pathExists, loadJson } from "#shared";
import { toWav16kMono } from "../lib/ffmpeg-client.mjs";
import { assertVenvReady, readJsonl, writeJsonl } from "../lib/embedding-client.mjs";
import { PIPELINE_ROOT, RESULTS_ROOT } from "../lib/paths.mjs";
import { JUDGED_EXPECTATIONS, expectationForText as expectation, judgeContour } from "../lib/prosody-client.mjs";
import { materializeRunDir } from "../lib/run-restore.mjs";
import { createRunCatalogApi } from "../lib/run-catalog-api.mjs";

const judge = (expect, contour, delta) => judgeContour(expect, contour, delta);

const execFileAsync = promisify(execFile);
const ROOT = join(PIPELINE_ROOT, "..");
const RESULTS_DIR = RESULTS_ROOT;
// 런 복원(run-restore)이 RUN_CATALOG_SERVER·API_TOKEN을 읽는다.
loadRepoEnv(ROOT);

const args = parseFlags(process.argv.slice(2));

async function main() {
  let runIds;
  if (args.runs) {
    runIds = String(args.runs).split(",").map((value) => value.trim()).filter(Boolean);
  } else {
    const entries = await readdir(RESULTS_DIR, { withFileTypes: true });
    runIds = [];
    for (const entry of entries) {
      if (entry.isDirectory() && await pathExists(join(RESULTS_DIR, entry.name, "speaker-scores"))) {
        runIds.push(entry.name);
      }
    }
  }
  if (!runIds.length) throw new Error("분석할 런이 없습니다.");
  console.log(`런 ${runIds.length}개 분석: ${runIds.join(", ")}`);

  const workDir = await ensureDirectory(
    args.out ? resolve(String(args.out)) : join(PIPELINE_ROOT, "runs", `prosody-${formatRunId()}`),
  );
  const segments = []; // {key, run, id, line_index, condition, profile_id, expect, wav, text}
  const engines = new Map(); // runId → "pg" (기록할 곳). null이면 기록 안 함

  for (const runId of runIds) {
    // 로컬 복원 캐시가 없으면 DB·S3에서 내려받는다.
    const source = await materializeRunDir(runId);
    engines.set(runId, source.engine);
    const runDir = source.runDir;
    const manifest = await loadJson(join(runDir, "manifest.json"));
    const lineText = new Map(manifest.lines.map((line) => [line.index, line.text]));
    for (const entry of manifest.results ?? []) {
      if (entry.status !== "passed") continue;
      const id = `${entry.letter}-r${entry.repetition}-l${String(entry.line_index).padStart(3, "0")}`;
      const text = lineText.get(entry.line_index) ?? "";
      const scoredWav = join(runDir, "speaker-scores", "wav", `${id}.wav`);
      let wav = scoredWav;
      if (!(await pathExists(scoredWav))) {
        // 오디오 경로는 기록된 절대경로가 아니라 런 필드에서 재구성한다.
        const mp3 = join(
          runDir, "segments", entry.letter,
          String(entry.repetition).padStart(2, "0"),
          `line-${String(entry.line_index + 1).padStart(3, "0")}.mp3`,
        );
        wav = join(workDir, "wav", `${runId}-${id}.wav`);
        await toWav16kMono(mp3, wav);
      }
      segments.push({
        key: `${runId}/${id}`, run: runId, id, line_index: entry.line_index,
        condition: entry.condition, profile_id: entry.profile_id,
        expect: expectation(text), wav, text,
      });
    }
  }
  console.log(`세그먼트 ${segments.length}개 F0 분석 중...`);

  // Python F0 분석 (배치 1회)
  const inPath = join(workDir, "wavs.jsonl");
  const outPath = join(workDir, "contours.jsonl");
  await writeJsonl(inPath, segments.map((seg) => ({ id: seg.key, wav: seg.wav })));
  const python = await assertVenvReady();
  await execFileAsync(python, [join(PIPELINE_ROOT, "py", "prosody_check.py"), "--in", inPath, "--out", outPath], {
    windowsHide: true, timeout: 60_000 + 200 * segments.length, maxBuffer: 32 * 1024 * 1024,
    env: { ...process.env, PYTHONUTF8: "1" },
  });
  const contours = new Map((await readJsonl(outPath)).map((row) => [row.id, row]));

  // 판정
  for (const seg of segments) {
    const contour = contours.get(seg.key);
    seg.contour = contour?.ok ? contour.contour : null;
    seg.final_delta_st = contour?.ok ? contour.final_delta_st : null;
    seg.verdict = seg.contour ? judge(seg.expect, seg.contour, seg.final_delta_st) : "unmeasured";
  }

  // A) 프로필별 규칙 위반 집계 (baseline은 별도 그룹)
  const groups = {};
  for (const seg of segments) {
    if (!seg.contour || !JUDGED_EXPECTATIONS.includes(seg.expect)) continue;
    const groupKey = seg.condition === "baseline" ? "baseline(중립)" : `routed/${seg.profile_id}`;
    const group = groups[groupKey] ??= { n: 0, violation: 0, soft: 0, samples: [] };
    group.n += 1;
    if (seg.verdict === "violation") {
      group.violation += 1;
      if (group.samples.length < 5) group.samples.push(`${seg.key} "${seg.text.slice(0, 24)}…" ${seg.expect}→${seg.contour} (Δ${seg.final_delta_st}st)`);
    }
    if (seg.verdict === "soft") group.soft += 1;
  }

  // B) 짝 비교: 같은 run/line에서 baseline ok & routed violation
  const byLine = new Map();
  for (const seg of segments) byLine.set(`${seg.run}:${seg.line_index}:${seg.condition}`, seg);
  const paired = {};
  for (const seg of segments) {
    if (seg.condition !== "routed" || !JUDGED_EXPECTATIONS.includes(seg.expect)) continue;
    const base = byLine.get(`${seg.run}:${seg.line_index}:baseline`);
    if (!base?.contour || !seg.contour) continue;
    const pair = paired[seg.profile_id] ??= { n: 0, routed_only_violation: 0, samples: [] };
    pair.n += 1;
    if (seg.verdict === "violation" && base.verdict !== "violation") {
      pair.routed_only_violation += 1;
      if (pair.samples.length < 5) pair.samples.push(`${seg.key} "${seg.text.slice(0, 24)}…" base=${base.contour}/routed=${seg.contour}`);
    }
  }

  const report = {
    runs: runIds,
    segment_count: segments.length,
    thresholds: { rise: "+1.0st", fall: "-1.0st", region: "문미 0.18s vs 직전 0.30s" },
    rule_based: Object.fromEntries(Object.entries(groups).map(([key, group]) => [key, {
      n: group.n, violation: group.violation, soft: group.soft,
      violation_rate: Number((group.violation / group.n).toFixed(3)),
      samples: group.samples,
    }])),
    paired: Object.fromEntries(Object.entries(paired).map(([key, pair]) => [key, {
      n: pair.n, routed_only_violation: pair.routed_only_violation,
      rate: Number((pair.routed_only_violation / Math.max(1, pair.n)).toFixed(3)),
      samples: pair.samples,
    }])),
    segments: segments.map(({ wav, ...rest }) => rest),
  };
  await writeJson(join(workDir, "prosody-report.json"), report);

  // pg 엔진 런은 결과가 제 자리(run_prosody_segments)로도 들어간다 — 런 기록은 백오피스 API(8788)다.
  const pgRuns = runIds.filter((runId) => engines.get(runId) === "pg");
  if (pgRuns.length) {
    const api = createRunCatalogApi();
    for (const runId of pgRuns) {
      const rows = segments
        .filter((seg) => seg.run === runId)
        .map((seg) => ({ id: seg.id, expect: seg.expect, contour: seg.contour, verdict: seg.verdict, delta_st: seg.final_delta_st }));
      await api.saveProsodyScores(runId, rows);
      console.log(`API 기록: run_prosody_segments ${rows.length}행 (run ${runId})`);
    }
  }

  const md = [
    `# 문미 억양 위반 리포트 (${runIds.length}개 런, 세그먼트 ${segments.length})`,
    "",
    "규칙: 판정의문문(?)=상승 기대, 평서문(.)=하강 기대. 의문사 의문문/말줄임/느낌표는 판정 제외.",
    "",
    "## A. 규칙 위반율 (그룹별)",
    "",
    "| 그룹 | 판정 대상 n | 위반 | soft(평탄) | 위반율 |",
    "|---|---|---|---|---|",
    ...Object.entries(report.rule_based).sort((a, b) => b[1].violation_rate - a[1].violation_rate)
      .map(([key, group]) => `| ${key} | ${group.n} | ${group.violation} | ${group.soft} | ${(group.violation_rate * 100).toFixed(1)}% |`),
    "",
    "## B. 짝 비교 — baseline은 정상인데 routed만 위반 (프로필 고질 결함 증거)",
    "",
    "| 프로필 | 짝 n | routed만 위반 | 비율 |",
    "|---|---|---|---|",
    ...Object.entries(report.paired).sort((a, b) => b[1].rate - a[1].rate)
      .map(([key, pair]) => `| ${key} | ${pair.n} | ${pair.routed_only_violation} | ${(pair.rate * 100).toFixed(1)}% |`),
    "",
    "## 위반 사례 (그룹별 최대 5개)",
    "",
    ...Object.entries(report.rule_based).flatMap(([key, group]) =>
      group.samples.length ? [`**${key}**`, ...group.samples.map((sample) => `- ${sample}`), ""] : []),
  ].join("\n");
  await writeFile(join(workDir, "prosody-report.md"), md);
  console.log(md);
  console.log(`\n상세: ${join(workDir, "prosody-report.json")}`);
}

// CLI로 직접 실행할 때만 동작 (임포트 시 실행 방지)
if (process.argv[1] && process.argv[1].endsWith("score-prosody-run.mjs")) {
  main().catch((error) => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
