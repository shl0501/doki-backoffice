#!/usr/bin/env node
// 분류 지연 벤치마크 — 같은 대본을 변형 × 모델 × 큐 × repeat으로 스트리밍 호출해
// 지표 셋과 usage를 잰다. 변형 간 최빈 선택 일치율, 전략별 자기 재현 점유율,
// 모델 간 라벨링, cue 태그 분포도 함께 낸다.
//
// 지표 3개 (전부 스트리밍으로 잰다):
//   ttft        최초 텍스트 토큰 도착
//   first_line  첫 줄의 분류 객체가 완성되는 시점
//   total       전체 응답 완성
//
// 설계와 결과 표: voice-lab/docs/classification/latency-bench.md
//
// 사용:
//   node voice-lab/tools/classify-latency-bench.mjs --models=gpt-5.6-luna --repeat=3
//   [--variants=current,minimal] [--tiers=default,fast]
//   [--cache-key=tts-emotion-router-v1]   프롬프트 캐시 라우팅 키(prompt_cache_key)
//   [--script-file=voice-lab/assets/emotion-coverage-script.txt]
//
// 런별로 reasoning 토큰과 cached_tokens(프롬프트 캐시 hit 크기)를 같이 찍는다.
// 호출 수 = 변형 수 × 모델 수 × 큐 수 × repeat. Fish 호출 0.

import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { performance } from "node:perf_hooks";
import { fileURLToPath } from "node:url";

import { loadJson, loadRepoEnv, parseFlags } from "#shared";
import { buildClassificationRequest, buildClassifierPrompt, splitScriptIntoLines } from "#shared/classification";
import { validateVoiceProfiles } from "#shared/voice-profiles";
import { loadVoiceProfiles } from "../lib/voice-catalog.mjs";
import { buildChatRequest, GEMINI_OPENAI_BASE_URL, isGeminiModel, normalizeChatUsage } from "../lib/chat-request-lib.mjs";
import { DEFAULT_SERVER, loadVocabulary } from "../lib/vocabulary-client.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PIPELINE_ROOT = resolve(HERE, "..");
const REPO_ROOT = resolve(PIPELINE_ROOT, "..");
loadRepoEnv(REPO_ROOT);

const args = parseFlags(process.argv.slice(2));

// cue·감정 허용 목록과 처리 큐 목록. main()이 `GET /voices`로 받아 채운다.
let VOCAB = null;
const vocab = () => {
  if (!VOCAB) throw new Error("어휘를 아직 받지 않았습니다 — loadVocabulary()가 먼저입니다.");
  return VOCAB;
};

const models = String(args.models ?? "gpt-5.6-luna").split(",").map((m) => m.trim()).filter(Boolean);
const variants = String(args.variants ?? "current,minimal").split(",").map((v) => v.trim()).filter(Boolean);
// 처리 큐 비교축 — --tiers=default,fast 로 주면 큐별로 같은 측정을 반복한다.
const tiers = String(args.tiers ?? args.tier ?? "default").split(",").map((t) => t.trim()).filter(Boolean);
const cacheKey = args.cache_key ? String(args.cache_key) : null;
const repeat = Number(args.repeat ?? 3);
const scriptPath = resolve(REPO_ROOT, String(args.script_file ?? "voice-lab/assets/emotion-coverage-script.txt"));
const profilePath = args.profiles ? resolve(REPO_ROOT, String(args.profiles)) : null;

// ── 변형 정의 ────────────────────────────────────────────────────────────
// 각 변형이 무엇을 검증하는 자인지는 latency-bench.md의 변형 표에 있다.
//
// minimal: current에서
//   - 출력의 reason·primary_emotion·intensity 제거
//   - 키 축약: lines→l, index→i, profile_id→p, cues→c
//   - 입력에서 allowed_cues·display_name 제거 (허용 목록은 스키마 enum이 든다)

