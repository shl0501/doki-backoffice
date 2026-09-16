#!/usr/bin/env node
// 7축 정의 워크시트와 로컬 듣기 페이지 생성기. 프로필 설명·투입 클립·사람 라벨·
// 청취 음원을 로컬 Voice Lab 런에서 모아 마크다운과 HTML로 낸다. 외부 호출 0.
// 설계: voice-lab/docs/emotion/audio-probe.md 부록 C
//
// 사용:
//   node voice-lab/tools/axis-definition-kit.mjs --dry-run
//   node voice-lab/tools/axis-definition-kit.mjs [--set=3ai] [--run=<run-id>]
//     [--out=voice-lab/AXIS-DEFINITION-WORKSHEET.md]

import { mkdir, readdir, writeFile } from "node:fs/promises";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { parseFlags, pathExists, loadJson } from "#shared";

import { EMOTIONS } from "../lib/emotion-map.mjs";
import { loadVoiceProfileSnapshot } from "../lib/voice-catalog.mjs";
import { loadPipelineConfig } from "../lib/pipeline-config.mjs";
import { activeModels, closeRegistry, loadRegistry } from "../lib/registry.mjs";
import { acceptancePlan, loadAcceptanceLines, loadEmotionalAcceptanceLines } from "../lib/acceptance-collect.mjs";
import {
  confusionFor, latestStressRun, passedClipDigest, renderListeningPage, renderWorksheet,
} from "../evaluation/analysis/axis-definition.mjs";
import { loadEmotionEvidence } from "../evaluation/analysis/run-evidence.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const LAB_ROOT = resolve(HERE, "..");
const REPO_ROOT = resolve(LAB_ROOT, "..");

const args = parseFlags(process.argv.slice(2));

// 기본 세트와, 세트별 기본 재료 런 id.
const SET = String(args.set ?? "3ai");
const RUN_ID = String(args.run ?? (SET === "3ai" ? "20260807-161230" : "20260807-011431"));
const outPath = resolve(REPO_ROOT, String(args.out ?? "voice-lab/AXIS-DEFINITION-WORKSHEET.md"));
const listenDir = join(LAB_ROOT, "runs", "axis-listening");


