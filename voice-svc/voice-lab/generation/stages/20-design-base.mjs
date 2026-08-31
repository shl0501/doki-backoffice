// Stage 2 — 보이스 디자인 → 후보 선택 → base 클론 등록 → base 임베딩 프로필 생성 → JA→KO 재앵커링.
// 설계: voice-lab/docs/generation/pipeline-design.md §2

import { readFile } from "node:fs/promises";
import { join } from "node:path";

import { ensureDirectory, requestAudio, writeJson, pathExists } from "#shared";
import { prepareForEmbedding, saveBase64Audio } from "../../lib/ffmpeg-client.mjs";
import { buildCentroid, embedClips } from "../../lib/embedding-client.mjs";
import { annotate } from "../../lib/emotion-map.mjs";
import { createCloneModel, requestVoiceDesign, ttsInlineReference } from "../fish-api.mjs";
import { buildTtsRequest } from "../../lib/pipeline-config.mjs";
import { PIPELINE_ROOT, consumeBudget } from "../run-state.mjs";
import { reanchorThreshold } from "../../lib/threshold.mjs";
import { cleanWorkDirectory, workDirectory } from "../workspace.mjs";

// base 대본(config.base.script_file)의 빈 줄을 걷어낸 목록. emotion-loop의 승격 경로도 쓴다.
export async function loadScriptLines(config) {
  const path = join(PIPELINE_ROOT, config.base.script_file);
  const text = await readFile(path, "utf8");
  const lines = text.split("\n").map((line) => line.trim()).filter(Boolean);
  if (lines.length < 4) throw new Error(`base 대본 줄이 부족합니다: ${path}`);
  return lines;
}

