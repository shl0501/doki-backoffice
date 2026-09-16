#!/usr/bin/env node
// 로컬 음원의 감정 분리도 점검 — 스트레스 런으로 축 centroid를 만들어 홀드아웃을
// 맞혀 보고, A/B 런의 같은 문장 baseline/routed 짝을 음향 지표와 SER 임베딩으로
// 비교한다. 외부 호출 0. 설계: voice-lab/docs/emotion/audio-probe.md
//
// 사용:
//   node voice-lab/tools/probe-emotion-audio.mjs --dry-run
//   node voice-lab/tools/probe-emotion-audio.mjs [--features=acoustic,ser]
//     [--set=3ai] [--reps=3] [--runs=6] [--json=<경로>]

import { readdir } from "node:fs/promises";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { ensureDirectory, parseFlags, pathExists, writeJson, loadJson } from "#shared";
import { EMOTION_IDS } from "../lib/emotion-map.mjs";
import { RESULTS_ROOT } from "../lib/paths.mjs";
import { buildEmotionCentroid, emotionEmbedClips, writeJsonl } from "../lib/embedding-client.mjs";
import { measureContours } from "../lib/prosody-client.mjs";
import {
  CONTRAST_FEATURES, axisAccuracy, centroidMatrix, chanceRate, collectPairs,
  featureContrast, pairDirection, runEligibility, splitFitTest,
} from "../evaluation/analysis/emotion-audio-probe.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const LAB_ROOT = resolve(HERE, "..");
const REPO_ROOT = resolve(LAB_ROOT, "..");

const args = parseFlags(process.argv.slice(2));

const SET = String(args.set ?? "3ai");
// 줄당 쓸 테이크 수.
const REPS = Number(args.reps ?? 3);
// 짝 비교에 쓸 A/B 런 수. 최근 것부터.
const RUN_LIMIT = Number(args.runs ?? 6);
const FEATURES = String(args.features ?? "acoustic,ser").split(",").map((f) => f.trim()).filter(Boolean);
// 이 런 id보다 앞선 A/B 런은 짝 비교에서 제외한다.
const MIN_RUN_ID = String(args.min_run ?? "20260808-003629");
// 스트레스 런 디렉터리는 `stress-<set>-*` 규칙을 따른다.
const STRESS_PREFIX = `stress-${SET}-`;
const workRoot = join(LAB_ROOT, "runs", `emotion-probe-${SET}`);

const pct = (value) => (Number.isFinite(value) ? `${Math.round(value * 100)}%` : "—");
const fmt = (value, digits = 3) => (Number.isFinite(value) ? value.toFixed(digits) : "—");

/** 스트레스 런의 클립 — 축별 기준점 재료. 줄당 앞쪽 REPS개만 쓴다. */
async function collectStressClips() {
  const dirs = await readdir(join(LAB_ROOT, "runs")).catch(() => []);
  const byAxis = {};
  for (const axis of EMOTION_IDS) {
    const candidates = dirs
      .map((name) => ({ name, match: new RegExp(`^${STRESS_PREFIX}${axis}-v(\\d+)$`).exec(name) }))
      .filter((entry) => entry.match)
      .sort((a, b) => Number(b.match[1]) - Number(a.match[1]));
    if (!candidates.length) { byAxis[axis] = { run: null, clips: [] }; continue; }
    const run = candidates[0].name;
    const wavDir = join(LAB_ROOT, "runs", run, "wav");
    const files = (await readdir(wavDir).catch(() => []))
      .filter((name) => /^l\d\d-r\d\d\.wav$/.test(name))
      .filter((name) => Number(name.slice(5, 7)) < REPS)
      .sort();
    byAxis[axis] = { run, clips: files.map((name) => ({ id: `${axis}:${basename(name, ".wav")}`, wav: join(wavDir, name) })) };
  }
  return byAxis;
}

