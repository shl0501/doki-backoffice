// 인수 증거 **수집** — 생성·측정·캐시. 조립(순수)은 lib/acceptance.mjs에 있다.
//
//   전담 감정 성우 + 감정 태그 → 검증문장 (축당 Fish 12 + 감정 대본 6)
//   중립 성우     + 같은 태그  → 같은 문장 (태그·문장별 해시 캐시 — 재검사 0)
//      → 같은 문장끼리 빼기 → 잡음 바닥·사람 배우 대역 대조 → 증거 리포트
//
// 파이프라인 finalize와 CLI가 같은 검사·캐시 계약을 사용한다. 캐시 키는 성우,
// 태그, 문장, TTS 설정을 포함하며 경로는 `runs/acceptance-<세트>/…`다.

import { createHash } from "node:crypto";
import { join } from "node:path";

import { ensureDirectory, requestAudio, writeJson, pathExists, loadJson } from "#shared";
import { annotate } from "./emotion-map.mjs";
import { toWav16kMono } from "./ffmpeg-client.mjs";
import { buildTtsRequest } from "./pipeline-config.mjs";
import { PIPELINE_ROOT } from "./paths.mjs";
import { expectationForText, judgeContour, measureContours } from "./prosody-client.mjs";
import { setNameFor } from "./registry.mjs";
import { buildAcceptanceEvidence } from "./acceptance.mjs";

/** 중립 성우 낭독 캐시 키 — 성우·태그·문장·TTS 파라미터가 같으면 같은 파일. */
function anchorCacheId(config, anchorReferenceId, cues, text) {
  const key = JSON.stringify({
    reference_id: anchorReferenceId, cues,
    model: config.fish.model, defaults: config.fish.tts_defaults, text,
  });
  return createHash("sha1").update(key).digest("hex").slice(0, 16);
}

export async function loadAcceptanceLines() {
  return (await loadJson(join(PIPELINE_ROOT, "assets", "acceptance-script-ko.json"))).lines;
}

/** 감정 대본 조건(축별 6문장). 감정 맥락이 포함된 제품 조건의 관찰에 사용한다. */
export async function loadEmotionalAcceptanceLines() {
  return (await loadJson(join(PIPELINE_ROOT, "assets", "acceptance-emotional-script-ko.json"))).lines;
}

async function loadReferenceDoc() {
  return loadJson(join(PIPELINE_ROOT, "data", "emotion-reference", "emotion-reference.ravdess.json"));
}

/**
 * 한 축의 생성 계획 — 작업 폴더 경로와 클립별 mp3 경로·캐시 id를 만든다.
 * dry-run의 견적과 실제 생성이 같은 함수를 부른다.
 */
export function acceptancePlan(config, { emotion, model, anchor, lines, emotionalLines = [] }) {
  const workRoot = join(PIPELINE_ROOT, "runs", `acceptance-${setNameFor(config)}`);
  const anchorDir = join(workRoot, "anchor");
  const cues = emotion.cue_ladder[0]; // 사다리 첫 단 cue
  const dir = join(workRoot, `${emotion.id}-v${model.version}`);
  const targetClips = lines.map((text, index) => ({
    index, text, id: `l${String(index).padStart(2, "0")}`,
    mp3: join(dir, "mp3", `l${String(index).padStart(2, "0")}.mp3`),
  }));
  const anchorClips = lines.map((text, index) => {
    const id = anchorCacheId(config, anchor.reference_id, cues, text);
    return { index, text, id, mp3: join(anchorDir, "mp3", `${id}.mp3`) };
  });
  // 감정 대본 조건 — 클립 id 접두는 e, 중립 대본 조건은 l. 앵커는 같은 해시 캐시를 쓴다.
  const emotionalTargetClips = emotionalLines.map((text, index) => ({
    index, text, id: `e${String(index).padStart(2, "0")}`,
    mp3: join(dir, "mp3", `e${String(index).padStart(2, "0")}.mp3`),
  }));
  const emotionalAnchorClips = emotionalLines.map((text, index) => {
    const id = anchorCacheId(config, anchor.reference_id, cues, text);
    return { index, text, id, mp3: join(anchorDir, "mp3", `${id}.mp3`) };
  });
  return { workRoot, anchorDir, dir, cues, targetClips, anchorClips, emotionalTargetClips, emotionalAnchorClips };
}

export async function countMisses(clips) {
  let misses = 0;
  for (const clip of clips) if (!(await pathExists(clip.mp3))) misses += 1;
  return misses;
}

async function generateMissing({ config, apiKey, clips, referenceId, cues, onTts }) {
  let generated = 0;
  for (const clip of clips) {
    if (await pathExists(clip.mp3)) continue;
    onTts?.();
    await requestAudio({
      endpoint: config.fish.tts_endpoint, apiKey, model: config.fish.model,
      request: buildTtsRequest(config, { text: annotate(clip.text, cues), referenceId }),
      outputPath: clip.mp3,
    });
    generated += 1;
  }
  return generated;
}

async function measureClips(clips, dir, name) {
  const wavs = [];
  for (const clip of clips) {
    const wav = join(dir, "wav", `${clip.id}.wav`);
    if (!(await pathExists(wav))) await toWav16kMono(clip.mp3, wav);
    wavs.push({ id: clip.id, wav });
  }
  return measureContours(wavs, join(dir, "prosody"), name);
}

