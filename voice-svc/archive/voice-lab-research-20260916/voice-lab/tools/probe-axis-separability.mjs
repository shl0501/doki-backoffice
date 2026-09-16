#!/usr/bin/env node
// 축 분리 사전 점검 — 프로필 설명으로 지은 축 앵커에 두 층의 문항을 최근접 매칭으로
// 물려 본다. 앵커 변형별 적중률, 축 간 코사인, avoid_for 누출, 전략이 갈린 줄의
// 예측을 낸다.
//
//   1) 정의 왕복 — 프로필 자신의 best_for·avoid_for 문구
//   2) 태깅 표본 — data/classification/tagging-samples.md의 실제 대사.
//      3전략이 모두 일치하고 점유율이 높은 줄만 채점하고, 갈린 줄은 오답으로 세지
//      않고 어느 전략을 닮았는지만 본다.
//
// 설계와 결과 표: voice-lab/docs/classification/embedding-design.md §8-1
//
// 사용:
//   node voice-lab/tools/probe-axis-separability.mjs --dry-run
//   node voice-lab/tools/probe-axis-separability.mjs [--providers=openai,gemini]
//   [--profiles=<로컬 snapshot.json>] [--json=<경로>]  # 생략하면 GET /voices
//
// 비용: 임베딩만. LLM·Fish 호출 0.

import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { loadJson, loadRepoEnv, parseFlags, writeJson } from "#shared";
import {
  ANCHOR_FIELDS, bestMatch, buildAvoidAnchor, buildAxisAnchor,
  cosine, distSummary, normalize, subtractDirection,
} from "../lib/axis-embed-lib.mjs";
import { validateVoiceProfiles } from "#shared/voice-profiles";
import { loadVoiceProfiles } from "../lib/voice-catalog.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PIPELINE_ROOT = resolve(HERE, "..");
const REPO_ROOT = resolve(PIPELINE_ROOT, "..");
loadRepoEnv(REPO_ROOT);

const args = parseFlags(process.argv.slice(2));

const providers = String(args.providers ?? "openai").split(",").map((p) => p.trim()).filter(Boolean);
const profilePath = args.profiles ? resolve(REPO_ROOT, String(args.profiles)) : null;
const SAMPLES_MD = join(PIPELINE_ROOT, "data", "classification", "tagging-samples.md");

// 앵커를 어떤 프로필 필드로 짓는가. `all(순환)`은 시험 문항인 best_for까지
// 앵커에 넣는 대조군이다.
const VARIANTS = {
  labels: ["labels"],
  desc: ["voice_description"],
  "labels+desc": ["labels", "voice_description"],
  "all(순환)": ANCHOR_FIELDS,
};

const fmt = (v, d = 3) => (Number.isFinite(v) ? v.toFixed(d) : "—");
const pct = (hits, total) => (total ? `${hits}/${total} (${((hits / total) * 100).toFixed(0)}%)` : "—");

/**
 * 태깅 표본 md(= `classify-context-bench --dump`의 산출물)의 표에서 줄별 3전략
 * 성우를 긁는다. 한 줄도 못 읽으면 던진다.
 */
async function loadTaggingSamples(axes) {
  const text = await readFile(SAMPLES_MD, "utf8");
  const rows = [];
  for (const line of text.split("\n")) {
    const cells = line.split("|").map((c) => c.trim());
    if (cells.length < 7) continue;
    if (!/^\d+\s*⚠?$/.test(cells[1])) continue;
    const source = cells[2];
    const picks = cells.slice(3, 6).map((cell) => {
      const match = cell.match(/^([a-z-]+)\s+(\d+)%/);
      return match ? { axis: match[1], share: Number(match[2]) } : null;
    });
    if (picks.some((p) => !p) || !source) continue;
    const agreed = picks.every((p) => p.axis === picks[0].axis);
    rows.push({
      text: source,
      axis: picks[0].axis,
      confident: agreed && picks.every((p) => p.share >= 90) && axes.includes(picks[0].axis),
      strategies: picks,
    });
  }
  if (!rows.length) throw new Error(`태깅 표본을 못 읽었습니다 (형식 변경?): ${SAMPLES_MD}`);
  return rows;
}

