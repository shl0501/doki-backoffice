#!/usr/bin/env node
// 축 검증셋에 사람 라벨을 기록하는 대화형 CLI. 화면 문자열은
// evaluation/analysis/axis-label.mjs가 만들고 여기는 키 입력·저장·요약만 맡는다.
// informed 라벨은 1차(blind) 파일과 따로 쓰고 --stats가 둘을 비교한다.
// 설계: voice-lab/docs/classification/embedding-design.md §5-0
//
// 사용:
//   node voice-lab/tools/label-axis-validation.mjs            # 이어서 답 달기 (informed)
//   node voice-lab/tools/label-axis-validation.mjs --stats    # 진행 상황만 보고 종료
//   [--draft=…] [--labels=…] [--profiles=…]                # 1차 파일을 보려면 --labels=로
//
// 입력: 1~7 감정 · x 제외 · u 직전 취소 · q 저장 후 종료. 각 입력을 즉시 저장한다.

import { mkdir } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { loadJson, parseFlags, writeJson } from "#shared";
import { validateVoiceProfiles } from "#shared/voice-profiles";
import { loadVoiceProfiles } from "../lib/voice-catalog.mjs";
import { shortVoiceLabel } from "../lib/chat-request-lib.mjs";
import {
  buildKeymap, buildQueue, createLabelDoc, intentAgreement, labelAgreement, labelProgress,
  pendingIndex, recordLabel, removeLabel, renderScript, verifyAgainstDraft,
} from "../evaluation/analysis/axis-label.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(HERE, "..", "..");

const args = parseFlags(process.argv.slice(2));

const draftPath = resolve(REPO_ROOT, String(args.draft ?? "voice-lab/data/axis-validation/draft.json"));
const labelsPath = resolve(REPO_ROOT, String(args.labels ?? "voice-lab/data/axis-validation/labels.informed.json"));
const profilePath = args.profiles ? resolve(REPO_ROOT, String(args.profiles)) : null;

// 설명 없는 라벨은 비교 기준으로만 읽고 쓰지 않는다.
const blindLabelsPath = resolve(REPO_ROOT, "voice-lab/data/axis-validation/labels.blind.json");

const pct = (part, total) => (total ? `${((part / total) * 100).toFixed(0)}%` : "—");

async function loadLabelDoc(draft, axisIds) {
  try {
    return await loadJson(labelsPath);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
    // 파일이 없으면 새로 만든다. guide는 축 설명을 보고 답한 라벨임을 표시한다.
    return { ...createLabelDoc(draft, axisIds), guide: "classifier-5-fields" };
  }
}

async function loadBlindDoc() {
  if (labelsPath === blindLabelsPath) return null; // 1차 파일 자신을 열었으면 비교하지 않는다
  try {
    return await loadJson(blindLabelsPath);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
    return null;
  }
}

async function save(doc) {
  await mkdir(dirname(labelsPath), { recursive: true });
  await writeJson(labelsPath, doc);
}

const topConfusion = (confusion, limit = 6) => Object.entries(confusion)
  .flatMap(([from, got]) => Object.entries(got).map(([axis, n]) => ({ from, axis, n })))
  .sort((a, b) => b.n - a.n).slice(0, limit);

async function printSummary(queue, doc, axisIds, keymap) {
  const progress = labelProgress(queue, doc, axisIds);
  const agreement = intentAgreement(queue, doc);
  console.log(`\n진행 ${progress.labeled + progress.excluded}/${progress.total}` +
    ` · 답한 줄 ${progress.labeled} · 뺀 줄 ${progress.excluded} · 남은 줄 ${progress.remaining}`);
  console.log(`축별: ${keymap.map((k) => `${k.label} ${progress.by_axis[k.axis]}`).join(" · ")}`);
  if (agreement.compared) {
    console.log(`\n초안 의도와 같은 답: ${agreement.same}/${agreement.compared} (${pct(agreement.same, agreement.compared)})`);
    console.log("  ⚠ 이건 라벨 천장이 아니다 — 천장은 같은 140줄에 Gemini 앙상블 8회를");
    console.log("    돌려 나오는 사람↔앙상블 일치율이다. 이 값은 진행 중 참고용이다.");
    const rows = topConfusion(agreement.confusion);
    if (rows.length) {
      console.log("  갈린 자리:");
      for (const row of rows) console.log(`    의도 ${row.from} → 사람 ${row.axis}  ${row.n}줄`);
    }
  }
  const blind = await loadBlindDoc();
  if (blind) {
    const diff = labelAgreement(queue, blind, doc);
    if (diff.compared) {
      console.log(`\n1차(설명 없이) 대비 같은 답: ${diff.same}/${diff.compared} (${pct(diff.same, diff.compared)})`);
      console.log("  이 차이가 ⓒ의 산출 수치다 — 같은 사람이 설명 없이 vs 보고 답했을 때.");
      const rows = topConfusion(diff.confusion);
      if (rows.length) {
        console.log("  달라진 자리:");
        for (const row of rows) console.log(`    1차 ${row.from} → 이번 ${row.axis}  ${row.n}줄`);
      }
    }
  }
  console.log(`\n라벨 → ${labelsPath}\n`);
}

