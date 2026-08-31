// Stage 3 — base 보이스 + 감정 cue로 발화를 생성하고, 게이트를 통과한 클립으로 감정별 클론을
// 만든 뒤 held-out 대본으로 최종 게이트를 건다. neutral 승격과 사람 클립 검토도 여기서 돈다.
// 설계: voice-lab/docs/generation/pipeline-design.md §2~§4

import { readFile } from "node:fs/promises";
import { join } from "node:path";

import { ensureDirectory, requestAudio, pathExists } from "#shared";
import { EMOTIONS, cuesForAttempt, samplingForAttempt, RETRY_LADDER } from "../../lib/emotion-map.mjs";
import { durationSeconds, makeCoverImage, prepareForEmbedding, safeFileId, toWav16kMono } from "../../lib/ffmpeg-client.mjs";
import { buildCentroid, embedClips, scoreAgainstProfile } from "../../lib/embedding-client.mjs";
import { annotate } from "../../lib/emotion-map.mjs";
import { deleteVoiceModel } from "../fish-api.mjs";
import { buildTtsRequest } from "../../lib/pipeline-config.mjs";
import { emotionClipId, emotionStageDir } from "../rebuild.mjs";
import { PIPELINE_ROOT, consumeBudget } from "../run-state.mjs";
import {
  AXIS_GATE_MODE, THRESHOLDS_ARE_PROVISIONAL, clipPasses, judgeEmotion, shouldAbandonAxis,
} from "../../lib/emotion-gate.mjs";
import { expectationForText, judgeContour, measureContours, prosodyGate } from "../../lib/prosody-client.mjs";
import {
  MAX_ACTIVE_PER_EMOTION, addModel, loadRegistry, markInactive, nextVersion,
  protectedReferenceIds, pruneCandidates, saveRegistry,
} from "../../lib/registry.mjs";
import {
  effectiveTargetClips, needsReview, undecidedClipIds, usableClips,
} from "../clip-review.mjs";
import { applyPromotion, completePromotion, promotionBlocksAxis, promotionMode } from "../promotion.mjs";
import { buildCentroidAndReanchor, loadScriptLines } from "./20-design-base.mjs";
import { cleanWorkDirectory, workDirectory } from "../workspace.mjs";

/**
 * 감정 게이트 — 대상 클립과 중립 기준본의 음향 차이를 판정한다.
 *
 * 기준본은 같은 base 화자·같은 문장·중립 cue로 뽑고, 문장 단위로 메모리와
 * 디스크(emotion-gate/neutral/<키>.mp3) 양쪽에 캐시한다.
 * getBaseId는 게터다 — 승격이 루프 중간에 base를 갈아 끼운다.
 */
function createEmotionGate({ ctx, config, loop, getBaseId, apiKey }) {
  const { state, log } = ctx;
  const gateDir = join(ctx.runDir, "emotion-gate");
  const workDir = workDirectory(ctx.runDir, "emotion-loop", "emotion-gate");
  const neutralCues = cuesForAttempt("neutral", 0);

  const cache = new Map();

  async function neutralFeatures(text) {
    if (cache.has(text)) return cache.get(text);
    const key = safeFileId(text).slice(0, 48);
    const mp3 = join(gateDir, "neutral", `${key}.mp3`);
    await ensureDirectory(join(gateDir, "neutral"));
    if (!(await pathExists(mp3))) {
      consumeBudget(state, config, "tts_calls");
      await requestAudio({
        endpoint: config.fish.tts_endpoint, apiKey, model: config.fish.model,
        request: buildTtsRequest(config, { text: annotate(text, neutralCues), referenceId: getBaseId() }),
        outputPath: mp3,
      });
      log(`  중립 기준본 생성: ${key}`);
    }
    await ensureDirectory(join(workDir, "neutral"));
    const wav = join(workDir, "neutral", `${key}.wav`);
    if (!(await pathExists(wav))) await toWav16kMono(mp3, wav);
    const rows = await measureContours([{ id: key, wav }], join(workDir, "prosody"), `neutral-${key}`);
    const features = rows.get(key) ?? null;
    cache.set(text, features);
    return features;
  }

  return {
    async judge({ axis, clipId, text, wav }) {
      const neutral = await neutralFeatures(text);
      const rows = await measureContours([{ id: clipId, wav }], join(workDir, "prosody"), `target-${clipId}`);
      return judgeEmotion(axis, rows.get(clipId) ?? null, neutral);
    },
  };
}