export async function run(ctx) {
  const { config, state, save, apiKey, log, flags } = ctx;
  const design = config.voice_design;
  const stageDir = join(ctx.runDir, "design");
  const workDir = workDirectory(ctx.runDir, "design-base");

  if (state.design?.t_op_final !== undefined) {
    log("design-base 이미 완료 — 건너뜀");
    state.stage = "emotion-loop";
    const saved = await save(state);
    await cleanWorkDirectory(workDir);
    return saved;
  }

  // config.base.reference_id가 있으면 해당 모델에서 centroid를 만들고 재앵커링한다.
  if (config.base.reference_id) {
    state.design ??= { rounds: 0, candidates: null, selected: null };
    if (!state.design.base_reference_id) {
      state.design.base_reference_id = config.base.reference_id;
      state.design.skipped_design = true;
      log(`기존 보이스를 base로 사용: ${config.base.reference_id} (voice-design 건너뜀)`);
      await save(state);
    }
    return buildCentroidAndReanchor(ctx, await loadScriptLines(config));
  }

  if (!design.instruction.trim()) {
    throw new Error("설정 파일의 voice_design.instruction이 비어 있습니다. 원하는 목소리를 텍스트로 설명해 주세요.");
  }

  state.design ??= { rounds: 0, candidates: null, selected: null };
  const scriptLines = await loadScriptLines(config);

  // 1) voice-design 후보 생성. 후보 오디오는 런 폴더에 저장하고 state.design.candidates에 적는다.
  if (!state.design.candidates) {
    consumeBudget(state, config, "voice_design_requests");
    state.design.rounds += 1;
    const referenceText = scriptLines.find((line) => line.length <= 150) ?? scriptLines[0].slice(0, 150);
    log(`voice-design 호출 (round ${state.design.rounds}, n=${design.n})`);
    const candidates = await requestVoiceDesign({
      endpoint: config.fish.voice_design_endpoint, apiKey,
      instruction: design.instruction, referenceText,
      language: design.language, n: design.n,
      seed: design.seed !== undefined ? design.seed + state.design.rounds - 1 : undefined,
    });
    const saved = [];
    for (let index = 0; index < candidates.length; index += 1) {
      const candidate = candidates[index];
      // 확장자는 .wav로 고정한다. 실제 컨테이너 포맷은 ffmpeg가 내용으로 식별한다.
      const path = join(stageDir, "candidates", `round-${state.design.rounds}`, `cand-${index}.wav`);
      await saveBase64Audio(candidate.audio_base64, path);
      saved.push({
        index,
        id: candidate.id ?? String(index),
        path,
        text: candidate.text ?? referenceText,
        duration_ms: candidate.duration_ms,
      });
    }
    state.design.candidates = saved;
    await save(state);
  }

  // 2) 후보 선택. --select-candidate=<n>은 지정 후보, --auto-select는 임베딩 중심성 최고 후보,
  //    둘 다 없으면 awaiting_user로 멈춘다.
  if (state.design.selected === null || state.design.selected === undefined) {
    if (flags.selectCandidate !== undefined) {
      const chosen = Number(flags.selectCandidate);
      if (!state.design.candidates.some((candidate) => candidate.index === chosen)) {
        throw new Error(`--select-candidate=${flags.selectCandidate} 에 해당하는 후보가 없습니다.`);
      }
      state.design.selected = chosen;
      log(`후보 ${chosen} 선택됨 (수동)`);
    } else if (flags.autoSelect) {
      const candidateWorkDir = workDirectory(ctx.runDir, "design-base", "candidates");
      const { prepared } = await prepareForEmbedding(
        state.design.candidates.map((candidate) => ({ id: `cand-${candidate.index}`, source: candidate.path })),
        join(candidateWorkDir, "wav"),
        { minSeconds: config.embedding.min_clip_seconds_embed },
      );
      if (prepared.length === 0) throw new Error("모든 후보가 임베딩 최소 길이에 미달합니다.");
      const { path: embPath } = await embedClips(prepared, candidateWorkDir, "candidates");
      const centroid = await buildCentroid(embPath, join(candidateWorkDir, "cand-centroid.json"));
      const best = Object.entries(centroid.to_centroid_by_id)
        .sort((a, b) => b[1] - a[1])[0];
      state.design.selected = Number(best[0].replace("cand-", ""));
      log(`후보 ${state.design.selected} 선택됨 (자동, 중심성 ${best[1].toFixed(4)})`);
    } else {
      state.status = "awaiting_user";
      state.note = [
        "voice-design 후보를 사람이 확인할 차례입니다.",
        ...state.design.candidates.map((candidate) => `  후보 ${candidate.index}: ${candidate.path}`),
        `재개: node voice-lab/generation/run-pipeline.mjs --resume=${state.run_id} --select-candidate=<번호>`,
        "자동 선택: --auto-select",
      ].join("\n");
      log(state.note);
      return save(state);
    }
    state.status = "running";
    state.note = null;
    await save(state);
    await cleanWorkDirectory(workDirectory(ctx.runDir, "design-base", "candidates"));
  }

  const selected = state.design.candidates.find((candidate) => candidate.index === state.design.selected);

  // 3) 선택 후보를 인라인 reference로 base 클립 생성. 인라인이 거부되면 임시 클론(2-pass)으로 전환한다.
  const clipsDir = await ensureDirectory(join(stageDir, "base-clips"));
  const clipTexts = [];
  for (let index = 0; index < config.base.clip_count; index += 1) {
    const parts = [];
    for (let offset = 0; offset < config.base.lines_per_clip; offset += 1) {
      parts.push(scriptLines[(index * config.base.lines_per_clip + offset) % scriptLines.length]);
    }
    clipTexts.push(parts.join(" "));
  }

  const baseClips = [];
  for (let index = 0; index < clipTexts.length; index += 1) {
    const outputPath = join(clipsDir, `clip-${String(index).padStart(2, "0")}.mp3`);
    baseClips.push({ path: outputPath, text: clipTexts[index] });
    if (await pathExists(outputPath)) continue;

    consumeBudget(state, config, "tts_calls");
    const request = buildTtsRequest(config, { text: clipTexts[index] });
    if (state.design.inline_reference_ok === false) {
      // 2-pass 경로 — 앞서 만든 임시 클론을 reference로 쓴다.
      request.reference_id = state.design.bootstrap_reference_id;
      await requestAudio({
        endpoint: config.fish.tts_endpoint, apiKey, model: config.fish.model, request, outputPath,
      });
    } else {
      try {
        await ttsInlineReference({
          apiKey, model: config.fish.model, request,
          referencePath: selected.path, referenceText: selected.text, outputPath,
        });
        state.design.inline_reference_ok = true;
      } catch (error) {
        if (state.design.inline_reference_ok === true) throw error; // 한 번 성공한 뒤의 실패는 던진다
        log(`인라인 reference 실패(${error.status ?? error.message}) → 2-pass 부트스트랩으로 전환`);
        consumeBudget(state, config, "model_creates");
        const bootstrap = await createCloneModel({
          apiKey, title: `vp-bootstrap-${state.run_id}`,
          clips: [{ path: selected.path, text: selected.text }],
        });
        state.design.inline_reference_ok = false;
        state.design.bootstrap_reference_id = bootstrap.reference_id;
        await save(state);
        request.reference_id = bootstrap.reference_id;
        await requestAudio({
          endpoint: config.fish.tts_endpoint, apiKey, model: config.fish.model, request, outputPath,
        });
      }
    }
    log(`base 클립 ${index + 1}/${clipTexts.length}`);
    await save(state);
  }

  // 4) base 클론 등록
  if (!state.design.base_reference_id) {
    consumeBudget(state, config, "model_creates");
    const model = await createCloneModel({
      apiKey, title: `vp-base-${state.run_id}`, clips: baseClips,
    });
    state.design.base_reference_id = model.reference_id;
    log(`base 클론 등록: ${model.reference_id} (state=${model.state})`);
    await save(state);
  }

  // 5) base centroid + 재앵커링
  return buildCentroidAndReanchor(ctx, scriptLines);
}

