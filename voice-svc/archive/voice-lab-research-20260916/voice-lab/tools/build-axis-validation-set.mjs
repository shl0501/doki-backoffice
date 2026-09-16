#!/usr/bin/env node
// 축 검증셋 초안 생성기 (20대본 × 7줄). LLM으로 대본을 뽑고 누출·구조·표면 중복을
// 검사해 draft.json에 쓴다. 사람 라벨은 tools/label-axis-validation.mjs가 별도 파일에 쌓는다.
// 설계: voice-lab/docs/classification/embedding-design.md §5-0
//
// 사용:
//   node voice-lab/tools/build-axis-validation-set.mjs --dry-run
//   node voice-lab/tools/build-axis-validation-set.mjs [--model=gemini-3.6-flash] [--scripts=20]
//     [--profiles=<로컬 snapshot.json>]  # 생략하면 GET /voices
//     [--out=voice-lab/data/axis-validation/draft.json] [--similarity[=openai]]
//
// 호출 수(LLM·임베딩)는 --dry-run이 낸다. Fish 호출은 없다.

import { mkdir } from "node:fs/promises";
import { dirname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { loadJson, loadRepoEnv, parseFlags, writeJson } from "#shared";
import { buildChatRequest, isGeminiModel, normalizeChatUsage } from "../lib/chat-request-lib.mjs";
import { GEMINI_OPENAI_BASE_URL } from "../lib/chat-request-lib.mjs";
import { cosine, normalize } from "../lib/axis-embed-lib.mjs";
import { validateVoiceProfiles } from "#shared/voice-profiles";
import { loadVoiceProfiles } from "../lib/voice-catalog.mjs";
import {
  DRAFT_ENDPOINTS, SCRIPT_SEEDS, SEED_VERSION,
  buildDraftRequest, buildLexicon, seededShuffle, summarizeDraft, validateDraft,
} from "../evaluation/analysis/axis-validation.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PIPELINE_ROOT = resolve(HERE, "..");
const REPO_ROOT = resolve(PIPELINE_ROOT, "..");
loadRepoEnv(REPO_ROOT);

const args = parseFlags(process.argv.slice(2));

// 기본 초안 모델.
const DEFAULT_DRAFT_MODEL = "gemini-3.6-flash";
// 동시에 띄우는 초안 요청 수 (제공자 rate limit에 맞춘 값).
const DRAFT_CONCURRENCY = 4;
// 대본 하나당 시도 횟수 — 초기 1 + 재시도 2.
const DRAFT_ATTEMPTS = 3;

const model = String(args.model ?? DEFAULT_DRAFT_MODEL);
const scriptCount = Number(args.scripts ?? SCRIPT_SEEDS.length);
const profilePath = args.profiles ? resolve(REPO_ROOT, String(args.profiles)) : null;
const outPath = resolve(REPO_ROOT, String(args.out ?? "voice-lab/data/axis-validation/draft.json"));
const similarityProvider = args.similarity === true ? "openai" : (args.similarity ? String(args.similarity) : null);

const pct = (part, total) => (total ? `${((part / total) * 100).toFixed(0)}%` : "—");

// 축 순서 셔플의 시드 기준값. SEED_VERSION과 따로 두므로 시드 판이 올라가도
// 축 자리는 그대로다. 설계: voice-lab/docs/classification/embedding-design.md §5-0
const AXIS_SHUFFLE_BASE = 1000;

/** 대본 i의 축 순서. 시드가 고정이라 --dry-run과 본 실행이 같은 순서를 낸다. */
const axisOrderFor = (axisIds, index) => seededShuffle(axisIds, AXIS_SHUFFLE_BASE + index);

function planScripts(axisIds) {
  return Array.from({ length: scriptCount }, (_, index) => {
    const seed = SCRIPT_SEEDS[index % SCRIPT_SEEDS.length];
    return {
      id: `s${String(index + 1).padStart(2, "0")}`,
      scene: seed.scene,
      speaker: seed.speaker,
      axis_order: axisOrderFor(axisIds, index),
    };
  });
}

// ── LLM 호출 ───────────────────────────────────────────────────────────────
//
// 요청은 Responses 모양으로 짓고 Gemini일 때만 chat.completions로 변환한다.
// 재시도는 429·5xx와 파싱·스키마 실패(`!error.status`)에만 걸고 나머지 4xx는
// 즉시 포기한다. 설계: voice-lab/docs/classification/embedding-design.md §5-0

async function sendDraft({ client, request, timeoutMs }) {
  if (isGeminiModel(model)) {
    const response = await client.chat.completions.create(buildChatRequest(request), { timeout: timeoutMs });
    const text = response.choices?.[0]?.message?.content;
    if (!text) throw new Error("Gemini 대본 응답이 비어 있습니다.");
    return { endpoint: DRAFT_ENDPOINTS.gemini, usage: normalizeChatUsage(response.usage), payload: JSON.parse(text) };
  }
  const response = await client.responses.create(request, { timeout: timeoutMs });
  if (response.status && response.status !== "completed") {
    throw new Error(`대본 생성이 완료되지 않았습니다: ${response.status}`);
  }
  if (!response.output_text) throw new Error("대본 응답에 output_text가 없습니다.");
  return { endpoint: DRAFT_ENDPOINTS.openai, usage: response.usage ?? null, payload: JSON.parse(response.output_text) };
}

async function draftOne({ client, profiles, plan }) {
  const request = buildDraftRequest({
    model, scene: plan.scene, speaker: plan.speaker, axisOrder: plan.axis_order, profiles,
  });
  let lastError;
  for (let attempt = 1; attempt <= DRAFT_ATTEMPTS; attempt += 1) {
    try {
      const response = await sendDraft({ client, request, timeoutMs: 90_000 });
      const draft = validateDraft(response.payload, { axisOrder: plan.axis_order });
      return {
        id: plan.id, scene: plan.scene, speaker: plan.speaker, scene_title: draft.scene_title,
        axis_order: plan.axis_order, attempts: attempt, usage: response.usage, lines: draft.lines,
      };
    } catch (error) {
      lastError = error;
      const retryableHttp = error?.status === 429 || error?.status >= 500;
      const invalidOutput = !error?.status;
      if (attempt === DRAFT_ATTEMPTS || (!retryableHttp && !invalidOutput)) break;
    }
  }
  return { id: plan.id, scene: plan.scene, failed: lastError?.message ?? "알 수 없는 실패" };
}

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

// ── 임베딩 근접 검사 (선택) ────────────────────────────────────────────────

async function reportSimilarity(flat, provider) {
  const { createTextEmbedder, hasEmbeddingConfig } = await import("../lib/text-embed-client.mjs");
  if (!hasEmbeddingConfig(provider)) {
    console.log(`\n[similarity] ${provider} 키가 없어 건너뜁니다.`);
    return null;
  }
  const embedder = createTextEmbedder({ provider });
  const raw = await embedder.embed(flat.map((item) => item.text));
  const vecs = raw.map((vec) => normalize(vec));

  const pairs = [];
  for (let i = 0; i < flat.length; i += 1) {
    for (let j = i + 1; j < flat.length; j += 1) {
      if (flat[i].axis === flat[j].axis) continue; // 축이 같은 쌍은 후보에서 뺀다
      pairs.push({ a: flat[i], b: flat[j], score: cosine(vecs[i], vecs[j]) });
    }
  }
  pairs.sort((x, y) => y.score - x.score);

  console.log(`\n── 축이 다른데 가까운 쌍 (${provider} · ${embedder.model}) ────────────────`);
  for (const pair of pairs.slice(0, 12)) {
    console.log(`  ${pair.score.toFixed(3)}  ${pair.a.axis}↔${pair.b.axis}`);
    console.log(`         "${pair.a.text}"`);
    console.log(`         "${pair.b.text}"`);
  }
  console.log("\n  ⚠ 이 목록은 **사람 검토의 후보**지 자동 제거 목록이 아니다. 임베딩이");
  console.log("    가깝다고 지우면 임베딩이 틀릴 문항만 골라 빼는 셈이라 검증셋이");
  console.log("    임베딩에 유리하게 굽는다. 사람이 읽고 '나도 못 가르겠다' 싶은 쌍만 뺀다.");
  return { provider, model: embedder.model, top: pairs.slice(0, 30).map((p) => ({
    score: p.score, a: { id: p.a.id, axis: p.a.axis, text: p.a.text }, b: { id: p.b.id, axis: p.b.axis, text: p.b.text },
  })) };
}

// ── main ───────────────────────────────────────────────────────────────────

async function main() {
  const { config, snapshot } = await loadVoiceProfiles({ path: profilePath, set: args.set ?? "1-ai" });
  const profiles = config.profiles;
  const axisIds = profiles.map((profile) => profile.id);
  const plans = planScripts(axisIds);
  const lexicon = buildLexicon(profiles);

  if (args.dry_run) {
    console.log(JSON.stringify({
      profile_source: profilePath ?? `api:/api/v1/voices#${snapshot.sha256}`,
      out: outPath,
      model,
      axes: axisIds,
      seed_version: SEED_VERSION,
      archive_used: false,
      scripts: plans.length,
      lines: plans.length * axisIds.length,
      lines_per_axis: plans.length,
      lexicon_terms: lexicon.length,
      // 축별 자리 분포 — 각 축이 대본의 몇 번째 줄에 왔는지의 횟수.
      axis_positions: Object.fromEntries(axisIds.map((axis) => [
        axis, plans.map((plan) => plan.axis_order.indexOf(axis))
          .reduce((counts, position) => { counts[position] += 1; return counts; }, Array(axisIds.length).fill(0)),
      ])),
      // 생성에 쓸 장면·화자 카드·축 순서를 그대로 보여준다.
      plan: plans.map((plan) => ({
        id: plan.id, scene: plan.scene, speaker: plan.speaker, axis_order: plan.axis_order,
      })),
      planned_llm_calls: plans.length,
      planned_llm_calls_worst_case: plans.length * DRAFT_ATTEMPTS,
      planned_embedding_calls: similarityProvider ? plans.length * axisIds.length : 0,
      planned_fish_calls: 0,
    }, null, 2));
    return;
  }

  const apiKey = isGeminiModel(model) ? process.env.GEMINI_API_KEY : process.env.OPENAI_API_KEY;
  if (!apiKey) throw new Error(`${isGeminiModel(model) ? "GEMINI_API_KEY" : "OPENAI_API_KEY"}가 없습니다.`);
  const { default: OpenAI } = await import("openai");
  const client = new OpenAI(
    isGeminiModel(model) ? { apiKey, baseURL: GEMINI_OPENAI_BASE_URL } : { apiKey },
  );

  console.log(`══ 초안 생성 · ${model} · 대본 ${plans.length}편 × ${axisIds.length}줄 ══`);
  const results = await runPool(plans, DRAFT_CONCURRENCY, async (plan) => {
    const result = await draftOne({ client, profiles, plan });
    console.log(result.failed ? `  ✗ ${result.id}  ${result.failed}` : `  ✓ ${result.id}  ${result.scene_title}`);
    return result;
  });

  const scripts = results.filter((result) => !result.failed);
  const failures = results.filter((result) => result.failed);
  if (!scripts.length) throw new Error("성공한 대본이 없습니다. 저장하지 않습니다.");

  const summary = summarizeDraft(scripts, lexicon, axisIds);
  const similarity = similarityProvider ? await reportSimilarity(summary.flat, similarityProvider) : null;

  const document = {
    generated_at: new Date().toISOString(),
    model,
    // 프로필 출처는 경로가 아니라 세트·해시·수집 시각으로 남긴다.
    profiles_snapshot: { set: snapshot.set, sha256: snapshot.sha256, captured_at: snapshot.captured_at },
    seed_version: SEED_VERSION,
    archive_used: false,
    // 사람 라벨은 아직 없다. 라벨링 도구가 이 파일을 읽어 별도 파일에 정답을 쌓는다.
    human_labels: null,
    scripts: scripts.map((script) => ({
      id: script.id, scene: script.scene, speaker: script.speaker,
      scene_title: script.scene_title, attempts: script.attempts,
      lines: script.lines.map((line) => ({
        ...line,
        flags: summary.leaks.find((leak) => leak.id === `${script.id}:${line.index}`)?.flags ?? { lexicon: [], bracket: false },
      })),
    })),
    failures: failures.map((failure) => ({ id: failure.id, scene: failure.scene, error: failure.failed })),
    ...(similarity ? { similarity } : {}),
  };
  await mkdir(dirname(outPath), { recursive: true });
  await writeJson(outPath, document);

  // ── 출력 ──
  console.log(`\n── 수확 ──────────────────────────────────────────────────────`);
  console.log(`  대본 ${summary.scripts}/${plans.length} · 줄 ${summary.lines} · 실패 ${failures.length}`);
  console.log(`  축별: ${axisIds.map((axis) => `${axis} ${summary.by_axis[axis]}`).join(" · ")}`);
  if (summary.length) {
    console.log(`  길이: ${summary.length.min}~${summary.length.max}자 (평균 ${summary.length.mean.toFixed(1)})`);
  }

  console.log(`\n── 감정 어휘 누출 ${summary.leaks.length}줄 / ${summary.lines} (${pct(summary.leaks.length, summary.lines)}) ──`);
  for (const leak of summary.leaks) {
    const why = [...leak.flags.lexicon, ...(leak.flags.bracket ? ["[대괄호]"] : [])].join(", ");
    console.log(`  ${leak.id.padEnd(8)} ${leak.axis.padEnd(13)} ${why}`);
    console.log(`           "${leak.text}"`);
  }
  if (!summary.leaks.length) console.log("  없음");

  console.log(`\n── 회상형 어미로 끝난 줄 (축에 몰리면 표면 규칙이 생긴다) ────`);
  for (const axis of axisIds) {
    const row = summary.retrospect[axis];
    const bar = "█".repeat(row.hits);
    console.log(`  ${axis.padEnd(13)} ${String(row.hits).padStart(2)}/${row.total}  ${bar}`);
  }
  console.log("  v1에서는 wistful 11/20, 다른 축 0~3이었다 — 말끝만 보고 절반을 맞힐 수 있었다.");

  console.log(`\n── 표면이 겹치는 쌍 (overlap ≥ 0.5) ──────────────────────────`);
  for (const pair of summary.duplicates) {
    console.log(`  ${pair.score.toFixed(2)}  ${pair.a.id} ↔ ${pair.b.id}`);
    console.log(`         "${pair.a.text}"`);
    console.log(`         "${pair.b.text}"`);
  }
  if (!summary.duplicates.length) console.log("  없음 (표면 반복만 본다 — 의미 충돌은 --similarity가 후보를 올린다)");

  const risky = summary.flat.filter((item) => item.axis === "sad" || item.axis === "wistful");
  console.log(`\n── sad ↔ wistful ${risky.length}줄 — 먼저 읽을 것 ──────────────────`);
  console.log("  §8-1에서 양 제공자 모두 sad가 최악(25%)이었고 가장 붙은 쌍도 양쪽 다");
  console.log("  이 쌍이었다(cos 0.713 / 0.853). 두 축의 정의가 실제로 겹친다.");
  for (const item of risky) console.log(`  ${item.axis.padEnd(9)} ${item.id.padEnd(8)} "${item.text}"`);

  console.log(`\n초안 → ${outPath}`);
  console.log("\n다음: 사람이 검토하고(누출·중복 줄을 빼거나 고친다) 7지선다로 정답을 붙인다.");
  console.log("이 파일의 intended_axis는 라벨링 때 **가린다** — 보고 라벨하면 천장이 오염된다.\n");
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