async function main() {
  const { config } = await loadVoiceProfiles({ path: profilePath, set: args.set ?? "1-ai" });
  const profiles = config.profiles;
  const axisIds = profiles.map((profile) => profile.id);
  const keymap = buildKeymap(profiles, shortVoiceLabel);

  const draft = await loadJson(draftPath);
  const queue = buildQueue(draft);
  const doc = await loadLabelDoc(draft, axisIds);

  // 초안과 라벨의 대사 원문이 어긋나면 중단한다.
  const problems = verifyAgainstDraft(queue, doc);
  if (problems.length) {
    console.error("라벨 파일이 지금 초안과 맞지 않습니다. 어느 쪽을 버릴지 정하고 다시 실행하세요.\n");
    for (const problem of problems.slice(0, 10)) console.error(`  - ${problem}`);
    if (problems.length > 10) console.error(`  … 외 ${problems.length - 10}건`);
    process.exitCode = 1;
    return;
  }

  if (args.stats) {
    await printSummary(queue, doc, axisIds, keymap);
    return;
  }

  if (!process.stdin.isTTY) {
    // TTY가 아니면 키를 하나씩 받을 수 없으므로 실행 방법만 안내하고 끝낸다.
    console.error("이 도구는 키를 하나씩 받습니다. 지금 셸은 키 입력을 넘겨주지 못합니다.\n");
    console.error("터미널 창을 직접 열고 아래를 붙여넣으세요.\n");
    console.error(`  cd "${REPO_ROOT}"`);
    console.error("  node voice-lab/tools/label-axis-validation.mjs\n");
    console.error("진행 상황만 보려면 --stats를 붙이면 어디서나 됩니다.");
    process.exitCode = 1;
    return;
  }

  const byKey = new Map(keymap.map((entry) => [entry.key, entry.axis]));
  let cursor = pendingIndex(queue, doc);
  if (cursor === -1) {
    console.log("모든 줄에 답이 붙어 있습니다.");
    await printSummary(queue, doc, axisIds, keymap);
    return;
  }

  process.stdin.setRawMode(true);
  process.stdin.resume();
  process.stdin.setEncoding("utf8");

  let last = null;
  const draw = () => {
    console.clear();
    console.log(renderScript(queue[cursor], { keymap, doc, progress: labelProgress(queue, doc, axisIds), profiles }));
  };

  const finish = async () => {
    process.stdin.setRawMode(false);
    process.stdin.pause();
    await save(doc);
    console.clear();
    await printSummary(queue, doc, axisIds, keymap);
  };

  draw();
  for await (const chunk of process.stdin) {
    const key = chunk.toLowerCase();
    if (key === "q" || key === "") { await finish(); return; }

    if (key === "u") {
      if (last) { removeLabel(doc, last); cursor = queue.indexOf(last); last = null; await save(doc); }
      draw();
      continue;
    }

    const value = byKey.has(key) ? { axis: byKey.get(key) } : (key === "x" ? { excluded: true } : null);
    if (!value) { draw(); continue; }

    recordLabel(doc, queue[cursor], value, new Date().toISOString());
    last = queue[cursor];
    await save(doc);

    const next = pendingIndex(queue, doc, cursor + 1);
    if (next === -1) { await finish(); console.log("140줄 전부 끝났습니다.\n"); return; }
    cursor = next;
    draw();
  }
}

main().catch((error) => {
  if (process.stdin.isTTY) process.stdin.setRawMode(false);
  console.error(error.message);
  process.exitCode = 1;
});
