#!/usr/bin/env node
// 임베딩 제공자 A/B — 사람 라벨(informed)이 붙은 줄을 앵커 변형별 최근접 매칭으로
// 분류하고 informed 일치·천장 대비·허용 집합 세 값으로 채점해 embed-probe.json에 쓴다.
// 설계와 결과 표: voice-lab/docs/classification/embedding-design.md §8-5
//
// 사용:
//   node voice-lab/tools/probe-embed-classifier.mjs --dry-run     # 호출 수만 (키 불필요)
//   node voice-lab/tools/probe-embed-classifier.mjs               # 실측정 (키 있는 제공자만)
//   [--providers=openai,gemini] [--labels=…] [--ceiling=…] [--profiles=…] [--out=…]
//
// 임베딩 호출 수는 --dry-run이 낸다. LLM·Fish 호출 0.

import { mkdir } from "node:fs/promises";
import { dirname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { loadJson, loadRepoEnv, parseFlags, writeJson } from "#shared";
import { bestMatch, normalize, subtractDirection } from "../lib/axis-embed-lib.mjs";
import { validateVoiceProfiles } from "#shared/voice-profiles";
import { loadVoiceProfiles } from "../lib/voice-catalog.mjs";
import { buildQueue, labelAgreement } from "../evaluation/analysis/axis-label.mjs";
import {
  ALLOWED_VOTE_FLOOR, ANCHOR_VARIANTS, AVOID_WEIGHT,
  allowedSets, buildAnchorTexts, scorePredictions, scoredItems,
} from "../evaluation/analysis/embed-classifier.mjs";
import { majorityLabelDoc } from "../evaluation/analysis/label-ceiling.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PIPELINE_ROOT = resolve(HERE, "..");
const REPO_ROOT = resolve(PIPELINE_ROOT, "..");
loadRepoEnv(REPO_ROOT);

const args = parseFlags(process.argv.slice(2));

const draftPath = resolve(REPO_ROOT, String(args.draft ?? "voice-lab/data/axis-validation/draft.json"));
const labelsPath = resolve(REPO_ROOT, String(args.labels ?? "voice-lab/data/axis-validation/labels.informed.json"));
const ceilingPath = resolve(REPO_ROOT, String(args.ceiling ?? "voice-lab/data/axis-validation/ceiling.json"));
const profilePath = args.profiles ? resolve(REPO_ROOT, String(args.profiles)) : null;
const outPath = resolve(REPO_ROOT, String(args.out ?? "voice-lab/data/axis-validation/embed-probe.json"));
const providers = String(args.providers ?? "openai,gemini").split(",").map((name) => name.trim()).filter(Boolean);

const pct = (part, total) => (total ? `${((part / total) * 100).toFixed(0)}%` : "—");
const relPath = (path) => relative(REPO_ROOT, path).replaceAll("\\", "/");

async function main() {
  const { config, snapshot } = await loadVoiceProfiles({ path: profilePath, set: args.set ?? "1-ai" });
  const profiles = config.profiles;

  const informedDoc = await loadJson(labelsPath);
  const ceiling = await loadJson(ceilingPath);
  const draft = await loadJson(draftPath);

  const items = scoredItems(informedDoc);
  const anchors = buildAnchorTexts(profiles);
  const allowed = allowedSets(items, ceiling.votes);
  const wideLines = Object.values(allowed).filter((set) => set.length > 1).length;

  // 천장은 ceiling.json에 저장된 표에서 그때마다 다시 계산한다.
  const queue = buildQueue(draft);
  const ensembleDoc = majorityLabelDoc(ceiling.votes, informedDoc.axes, ceiling.generated_at);
  const ceilingAgreement = labelAgreement(queue, informedDoc, ensembleDoc);
  const ceilingRate = ceilingAgreement.compared ? ceilingAgreement.same / ceilingAgreement.compared : 0;

  const anchorTexts = new Set();
  for (const anchor of anchors) {
    for (const text of Object.values(anchor.variants)) anchorTexts.add(text);
    if (anchor.avoid) anchorTexts.add(anchor.avoid);
  }
  const uniqueTexts = [...new Set([...items.map((item) => item.text), ...anchorTexts])];

  if (args.dry_run) {
    console.log(JSON.stringify({
      labels: relPath(labelsPath),
      ceiling: relPath(ceilingPath),
      out: relPath(outPath),
      providers,
      items: items.length,
      anchor_texts: anchorTexts.size,
      variants: [...Object.keys(ANCHOR_VARIANTS), "labels+desc-avoid"],
      allowed_wide_lines: wideLines, // 허용 집합이 사람 라벨보다 넓은 줄 수
      ceiling_rate: Number(ceilingRate.toFixed(4)),
      archive_used: false,
      planned_embedding_calls_per_provider: uniqueTexts.length,
      planned_embedding_calls_total: uniqueTexts.length * providers.length,
      planned_llm_calls: 0,
      planned_fish_calls: 0,
    }, null, 2));
    return;
  }

  const { createTextEmbedder, hasEmbeddingConfig } = await import("../lib/text-embed-client.mjs");
  const results = {};

  for (const provider of providers) {
    if (!hasEmbeddingConfig(provider)) {
      console.log(`[${provider}] 키가 없어 건너뜁니다.`);
      continue;
    }
    const embedder = createTextEmbedder({ provider });
    console.log(`══ ${provider} · ${embedder.model} · 텍스트 ${uniqueTexts.length}개 ══`);
    const raw = await embedder.embed(uniqueTexts);
    const vecOf = new Map(uniqueTexts.map((text, index) => [text, normalize(raw[index])]));

    const variantResults = {};
    const variantNames = [...Object.keys(ANCHOR_VARIANTS), "labels+desc-avoid"];
    for (const variant of variantNames) {
      // bestMatch는 후보를 {축id: 벡터} 객체로 받는다 (probe-axis-separability와 동일).
      const candidates = Object.fromEntries(anchors.map((anchor) => {
        if (variant === "labels+desc-avoid") {
          const base = vecOf.get(anchor.variants["labels+desc"]);
          return [anchor.axis, anchor.avoid ? subtractDirection(base, vecOf.get(anchor.avoid), AVOID_WEIGHT) : base];
        }
        return [anchor.axis, vecOf.get(anchor.variants[variant])];
      }));
      const predictions = items.map((item) => {
        const match = bestMatch(vecOf.get(item.text), candidates);
        return { id: item.id, predicted: match.id, margin: match.margin };
      });
      const score = scorePredictions(items, predictions, allowed);
      variantResults[variant] = { ...score, predictions };

      console.log(`\n─ ${variant} ─`);
      console.log(`  informed 일치: ${score.strict}/${score.n} (${pct(score.strict, score.n)})` +
        ` · 천장 대비 ${pct(score.strict_rate, ceilingRate)}` +
        ` · 허용 집합: ${score.allowed}/${score.n} (${pct(score.allowed, score.n)})`);
      console.log(`  축별: ${informedDoc.axes.map((axis) => {
        const row = score.by_axis[axis];
        return row ? `${axis} ${row.strict}/${row.n}` : `${axis} —`;
      }).join(" · ")}`);
      const bias = Object.entries(score.predicted_counts).sort((a, b) => b[1] - a[1])
        .map(([axis, count]) => `${axis} ${count}`).join(" · ");
      console.log(`  예측 분포(편향): ${bias}`);
      const confusionRows = Object.entries(score.confusion)
        .flatMap(([human, got]) => Object.entries(got).map(([axis, count]) => ({ human, axis, count })))
        .sort((a, b) => b.count - a.count).slice(0, 5);
      if (confusionRows.length) {
        console.log(`  갈린 자리: ${confusionRows.map((row) => `${row.human}→${row.axis} ${row.count}`).join(" · ")}`);
      }
    }
    results[provider] = { model: embedder.model, dimensions: embedder.dimensions, variants: variantResults };
  }

  if (!Object.keys(results).length) throw new Error("실행된 제공자가 없습니다 (키 확인).");

  const document = {
    generated_at: new Date().toISOString(),
    labels: relPath(labelsPath),
    ceiling: relPath(ceilingPath),
    profiles_snapshot: { set: snapshot.set, sha256: snapshot.sha256, captured_at: snapshot.captured_at },
    archive_used: false,
    ceiling_rate: ceilingRate,
    allowed_vote_floor: ALLOWED_VOTE_FLOOR,
    allowed_sets: allowed,
    items: items.length,
    results,
  };
  await mkdir(dirname(outPath), { recursive: true });
  await writeJson(outPath, document);

  console.log(`\n천장(다수결): ${pct(ceilingAgreement.same, ceilingAgreement.compared)} — 위 수치는 이 대비로 읽는다.`);
  console.log(`⚠ ±6%p가 잡음 경계다(§8) — 5%p 차이로 제공자를 고르지 않는다.`);
  console.log(`\n결과 → ${outPath}`);
  console.log("다음: 설계 문서 §8-5에 기록한다.");
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