function buildMinimalRequest(lines, profiles, model) {
  const candidates = profiles.map((profile) => ({
    id: profile.id,
    labels: profile.labels,
    voice_description: profile.voice_description,
    best_for: profile.best_for,
    avoid_for: profile.avoid_for,
  }));
  return {
    model,
    reasoning: { effort: "low" },
    store: false,
    instructions: [
      "You classify each Korean TTS line and choose one human-curated voice profile.",
      "Analyze the complete script for context, but return exactly one result per input index.",
      "Choose the profile id (p) and one or two S2 bracket delivery cues (c).",
      "Cues are delivery directions only, never dialogue text.",
    ].join("\n"),
    input: JSON.stringify({ candidates, lines }),
    text: {
      format: {
        type: "json_schema",
        name: "routing_min",
        strict: true,
        schema: {
          type: "object",
          additionalProperties: false,
          required: ["l"],
          properties: {
            l: {
              type: "array",
              items: {
                type: "object",
                additionalProperties: false,
                required: ["i", "p", "c"],
                properties: {
                  i: { type: "integer", minimum: 0 },
                  p: { type: "string", enum: profiles.map((profile) => profile.id) },
                  c: { type: "array", minItems: 1, maxItems: 2, items: { type: "string", enum: vocab().cueAllowlist } },
                },
              },
            },
          },
        },
      },
    },
  };
}

// hybrid: minimal과 같되 출력의 reason(r)만 되살린 변형.
function buildHybridRequest(lines, profiles, model) {
  const candidates = profiles.map((profile) => ({
    id: profile.id,
    labels: profile.labels,
    voice_description: profile.voice_description,
    best_for: profile.best_for,
    avoid_for: profile.avoid_for,
    default_cues: profile.default_cues,
  }));
  return {
    model,
    reasoning: { effort: "low" },
    store: false,
    instructions: [
      "You classify each Korean TTS line and choose one human-curated voice profile.",
      "Analyze the complete script for context, but return exactly one result per input index.",
      "Never rewrite, quote, merge, split, translate, or normalize the original text.",
      "Fields: i=line index, p=profile id, c=one or two compatible S2 bracket cues, r=brief reason.",
      "Cues are delivery directions only. Do not put dialogue text inside cues.",
      "Prefer one clear emotion per line and avoid conflicting or excessive acting directions.",
    ].join("\n"),
    input: JSON.stringify({ candidates, lines }),
    text: {
      format: {
        type: "json_schema",
        name: "routing_hybrid",
        strict: true,
        schema: {
          type: "object",
          additionalProperties: false,
          required: ["l"],
          properties: {
            l: {
              type: "array",
              items: {
                type: "object",
                additionalProperties: false,
                required: ["i", "p", "c", "r"],
                properties: {
                  i: { type: "integer", minimum: 0 },
                  p: { type: "string", enum: profiles.map((profile) => profile.id) },
                  c: { type: "array", minItems: 1, maxItems: 2, items: { type: "string", enum: vocab().cueAllowlist } },
                  r: { type: "string", minLength: 1 },
                },
              },
            },
          },
        },
      },
    },
  };
}

// reversed: current와 완전히 같은 요청이되 input JSON의 순서만
// {lines 먼저, 고정부(candidates·allowed_cues) 뒤}로 뒤집는다.
function buildReversedRequest(lines, profiles, model) {
  const request = buildClassificationRequest(lines, profiles, model, null, vocab().cueAllowlist);
  const parsed = JSON.parse(buildClassifierPrompt(lines, profiles, vocab().cueAllowlist).input);
  return { ...request, input: JSON.stringify({ lines: parsed.lines, candidates: parsed.candidates, allowed_cues: parsed.allowed_cues }) };
}

// cue-described: current와 같되 allowed_cues를 이름 목록이 아니라
// {태그: 공식 설명} 맵으로 보낸다 (설명 출처: `GET /voices`의 cue_descriptions).
function buildCueDescribedRequest(lines, profiles, model) {
  const request = buildClassificationRequest(lines, profiles, model, null, vocab().cueAllowlist);
  const parsed = JSON.parse(buildClassifierPrompt(lines, profiles, vocab().cueAllowlist).input);
  return {
    ...request,
    input: JSON.stringify({ candidates: parsed.candidates, allowed_cues: vocab().cueDescriptions, lines: parsed.lines }),
  };
}