function scoreSet(items, protos, vec) {
  const perAxis = {};
  let hits = 0;
  for (const item of items) {
    const match = bestMatch(vec(item.text), protos);
    const ok = match.id === item.axis;
    if (ok) hits += 1;
    const bucket = (perAxis[item.axis] ??= { total: 0, hits: 0, confusedWith: {} });
    bucket.total += 1;
    if (ok) bucket.hits += 1;
    else bucket.confusedWith[match.id] = (bucket.confusedWith[match.id] ?? 0) + 1;
  }
  return { total: items.length, hits, rate: items.length ? hits / items.length : 0, perAxis };
}

async function main() {
  const { config, snapshot } = await loadVoiceProfiles({ path: profilePath, set: args.set ?? "1-ai" });
  const profiles = config.profiles;
  const axes = profiles.map((p) => p.id);

  const bestItems = profiles.flatMap((p) => (p.best_for ?? []).map((text) => ({ axis: p.id, text })));
  const avoidItems = profiles.flatMap((p) => (p.avoid_for ?? []).map((text) => ({ axis: p.id, text })));
  const samples = await loadTaggingSamples(axes);

  const confident = samples.filter((s) => s.confident);
  const split = samples.filter((s) => !s.confident);

  const variantAnchors = Object.fromEntries(Object.entries(VARIANTS).map(([name, fields]) => [
    name, Object.fromEntries(profiles.map((p) => [p.id, buildAxisAnchor(p, fields)])),
  ]));
  const avoidAnchors = Object.fromEntries(
    profiles.map((p) => [p.id, buildAvoidAnchor(p)]).filter(([, t]) => t),
  );

  const unique = [...new Set([
    ...Object.values(variantAnchors).flatMap((byAxis) => Object.values(byAxis)),
    ...Object.values(avoidAnchors),
    ...bestItems.map((i) => i.text),
    ...avoidItems.map((i) => i.text),
    ...samples.map((s) => s.text),
  ])];

  if (args.dry_run) {
    const confidentAxes = {};
    for (const row of confident) confidentAxes[row.axis] = (confidentAxes[row.axis] ?? 0) + 1;
    console.log(JSON.stringify({
      profile_source: profilePath ?? `api:/api/v1/voices#${snapshot.sha256}`,
      axes,
      variants: Object.keys(VARIANTS),
      archive_used: false,
      layers: {
        "1_definition": { best_for: bestItems.length, avoid_for: avoidItems.length },
        "2_tagging_samples": { total: samples.length, confident: confident.length, split: split.length, confident_by_axis: confidentAxes },
      },
      unique_texts: unique.length,
      providers,
      planned_embedding_calls_per_provider: unique.length,
      planned_embedding_calls_total: unique.length * providers.length,
      planned_llm_calls: 0,
      planned_fish_calls: 0,
    }, null, 2));
    return;
  }

  const { createTextEmbedder, hasEmbeddingConfig } = await import("../lib/text-embed-client.mjs");
  const report = { profiles_snapshot: snapshot, generated_at: new Date().toISOString(), providers: {} };

  for (const provider of providers) {
    if (!hasEmbeddingConfig(provider)) {
      console.log(`\n[${provider}] 키가 없어 건너뜁니다.`);
      continue;
    }
    const embedder = createTextEmbedder({ provider });
    console.log(`\n══ ${provider} · ${embedder.model} · ${embedder.dimensions}d · 텍스트 ${unique.length}개 ══`);

    const raw = await embedder.embed(unique);
    const byText = new Map(unique.map((t, i) => [t, normalize(raw[i])]));
    const vec = (t) => {
      const found = byText.get(t);
      if (!found) throw new Error(`임베딩이 없습니다: ${t.slice(0, 40)}`);
      return found;
    };

    const perVariant = {};
    for (const [name, byAxis] of Object.entries(variantAnchors)) {
      const protos = Object.fromEntries(Object.entries(byAxis).map(([id, t]) => [id, vec(t)]));
      const ids = Object.keys(protos);

      const off = [];
      let worst = { pair: null, score: -1 };
      for (let i = 0; i < ids.length; i += 1) {
        for (let j = i + 1; j < ids.length; j += 1) {
          const score = cosine(protos[ids[i]], protos[ids[j]]);
          off.push(score);
          if (score > worst.score) worst = { pair: [ids[i], ids[j]], score };
        }
      }

      const avoidLeaks = avoidItems.filter((i) => bestMatch(vec(i.text), protos).id === i.axis);
      perVariant[name] = {
        off_diagonal: distSummary(off),
        closest_pair: worst,
        best_for: scoreSet(bestItems, protos, vec),
        avoid_leaks: { total: avoidItems.length, leaks: avoidLeaks.length, items: avoidLeaks },
        confident: scoreSet(confident, protos, vec),
        split: split.map((s) => ({
          text: s.text,
          predicted: bestMatch(vec(s.text), protos).id,
          strategies: Object.fromEntries(["full", "accum-last", "isolated"].map((k, i) => [k, s.strategies[i].axis])),
        })),
      };
    }

    // labels+desc 앵커에서 avoid 앵커 방향을 빼 만드는 파생 변형.
    const base = Object.fromEntries(Object.entries(variantAnchors["labels+desc"]).map(([id, t]) => [id, vec(t)]));
    const pushed = Object.fromEntries(Object.entries(base).map(([id, v]) => [
      id, avoidAnchors[id] ? subtractDirection(v, vec(avoidAnchors[id]), 0.3) : v,
    ]));
    perVariant["labels+desc −avoid"] = {
      off_diagonal: null, closest_pair: null,
      best_for: scoreSet(bestItems, pushed, vec),
      avoid_leaks: null,
      confident: scoreSet(confident, pushed, vec),
      split: [],
    };

    report.providers[provider] = { model: embedder.model, dimensions: embedder.dimensions, variants: perVariant };

    // ── 출력 ──
    console.log("\n── 층별 적중률 (무작위 = 14%) ─────────────────────────────────");
    console.log(`변형                    정의왕복(${bestItems.length})   확정줄(${confident.length})`);
    for (const [name, d] of Object.entries(perVariant)) {
      console.log(
        `${name.padEnd(22)} ${pct(d.best_for.hits, d.best_for.total).padEnd(14)} ` +
        `${pct(d.confident.hits, d.confident.total)}`,
      );
    }

    console.log("\n── 축 간 코사인 · avoid 누출 ──────────────────────────────────");
    for (const [name, d] of Object.entries(perVariant)) {
      if (!d.off_diagonal) continue;
      console.log(
        `${name.padEnd(22)} 평균 ${fmt(d.off_diagonal.mean)} · 최대 ${fmt(d.closest_pair.score)} (${d.closest_pair.pair.join("↔")})` +
        ` · 누출 ${d.avoid_leaks.leaks}/${d.avoid_leaks.total}`,
      );
    }

    const main = perVariant["labels+desc"];
    console.log("\n── 축별 정의왕복 (labels+desc) ────────────────────────────────");
    for (const axis of axes) {
      const b = main.best_for.perAxis[axis];
      if (!b) { console.log(`  ${axis.padEnd(14)} 문항 없음`); continue; }
      const top = Object.entries(b.confusedWith).sort((x, y) => y[1] - x[1]).slice(0, 2)
        .map(([id, n]) => `${id} ${n}`).join(", ");
      console.log(`  ${axis.padEnd(14)} ${pct(b.hits, b.total).padEnd(16)}${top ? `→ ${top}` : ""}`);
    }

    if (main.split.length) {
      console.log("\n── 전략이 갈린 줄 — 오답이 아니라 '누구를 닮았나' ─────────────");
      for (const row of main.split) {
        const like = Object.entries(row.strategies).filter(([, a]) => a === row.predicted).map(([k]) => k);
        console.log(`  → ${row.predicted.padEnd(13)} ${like.length ? `= ${like.join("·")}` : "(셋 다 아님)"}   "${row.text.slice(0, 34)}"`);
      }
    }
  }

  if (args.json) {
    const out = resolve(REPO_ROOT, String(args.json));
    await writeJson(out, report);
    console.log(`\n리포트 → ${out}`);
  }

  console.log("\n판정: 이건 게이트가 아니라 **연막 점검**이다. 정의왕복은 문자열 겹침을");
  console.log("재고 있을 수 있고, 확정줄은 실제 대사지만 n이 작고 gemini 10회 최빈이지");
  console.log("정답이 아니다. 파국이면 멈추고, 잘 나와도 '진행해도 되겠다'까지다.");
  console.log("진짜 판정은 검증셋 140줄이 생긴 뒤다.\n");
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
