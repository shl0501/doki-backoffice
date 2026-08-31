import assert from "node:assert/strict";
import { mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { loadEmotionEvidence } from "../evaluation/analysis/run-evidence.mjs";
import { writeStateFile } from "../generation/run-state.mjs";

async function withTempDirectory(run) {
  const directory = await mkdtemp(join(tmpdir(), "voice-lab-state-"));
  try {
    await run(directory);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}

test("state 파일은 임시 파일을 남기지 않고 완성된 JSON으로 교체한다", async () => {
  await withTempDirectory(async (directory) => {
    const path = join(directory, "state", "run-1", "state.json");
    await writeStateFile(path, { version: 1, marker: "first" });
    await writeStateFile(path, { version: 1, marker: "second" });

    assert.deepEqual(JSON.parse(await readFile(path, "utf8")), { version: 1, marker: "second" });
    assert.deepEqual(await readdir(join(directory, "state", "run-1")), ["state.json"]);
  });
});

test("감정 기록은 state를 우선하고 state가 없으면 summary로 폴백한다", async () => {
  await withTempDirectory(async (labRoot) => {
    const statePath = join(labRoot, "state", "run-1", "state.json");
    const summaryPath = join(labRoot, "runs", "run-1", "emotions", "sad", "summary.json");
    await writeStateFile(statePath, { emotions: { sad: { marker: "state" } } });
    await writeStateFile(summaryPath, { marker: "summary" });

    assert.deepEqual(
      await loadEmotionEvidence({ labRoot, runId: "run-1", axis: "sad" }),
      { record: { marker: "state" }, source: "state" },
    );

    const legacySummaryPath = join(labRoot, "runs", "legacy", "emotions", "sad", "summary.json");
    await writeStateFile(legacySummaryPath, { marker: "legacy" });
    assert.deepEqual(
      await loadEmotionEvidence({ labRoot, runId: "legacy", axis: "sad" }),
      { record: { marker: "legacy" }, source: "legacy-summary" },
    );
  });
});
