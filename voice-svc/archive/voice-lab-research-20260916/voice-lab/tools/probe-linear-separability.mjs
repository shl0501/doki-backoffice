#!/usr/bin/env node
// 선형 프로브 — 사람 라벨(informed) 줄의 임베딩 위에 소프트맥스 회귀를
// 교차검증(기본 leave-one-out)으로 학습하고, informed 일치·천장 대비·허용 집합으로
// 채점해 linear-probe.json에 쓴다. 임베딩은 문장 해시 캐시에 쌓여 새 문장만 부르고,
// 학습에 난수가 없어 같은 입력이면 같은 결과가 나온다.
// 설계와 결과 표: voice-lab/docs/classification/embedding-design.md §8-6
//
// 사용:
//   node voice-lab/tools/probe-linear-separability.mjs --dry-run   # 신규 임베딩 수만 (키 불필요)
//   node voice-lab/tools/probe-linear-separability.mjs             # 실측정
//   [--provider=gemini] [--folds=0(=LOO)] [--epochs=200] [--lr=0.5] [--l2=0.01]
//   [--labels=…] [--draft=…] [--ceiling=…] [--cache=…] [--out=…]
//
// 임베딩 호출 수(캐시에 없는 문장 수)는 --dry-run이 낸다. LLM·Fish 호출 0.

