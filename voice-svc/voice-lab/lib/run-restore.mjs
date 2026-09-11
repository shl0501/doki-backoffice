// 채점 도구가 원격 런을 로컬 디렉터리로 materialize하는 복원 포트.
// 카탈로그 메타데이터와 오디오 객체를 채점 파이프라인의 파일 레이아웃으로 구성하며,
// 이미 구성된 디렉터리는 복원 캐시로 재사용한다. 정본은 DB·S3다.

import { writeFile } from "node:fs/promises";
import { join } from "node:path";

import { ensureDirectory, writeJson } from "#shared";
import { RESULTS_ROOT } from "./paths.mjs";
import { createRunCatalogApi } from "./run-catalog-api.mjs";
import { createProductApi } from "./product-api.mjs";

/**
 * 런 ID를 로컬 런 디렉터리로 바꾼다. `manifest.json`이 이미 있으면 그대로 쓰고,
 * 없으면 카탈로그 export와 오디오 객체를 내려받아 다시 만든다.
 *
 * @returns {{ runDir: string, engine: "pg" }}
 */
export async function materializeRunDir(runId, {
  catalog = createRunCatalogApi(),
  product = createProductApi({
    base: process.env.EMOTION_VOICE_SERVER || "http://127.0.0.1:8787",
    token: process.env.API_TOKEN || null,
  }),
} = {}) {
  if (!/^[\w-]+$/.test(runId)) throw new Error(`런 ID 형식이 아닙니다: ${runId}`);
  const runDir = join(RESULTS_ROOT, runId);

  const { readFile } = await import("node:fs/promises");
  try {
    await readFile(join(runDir, "manifest.json"));
    return { runDir, engine: "pg" };
  } catch { /* 캐시 없음 — DB·S3에서 복원 */ }

  const { run, lines, calls } = await catalog.exportRun(runId);
  if (!run) throw new Error(`카탈로그에 없는 런입니다: ${runId}`);

  const results = [];
  for (const call of calls) {
    const repeatId = String(call.repetition).padStart(2, "0");
    const lineId = String(call.line_index + 1).padStart(3, "0");
    const entry = {
      repetition: call.repetition,
      letter: call.letter,
      condition: call.condition,
      line_index: call.line_index,
      profile_id: call.profile_id,
      status: call.status,
    };
    // 오디오는 `tts_via: "product"` 런이면 제품 API의 asset, 직접 모드 런이면 백오피스 API의 객체에서 온다.
    if (call.status === "passed" && (call.audio_asset_id || call.object_key)) {
      const directory = await ensureDirectory(join(runDir, "segments", call.letter, repeatId));
      const localPath = join(directory, `line-${lineId}.mp3`);
      await writeFile(localPath, call.audio_asset_id
        ? await product.audioAsset(call.audio_asset_id)
        : await catalog.object(call.object_key));
      entry.output = localPath;
    }
    results.push(entry);
  }

  // 채점 도구들이 읽는 v2 매니페스트 모양 그대로 복원한다.
  await writeJson(join(runDir, "manifest.json"), {
    version: run.schema_version ?? 2,
    restored_from: "run-catalog-api",
    started_at: run.started_at,
    status: run.status,
    profile_file: run.profile_file,
    voice_snapshot: run.voice_snapshot ?? null,
    model: run.model,
    temperature: run.temperature,
    top_p: run.top_p,
    repetitions: run.repetitions,
    baseline_profile_id: run.baseline_profile_id,
    planned_fish_calls: run.planned_fish_calls,
    lines: lines.map((line) => ({
      index: line.line_index,
      text: line.text,
      annotated_text: line.annotated_text,
      selected_profile_id: line.selected_profile_id,
      primary_emotion: line.primary_emotion,
      intensity: line.intensity,
      cues: line.cues,
      reason: line.reason,
    })),
    results,
  });

  return { runDir, engine: "pg" };
}