// base centroid를 만들고 JA→KO 재앵커링으로 t_op_final을 확정한다.
// 호출자 셋: 클론된 base 경로, 기존 보이스 경로(config.base.reference_id), emotion-loop의
// neutral 승격(centroidDirName="centroid-promoted"). centroidDirName이 산출물 폴더와
// 재앵커링 진단 파일 이름을 가른다.
export async function buildCentroidAndReanchor(ctx, scriptLines, { centroidDirName = "centroid" } = {}) {
  const { config, state, save, apiKey, log } = ctx;
  const stageDir = join(ctx.runDir, "design");
  const workDir = workDirectory(ctx.runDir, "design-base", centroidDirName);

  const centroidDir = await ensureDirectory(join(stageDir, centroidDirName));
  const centroidClips = [];
  for (let index = 0; index < config.base.centroid_line_count; index += 1) {
    const text = scriptLines[index % scriptLines.length];
    const outputPath = join(centroidDir, `line-${String(index).padStart(2, "0")}.mp3`);
    centroidClips.push({ id: `centroid-${index}`, source: outputPath });
    if (await pathExists(outputPath)) continue;
    consumeBudget(state, config, "tts_calls");
    await requestAudio({
      endpoint: config.fish.tts_endpoint, apiKey, model: config.fish.model,
      request: buildTtsRequest(config, { text, referenceId: state.design.base_reference_id }),
      outputPath,
    });
    await save(state);
  }
  const { prepared } = await prepareForEmbedding(
    centroidClips, join(workDir, "wav"), { minSeconds: config.embedding.min_clip_seconds_embed },
  );
  if (prepared.length < 2) throw new Error("centroid용 클립이 부족합니다 (2개 미만).");
  const { path: embPath } = await embedClips(prepared, workDir, "centroid");
  const centroidPath = join(centroidDir, "base-centroid.json");
  const centroid = await buildCentroid(embPath, centroidPath);

  const reanchor = reanchorThreshold({
    tOp: state.calibration.t_op,
    calibration: state.calibration,
    koWithin: centroid.within_pairs,
    reanchorMargin: config.base.reanchor_margin,
    margin: config.calibration.margin,
  });
  if (!reanchor.ok) {
    state.status = "failed";
    state.note = `재앵커링 실패: ${reanchor.reason}`;
    // 진단 파일 이름에 centroidDirName을 섞는다 (기본 경로만 접미 없음).
    const diagnosticsName = centroidDirName === "centroid"
      ? "reanchor-diagnostics.json" : `reanchor-diagnostics.${centroidDirName}.json`;
    await writeJson(join(stageDir, diagnosticsName), {
      reanchor, ko_within: centroid.within_pairs, calibration: state.calibration,
    });
    await save(state);
    throw new Error(state.note);
  }

  state.design.centroid_path = centroidPath;
  state.design.ko_within = centroid.within_pairs;
  state.design.reanchor = reanchor;
  state.design.t_op_final = reanchor.t_op;
  state.stage = "emotion-loop";
  log(`base 프로필 완료. T_op(final)=${reanchor.t_op.toFixed(4)} (${reanchor.reason})`);
  const saved = await save(state);
  await cleanWorkDirectory(workDirectory(ctx.runDir, "design-base"));
  return saved;
}
