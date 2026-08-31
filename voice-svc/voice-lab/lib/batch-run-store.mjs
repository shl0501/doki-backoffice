import { readFile, rm } from "node:fs/promises";
import { join } from "node:path";
import { ensureDirectory } from "#shared";

const keyOf = (row) => `${row.repetition}/${row.letter}/${row.line_index}`;

export function createBatchRunStore({ runId, runDir, characterId, client, voiceSnapshot }) {
  const evidence = new Map();
  // 이미 올린 call — saveManifest는 호출마다 다시 불린다.
  const uploaded = new Set();
  let lines = [];

  // 직접 모드 런의 오디오는 로컬에만 있다. 서버가 object_key·bytes·sha256을 채운다.
  async function uploadDirectAudio(call) {
    const key = keyOf(call);
    if (call.status !== "passed" || call.audio_asset_id || !call.output || uploaded.has(key)) return;
    try {
      await client.uploadCallAudio(
        runId,
        { repetition: call.repetition, letter: call.letter, lineIndex: call.line_index },
        await readFile(call.output),
        "audio/mpeg",
      );
    } catch (error) {
      throw new Error(`call 오디오를 백오피스 API(8788)에 올리지 못했습니다 (run ${runId}, ${key}): ${error.message}`, { cause: error });
    }
    uploaded.add(key);
  }

  return {
    engine: "http",
    runId,
    async recordGeneration() {},
    async recordClassification(classification) { lines = classification.lines; },
    async saveManifest(report) {
      await client.saveRun(runId, {
        run: { ...report, kind: "batch_ab", character_id: characterId,
          finished_at: ["passed", "failed", "classified_only"].includes(report.status) ? new Date().toISOString() : null },
        lines,
        voice_snapshot: voiceSnapshot,
      });
      for (const call of report.results) await client.saveRunCall(runId, call, evidence.get(keyOf(call)) ?? {});
      // 행을 먼저 만든 뒤에 올린다 — 없는 행에 올리면 404다.
      for (const call of report.results) await uploadDirectAudio(call);
    },
    async appendCallEvidence(item) { evidence.set(keyOf(item), item); },
    async segmentTarget(letter, repeatId, lineId) {
      const directory = await ensureDirectory(join(runDir, "segments", letter, repeatId));
      return { path: join(directory, `line-${lineId}.mp3`), letter, repeatId, lineId };
    },
    async saveCombined(letter, repeatId, localPath) {
      const name = `${letter}-${repeatId}.mp3`;
      const saved = await client.uploadRunOutput(runId, name, await readFile(localPath), "audio/mpeg");
      return { output: saved.object_key };
    },
    async sealBlind(mappings) { await client.saveBlindMappings(runId, mappings); },
    async writeEvaluationCsv() {},
    async writeSummary() {},
    async cleanupLocal() { await rm(runDir, { recursive: true, force: true }); },
  };
}
