#!/usr/bin/env node
// 감정 기준표 생성기 — 사람 배우가 연기한 병렬 수록 코퍼스에서 (감정 − 중립) 짝 차이와
// 반복 녹음짝 잡음 바닥을 재서 data/emotion-reference/emotion-reference.<코퍼스>.json에 쓴다.
// 입력 음원(`voice-lab/corpora/`)은 커밋되지 않고 산출물에는 수치와 출처만 남는다.
// 외부 호출 0 — 로컬 ffmpeg와 로컬 Python만 쓴다.
// 설계: voice-lab/docs/emotion/reference.md
//
// 사용:
//   node voice-lab/tools/build-emotion-reference.mjs --dry-run
//   node voice-lab/tools/build-emotion-reference.mjs [--corpus=ravdess]
//     [--dir=voice-lab/corpora/ravdess] [--out=voice-lab/data/emotion-reference/emotion-reference.ravdess.json]

import { readdir } from "node:fs/promises";
import { basename, dirname, extname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { ensureDirectory, parseFlags, pathExists, writeJson } from "#shared";
import { toWav16kMono } from "../lib/ffmpeg-client.mjs";
import { measureContours } from "../lib/prosody-client.mjs";
import { AXIS_AROUSAL } from "../lib/emotion-gate.mjs";
import {
  AROUSAL_FEATURES, AXIS_TO_CORPUS_EMOTION, CORPUS_ADAPTERS, REFERENCE_FEATURES,
  axesWithoutReference, buildNeutralPairs, buildRepetitionPairs, pairedDifferences,
  repetitionNoiseFloor, summarizeBucket,
} from "../lib/emotion-reference.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const LAB_ROOT = resolve(HERE, "..");
const REPO_ROOT = resolve(LAB_ROOT, "..");

const args = parseFlags(process.argv.slice(2));

const CORPUS_ID = String(args.corpus ?? "ravdess");
const adapter = CORPUS_ADAPTERS[CORPUS_ID];
if (!adapter) {
  console.error(`모르는 코퍼스: ${CORPUS_ID} (아는 것: ${Object.keys(CORPUS_ADAPTERS).join(", ")})`);
  process.exit(1);
}

const corpusDir = resolve(REPO_ROOT, String(args.dir ?? `voice-lab/corpora/${CORPUS_ID}`));
const workRoot = join(LAB_ROOT, "runs", `emotion-reference-${CORPUS_ID}`);
const outPath = resolve(REPO_ROOT, String(
  args.out ?? `voice-lab/data/emotion-reference/emotion-reference.${CORPUS_ID}.json`,
));

const fmt = (value, digits = 2) => (Number.isFinite(value) ? value.toFixed(digits) : "—");

/** 코퍼스 디렉터리를 훑어 어댑터가 알아보는 wav만 모은다. */
async function collectEntries(dir) {
  const entries = [];
  const skipped = [];
  async function walk(current) {
    for (const item of await readdir(current, { withFileTypes: true })) {
      const path = join(current, item.name);
      if (item.isDirectory()) { await walk(path); continue; }
      if (extname(item.name).toLowerCase() !== ".wav") continue;
      const meta = adapter.parse(item.name);
      if (!meta) { skipped.push(item.name); continue; }
      entries.push({ id: basename(item.name, extname(item.name)), source: path, ...meta });
    }
  }
  await walk(dir);
  return { entries, skipped };
}

/** 동시 실행 상한을 지키는 작은 풀. 결과는 입력 순서로 되돌린다. */
async function mapPool(items, limit, worker) {
  const results = new Array(items.length);
  let index = 0;
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (index < items.length) {
      const current = index++;
      results[current] = await worker(items[current], current);
    }
  }));
  return results;
}

