#!/usr/bin/env node
// 분류 입력 전략 비교 벤치 — 같은 대본을 세 전략으로 반복 분류해 full의 최빈 선택
// 대비 성우·cue 일치율과 전략별 자기 재현 점유율을 낸다.
//
//   full        대본 전체를 한 번에 (비교 기준)
//   accum-last  0..k줄을 넣고 마지막 줄 하나만 태깅 (출력 스키마가 1줄)
//   isolated    그 줄 하나만
//
// 설계와 결과 표: voice-lab/docs/classification/latency-bench.md 실험 9·10
//
// 사용:
//   node voice-lab/tools/classify-context-bench.mjs [--model=gemini-3.5-flash-lite]
//     [--repeat=10] [--script-file=…] [--profiles=…] [--concurrency=4]
//
// 비용: 호출 = repeat × (1 + 줄수 × 2). Fish 0회.

import { readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { loadJson, loadRepoEnv, parseFlags } from "#shared";
import { buildClassifierPrompt, splitScriptIntoLines, validateClassification } from "#shared/classification";
import { validateVoiceProfiles } from "#shared/voice-profiles";
import { requestClassification } from "../lib/classification-client.mjs";
import { loadVoiceProfiles } from "../lib/voice-catalog.mjs";
import { buildChatRequest, GEMINI_OPENAI_BASE_URL, isGeminiModel } from "../lib/chat-request-lib.mjs";
import { DEFAULT_SERVER, loadVocabulary } from "../lib/vocabulary-client.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(HERE, "..", "..");
loadRepoEnv(REPO_ROOT);

const args = parseFlags(process.argv.slice(2));

// cue·감정 허용 목록. main()이 `GET /voices`로 한 벌 받아 채운다.
let VOCAB = null;
const vocab = () => {
  if (!VOCAB) throw new Error("어휘를 아직 받지 않았습니다 — loadVocabulary()가 먼저입니다.");
  return VOCAB;
};

const model = String(args.model ?? "gemini-3.5-flash-lite");
const repeat = Number(args.repeat ?? 10);
const concurrency = Number(args.concurrency ?? 4);
const scriptPath = resolve(REPO_ROOT, String(args.script_file ?? "voice-lab/assets/emotion-coverage-script.txt"));
const profilePath = args.profiles ? resolve(REPO_ROOT, String(args.profiles)) : null;

/** 누적 입력 + 마지막 줄만 태깅하는 요청. 출력 스키마를 1줄로 좁힌다. */
function buildLastLineRequest(context, target, profiles, model) {
  const prompt = buildClassifierPrompt([...context, target], profiles, vocab().cueAllowlist);
  const parsed = JSON.parse(prompt.input);
  return {
    model,
    reasoning: { effort: "low" },
    store: false,
    instructions: [
      prompt.instructions,
      `Return exactly ONE result: the classification of the LAST line (index ${target.index}).`,
      "The earlier lines are context only. Do not classify them.",
    ].join("\n"),
    input: JSON.stringify({ candidates: parsed.candidates, allowed_cues: parsed.allowed_cues, lines: parsed.lines }),
    text: {
      format: {
        type: "json_schema",
        name: "fish_tts_emotion_routing_last",
        strict: true,
        schema: {
          type: "object",
          additionalProperties: false,
          required: ["lines"],
          properties: {
            lines: {
              type: "array",
              minItems: 1,
              maxItems: 1,
              items: {
                type: "object",
                additionalProperties: false,
                required: ["index", "profile_id", "primary_emotion", "intensity", "cues", "reason"],
                properties: {
                  index: { type: "integer", minimum: 0 },
                  profile_id: { type: "string", enum: profiles.map((profile) => profile.id) },
                  primary_emotion: { type: "string", enum: vocab().emotionAllowlist },
                  intensity: { type: "string", enum: ["low", "medium", "high"] },
                  cues: { type: "array", minItems: 1, maxItems: 2, items: { type: "string", enum: vocab().cueAllowlist } },
                  reason: { type: "string", minLength: 1 },
                },
              },
            },
          },
        },
      },
    },
  };
}

async function callOnce(client, model, request) {
  if (isGeminiModel(model)) {
    const response = await client.chat.completions.create(buildChatRequest(request));
    const text = response.choices?.[0]?.message?.content;
    if (!text) throw new Error("Gemini 응답이 비어 있습니다.");
    return JSON.parse(text);
  }
  const response = await client.responses.create(request);
  if (!response.output_text) throw new Error("output_text가 없습니다.");
  return JSON.parse(response.output_text);
}

async function mapPool(items, limit, fn) {
  const results = new Array(items.length);
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (next < items.length) {
      const index = next;
      next += 1;
      results[index] = await fn(items[index]);
    }
  }));
  return results;
}