async function main() {
  const [{ config: profilesConfig, snapshot: profilesSnapshot }, signatures, stressScript] = await Promise.all([
    loadVoiceProfileSnapshot({ set: SET }),
    loadJson(join(LAB_ROOT, "assets", `emotion-signature-texts.${SET}.json`)),
    loadJson(join(LAB_ROOT, "assets", "prosody-stress-script-ko.json")),
  ]);
  const profileById = new Map(profilesConfig.profiles.map((profile) => [profile.id, profile]));

  // 사람 라벨은 있으면 쓰고 없으면 그 절을 "자료 없음"으로 둔다.
  const draftPath = join(LAB_ROOT, "data", "axis-validation", "draft.json");
  const labelsPath = join(LAB_ROOT, "data", "axis-validation", "labels.blind.json");
  const draft = (await pathExists(draftPath)) ? await loadJson(draftPath) : null;
  const labelDoc = (await pathExists(labelsPath)) ? await loadJson(labelsPath) : null;

  const runDirs = await readdir(join(LAB_ROOT, "runs")).catch(() => []);

  // 인수 증거 캐시에서 같은 문장·같은 태그의 전담↔중립 짝을 비교 재료로 모은다.
  // 설정·레지스트리·대본이 없는 세트면 비교 절 없이 진행한다.
  let acceptanceContext = null;
  try {
    const config = await loadPipelineConfig(join(LAB_ROOT, "generation", "config", `pipeline-config.${SET}.json`));
    const registry = await loadRegistry(config);
    const anchor = [...activeModels(registry, "neutral")].sort((a, b) => b.version - a.version)[0];
    if (anchor) {
      acceptanceContext = {
        config, registry, anchor,
        lines: await loadAcceptanceLines(),
        emotional: await loadEmotionalAcceptanceLines(),
      };
    }
  } catch { /* 설정·레지스트리·대본이 없으면 비교 없이 진행 */ }

  async function comparePairs(emotion) {
    if (!acceptanceContext || emotion.id === "neutral") return null;
    const model = [...activeModels(acceptanceContext.registry, emotion.id)].sort((a, b) => b.version - a.version)[0];
    if (!model) return null;
    const plan = acceptancePlan(acceptanceContext.config, {
      emotion, model, anchor: acceptanceContext.anchor,
      lines: acceptanceContext.lines,
      emotionalLines: acceptanceContext.emotional[emotion.id] ?? [],
    });
    const rel = (path) => relative(listenDir, path).replaceAll("\\", "/");
    // 양쪽 파일이 실재하는 짝만 싣고, 감정 대본 짝을 중립 대본 짝보다 앞에 세운다.
    const rows = [];
    const collect = async (targets, anchors, kind) => {
      for (let index = 0; index < targets.length; index += 1) {
        if (!(await pathExists(targets[index].mp3)) || !(await pathExists(anchors[index].mp3))) continue;
        rows.push({ kind, text: targets[index].text, target: rel(targets[index].mp3), anchor: rel(anchors[index].mp3) });
      }
    };
    await collect(plan.emotionalTargetClips, plan.emotionalAnchorClips, "감정 대본");
    await collect(plan.targetClips, plan.anchorClips, "중립 대본");
    return rows.length ? {
      rows, cues: plan.cues,
      target_version: model.version, anchor_version: acceptanceContext.anchor.version,
    } : null;
  }

  const sections = [];
  for (const emotion of EMOTIONS) {
    const axis = emotion.id;
    const evidence = await loadEmotionEvidence({ labRoot: LAB_ROOT, runId: RUN_ID, axis });
    const digest = evidence ? passedClipDigest(evidence.record) : null;

    const stress = latestStressRun(axis, runDirs, `stress-${SET}-`);
    let listen = null;
    if (stress) {
      const texts = stressScript.lines?.[axis] ?? [];
      const files = [];
      for (const [index, text] of texts.entries()) {
        const name = `l${String(index).padStart(2, "0")}-r00.mp3`;
        // 문서에 적기 전에 mp3가 실재하는지 확인한다.
        if (await pathExists(join(LAB_ROOT, "runs", stress.name, "mp3", name))) files.push({ name, text });
      }
      // 청취 조건 표시용으로 스트레스 런에 붙은 cue(사다리 첫 단)를 함께 기록한다.
      listen = { run: stress.name, files, applied_cue: emotion.cue_ladder?.[0] ?? [] };
    }

    sections.push({
      axis,
      label_ko: emotion.label_ko,
      display_name: profileById.get(axis)?.display_name ?? null,
      profile: profileById.get(axis) ?? null,
      signature: signatures.texts?.[axis] ?? null,
      cue_ladder: emotion.cue_ladder ?? null,
      digest,
      confusion: draft && labelDoc ? confusionFor(axis, draft, labelDoc) : null,
      listen,
      compare: await comparePairs(emotion),
    });
  }

  if (args.dry_run) {
    console.log(JSON.stringify({
      set: SET,
      run_id: RUN_ID,
      profiles_snapshot: { set: profilesSnapshot.set, sha256: profilesSnapshot.sha256, captured_at: profilesSnapshot.captured_at },
      human_labels: Boolean(draft && labelDoc),
      out: outPath,
      listening_page: join(listenDir, "index.html"),
      axes: sections.map((section) => ({
        axis: section.axis,
        clips: section.digest?.clips ?? null,
        distinct_texts: section.digest?.distinct_texts ?? null,
        pass_rate: section.digest ? Number(section.digest.pass_rate?.toFixed(2)) : null,
        human_kept: section.confusion ? `${section.confusion.kept}/${section.confusion.intended}` : null,
        stress_run: section.listen?.run ?? null,
        mp3_found: section.listen?.files.length ?? 0,
        compare_pairs: section.compare?.rows.length ?? 0,
      })),
      planned_llm_calls: 0,
      planned_fish_calls: 0,
      planned_embedding_calls: 0,
    }, null, 2));
    return;
  }

  const generatedAt = new Date().toISOString();
  // --page-only는 워크시트를 그대로 두고 듣기 페이지만 다시 만든다.
  if (!args.page_only) {
    await writeFile(outPath, renderWorksheet({ sections, generatedAt, sourceRun: RUN_ID, stressSet: SET }));
  }
  await mkdir(listenDir, { recursive: true });
  await writeFile(join(listenDir, "index.html"), renderListeningPage({ sections, generatedAt, stressSet: SET }));

  console.log(`══ 7축 정의 워크시트 · ${SET} · 재료 런 ${RUN_ID} ══\n`);
  console.log("축            클립  대사종  통과율   사람이 유지   들을 파일");
  for (const section of sections) {
    const d = section.digest;
    const c = section.confusion;
    console.log(
      `  ${section.axis.padEnd(13)}` +
      `${String(d?.clips ?? "—").padStart(3)}` +
      `${String(d?.distinct_texts ?? "—").padStart(7)}` +
      `${(d?.pass_rate != null ? `${Math.round(d.pass_rate * 100)}%` : "—").padStart(8)}` +
      `${(c ? `${c.kept}/${c.intended}` : "—").padStart(13)}` +
      `${String(section.listen?.files.length ?? 0).padStart(11)}개`,
    );
  }

  const missing = sections.filter((section) => !section.digest || !section.listen?.files.length);
  if (missing.length) {
    console.log(`\n⚠ 자료가 빠진 축: ${missing.map((section) => section.axis).join(", ")}`);
  }

  if (!args.page_only) console.log(`\n워크시트 → ${outPath}`);
  console.log(`${args.page_only ? "\n" : ""}듣기 페이지 → ${join(listenDir, "index.html")} (워크시트는 --page-only라 보존)`);
  console.log("\n브라우저로 듣기 페이지를 열고, 워크시트의 빈칸을 채우면 됩니다.");
  console.log("설정에 적힌 말을 옮기지 말고 **들은 대로** 적는 것이 요점입니다.\n");
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
}).finally(closeRegistry);