function cloneTitle(config, emotion, version) {
  return (config.emotion_loop.title_template ?? "1-ai-{title_ko}{version}")
    .replaceAll("{id}", emotion.id)
    .replaceAll("{label_ko}", emotion.label_ko)
    .replaceAll("{title_ko}", emotion.title_ko)
    .replaceAll("{version}", String(version));
}

async function scoreClips(clips, workDir, name, profilePath, minEmbedSeconds) {
  const { prepared } = await prepareForEmbedding(clips, join(workDir, "wav"), { minSeconds: minEmbedSeconds });
  if (prepared.length === 0) return {};
  const { path: embPath } = await embedClips(prepared, workDir, name);
  const result = await scoreAgainstProfile(embPath, profilePath, join(workDir, `${name}.scores.json`));
  return result.scores;
}

export async function run(ctx) {
  const { config, state, save, apiKey, log } = ctx;
  const loop = config.emotion_loop;
  const humanReview = Boolean(loop.human_review);
  const minEmbed = config.embedding.min_clip_seconds_embed;

  const scriptAsset = JSON.parse(await readFile(join(PIPELINE_ROOT, loop.script_file), "utf8"));
  const validationLines = (await readFile(join(PIPELINE_ROOT, loop.validation_file), "utf8"))
    .split("\n").map((line) => line.trim()).filter(Boolean);
  // 세트가 축마다 정의한 대표 발화. 아래에서 대본 풀의 첫 슬롯에 꽂는다.
  const signatures = loop.signature_file
    ? JSON.parse(await readFile(join(PIPELINE_ROOT, loop.signature_file), "utf8")).texts
    : {};

  // 감정 게이트를 켜면 문장마다 중립 기준본 TTS가 1회씩 더 든다.
  const emotionGate = loop.emotion_gate?.enabled
    ? createEmotionGate({ ctx, config, loop, getBaseId: () => state.design.base_reference_id, apiKey })
    : null;
  if (emotionGate) {
    log(`감정 게이트 켜짐 — 문장마다 중립 기준본을 만든다 (cap ${loop.per_emotion_tts_cap})`);
    if (THRESHOLDS_ARE_PROVISIONAL) {
      log("  ⚠ 통과 임계는 잠정이다 — 출처는 사람 배우 반복짝 잡음 바닥으로 유효하지만");
      log("     영어 코퍼스 단일 출처다. 세 언어 생존·사람 청취 보정 전까지 잠정.");
    }
  }

  // 축별 실패는 record.abandoned에 기록하고 나머지 축을 처리한다. 하나라도 접히면
  // 스테이지 종료 상태를 needs_attention으로 설정한다.
  async function abandonAxis(record, emotion, reason) {
    record.abandoned = { reason, at: new Date().toISOString() };
    log(`⚠ ${emotion.id}(${emotion.label_ko}) 축을 접고 계속: ${reason}`);
    await save(state);
  }

  // 검토 대기 축을 모아 두었다가 루프 끝에서 한 번에 awaiting_user로 멈춘다.
  const pendingReview = [];

  emotions: for (const emotion of EMOTIONS) {
    // neutral 승격 체크포인트 — neutral이 held-out까지 통과했고 승격이 미완이면
    // 중립 클론을 base로 바꾸고 centroid·재앵커링을 다시 확정한다.
    // 중간에 끊기면 promotion.done이 false로 남아 재개가 여기서 다시 시도한다.
    if (promotionMode(config) === "neutral_clone" && !state.design.promotion?.done) {
      const neutral = state.emotions.neutral;
      if (neutral?.reference_id && neutral?.final_gate?.passed) {
        if (!state.design.promotion) {
          applyPromotion(state, { neutralReferenceId: neutral.reference_id });
          await save(state);
          log(`base 승격: ${state.design.promotion.source} → ${neutral.reference_id} (neutral 클론)`);
        }
        await buildCentroidAndReanchor(ctx, await loadScriptLines(config), { centroidDirName: "centroid-promoted" });
        completePromotion(state);
        await save(state);
        log(`승격 완료 — 이후 축은 T_op(final)=${state.design.t_op_final.toFixed(4)}, 승격된 centroid 기준`);
      } else if (promotionBlocksAxis(state, config, emotion.id)) {
        // 승격 미완 + neutral 아닌 축 → 루프를 끊는다.
        break;
      }
    }

    // 앵커는 축마다 state에서 다시 읽는다 (승격이 루프 중간에 갈아 끼운다).
    const tOp = state.design.t_op_final;
    const profilePath = state.design.centroid_path;
    const baseId = state.design.base_reference_id;

    const existing = state.emotions[emotion.id];
    if (existing?.reference_id && existing?.final_gate?.passed) continue;

    const basePool = scriptAsset.lines[emotion.id];
    if (!basePool?.length) throw new Error(`감정 대본에 ${emotion.id} 줄이 없습니다.`);
    // 서명은 문자열 또는 문자열 배열이다. 배열은 공백으로 이어 붙여 한 발화로 만든다.
    const signature = signatures?.[emotion.id];
    const signatureLines = signature ? [Array.isArray(signature) ? signature.join(" ") : signature] : [];
    const pool = [...signatureLines, ...basePool];
    const record = state.emotions[emotion.id] ??= {
      passed_clips: [], attempts: [], tts_used: 0, reference_id: null, final_gate: null,
    };
    // 2세대부터 산출물 폴더와 클립 id에 세대 번호가 섞인다.
    const generation = record.generation ?? 1;
    const stageDir = emotionStageDir(ctx.runDir, emotion.id, generation);
    if (generation > 1) log(`${emotion.id} ${generation}세대 재생성 — 산출물은 g${generation}/에 쌓인다`);
    // 축별 게이트 모드: enforce는 합불에 반영, observe는 기록만, off는 판정하지 않는다.
    const gateMode = AXIS_GATE_MODE[emotion.id] ?? "observe";
    if (emotionGate && gateMode !== "off") log(`${emotion.id} 감정 게이트 모드: ${gateMode}`);
    // 재클론 잔여 횟수와 제외 목록은 state에 남아 재개 때 이어진다.
    record.reclone_left ??= loop.reclone_retries;
    record.excluded ??= [];
    if (record.abandoned) delete record.abandoned; // 재진입하면 접힘 표식을 지운다

    // --- 3a. 통과 클립 수집 ---
    let slot = record.passed_clips.length;
    let lineCursor = record.attempts.length; // 결정적 줄 선택 (재개 시에도 이어짐)
    // 수집 목표는 usableClips(제외되지 않은 통과 클립)와 effectiveTargetClips(추가 샘플링
    // 요청을 더한 목표 수) 기준이다. 상한은 per_emotion_tts_cap.
    while (
      (usableClips(record).length < effectiveTargetClips(record, loop)
        || totalSeconds(usableClips(record)) < loop.target_seconds)
      && record.tts_used < loop.per_emotion_tts_cap
    ) {
      let passed = false;
      for (let attempt = 0; attempt < RETRY_LADDER.length; attempt += 1) {
        if (record.tts_used >= loop.per_emotion_tts_cap) break;
        const sampling = samplingForAttempt(attempt);
        if (sampling.next_line) lineCursor += 1;
        const poolIndex = lineCursor % pool.length;
        const line = pool[poolIndex];
        // 서명 슬롯의 길이 하한은 3초, 나머지는 loop.min_clip_seconds.
        const minClipSeconds = poolIndex < signatureLines.length
          ? Math.min(3, loop.min_clip_seconds)
          : loop.min_clip_seconds;
        const cues = cuesForAttempt(emotion.id, attempt);
        // 대괄호로 시작하는 줄([sobbing]… 등)은 사다리 cue를 덧붙이지 않고 그대로 보낸다.
        // 판정·전사에는 태그를 제거한 원문(plainLine)을 쓴다.
        const hasEmbeddedTags = /^\[/.test(line);
        const plainLine = hasEmbeddedTags ? line.replaceAll(/\[[^\]]+\]/g, "").trim() : line;
        const ttsText = hasEmbeddedTags ? line : annotate(line, cues);
        const clipId = emotionClipId(emotion.id, generation, slot, attempt);
        const outputPath = join(stageDir, "clips", `${clipId}.mp3`);
        await ensureDirectory(join(stageDir, "clips"));

        if (!(await pathExists(outputPath))) {
          consumeBudget(state, config, "tts_calls");
          record.tts_used += 1;
          await requestAudio({
            endpoint: config.fish.tts_endpoint, apiKey, model: config.fish.model,
            request: buildTtsRequest(config, {
              text: ttsText,
              temperature: sampling.temperature, topP: sampling.top_p,
              referenceId: baseId,
            }),
            outputPath,
          });
        }

        const duration = await durationSeconds(outputPath);
        const scoringDir = workDirectory(
          ctx.runDir, "emotion-loop", emotion.id, `g${generation}`, "scoring", clipId,
        );
        const scores = await scoreClips(
          [{ id: clipId, source: outputPath }], scoringDir, clipId, profilePath, minEmbed,
        );
        const cosine = scores[clipId];
        const speakerOk = cosine !== undefined && cosine >= tOp
          && duration !== null && duration >= minClipSeconds;
        // 억양 게이트: 화자 게이트 통과분만 검사 (statement→상승, 판정의문문→하강이면 탈락)
        let prosody = { passed: true, verdict: "skipped" };
        if (speakerOk) {
          prosody = await prosodyGate(
            { id: clipId, wav: join(scoringDir, "wav", `${clipId}.wav`), text: plainLine },
            join(scoringDir, "prosody"),
          );
        }
        // 감정 게이트: 같은 문장의 중립 기준본과 대상 클립의 음향 차이를 본다.
        // 화자·억양 게이트를 통과한 클립에만 적용한다.
        let emotionVerdict = { passed: true, verdict: "skipped" };
        if (speakerOk && prosody.passed && emotionGate && gateMode !== "off") {
          emotionVerdict = await emotionGate.judge({
            axis: emotion.id, clipId, text: plainLine,
            wav: join(scoringDir, "wav", `${clipId}.wav`),
          });
        }
        // observe 축은 flat이어도 통과한다. 판정은 attempts에 남고, 차단은 enforce 축만이다.
        const ok = clipPasses({
          speakerOk, prosodyOk: prosody.passed, gateMode, emotionOk: emotionVerdict.passed,
        });
        record.attempts.push({
          clip: clipId, slot, attempt, cues, cosine: cosine ?? null,
          duration_s: duration, prosody: prosody.verdict ?? null,
          prosody_delta_st: prosody.final_delta_st ?? null,
          emotion: emotionVerdict.verdict ?? null,
          emotion_delta: emotionVerdict.delta ?? null, passed: ok,
        });
        log(`${emotion.id} slot ${slot} attempt ${attempt}: cosine=${cosine?.toFixed(4) ?? "n/a"} dur=${duration?.toFixed(1) ?? "?"}s prosody=${prosody.verdict ?? "-"} emotion=${emotionVerdict.verdict}${emotionVerdict.delta != null ? `(${emotionVerdict.delta})` : ""} → ${ok ? "PASS" : "fail"}`);
        if (ok) {
          record.passed_clips.push({ id: clipId, path: outputPath, text: ttsText, plain_text: plainLine, cosine, duration_s: duration });
          passed = true;
        }
        await save(state);
        await cleanWorkDirectory(scoringDir);
        if (ok) break;
      }
      slot += 1;
      lineCursor += 1;
      if (!passed && record.tts_used >= loop.per_emotion_tts_cap) break;
      // enforce 축에서 flat 판정이 임계 이상 쌓이면 수집을 접는다.
      if (emotionGate && gateMode === "enforce"
        && shouldAbandonAxis(record.attempts.map((a) => ({ verdict: a.emotion })))) {
        await abandonAxis(record, emotion, "감정 게이트 flat 비율 초과 — cue가 감정을 끌어내지 못한다");
        continue emotions;
      }
    }

    const usable = usableClips(record);
    if (usable.length < 2) {
      await abandonAxis(record, emotion,
        `쓸 수 있는 클립 ${usable.length}개뿐 (cap=${loop.per_emotion_tts_cap} 소진) — T_op·cue 사다리·재료를 검토해야 한다`);
      continue;
    }
    if (usable.length < effectiveTargetClips(record, loop)) {
      log(`경고: ${emotion.id} 쓸 수 있는 클립 ${usable.length}/${effectiveTargetClips(record, loop)} (캡 도달) — 있는 클립으로 진행`);
    }

    // --- 검토 관문: 결정 안 된 클립이 있으면 클론을 뜨지 않고 사람을 기다린다 ---
    if (humanReview && needsReview(record)) {
      pendingReview.push(emotion.id);
      log(`${emotion.id}: 검토 대기 클립 ${undecidedClipIds(record).length}개 — 클론 전 사람 확인 필요`);
      continue;
    }

    // --- 3b. 감정 클론 생성 + 최종 게이트 (실패 시 부분집합 교체 재클론) ---
    while (!record.final_gate?.passed) {
      if (!record.reference_id) {
        // 검토 모드에서는 승인된 클립만 클론 재료가 된다.
        const approvedSet = humanReview ? new Set(record.review?.approved ?? []) : null;
        const ranked = [...record.passed_clips]
          .filter((clip) => !record.excluded.includes(clip.id))
          .filter((clip) => !approvedSet || approvedSet.has(clip.id))
          .sort((a, b) => b.cosine - a.cosine);
        const selection = [];
        let seconds = 0;
        for (const clip of ranked) {
          if (seconds >= loop.clone_max_seconds) break;
          selection.push(clip);
          seconds += clip.duration_s;
        }
        if (selection.length < 2) {
          await abandonAxis(record, emotion, "클론에 쓸 클립이 부족하다 (제외 누적 후 2개 미만)");
          continue emotions;
        }
        consumeBudget(state, config, "model_creates");
        const { createCloneModel } = await import("../fish-api.mjs");
        // 버전 넘버링: 세트별 레지스트리 기준 다음 번호 (제목은 config 템플릿)
        const registry = await loadRegistry(config);
        record.pending_version ??= nextVersion(registry, emotion.id);
        const title = cloneTitle(config, emotion, record.pending_version);
        // 감정 라벨을 넣은 단색 커버 이미지 (공개 모델의 필수 항목)
        const coverImagePath = join(stageDir, "cover.png");
        await makeCoverImage({ text: emotion.title_ko, color: emotion.cover_color, outputPath: coverImagePath });
        const model = await createCloneModel({
          apiKey, title,
          visibility: loop.visibility ?? "private",
          coverImagePath,
          // 전사(texts)는 태그를 제거한 원문을 넘긴다.
          clips: selection.map((clip) => ({ path: clip.path, text: clip.plain_text ?? clip.text })),
        });
        record.reference_id = model.reference_id;
        record.clone_clips = selection.map((clip) => clip.id);
        log(`${emotion.id} 클론 등록: ${model.reference_id} (클립 ${selection.length}개, ${seconds.toFixed(0)}s)`);
        await save(state);
      }

      // held-out 검증 대본으로 게이트
      const gateDir = await ensureDirectory(join(stageDir, "gate", record.reference_id));
      const gateWorkDir = workDirectory(
        ctx.runDir, "emotion-loop", emotion.id, `g${generation}`, "gate", record.reference_id,
      );
      const gateClips = [];
      const primaryCues = emotion.cue_ladder[0];
      for (let index = 0; index < Math.min(4, validationLines.length); index += 1) {
        const outputPath = join(gateDir, `gate-${index}.mp3`);
        gateClips.push({ id: `gate-${index}`, source: outputPath });
        if (await pathExists(outputPath)) continue;
        consumeBudget(state, config, "tts_calls");
        await requestAudio({
          endpoint: config.fish.tts_endpoint, apiKey, model: config.fish.model,
          request: buildTtsRequest(config, {
            text: annotate(validationLines[index], primaryCues),
            referenceId: record.reference_id,
          }),
          outputPath,
        });
        await save(state);
      }
      const scores = await scoreClips(gateClips, gateWorkDir, "gate", profilePath, minEmbed);
      const values = Object.values(scores);
      const mean = values.reduce((sum, value) => sum + value, 0) / values.length;
      const min = Math.min(...values);
      // 억양 게이트: held-out 대본(평서문) 기준 위반 0건 요구
      const gateContours = await measureContours(
        gateClips.map((clip) => ({ id: clip.id, wav: join(gateWorkDir, "wav", `${clip.id}.wav`) })),
        join(gateWorkDir, "prosody"), "gate",
      );
      let prosodyViolations = 0;
      for (let index = 0; index < gateClips.length; index += 1) {
        const contour = gateContours.get(`gate-${index}`);
        if (!contour?.ok) continue;
        if (judgeContour(expectationForText(validationLines[index]), contour.contour, contour.final_delta_st) === "violation") {
          prosodyViolations += 1;
        }
      }
      const passed = values.length >= 2 && mean >= tOp && min >= tOp - loop.final_gate_min_delta
        && prosodyViolations === 0;
      record.final_gate = { passed, mean, min, prosody_violations: prosodyViolations, scores, reference_id: record.reference_id };
      log(`${emotion.id} 최종 게이트: mean=${mean.toFixed(4)} min=${min.toFixed(4)} prosody_violations=${prosodyViolations} → ${passed ? "PASS" : "FAIL"}`);
      await save(state);

      if (passed) {
        // 레지스트리 등록 (게이트 통과 모델만)
        const registry = await loadRegistry(config);
        addModel(registry, emotion.id, {
          version: record.pending_version,
          reference_id: record.reference_id,
          title: cloneTitle(config, emotion, record.pending_version),
          gate: { mean, min, prosody_violations: prosodyViolations },
        });
        // 활성 상한 초과분을 레지스트리에서 비활성으로 표시한다. 방금 등록한 모델과
        // 제품이 serving 중인 reference_id는 건드리지 않는다. Fish 계정의 모델 삭제는
        // tools/prune-registry.mjs로 따로 한다.
        const protectedIds = await protectedReferenceIds();
        for (const model of pruneCandidates(registry, emotion.id, { protectedId: record.reference_id })) {
          if (protectedIds.has(model.reference_id)) continue;
          markInactive(registry, emotion.id, model.reference_id,
            `활성 상한 ${MAX_ACTIVE_PER_EMOTION} 초과 — compositeScore 최저로 자동 비활성`);
          log(`${emotion.id} 레지스트리 프루닝: v${model.version}(${model.reference_id}) 비활성`);
        }
        await saveRegistry(registry, config);
      } else {
        if (record.reclone_left <= 0) {
          await abandonAxis(record, emotion,
            `최종 게이트 실패 (mean=${mean.toFixed(4)}, min=${min.toFixed(4)}, prosody=${prosodyViolations}, `
            + `T_op=${tOp.toFixed(4)}) · 재클론 소진. 실패 클론 ${record.reference_id}는 계정에 남아 있다`);
          continue emotions;
        }
        record.reclone_left -= 1;
        // 실패한 클론 모델은 계정에서 제거하고, 가장 낮은 cosine 클립을 제외해 재클론
        try {
          await deleteVoiceModel({ apiKey, referenceId: record.reference_id });
          log(`${emotion.id} 게이트 실패 클론 삭제: ${record.reference_id}`);
        } catch (error) {
          log(`실패 클론 삭제 불가(${error.message}) — 수동 정리 필요: ${record.reference_id}`);
        }
        const lowest = [...record.passed_clips]
          .filter((clip) => record.clone_clips.includes(clip.id))
          .sort((a, b) => a.cosine - b.cosine)[0];
        record.excluded.push(lowest.id);
        log(`${emotion.id} 재클론: ${lowest.id} 제외 후 재시도`);
        record.reference_id = null;
        record.final_gate = null;
        await save(state);
      }
    }

    // 게이트 클립으로 감정별 centroid를 저장해 finalize의 base+7축 행렬에 사용한다.
    const gateDir = join(stageDir, "gate", record.reference_id);
    const gateWorkDir = workDirectory(
      ctx.runDir, "emotion-loop", emotion.id, `g${generation}`, "gate", record.reference_id,
    );
    const { prepared } = await prepareForEmbedding(
      (await Promise.all(
        Array.from({ length: Math.min(4, validationLines.length) }, async (_, index) => ({
          id: `gate-${index}`, source: join(gateDir, `gate-${index}.mp3`),
        })),
      )),
      join(gateWorkDir, "wav"), { minSeconds: minEmbed },
    );
    const { path: embPath } = await embedClips(prepared, gateWorkDir, "gate-centroid-src");
    const centroid = await buildCentroid(embPath, join(gateDir, "emotion-centroid.json"));
    record.centroid_path = join(gateDir, "emotion-centroid.json");
    record.centroid = centroid.centroid;
    await save(state);
    await cleanWorkDirectory(workDirectory(ctx.runDir, "emotion-loop", emotion.id, `g${generation}`));
  }

  // 검토 대기 축이 있으면 awaiting_user로 멈춘다 — 백오피스 잡 화면이 클립을 듣고
  // 승인/제외/추가 샘플링을 정한 뒤 review.decisions와 함께 재개한다.
  if (pendingReview.length) {
    state.review = { stage: "clips", pending: pendingReview, requested_at: new Date().toISOString() };
    state.status = "awaiting_user";
    state.note = [
      `클립 검토 대기: ${pendingReview.join(", ")}`,
      "백오피스 생성 잡 화면에서 축별 클립을 듣고 승인/제외(필요하면 추가 샘플링)를 정한 뒤 재개하세요.",
      `CLI 재개: node voice-lab/generation/run-pipeline.mjs --resume=${state.run_id} --clip-decisions=<decisions.json>`,
    ].join("\n");
    log(state.note);
    return save(state);
  }

  // finalize의 입력 계약은 7축 완비다. 접힌 축이 있으면 needs_attention으로 저장하고 멈춘다.
  const abandonedAxes = EMOTIONS.filter(
    (e) => state.emotions[e.id]?.abandoned && !state.emotions[e.id]?.final_gate?.passed,
  );
  if (abandonedAxes.length) {
    state.status = "needs_attention";
    state.note = `접힌 축: ${abandonedAxes.map((e) => e.id).join(", ")} — 사유는 state.emotions.<축>.abandoned. `
      + "재료·정의를 손본 뒤 --resume으로 재개하면 접힌 축만 다시 시도한다.";
    log(`⚠ ${abandonedAxes.length}개 축이 접혔다: ${abandonedAxes.map((e) => e.id).join(", ")}`);
    return save(state);
  }

  state.stage = "finalize";
  const saved = await save(state);
  await cleanWorkDirectory(workDirectory(ctx.runDir, "emotion-loop"));
  return saved;
}

function totalSeconds(clips) {
  return clips.reduce((sum, clip) => sum + (clip.duration_s ?? 0), 0);
}