const VARIANTS = {
  current: {
    build: (lines, profiles, model) => buildClassificationRequest(lines, profiles, model, null, vocab().cueAllowlist),
    normalize: (payload) => payload.lines.map((line) => ({ index: line.index, profile: line.profile_id, cues: [...line.cues].sort() })),
  },
  "cue-described": {
    build: buildCueDescribedRequest,
    normalize: (payload) => payload.lines.map((line) => ({ index: line.index, profile: line.profile_id, cues: [...line.cues].sort() })),
  },
  reversed: {
    build: buildReversedRequest,
    normalize: (payload) => payload.lines.map((line) => ({ index: line.index, profile: line.profile_id, cues: [...line.cues].sort() })),
  },
  minimal: {
    build: buildMinimalRequest,
    normalize: (payload) => payload.l.map((line) => ({ index: line.i, profile: line.p, cues: [...line.c].sort() })),
  },
  hybrid: {
    build: buildHybridRequest,
    normalize: (payload) => payload.l.map((line) => ({ index: line.i, profile: line.p, cues: [...line.c].sort() })),
  },
};

// ── 스트리밍 파서 — 줄 객체 완성 시점을 구조로 감지 ─────────────────────
// 두 스키마 다 { key: [ {줄}, {줄}, … ] } 모양이라, 문자열 인지 괄호 깊이만
// 세면 된다: depth 3→2로 닫히는 '}'가 줄 하나의 완성이다.

function createLineScanner(onLine) {
  let depth = 0;
  let inString = false;
  let escaped = false;
  return (chunk) => {
    for (const ch of chunk) {
      if (inString) {
        if (escaped) escaped = false;
        else if (ch === "\\") escaped = true;
        else if (ch === '"') inString = false;
        continue;
      }
      if (ch === '"') inString = true;
      else if (ch === "{" || ch === "[") depth += 1;
      else if (ch === "}" || ch === "]") {
        if (ch === "}" && depth === 3) onLine();
        depth -= 1;
      }
    }
  };
}

// ── Gemini 경로 ──────────────────────────────────────────────────────────
//
// Gemini는 Responses API가 없어 OpenAI 호환층(chat.completions)으로 붙인다.
// 요청 변환·모델 판별·usage 정규화는 lib/chat-request-lib.mjs가 하고,
// OpenAI 전용인 service_tier·prompt_cache_key는 Gemini에 보내지 않는다.

const isGemini = isGeminiModel;

async function measureChat(client, request) {
  const t0 = performance.now();
  const since = () => Number((performance.now() - t0).toFixed(0));

  let ttft = null;
  let firstLine = null;
  let lineCount = 0;
  let text = "";
  let usage = null;
  const scan = createLineScanner(() => {
    lineCount += 1;
    if (firstLine === null) firstLine = since();
  });

  const stream = await client.chat.completions.create({
    ...buildChatRequest(request),
    stream: true,
    stream_options: { include_usage: true },
  });
  for await (const chunk of stream) {
    const delta = chunk.choices?.[0]?.delta?.content ?? "";
    if (delta) {
      if (ttft === null) ttft = since();
      text += delta;
      scan(delta);
    }
    if (chunk.usage) usage = normalizeChatUsage(chunk.usage);
  }
  const total = since();
  return { ttft, firstLine, total, lineCount, usage, payload: JSON.parse(text) };
}

// ── 1회 측정 ─────────────────────────────────────────────────────────────

async function measure(client, request) {
  const t0 = performance.now();
  const since = () => Number((performance.now() - t0).toFixed(0));

  let ttft = null;
  let firstLine = null;
  let lineCount = 0;
  let text = "";
  let usage = null;
  const scan = createLineScanner(() => {
    lineCount += 1;
    if (firstLine === null) firstLine = since();
  });

  const stream = await client.responses.create({ ...request, stream: true });
  for await (const event of stream) {
    if (event.type === "response.output_text.delta") {
      if (ttft === null) ttft = since();
      text += event.delta;
      scan(event.delta);
    } else if (event.type === "response.completed") {
      usage = event.response?.usage ?? null;
    }
  }
  const total = since();
  return { ttft, firstLine, total, lineCount, usage, payload: JSON.parse(text) };
}

const mean = (values) => values.reduce((sum, v) => sum + v, 0) / values.length;
const stdev = (values) => {
  const m = mean(values);
  return Math.sqrt(mean(values.map((v) => (v - m) ** 2)));
};
const fmt = (values) => `${Math.round(mean(values))}±${Math.round(stdev(values))}`;

// ── 본체 ─────────────────────────────────────────────────────────────────

