#!/usr/bin/env node
// 라벨 천장 측정 — 검증셋 대본에 Gemini 앙상블(3모델 8표)을 돌려 사람(informed)
// 라벨과의 다수결·소프트·축별 일치율을 재고, 줄 단위 표 분포를 ceiling.json에 남긴다.
// --stats는 저장된 표만 다시 읽어 분석한다(호출 0).
// 설계와 결과 표: voice-lab/docs/classification/embedding-design.md §8-4
//
// 사용:
//   node voice-lab/tools/probe-label-ceiling.mjs --dry-run   # 호출 수만 (키 불필요, 과금 0)
//   node voice-lab/tools/probe-label-ceiling.mjs             # 실측정 (GEMINI_API_KEY 필요)
//   node voice-lab/tools/probe-label-ceiling.mjs --stats     # 저장된 표로 분석만 (과금 0)
//   [--draft=…] [--labels=…] [--blind-labels=…] [--profiles=…] [--out=…]
//
// LLM 호출 수(대본 수 × 8, 재시도 포함 최악치)는 --dry-run이 낸다. Fish·임베딩 0.
// 대본 하나가 끝날 때마다 ceiling.json을 다시 쓴다.

import { mkdir } from "node:fs/promises";
import { dirname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { loadJson, loadRepoEnv, parseFlags, writeJson } from "#shared";
import { requestClassification } from "../lib/classification-client.mjs";
import { GEMINI_OPENAI_BASE_URL } from "../lib/chat-request-lib.mjs";
import { validateVoiceProfiles } from "#shared/voice-profiles";
import { loadVoiceProfiles } from "../lib/voice-catalog.mjs";
import { buildQueue, labelAgreement, verifyAgainstDraft } from "../evaluation/analysis/axis-label.mjs";
import {
  ENSEMBLE_RUNS, ENSEMBLE_SPEC, SPLIT_SHARE, axisAgreement, flippedLines,
  majorityLabelDoc, planEnsemble, sanitizeLines, softAgreement, splitOverlap, tallyVotes,
} from "../evaluation/analysis/label-ceiling.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PIPELINE_ROOT = resolve(HERE, "..");
const REPO_ROOT = resolve(PIPELINE_ROOT, "..");
loadRepoEnv(REPO_ROOT);

const args = parseFlags(process.argv.slice(2));

const draftPath = resolve(REPO_ROOT, String(args.draft ?? "voice-lab/data/axis-validation/draft.json"));
const labelsPath = resolve(REPO_ROOT, String(args.labels ?? "voice-lab/data/axis-validation/labels.informed.json"));
const blindLabelsPath = resolve(REPO_ROOT, String(args.blind_labels ?? "voice-lab/data/axis-validation/labels.blind.json"));
const profilePath = args.profiles ? resolve(REPO_ROOT, String(args.profiles)) : null;
const outPath = resolve(REPO_ROOT, String(args.out ?? "voice-lab/data/axis-validation/ceiling.json"));

// 동시 호출 상한 (제공자 rate limit에 맞춘 값).
const CONCURRENCY = 4;

const pct = (part, total) => (total ? `${((part / total) * 100).toFixed(0)}%` : "—");
const relPath = (path) => relative(REPO_ROOT, path).replaceAll("\\", "/");

/** 동시 실행 한도를 지키는 최소 풀. 순서는 입력 순으로 되돌린다. */
async function runPool(items, limit, worker) {
  const results = new Array(items.length);
  let cursor = 0;
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (cursor < items.length) {
      const index = cursor;
      cursor += 1;
      results[index] = await worker(items[index], index);
    }
  }));
  return results;
}

function accumulateUsage(byModel, model, usage) {
  const row = (byModel[model] ??= { calls: 0, input_tokens: 0, output_tokens: 0, total_tokens: 0 });
  row.calls += 1;
  row.input_tokens += usage?.input_tokens ?? 0;
  row.output_tokens += usage?.output_tokens ?? 0;
  row.total_tokens += usage?.total_tokens ?? 0;
}

const voteLine = (entry) => Object.entries(entry.votes)
  .sort((a, b) => b[1] - a[1]).map(([axis, count]) => `${axis} ${count}`).join(" · ");

// ── 분석 (--stats · 실측정 직후 공용, 과금 0) ──────────────────────────────