async function main() {
  const profiles = (await loadVoiceProfiles({ path: profilePath, set: args.set ?? "1-ai" })).config.profiles;
  const lines = splitScriptIntoLines(await readFile(scriptPath, "utf8"));
  const perRep = 1 + lines.length * 2;
  console.log(`대본 ${lines.length}줄 · 모델 ${model} · 반복 ${repeat} · 동시 ${concurrency}`);
  console.log(`호출 ${repeat}×(1+${lines.length}×2) = ${repeat * perRep}회 · Fish 0회\n`);
  if (args.dry_run) return;

  // 벤치 스키마의 enum에 쓸 cue·감정 허용 목록을 제품 API에서 받는다.
  VOCAB = await loadVocabulary({ base: args.server ? String(args.server) : DEFAULT_SERVER });

  const { default: OpenAI } = await import("openai");
  const client = isGeminiModel(model)
    ? new OpenAI({ apiKey: process.env.GEMINI_API_KEY, baseURL: GEMINI_OPENAI_BASE_URL })
    : new OpenAI({ apiKey: process.env.OPENAI_API_KEY });

  const classify = async (subset) => (await requestClassification({ client, model, lines: subset, profiles })).lines;
  const pick = (validated, index) => {
    const line = validated.find((entry) => entry.index === index);
    return { profile: line.selected_profile_id, cues: [...line.cues].sort().join("+") };
  };

  // choices[strategy][rep] = index → {profile, cues}
  const choices = { full: [], accumLast: [], isolated: [] };
  for (let rep = 1; rep <= repeat; rep += 1) {
    process.stdout.write(`#${String(rep).padStart(2)} full ... `);
    const full = await classify(lines);
    choices.full.push(new Map(lines.map((line) => [line.index, pick(full, line.index)])));

    process.stdout.write("accum-last ... ");
    const accumLast = await mapPool(lines, concurrency, async (line) => {
      const payload = await callOnce(client, model, buildLastLineRequest(lines.slice(0, line.index), line, profiles, model));
      return [line.index, pick(validateClassification(payload, [line], profiles, vocab().cueAllowlist), line.index)];
    });
    choices.accumLast.push(new Map(accumLast));

    process.stdout.write("isolated ... ");
    const isolated = await mapPool(lines, concurrency, async (line) => {
      const validated = await classify([line]);
      return [line.index, pick(validated, line.index)];
    });
    choices.isolated.push(new Map(isolated));
    console.log("완료");
  }

  // 전략×줄의 최빈 선택 (성우, cue 세트 각각).
  const modal = (strategy, index, key) => {
    const counts = {};
    for (const rep of choices[strategy]) {
      const value = rep.get(index)?.[key];
      if (value) counts[value] = (counts[value] ?? 0) + 1;
    }
    const [value, count] = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
    return { value, share: count / choices[strategy].length };
  };

  console.log("\n── 줄별 최빈 성우 (full 기준, ✗ = full과 다름) ──────────────────────");
  console.log(`줄  ${"full".padEnd(20)}${"accum-last".padEnd(22)}isolated`);
  const agreement = { accumLast: { profile: 0, cues: 0 }, isolated: { profile: 0, cues: 0 } };
  const cueRows = [];
  for (const line of lines) {
    const cells = {};
    for (const strategy of ["full", "accumLast", "isolated"]) {
      cells[strategy] = { profile: modal(strategy, line.index, "profile"), cues: modal(strategy, line.index, "cues") };
    }
    for (const strategy of ["accumLast", "isolated"]) {
      if (cells[strategy].profile.value === cells.full.profile.value) agreement[strategy].profile += 1;
      if (cells[strategy].cues.value === cells.full.cues.value) agreement[strategy].cues += 1;
    }
    const cell = (strategy) => {
      const { value, share } = cells[strategy].profile;
      const mark = strategy !== "full" && value !== cells.full.profile.value ? "✗" : " ";
      return `${mark}${value} ${(share * 100).toFixed(0)}%`;
    };
    console.log(`${String(line.index + 1).padEnd(4)}${cell("full").padEnd(20)}${cell("accumLast").padEnd(22)}${cell("isolated")}`);
    if (cells.accumLast.cues.value !== cells.full.cues.value || cells.isolated.cues.value !== cells.full.cues.value) {
      cueRows.push(`줄${line.index + 1}: full[${cells.full.cues.value}] accum-last[${cells.accumLast.cues.value}] isolated[${cells.isolated.cues.value}]`);
    }
  }

  console.log(`\n성우 일치 (full 대비): accum-last ${agreement.accumLast.profile}/${lines.length} · isolated ${agreement.isolated.profile}/${lines.length}`);
  console.log(`cue 일치 (full 대비):  accum-last ${agreement.accumLast.cues}/${lines.length} · isolated ${agreement.isolated.cues}/${lines.length}`);
  if (cueRows.length) {
    console.log("\ncue가 갈린 줄:");
    for (const row of cueRows) console.log(`  ${row}`);
  }

  // --dump: 원문과 전략별 줄 태깅을 나란히 적은 마크다운 표를 파일에 덧붙인다.
  if (args.dump) {
    const rows = lines.map((line) => {
      const cellOf = (strategy) => {
        const profile = modal(strategy, line.index, "profile");
        const cues = modal(strategy, line.index, "cues");
        return `${profile.value} ${(profile.share * 100).toFixed(0)}%<br>\`${cues.value.split("+").map((c) => `[${c}]`).join("")}\` ${(cues.share * 100).toFixed(0)}%`;
      };
      const same = ["accumLast", "isolated"].every((s) =>
        modal(s, line.index, "profile").value === modal("full", line.index, "profile").value
        && modal(s, line.index, "cues").value === modal("full", line.index, "cues").value);
      return `| ${line.index + 1}${same ? "" : " ⚠"} | ${line.text} | ${cellOf("full")} | ${cellOf("accumLast")} | ${cellOf("isolated")} |`;
    });
    const doc = [
      "",
      `### ${scriptPath.split(/[\\/]/).pop()} — ${model}, ${repeat}회 최빈`,
      "",
      "셀 = 성우 점유율 / `[cue]` 점유율. ⚠ = 세 전략이 완전히 같지는 않은 줄.",
      "",
      "| # | 원문 | full (현행) | accum-last (과거만) | isolated (단독) |",
      "|---|---|---|---|---|",
      ...rows,
      "",
      `성우 일치: accum-last ${agreement.accumLast.profile}/${lines.length} · isolated ${agreement.isolated.profile}/${lines.length}　　`,
      `cue 일치: accum-last ${agreement.accumLast.cues}/${lines.length} · isolated ${agreement.isolated.cues}/${lines.length}`,
      "",
    ].join("\n");
    const { appendFile } = await import("node:fs/promises");
    await appendFile(resolve(REPO_ROOT, String(args.dump)), doc, "utf8");
    console.log(`\n산출물 기록: ${args.dump}`);
  }

  // 전략별 자기 재현성 — 줄별 최빈 성우 점유율의 평균.
  for (const strategy of ["full", "accumLast", "isolated"]) {
    const shares = lines.map((line) => modal(strategy, line.index, "profile").share);
    console.log(`${strategy.padEnd(9)} 평균 점유율 ${(shares.reduce((s, v) => s + v, 0) / shares.length * 100).toFixed(0)}%`);
  }
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