import { mkdir } from "node:fs/promises";
import { dirname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { loadJson, loadRepoEnv, parseFlags, sha256, writeJson } from "#shared";
import { normalize } from "../lib/axis-embed-lib.mjs";
import { buildQueue, labelAgreement, verifyAgainstDraft } from "../evaluation/analysis/axis-label.mjs";
import { allowedSets, scorePredictions, scoredItems } from "../evaluation/analysis/embed-classifier.mjs";
import { majorityLabelDoc } from "../evaluation/analysis/label-ceiling.mjs";
import { PROBE_DEFAULTS, crossValidate } from "../evaluation/analysis/linear-probe.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PIPELINE_ROOT = resolve(HERE, "..");
const REPO_ROOT = resolve(PIPELINE_ROOT, "..");
loadRepoEnv(REPO_ROOT);

const args = parseFlags(process.argv.slice(2));

const provider = String(args.provider ?? "gemini"); // 기본 임베딩 제공자
const labelsPath = resolve(REPO_ROOT, String(args.labels ?? "voice-lab/data/axis-validation/labels.informed.json"));
const draftPath = resolve(REPO_ROOT, String(args.draft ?? "voice-lab/data/axis-validation/draft.json"));
const ceilingPath = resolve(REPO_ROOT, String(args.ceiling ?? "voice-lab/data/axis-validation/ceiling.json"));
const cachePath = resolve(REPO_ROOT, String(args.cache ?? `voice-lab/data/axis-validation/embed-cache.${provider}.json`));
const outPath = resolve(REPO_ROOT, String(args.out ?? "voice-lab/data/axis-validation/linear-probe.json"));

const hyper = {
  epochs: Number(args.epochs ?? PROBE_DEFAULTS.epochs),
  lr: Number(args.lr ?? PROBE_DEFAULTS.lr),
  l2: Number(args.l2 ?? PROBE_DEFAULTS.l2),
};

const pct = (part, total) => (total ? `${((part / total) * 100).toFixed(0)}%` : "—");
const relPath = (path) => relative(REPO_ROOT, path).replaceAll("\\", "/");

async function loadCache() {
  try {
    return await loadJson(cachePath);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
    return { provider, model: null, dimensions: null, vectors: {} };
  }
}

async function main() {
  const informedDoc = await loadJson(labelsPath);
  const draft = await loadJson(draftPath);
  const ceiling = await loadJson(ceilingPath);

  const queue = buildQueue(draft);
  const problems = verifyAgainstDraft(queue, informedDoc);
  if (problems.length) {
    console.error("라벨이 초안과 맞지 않습니다.\n");
    for (const problem of problems.slice(0, 10)) console.error(`  - ${problem}`);
    process.exitCode = 1;
    return;
  }

  const items = scoredItems(informedDoc);
  const classes = informedDoc.axes;
  const folds = Number(args.folds ?? 0) || items.length; // 0 = leave-one-out
  const cache = await loadCache();
  const missing = items.filter((item) => !cache.vectors[sha256(item.text)]);

  if (args.dry_run) {
    console.log(JSON.stringify({
      labels: relPath(labelsPath),
      cache: relPath(cachePath),
      out: relPath(outPath),
      provider,
      items: items.length,
      cached: items.length - missing.length,
      folds,
      hyper,
      archive_used: false,
      planned_embedding_calls: missing.length,
      planned_llm_calls: 0,
      planned_fish_calls: 0,
    }, null, 2));
    return;
  }

  if (missing.length) {
    const { createTextEmbedder, hasEmbeddingConfig } = await import("../lib/text-embed-client.mjs");
    if (!hasEmbeddingConfig(provider)) throw new Error(`${provider} 임베딩 키가 없습니다.`);
    const embedder = createTextEmbedder({ provider });
    console.log(`임베딩 ${missing.length}개 (캐시 적중 ${items.length - missing.length}) · ${embedder.model}`);
    const raw = await embedder.embed(missing.map((item) => item.text));
    missing.forEach((item, index) => {
      cache.vectors[sha256(item.text)] = raw[index];
    });
    cache.provider = provider;
    cache.model = embedder.model;
    cache.dimensions = embedder.dimensions;
    await mkdir(dirname(cachePath), { recursive: true });
    await writeJson(cachePath, cache);
  } else {
    console.log(`임베딩 캐시 적중 ${items.length}/${items.length} — API 호출 0`);
  }

  const vectors = new Map(items.map((item) => [item.id, normalize(cache.vectors[sha256(item.text)])]));
  const vectorOf = (item) => vectors.get(item.id);

  console.log(`학습: 소프트맥스 회귀 · ${folds}-폴드 교차검증 · epochs ${hyper.epochs} · lr ${hyper.lr} · l2 ${hyper.l2}`);
  const started = Date.now();
  const predictions = crossValidate({ items, vectorOf, classes, folds, ...hyper });
  const elapsed = ((Date.now() - started) / 1000).toFixed(1);

  const allowed = allowedSets(items, ceiling.votes);
  const score = scorePredictions(items, predictions, allowed);

  const ensembleDoc = majorityLabelDoc(ceiling.votes, classes, ceiling.generated_at);
  const ceilingAgreement = labelAgreement(queue, informedDoc, ensembleDoc);
  const ceilingRate = ceilingAgreement.compared ? ceilingAgreement.same / ceilingAgreement.compared : 0;

  console.log(`\n══ 선형 프로브 (${provider}) · ${elapsed}s ══`);
  console.log(`informed 일치: ${score.strict}/${score.n} (${pct(score.strict, score.n)})` +
    ` · 천장 대비 ${pct(score.strict_rate, ceilingRate)}` +
    ` · 허용 집합: ${score.allowed}/${score.n} (${pct(score.allowed, score.n)})`);
  console.log(`축별: ${classes.map((axis) => {
    const row = score.by_axis[axis];
    return row ? `${axis} ${row.strict}/${row.n}` : `${axis} —`;
  }).join(" · ")}`);
  const bias = Object.entries(score.predicted_counts).sort((a, b) => b[1] - a[1])
    .map(([axis, count]) => `${axis} ${count}`).join(" · ");
  console.log(`예측 분포: ${bias}`);
  const confusionRows = Object.entries(score.confusion)
    .flatMap(([human, got]) => Object.entries(got).map(([axis, count]) => ({ human, axis, count })))
    .sort((a, b) => b.count - a.count).slice(0, 6);
  if (confusionRows.length) {
    console.log(`갈린 자리: ${confusionRows.map((row) => `${row.human}→${row.axis} ${row.count}`).join(" · ")}`);
  }
  console.log(`\n비교: 최근접 앵커 최고 36%(§8-5) · 천장 ${pct(ceilingAgreement.same, ceilingAgreement.compared)}(§8-4) — ±6%p가 잡음 경계다(§8).`);

  const document = {
    generated_at: new Date().toISOString(),
    provider,
    model: cache.model,
    dimensions: cache.dimensions,
    labels: relPath(labelsPath),
    ceiling: relPath(ceilingPath),
    archive_used: false,
    folds,
    hyper,
    items: items.length,
    ceiling_rate: ceilingRate,
    strict: score.strict,
    strict_rate: score.strict_rate,
    allowed: score.allowed,
    allowed_rate: score.allowed_rate,
    by_axis: score.by_axis,
    predicted_counts: score.predicted_counts,
    confusion: score.confusion,
    margin_mean: score.margin_mean,
    predictions,
  };
  await mkdir(dirname(outPath), { recursive: true });
  await writeJson(outPath, document);
  console.log(`\n결과 → ${outPath}`);
  console.log("다음: 설계 문서 §8-6에 기록한다 (통과든 실패든).");
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