/** A/B 런에서 같은 줄의 baseline/routed 짝과 wav 경로를 모은다. 최근 런부터 본다. */
async function collectPairedClips() {
  const resultsDir = RESULTS_ROOT;
  const runIds = (await readdir(resultsDir).catch(() => [])).sort().reverse();
  const runs = [];
  const rejected = [];
  for (const runId of runIds) {
    if (runs.length >= RUN_LIMIT) break;
    const manifestPath = join(resultsDir, runId, "manifest.json");
    const wavDir = join(resultsDir, runId, "speaker-scores", "wav");
    if (!(await pathExists(manifestPath)) || !(await pathExists(wavDir))) continue;
    const manifest = await loadJson(manifestPath);
    // 세트가 다르거나 현재 축 집합 밖의 값이 섞인 런은 제외 사유를 남긴다.
    const eligible = runEligibility(manifest, { set: SET, axisIds: EMOTION_IDS, minRunId: MIN_RUN_ID, runId });
    if (!eligible.ok) { rejected.push({ run: runId, reason: eligible.reason }); continue; }
    const pairs = collectPairs(manifest);
    if (!pairs.length) continue;
    const available = [];
    for (const pair of pairs) {
      const routed = join(wavDir, `${pair.routed_id}.wav`);
      const baseline = join(wavDir, `${pair.baseline_id}.wav`);
      if (await pathExists(routed) && await pathExists(baseline)) {
        available.push({ ...pair, routed_id: `${runId}:${pair.routed_id}`, baseline_id: `${runId}:${pair.baseline_id}`, routed_wav: routed, baseline_wav: baseline });
      }
    }
    if (available.length) runs.push({ runId, pairs: available });
  }
  return { runs, rejected };
}

function clipsOfPairs(runs) {
  const clips = [];
  for (const run of runs) {
    for (const pair of run.pairs) {
      clips.push({ id: pair.routed_id, wav: pair.routed_wav });
      clips.push({ id: pair.baseline_id, wav: pair.baseline_wav });
    }
  }
  return clips;
}