/** 줄마다 judgeContour를 걸어 violation 판정 수를 센다. 측정 실패 줄은 건너뛴다. */
function countProsodyViolations(lines, contours, idOf) {
  let violations = 0;
  lines.forEach((text, index) => {
    const contour = contours.get(idOf(index));
    if (!contour?.ok) return;
    if (judgeContour(expectationForText(text), contour.contour, contour.final_delta_st) === "violation") violations += 1;
  });
  return violations;
}

/**
 * 한 축의 인수 증거를 생성·측정·조립해 `acceptance-report.json`으로 저장하고 반환한다.
 *
 * @param onTts Fish 호출 1회마다 불린다. 파이프라인이 런 예산 차감에 쓰고,
 *              CLI 단독 실행은 넘기지 않는다.
 */
export async function collectAcceptanceEvidence({ config, emotion, model, anchor, apiKey, onTts }) {
  const lines = await loadAcceptanceLines();
  const emotionalLines = (await loadEmotionalAcceptanceLines())[emotion.id] ?? [];
  const reference = await loadReferenceDoc();
  const plan = acceptancePlan(config, { emotion, model, anchor, lines, emotionalLines });

  await ensureDirectory(join(plan.dir, "mp3"));
  await ensureDirectory(join(plan.anchorDir, "mp3"));
  const madeTarget = await generateMissing({
    config, apiKey, clips: [...plan.targetClips, ...plan.emotionalTargetClips],
    referenceId: model.reference_id, cues: plan.cues, onTts,
  });
  const madeAnchor = await generateMissing({
    config, apiKey, clips: [...plan.anchorClips, ...plan.emotionalAnchorClips],
    referenceId: anchor.reference_id, cues: plan.cues, onTts,
  });

  const targetContours = await measureClips(plan.targetClips, plan.dir, "target");
  const anchorContours = await measureClips(plan.anchorClips, plan.anchorDir, "anchor");

  const pairedRows = plan.targetClips.map((clip, index) => ({
    text_id: clip.id,
    target: targetContours.get(clip.id) ?? null,
    anchor: anchorContours.get(plan.anchorClips[index].id) ?? null,
  }));
  const evidence = buildAcceptanceEvidence({ axis: emotion.id, pairedRows, reference });
  const prosodyViolations = countProsodyViolations(lines, targetContours, (index) => plan.targetClips[index].id);

  // ── 감정 대본 조건 — 감정 있는 글에 같은 태그를 걸어 같은 짝을 한 벌 더 만든다 ──
  let emotionalEvidence = null;
  let emotionalProsodyViolations = null;
  if (emotionalLines.length) {
    const emotionalTargetContours = await measureClips(plan.emotionalTargetClips, plan.dir, "target-emotional");
    const emotionalAnchorContours = await measureClips(plan.emotionalAnchorClips, plan.anchorDir, "anchor-emotional");
    const emotionalRows = plan.emotionalTargetClips.map((clip, index) => ({
      text_id: clip.id,
      target: emotionalTargetContours.get(clip.id) ?? null,
      anchor: emotionalAnchorContours.get(plan.emotionalAnchorClips[index].id) ?? null,
    }));
    emotionalEvidence = buildAcceptanceEvidence({ axis: emotion.id, pairedRows: emotionalRows, reference });
    emotionalProsodyViolations = countProsodyViolations(
      emotionalLines, emotionalTargetContours, (index) => plan.emotionalTargetClips[index].id,
    );
  }

  const report = {
    tool: "accept-emotion-model",
    decision: "",
    set: setNameFor(config),
    emotion: emotion.id, version: model.version, reference_id: model.reference_id,
    cues: plan.cues,
    anchor: { emotion: "neutral", version: anchor.version ?? null, reference_id: anchor.reference_id },
    generated_new: { target: madeTarget, anchor: madeAnchor },
    prosody_violations: prosodyViolations,
    our_voices_used_as_standard: false,
    reference_corpus: reference.corpus?.id ?? null,
    evidence,
    // 감정 대본 조건의 증거. 감정 대본이 없는 축이면 null.
    evidence_emotional: emotionalEvidence,
    prosody_violations_emotional: emotionalProsodyViolations,
    emotional_note: emotionalLines.length
      ? "감정 대본 조건: 같은 글을 양쪽이 읽어 글 효과는 상쇄. RAVDESS 대역과는 조건이 달라 참고만"
      : "감정 대본 없음 — assets/acceptance-emotional-script-ko.json에 이 축 항목이 없다",
    generated_at: new Date().toISOString(),
  };
  await writeJson(join(plan.dir, "acceptance-report.json"), report);
  return report;
}

/** 레지스트리 항목에 증거 요약을 남긴다 — 합불 칸(human_verdict)은 비워 둔다. */
export function recordAcceptanceOnRegistry(registry, emotionId, report) {
  const entry = (registry.emotions[emotionId] ?? []).find((item) => item.reference_id === report.reference_id);
  if (!entry) return false;
  entry.acceptance = {
    verdict_by: "human", human_verdict: null, // blind 청취가 채우는 자리
    cues: report.cues, flags: report.evidence.flags,
    prosody_violations: report.prosody_violations,
    updated_at: new Date().toISOString(),
  };
  return true;
}