async function printStats(queue, informedDoc, ceiling) {
  const votes = ceiling.votes ?? {};
  const voteCount = Object.keys(votes).length;
  if (!voteCount) {
    console.log("표가 없습니다. 먼저 실측정을 돌리세요 (--dry-run으로 호출 수 확인부터).");
    return;
  }

  const ensembleDoc = majorityLabelDoc(votes, informedDoc.axes, ceiling.generated_at);
  const hard = labelAgreement(queue, informedDoc, ensembleDoc);
  const soft = softAgreement(votes, informedDoc);
  const ties = Object.values(votes).filter((entry) => entry.tie).length;

  console.log(`\n══ 라벨 천장 — 사람(informed) ↔ 앙상블 ${ENSEMBLE_RUNS}표 ══`);
  console.log(`다수결 천장: ${hard.same}/${hard.compared} (${pct(hard.same, hard.compared)})` +
    (ties ? `  · 동표 ${ties}줄(비교 제외 — 보수적)` : ""));
  console.log(`소프트 천장: 사람 답이 표의 평균 ${(soft.mean_share * 100).toFixed(0)}%를 받음 (${soft.lines}줄)`);

  const confusionRows = Object.entries(hard.confusion)
    .flatMap(([human, got]) => Object.entries(got).map(([axis, n]) => ({ human, axis, n })))
    .sort((a, b) => b.n - a.n).slice(0, 8);
  if (confusionRows.length) {
    console.log("갈린 자리 (사람 → 앙상블 다수결):");
    for (const row of confusionRows) console.log(`  ${row.human} → ${row.axis}  ${row.n}줄`);
  }

  console.log("\n축별 (분모 = 사람 라벨):");
  const byAxis = axisAgreement(votes, informedDoc);
  for (const axis of informedDoc.axes) {
    const row = byAxis[axis];
    if (!row) continue;
    console.log(`  ${axis.padEnd(13)} ${row.same}/${row.lines} (${pct(row.same, row.lines)})` +
      (row.tied ? ` · 동표 ${row.tied}` : ""));
  }

  // 1차(blind) 라벨이 있으면 "사람 뒤집힘 × 앙상블 갈림" 판정표를 함께 낸다.
  let blindDoc = null;
  try {
    blindDoc = await loadJson(blindLabelsPath);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  if (blindDoc) {
    const flipped = flippedLines(blindDoc, informedDoc);
    const { table, split_ids } = splitOverlap(votes, flipped, informedDoc);
    console.log(`\n── 복합감정 가설 (갈린 줄 = 최다 득표 ${SPLIT_SHARE * 8}표 미만) ──`);
    console.log(`                 앙상블 갈림   앙상블 확고`);
    console.log(`  사람 뒤집음      ${String(table.flipped_split).padStart(4)}        ${String(table.flipped_solid).padStart(4)}`);
    console.log(`  사람 유지        ${String(table.stable_split).padStart(4)}        ${String(table.stable_solid).padStart(4)}`);
    console.log("  좌상이 크면: 문장이 원래 애매하다(허용 집합 채점 후보). 좌하가 크면: AI 쪽 약점.");
    if (split_ids.length) {
      console.log(`\n  갈린 줄 ${split_ids.length}개:`);
      for (const id of split_ids) {
        const entry = votes[id];
        const human = informedDoc.labels[id];
        console.log(`    ${id.padEnd(8)} 사람 ${human.axis.padEnd(13)} 표: ${voteLine(entry)}`);
        console.log(`             "${entry.text}"`);
      }
    }
  } else {
    console.log("\n(1차 라벨 파일이 없어 복합감정 판정표는 생략)");
  }

  if (ceiling.failures?.length) {
    console.log(`\n실패 슬롯 ${ceiling.failures.length}건 — 해당 줄의 표는 실제 응답 수 기준이다:`);
    for (const failure of ceiling.failures) console.log(`  ${failure.script_id} · ${failure.model}: ${failure.error}`);
  }
  console.log(`\n표 → ${outPath}\n`);
}

// ── main ───────────────────────────────────────────────────────────────────

async function main() {
  const { config, snapshot } = await loadVoiceProfiles({ path: profilePath, set: args.set ?? "1-ai" });
  const profiles = config.profiles;

  const draft = await loadJson(draftPath);
  const queue = buildQueue(draft);
  const informedDoc = await loadJson(labelsPath);

  // 초안과 라벨 원문이 어긋나면 천장 계산이 유효하지 않으므로 중단한다.
  const problems = verifyAgainstDraft(queue, informedDoc);
  if (problems.length) {
    console.error("informed 라벨이 지금 초안과 맞지 않습니다.\n");
    for (const problem of problems.slice(0, 10)) console.error(`  - ${problem}`);
    process.exitCode = 1;
    return;
  }

  if (args.stats) {
    let ceiling;
    try {
      ceiling = await loadJson(outPath);
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
      console.log(`아직 측정 결과가 없습니다 (${relPath(outPath)}).`);
      console.log("호출 수 확인: node voice-lab/tools/probe-label-ceiling.mjs --dry-run");
      return;
    }
    await printStats(queue, informedDoc, ceiling);
    return;
  }

  const plan = planEnsemble(draft, informedDoc);

  if (args.dry_run) {
    console.log(JSON.stringify({
      draft: relPath(draftPath),
      labels: relPath(labelsPath),
      out: relPath(outPath),
      ensemble: ENSEMBLE_SPEC,
      scripts: plan.scripts,
      skipped: plan.skipped, // 전 줄이 excluded라 호출하지 않는 대본
      archive_used: false,
      planned_llm_calls: plan.calls,
      planned_llm_calls_worst_case: plan.worst_case,
      planned_embedding_calls: 0,
      planned_fish_calls: 0,
    }, null, 2));
    return;
  }

  // 앙상블 세 모델이 전부 Gemini다 — 클라이언트 하나로 모델만 바꿔 부른다.
  const apiKey = process.env.GEMINI_API_KEY;
  if (!apiKey) throw new Error("GEMINI_API_KEY가 없습니다.");
  const { default: OpenAI } = await import("openai");
  const client = new OpenAI({ apiKey, baseURL: GEMINI_OPENAI_BASE_URL });

  const scriptById = new Map(draft.scripts.map((script) => [script.id, script]));
  const slots = ENSEMBLE_SPEC.flatMap((entry) =>
    Array.from({ length: entry.runs }, () => entry.model));

  console.log(`══ 라벨 천장 측정 · 대본 ${plan.scripts.length}편 × ${ENSEMBLE_RUNS}표 = ${plan.calls}회 ══`);
  if (plan.skipped.length) console.log(`  (건너뜀: ${plan.skipped.join(", ")} — 전 줄 excluded)`);

  const runs = [];
  const failures = [];
  const usageByModel = {};

  const save = async () => {
    const document = {
      generated_at: new Date().toISOString(),
      ensemble: ENSEMBLE_SPEC,
      profiles_snapshot: { set: snapshot.set, sha256: snapshot.sha256, captured_at: snapshot.captured_at },
      draft_generated_at: draft.generated_at,
      compared_labels: relPath(labelsPath),
      archive_used: false,
      scripts_planned: plan.scripts,
      skipped: plan.skipped,
      votes: tallyVotes(draft, runs),
      failures,
      usage_by_model: usageByModel,
    };
    await mkdir(dirname(outPath), { recursive: true });
    await writeJson(outPath, document);
    return document;
  };

  let document = null;
  for (const scriptId of plan.scripts) {
    const script = scriptById.get(scriptId);
    // intended_axis·flags를 벗긴 줄만 앙상블에 넘긴다.
    const lines = sanitizeLines(script);
    const results = await runPool(slots, CONCURRENCY, async (model) => {
      try {
        const response = await requestClassification({ client, model, lines, profiles });
        accumulateUsage(usageByModel, model, response.usage);
        return {
          model, script_id: scriptId,
          lines: response.lines.map((line) => ({ index: line.index, selected_profile_id: line.selected_profile_id })),
        };
      } catch (error) {
        return { model, script_id: scriptId, error: error.message ?? String(error) };
      }
    });
    for (const result of results) {
      if (result.error) failures.push(result);
      else runs.push(result);
    }
    const ok = results.filter((result) => !result.error).length;
    console.log(`  ${ok === ENSEMBLE_RUNS ? "✓" : "△"} ${scriptId}  ${ok}/${ENSEMBLE_RUNS}표`);
    document = await save(); // 대본 하나가 끝날 때마다 저장한다
  }

  if (!runs.length) throw new Error("성공한 호출이 없습니다.");
  await printStats(queue, informedDoc, document);
  console.log("다음: 이 수치를 설계 문서 §8-4에 기록한다. 재분석은 --stats (과금 0).");
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