async function main() {
  const stress = await collectStressClips();
  const { runs: pairedRuns, rejected } = await collectPairedClips();
  const allPairs = pairedRuns.flatMap((run) => run.pairs);
  const stressClips = Object.values(stress).flatMap((entry) => entry.clips);
  const pairClips = clipsOfPairs(pairedRuns);

  if (args.dry_run) {
    console.log(JSON.stringify({
      set: SET,
      features: FEATURES,
      reps_per_line: REPS,
      work_dir: workRoot,
      axis_source: Object.fromEntries(Object.entries(stress).map(([axis, entry]) => [
        axis, { run: entry.run, clips: entry.clips.length },
      ])),
      paired_runs: pairedRuns.map((run) => ({ run: run.runId, pairs: run.pairs.length })),
      rejected_runs: rejected,
      paired_total: allPairs.length,
      clips_to_measure: stressClips.length + pairClips.length,
      chance_rate: chanceRate(EMOTION_IDS.length),
      planned_fish_calls: 0,
      planned_llm_calls: 0,
      planned_remote_embedding_calls: 0,
    }, null, 2));
    return;
  }

  await ensureDirectory(workRoot);
  if (rejected.length) {
    console.log(`제외한 A/B 런 ${rejected.length}개 — 세트가 다르거나 폐기된 축이 섞였다:`);
    for (const row of rejected.slice(0, 5)) console.log(`  ${row.run}  ${row.reason}`);
    if (rejected.length > 5) console.log(`  … 외 ${rejected.length - 5}개`);
    console.log("");
  }
  const missing = Object.entries(stress).filter(([, entry]) => !entry.clips.length).map(([axis]) => axis);
  if (missing.length) console.log(`⚠ 기준점 재료가 없는 축: ${missing.join(", ")}\n`);

  const report = { set: SET, generated_at: new Date().toISOString(), reps_per_line: REPS, features: {} };

  // ── acoustic ─────────────────────────────────────────────────────────────
  if (FEATURES.includes("acoustic")) {
    console.log(`══ 음향 특징 · 클립 ${stressClips.length + pairClips.length}개 ══`);
    const contours = await measureContours(
      [...stressClips, ...pairClips].map(({ id, wav }) => ({ id, wav })),
      join(workRoot, "acoustic"), "probe",
    );
    const features = Object.fromEntries(contours);
    const contrast = featureContrast(allPairs, features);
    report.features.acoustic = { measured: contours.size, contrast };

    console.log("\n── 같은 문장에서 감정 성우 − 중립 성우 (평균 차이) ──────────");
    console.log(`축            n   F0(Hz)  F0폭(st)  세기(dB)  거칢(dB)  속도(Hz)`);
    for (const axis of EMOTION_IDS) {
      const row = contrast[axis];
      if (!row) { console.log(`  ${axis.padEnd(13)} —`); continue; }
      const m = row.mean;
      console.log(
        `  ${axis.padEnd(13)}${String(row.total).padStart(3)}` +
        `${fmt(m.f0_median_hz, 1).padStart(9)}${fmt(m.f0_range_st, 2).padStart(10)}` +
        `${fmt(m.intensity_mean_db, 2).padStart(10)}${fmt(m.hnr_mean_db, 2).padStart(10)}` +
        `${fmt(m.voiced_rate_hz, 2).padStart(10)}`,
      );
    }
    console.log("  (중립이 기준점이라 neutral 행은 정의상 0에 가깝다)");
  }

  // ── ser ──────────────────────────────────────────────────────────────────
  if (FEATURES.includes("ser")) {
    console.log(`\n══ 감정 표현 임베딩 · 기준 ${stressClips.length}개 + 짝 ${pairClips.length}개 ══`);
    console.log("  (CPU에서 클립당 1~2초 걸립니다)");
    const serDir = join(workRoot, "ser");
    const { rows: stressRows } = await emotionEmbedClips(stressClips, serDir, "stress");
    const vectors = Object.fromEntries(stressRows.map((row) => [row.id, row.emb]));

    const idsByAxis = Object.fromEntries(Object.entries(stress).map(([axis, entry]) => [
      axis, entry.clips.map((clip) => clip.id).filter((id) => vectors[id]),
    ]));
    const { fit, test } = splitFitTest(idsByAxis);

    const centroids = {};
    for (const [axis, ids] of Object.entries(fit)) {
      if (ids.length < 2) continue;
      const embPath = join(serDir, `fit-${axis}.emb.jsonl`);
      await writeJsonl(embPath, ids.map((id) => ({ id, emb: vectors[id] })));
      const centroid = await buildEmotionCentroid(embPath, join(serDir, `fit-${axis}.centroid.json`));
      centroids[axis] = centroid.centroid;
    }

    const accuracy = axisAccuracy(test, vectors, centroids);
    const { matrix, closest } = centroidMatrix(centroids);

    let direction = null;
    if (pairClips.length) {
      const { rows: pairRows } = await emotionEmbedClips(pairClips, serDir, "pairs");
      for (const row of pairRows) vectors[row.id] = row.emb;
      direction = pairDirection(allPairs, vectors, centroids);
    }
    report.features.ser = { accuracy, centroid_matrix: matrix, closest_pair: closest, direction };

    const chance = chanceRate(Object.keys(centroids).length);
    console.log(`\n── ① 축 분리 (홀드아웃 ${accuracy.total}개, 무작위 ${pct(chance)}) ─────────`);
    console.log(`  전체 적중 ${accuracy.hits}/${accuracy.total} (**${pct(accuracy.rate)}**)`);
    for (const axis of EMOTION_IDS) {
      const bucket = accuracy.perAxis[axis];
      if (!bucket?.total) continue;
      const top = Object.entries(bucket.confusedWith).sort((a, b) => b[1] - a[1]).slice(0, 2)
        .map(([id, n]) => `${id} ${n}`).join(", ");
      console.log(`  ${axis.padEnd(13)} ${pct(bucket.hits / bucket.total).padStart(4)} (${bucket.hits}/${bucket.total})${top ? `  → ${top}` : ""}`);
    }
    console.log(`  가장 붙은 쌍: ${closest.pair?.join("↔") ?? "—"} ${fmt(closest.score)}`);
    console.log("  ⚠ 축마다 대사가 달라 텍스트 교란이 있다. ②가 진짜 판정이다.");

    if (direction) {
      console.log(`\n── ② 짝 비교 — routed가 중립보다 자기 축에 가까운가 ──────────`);
      console.log(`  전체 ${direction.closer}/${direction.total} (**${pct(direction.rate)}**) · 동전 던지기 = 50%`);
      for (const axis of EMOTION_IDS) {
        const bucket = direction.perAxis[axis];
        if (!bucket) continue;
        console.log(`  ${axis.padEnd(13)} ${pct(bucket.rate).padStart(4)} (${bucket.closer}/${bucket.total})  평균차 ${fmt(bucket.mean_delta, 4)}`);
      }
    }
  }

  const jsonPath = args.json ? resolve(REPO_ROOT, String(args.json)) : join(workRoot, "probe-report.json");
  await writeJson(jsonPath, report);
  console.log(`\n리포트 → ${jsonPath}`);
  console.log("\n판정: 이건 '감정이 맞다'가 아니라 '감정마다 다르게 읽힌다'까지다.");
  console.log("맞는지는 사람 귀가 정한다 — 채점 화면은 이미 있다(backoffice /runs/:id/blind).\n");
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