async function main() {
  if (!(await pathExists(corpusDir))) {
    console.error(`코퍼스 디렉터리가 없습니다: ${corpusDir}`);
    console.error(`받는 법: ${adapter.source}`);
    process.exit(1);
  }

  const { entries, skipped } = await collectEntries(corpusDir);
  const { pairs, unpaired, neutral_count } = buildNeutralPairs(entries, { neutralLabel: adapter.neutral_label });

  // 짝에 실제로 쓰이는 클립만 측정 대상으로 남긴다.
  const usedIds = new Set(pairs.flatMap((pair) => [pair.neutral_id, pair.target_id]));
  const used = entries.filter((entry) => usedIds.has(entry.id));

  const byEmotion = {};
  for (const entry of entries) byEmotion[entry.emotion] = (byEmotion[entry.emotion] ?? 0) + 1;

  if (args.dry_run) {
    console.log(JSON.stringify({
      tool: "build-emotion-reference",
      corpus: { id: adapter.id, language: adapter.language, license: adapter.license, source: adapter.source },
      corpus_dir: corpusDir,
      our_voices_used: false,     // 기준을 우리 성우가 아닌 외부 코퍼스에서 뽑았다는 표시
      wav_found: entries.length,
      skipped_files: skipped.length,
      clips_by_emotion: byEmotion,
      neutral_anchors: neutral_count,
      pairs: pairs.length,
      unpaired: unpaired.length,
      clips_to_measure: used.length,
      axes_without_reference: axesWithoutReference(CORPUS_ID),
      writes: [workRoot, outPath],
      planned_fish_calls: 0, planned_llm_calls: 0, planned_remote_embedding_calls: 0,
    }, null, 2));
    return;
  }

  console.log(`══ ${adapter.id} (${adapter.language}) · ${adapter.note} ══`);
  console.log(`  wav ${entries.length}개 · 중립 기준점 ${neutral_count}개 · 짝 ${pairs.length}개`);
  if (skipped.length) console.log(`  형식이 안 맞아 건너뛴 파일 ${skipped.length}개`);
  if (unpaired.length) console.log(`  짝을 못 맺어 버린 클립 ${unpaired.length}개`);

  // ── 16kHz mono 변환 (우리 클립의 측정 조건과 같게 맞춘다) ──────────────
  // 변환분은 캐시하고 이미 있으면 건너뛴다.
  const wavDir = join(workRoot, "wav16k");
  await ensureDirectory(wavDir);
  console.log(`\n── 16kHz mono 변환 ${used.length}개 ──`);
  let converted = 0;
  await mapPool(used, 4, async (entry) => {
    entry.wav = join(wavDir, `${entry.id}.wav`);
    if (!(await pathExists(entry.wav))) { await toWav16kMono(entry.source, entry.wav); converted += 1; }
  });
  console.log(`  새로 변환 ${converted}개 · 캐시 ${used.length - converted}개`);

  // ── 음향 측정 ──────────────────────────────────────────────────────────
  console.log(`\n── 음향 측정 ${used.length}개 (로컬 Python) ──`);
  const started = Date.now();
  const measurements = await measureContours(
    used.map(({ id, wav }) => ({ id, wav })), join(workRoot, "acoustic"), "reference",
  );
  const failed = [...measurements.values()].filter((row) => !row.ok).length;
  console.log(`  측정 ${measurements.size}개 · 실패 ${failed}개 · ${Math.round((Date.now() - started) / 1000)}초`);

  // ── 짝 차이 집계 ───────────────────────────────────────────────────────
  const buckets = pairedDifferences(pairs, measurements, REFERENCE_FEATURES);
  const summaries = [...buckets.values()].map((bucket) => summarizeBucket(bucket, REFERENCE_FEATURES));
  summaries.sort((a, b) => a.emotion.localeCompare(b.emotion) || String(a.intensity).localeCompare(String(b.intensity)));

  // ── 반복짝 잡음 바닥 ───────────────────────────────────────────────────
  // 같은 배우·문장·감정·강도의 재수록 쌍 |차이|. 중립 짝만의 값과 전체 pooled 값을
  // 함께 낸다. 쓰임: voice-lab/docs/emotion/calibration.md §1
  const { pairs: repPairs, unpaired: repUnpaired } = buildRepetitionPairs(entries);
  const neutralRepPairs = repPairs.filter((pair) => pair.emotion === adapter.neutral_label);
  const noiseNeutral = repetitionNoiseFloor(neutralRepPairs, measurements, REFERENCE_FEATURES);
  const noisePooled = repetitionNoiseFloor(repPairs, measurements, REFERENCE_FEATURES);

  console.log(`\n── 반복 녹음짝 잡음 바닥 (같은 배우·문장·감정의 재수록 |차이|) ──`);
  console.log(`  반복짝 ${repPairs.length}개 (중립만 ${neutralRepPairs.length}개) · 짝 못 맺은 조합 ${repUnpaired.length}`);
  console.log(`  지표                     중립 중앙값   중립 p75   전체 중앙값`);
  for (const feature of REFERENCE_FEATURES) {
    const n = noiseNeutral[feature];
    const p = noisePooled[feature];
    console.log(
      `  ${feature.padEnd(22)}${fmt(n.median_abs).padStart(9)}${fmt(n.p75_abs).padStart(11)}${fmt(p.median_abs).padStart(12)}`,
    );
  }
  console.log(`  → min_delta 후보 = 중립 반복짝 |차이| 중앙값 — "테이크 잡음을 넘게 움직였는가"`);

  // ── 표 ─────────────────────────────────────────────────────────────────
  console.log(`\n── 같은 배우·같은 문장에서 (감정 − 중립) 중앙값 ──────────────`);
  console.log(`감정         강도     짝    F0(Hz)   기복(st)   세기(dB)   거칢(dB)   속도(Hz)`);
  for (const row of summaries) {
    const f = row.per_feature;
    console.log(
      `  ${row.emotion.padEnd(11)}${String(row.intensity ?? "-").padEnd(8)}${String(row.pairs).padStart(4)}`
      + fmt(f.f0_median_hz?.median, 1).padStart(10)
      + fmt(f.f0_range_st?.median).padStart(11)
      + fmt(f.intensity_mean_db?.median).padStart(11)
      + fmt(f.hnr_mean_db?.median).padStart(11)
      + fmt(f.voiced_rate_hz?.median).padStart(11),
    );
  }

  console.log(`\n── 각성 지표 부호 일치율 (짝 중 몇 %가 같은 방향으로 움직였나) ──`);
  console.log(`감정         강도    ${AROUSAL_FEATURES.map((f) => f.padStart(20)).join("")}`);
  for (const row of summaries) {
    const cells = AROUSAL_FEATURES.map((feature) => {
      const cell = row.per_feature[feature];
      if (!cell?.n) return "—".padStart(20);
      const arrow = cell.sign_direction > 0 ? "↑" : cell.sign_direction < 0 ? "↓" : "·";
      const star = cell.p_sign < 0.001 ? "***" : cell.p_sign < 0.01 ? "**" : cell.p_sign < 0.05 ? "*" : "";
      return `${arrow}${Math.round(cell.sign_rate * 100)}%${star}`.padStart(20);
    });
    console.log(`  ${row.emotion.padEnd(11)}${String(row.intensity ?? "-").padEnd(7)}${cells.join("")}`);
  }
  console.log(`  ↑↓ 는 짝의 다수가 움직인 방향. * p<.05  ** p<.01  *** p<.001 (두쪽 정확 부호검정)`);

  // ── 문헌 방향과의 대조 ─────────────────────────────────────────────────
  console.log(`\n── 문헌이 말한 방향과 사람 배우가 실제로 낸 방향 ──────────────`);
  const mapping = AXIS_TO_CORPUS_EMOTION[CORPUS_ID] ?? {};
  for (const [axis, corpusEmotion] of Object.entries(mapping)) {
    if (axis === "neutral") continue;
    const expected = AXIS_AROUSAL[axis]?.direction;
    if (!corpusEmotion) {
      console.log(`  ${axis.padEnd(13)} 외부 기준 없음 — 표준 감정 범주가 아니다. 방향(${expected > 0 ? "↑" : "↓"})만 남는다`);
      continue;
    }
    const row = summaries.find((s) => s.emotion === corpusEmotion && s.intensity !== "strong");
    if (!row) { console.log(`  ${axis.padEnd(13)} ${corpusEmotion}: 짝 없음`); continue; }
    const agree = AROUSAL_FEATURES.filter((feature) => {
      const cell = row.per_feature[feature];
      return cell?.n && cell.sign_direction === expected && cell.p_sign < 0.05;
    });
    console.log(
      `  ${axis.padEnd(13)} ${corpusEmotion.padEnd(10)} 기대 ${expected > 0 ? "↑" : "↓"}`
      + ` · 각성 3지표 중 ${agree.length}개 일치 (${agree.join(", ") || "없음"})`,
    );
  }

  // ── 저장 ───────────────────────────────────────────────────────────────
  const report = {
    tool: "build-emotion-reference",
    generated_at: new Date().toISOString(),
    corpus: {
      id: adapter.id, language: adapter.language, license: adapter.license,
      source: adapter.source, note: adapter.note,
    },
    our_voices_used: false,
    method: {
      unit: "같은 배우·같은 문장·같은 회차에서 (감정 − 중립)",
      measured_at: "16kHz mono (우리 클립과 같은 조건으로 맞춤)",
      statistic: "중앙값과 사분위 — 배우마다 연기 강도가 달라 분포가 늘어진다",
      test: "두쪽 정확 부호검정",
      features: REFERENCE_FEATURES,
      arousal_features: AROUSAL_FEATURES,
      direction_source: "emotion-gate.mjs AXIS_AROUSAL (eGeMAPS · Juslin & Laukka)",
    },
    counts: {
      wav_found: entries.length, skipped_files: skipped.length,
      neutral_anchors: neutral_count, pairs: pairs.length,
      unpaired: unpaired.length, measured: measurements.size, measure_failed: failed,
      repetition_pairs: repPairs.length, repetition_pairs_neutral: neutralRepPairs.length,
    },
    // 게이트 min_delta가 인용하는 잡음 바닥.
    repetition_noise: {
      unit: "같은 배우·같은 문장·같은 감정·같은 강도의 재수록 |차이|",
      neutral: noiseNeutral,
      pooled: noisePooled,
    },
    axes_without_reference: axesWithoutReference(CORPUS_ID),
    axis_mapping: mapping,
    emotions: summaries,
    limits: [
      "이 표는 **크기의 출처**일 뿐 게이트 임계가 아니다. 임계로 승격하려면 사람 청취 보정이 남는다.",
      "언어가 다르다. 각성 지표는 언어를 비교적 덜 타지만 정서가는 그렇지 않다 — 이 표도 각성만 믿는다.",
      "affectionate·wistful은 표준 감정 범주가 아니라 어느 코퍼스에도 없다. 인접 감정으로 대리하지 않고 비워 둔다.",
      "연기된 감정이지 자연 발화가 아니다. 배우는 감정을 과장하는 경향이 있어 크기가 상한 쪽으로 치우칠 수 있다.",
      "음원은 재배포하지 않는다. 이 파일에 담긴 것은 측정 수치와 출처뿐이다.",
    ],
  };
  await ensureDirectory(dirname(outPath));
  await writeJson(outPath, report);
  console.log(`\n기준표 → ${outPath}`);
  console.log(`빈 축: ${report.axes_without_reference.join(", ") || "없음"}`);
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