async function main() {
  for (const variant of variants) {
    if (!VARIANTS[variant]) throw new Error(`알 수 없는 변형: ${variant} (가능: ${Object.keys(VARIANTS).join(", ")})`);
  }
  if (models.some((m) => !isGemini(m)) && !process.env.OPENAI_API_KEY) throw new Error("OPENAI_API_KEY가 없습니다.");
  if (models.some(isGemini) && !process.env.GEMINI_API_KEY) throw new Error("GEMINI_API_KEY가 없습니다.");

  const profiles = (await loadVoiceProfiles({ path: profilePath, set: args.set ?? "1-ai" })).config.profiles;
  const lines = splitScriptIntoLines(await readFile(scriptPath, "utf8"));
  const plannedCalls = variants.length * models.length * tiers.length * repeat;

  console.log(`대본 ${lines.length}줄 · 변형 [${variants.join(", ")}] · 모델 [${models.join(", ")}] · 큐 [${tiers.join(", ")}] · 반복 ${repeat}${cacheKey ? ` · 캐시키 ${cacheKey}` : ""}`);
  console.log(`OpenAI 호출 ${plannedCalls}회 · Fish 0회\n`);
  if (args.dry_run) return;

  // 어휘는 제품 API가 정의처다. 여기서 받아야 벤치의 스키마가 제품의 스키마와 같다.
  // 처리 큐 허용값도 같은 응답에서 받는다.
  VOCAB = await loadVocabulary({ base: args.server ? String(args.server) : DEFAULT_SERVER });
  for (const tier of tiers) {
    if (!VOCAB.serviceTiers.includes(tier)) {
      throw new Error(`알 수 없는 처리 모드: ${tier} (가능: ${VOCAB.serviceTiers.join(", ")})`);
    }
  }

  const { default: OpenAI } = await import("openai");
  const client = new OpenAI({ apiKey: process.env.OPENAI_API_KEY });
  const geminiClient = models.some(isGemini)
    ? new OpenAI({ apiKey: process.env.GEMINI_API_KEY, baseURL: GEMINI_OPENAI_BASE_URL })
    : null;

  const results = []; // {model, variant, runs:[{ttft,firstLine,total,usage}], allChoices:[…런별]}
  let usageShown = false;
  for (const model of models) {
    for (const variant of variants) {
      for (const tier of tiers) {
      const runs = [];
      const allChoices = [];
      const tag = tiers.length > 1 ? `${variant}@${tier}` : variant;
      for (let attempt = 1; attempt <= repeat; attempt += 1) {
        process.stdout.write(`${model} / ${tag} #${String(attempt).padStart(2)} ... `);
        try {
          const request = VARIANTS[variant].build(lines, profiles, model);
          const run = isGemini(model)
            ? await measureChat(geminiClient, request)
            : await measure(client, {
                ...request,
                service_tier: tier,
                ...(cacheKey ? { prompt_cache_key: cacheKey } : {}),
              });
          if (run.lineCount !== lines.length) throw new Error(`줄 수 불일치: ${run.lineCount}/${lines.length}`);
          runs.push(run);
          allChoices.push(VARIANTS[variant].normalize(run.payload));
          const reasoning = run.usage?.output_tokens_details?.reasoning_tokens ?? 0;
          const cached = run.usage?.input_tokens_details?.cached_tokens ?? 0;
          console.log(`ttft ${run.ttft} · 첫줄 ${run.firstLine} · 전체 ${run.total}ms · out ${run.usage?.output_tokens ?? "?"} (r${reasoning}) · cache ${cached}`);
          // 첫 성공 런에서 usage 원문을 한 번 출력한다.
          if (!usageShown) { usageShown = true; console.log(`  usage(raw): ${JSON.stringify(run.usage)}`); }
        } catch (error) {
          console.log(`실패 — ${error.message}`);
        }
      }
      results.push({ model, variant: tag, baseVariant: variant, runs, allChoices });
      }
    }
  }

  // ── 요약 표 (평균 ± 표준편차) ──
  console.log("\n── 요약 (평균±σ) ─────────────────────────────────────────────────────");
  console.log("모델 / 변형                        ttft      첫줄       전체     out tok   reasoning     cached");
  for (const r of results) {
    if (!r.runs.length) { console.log(`${r.model} / ${r.variant}   전부 실패`); continue; }
    console.log(
      `${(r.model + " / " + r.variant).padEnd(30)} ${fmt(r.runs.map((x) => x.ttft)).padStart(9)} ${fmt(r.runs.map((x) => x.firstLine)).padStart(9)} ${fmt(r.runs.map((x) => x.total)).padStart(10)} ${fmt(r.runs.map((x) => x.usage?.output_tokens ?? 0)).padStart(9)} ${fmt(r.runs.map((x) => x.usage?.output_tokens_details?.reasoning_tokens ?? 0)).padStart(9)} ${fmt(r.runs.map((x) => x.usage?.input_tokens_details?.cached_tokens ?? 0)).padStart(10)}`,
    );
  }

  // ── 캐시 hit/miss 상관 — hit(cached>0)과 miss의 지표를 갈라 본다 ──
  const all = results.flatMap((r) => r.runs);
  const hits = all.filter((x) => (x.usage?.input_tokens_details?.cached_tokens ?? 0) > 0);
  const misses = all.filter((x) => (x.usage?.input_tokens_details?.cached_tokens ?? 0) === 0);
  if (hits.length && misses.length) {
    console.log("\n── 캐시 hit vs miss (전체 런 통합) ──────────────────────────────────");
    console.log(`hit  ${String(hits.length).padStart(3)}회   ttft ${fmt(hits.map((x) => x.ttft))} · 첫줄 ${fmt(hits.map((x) => x.firstLine))} · 전체 ${fmt(hits.map((x) => x.total))}`);
    console.log(`miss ${String(misses.length).padStart(3)}회   ttft ${fmt(misses.map((x) => x.ttft))} · 첫줄 ${fmt(misses.map((x) => x.firstLine))} · 전체 ${fmt(misses.map((x) => x.total))}`);
  } else if (all.length) {
    console.log(`\n캐시: ${hits.length ? "전 런 hit" : "전 런 miss"} — hit/miss 비교 불가 (${all.length}회)`);
  }

  // ── 줄별 최빈 선택과 안정성 ──
  // 런 N개에서 줄마다 가장 많이 나온 성우가 그 변형의 선택이고, 그 최빈값이 나온
  // 비율이 재현 안정성이다.
  const modal = (r) => {
    if (!r.allChoices.length) return null;
    return lines.map((line) => {
      const counts = {};
      const cueCounts = {};
      for (const choices of r.allChoices) {
        const pick = choices.find((c) => c.index === line.index);
        if (pick?.profile) counts[pick.profile] = (counts[pick.profile] ?? 0) + 1;
        if (pick?.cues) {
          const key = pick.cues.join("+");
          cueCounts[key] = (cueCounts[key] ?? 0) + 1;
        }
      }
      const [profile, count] = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
      const cues = Object.entries(cueCounts).sort((a, b) => b[1] - a[1])[0]?.[0] ?? "";
      return { index: line.index, profile, share: count / r.allChoices.length, cues };
    });
  };

// cue 2개 비율 — 태그를 상한까지 채우는 경향의 지표.
  const twoCueRate = (r) => {
    const all = r.allChoices.flat();
    if (!all.length) return null;
    return all.filter((choice) => choice.cues.length === 2).length / all.length;
  };

  console.log("\n── 재현 안정성 (같은 변형, 런 간 — 줄별 최빈 성우의 점유율) ─────────");
  for (const r of results) {
    const m = modal(r);
    if (!m) continue;
    const avgShare = mean(m.map((x) => x.share));
    const unstable = m.filter((x) => x.share < 0.8);
    console.log(`${r.model} / ${r.variant}: 평균 점유율 ${(avgShare * 100).toFixed(0)}% · cue 2개 ${(twoCueRate(r) * 100).toFixed(0)}% · 불안정(<80%) ${unstable.length}줄${unstable.length ? " — " + unstable.map((x) => `줄${x.index + 1}(${x.profile} ${(x.share * 100).toFixed(0)}%)`).join(", ") : ""}`);
  }

  // ── 변형 간 비교 — 최빈 선택끼리 ──
  console.log("\n── 변형 간 일치 (최빈 선택 기준, current 대비) ──────────────────────");
  for (const model of models) {
    // 다중 큐 실행에서는 첫 큐의 current가 기준이 된다 (tag가 current@큐라서 baseVariant로 찾는다).
    const baseResult = results.find((r) => r.model === model && r.baseVariant === "current");
    const base = baseResult ? modal(baseResult) : null;
    if (!base) { console.log(`${model}: current 없음 — 비교 생략`); continue; }
    for (const r of results.filter((x) => x.model === model && x !== baseResult)) {
      const m = modal(r);
      if (!m) continue;
      const diffs = base.filter((b) => m.find((x) => x.index === b.index)?.profile !== b.profile);
      console.log(`${model} / ${r.variant}: 성우 일치 ${base.length - diffs.length}/${base.length}${diffs.length ? " — 어긋남: " + diffs.map((b) => `줄${b.index + 1}(${b.profile}→${m.find((x) => x.index === b.index).profile})`).join(", ") : ""}`);
      const cueDiffs = base.filter((b) => {
        const other = m.find((x) => x.index === b.index);
        return other && other.cues !== b.cues;
      });
      if (cueDiffs.length) {
        console.log(`  cue 변화 ${cueDiffs.length}줄 — ${cueDiffs.map((b) => `줄${b.index + 1}(${b.cues || "∅"}→${m.find((x) => x.index === b.index).cues || "∅"})`).join(", ")}`);
      }
    }
  }

  // ── 모델 간 라벨링 — 줄별 최빈 성우를 모델끼리 나란히 놓고 갈린 줄을 표시한다 ──
  if (models.length > 1) {
    const byModel = models
      .map((model) => results.find((x) => x.model === model && x.runs.length))
      .filter(Boolean)
      .map((r) => ({ model: r.model, choices: modal(r) }))
      .filter((x) => x.choices);
    if (byModel.length > 1) {
      const short = (m) => m.replace(/^gemini-/, "").replace(/^gpt-/, "").replace(/-preview$/, "");
      const width = Math.max(...byModel.map((x) => short(x.model).length + 1), 20);
      console.log("\n── 모델 간 라벨링 (줄별 최빈 성우 · 런 점유율%) ─────────────────────");
      console.log(["줄  ", ...byModel.map((x) => short(x.model).padEnd(width))].join(""));
      let agreeCount = 0;
      for (const line of lines) {
        const picks = byModel.map((x) => x.choices.find((c) => c.index === line.index));
        const agree = new Set(picks.map((p) => p?.profile)).size === 1;
        if (agree) agreeCount += 1;
        console.log([
          String(line.index + 1).padEnd(4),
          ...picks.map((p) => (p ? `${p.profile} ${(p.share * 100).toFixed(0)}%` : "—").padEnd(width)),
        ].join("") + (agree ? "" : "   ← 갈림"));
      }
      console.log(`전 모델 일치 ${agreeCount}/${lines.length}줄`);
    }
  }

  // ── cue 태그 사용 분포 (전체 런 합산) ──
  // 사람용 표와, 여러 대본 실행을 밖에서 합산할 때 쓰는 TAGS JSON 한 줄.
  console.log("\n── cue 태그 사용 분포 (전체 런 합산) ─────────────────────────────────");
  for (const model of models) {
    const perVariant = results
      .filter((r) => r.model === model && r.allChoices.length)
      .map((r) => {
        const counts = {};
        for (const choices of r.allChoices) {
          for (const choice of choices) {
            for (const tag of choice.cues) counts[tag] = (counts[tag] ?? 0) + 1;
          }
        }
        console.log(`TAGS ${JSON.stringify({ model, variant: r.variant, script: scriptPath, counts })}`);
        return { variant: r.variant, counts };
      });
    if (perVariant.length < 2) continue;
    const union = [...new Set(perVariant.flatMap((x) => Object.keys(x.counts)))]
      .sort((a, b) => Math.max(...perVariant.map((x) => x.counts[b] ?? 0)) - Math.max(...perVariant.map((x) => x.counts[a] ?? 0)));
    console.log(`${model} — ${perVariant.map((x) => x.variant).join(" / ")}`);
    for (const tag of union) {
      const row = perVariant.map((x) => String(x.counts[tag] ?? 0).padStart(4)).join(" /");
      console.log(`  ${tag.padEnd(18)}${row}`);
    }
  }
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
